"""Read-only check of a GPU lifecycle policy against the real Pod. For the OWNER to run (never started by a test or by the manager):

    py -3.12 -m worker.pod_policy_check <policy.json>                 policy file checks + ONE read-only GET of the approved Pod, then PASS/FAIL per check
    py -3.12 -m worker.pod_policy_check <policy.json> --offline       policy file checks only (no network, no key needed)
    py -3.12 -m worker.pod_policy_check <policy.json> --list-fields   ONE read-only GET: prints the FIELD NAMES of the Pod record (never values; free-form maps such as environment variables and
                                                                      ports collapse to placeholders; cannot be combined with --offline; without a policy file use `python -m worker.pod_control
                                                                      --fields <pod id>`) so the datacenter, cloud and image
                                                                      field names RunPod really uses can be confirmed
    add --json for machine-readable output

What it can NOT do: start, stop, create, edit or terminate anything (it only uses `PodControl.get`). It never prints the API key, the SSH key path or content, a URL, a response body, or a credential.
The identity checks are the SAME function the manager enforces (worker.pod_lifecycle.identity_checks), so a PASS here is what the manager will accept. Exit code 0 = no blocking problem,
1 = at least one FAIL or UNREADABLE (a fact the Pod record does not show FAILS CLOSED), 2 = bad usage or an invalid policy file."""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import List, Mapping, Optional, Sequence, Tuple

from .pod_control import PodControl, PodControlError, PodInfo, RunPodRestControl
from .pod_lifecycle import BLOCKING, LifecyclePolicy, PolicyError, identity_checks, load_policy

Check = Tuple[str, str, str]          # (name, status, detail); status: PASS FAIL UNREADABLE NOT_CONFIGURED NOT_CHECKED INFO


def policy_checks(p: LifecyclePolicy, environ: Mapping[str, str], online: bool, key_env: str = "RUNPOD_API_KEY") -> List[Check]:
    """Checks that need only the policy file and this PC (never prints the key, the path or the file content)."""
    out: List[Check] = [("policy_file", "PASS", "the policy file is valid")]
    out.append(("api_key", "PASS" if environ.get(key_env) else ("FAIL" if online else "INFO"), "%s is %s" % (key_env, "set" if environ.get(key_env) else "not set (needed for the online check and for start/stop)")))
    out.append(("ssh_key_file", "PASS" if os.path.isfile(p.key_path) else "FAIL", "the SSH private key file %s on this PC" % ("exists" if os.path.isfile(p.key_path) else "was not found")))
    out.append(("auto_start", "INFO", "ENABLED" if p.auto_start_enabled else "disabled (safe default)"))
    out.append(("auto_stop", "INFO", "enabled" if p.auto_stop_enabled else "DISABLED: an idle Pod is never stopped automatically"))
    out.append(("limits", "INFO", "price ceiling $%.3f/h, session cap $%.2f, daily cap $%.2f, idle stop %d s" % (p.rate_ceiling_per_hour, p.session_cap_usd, p.daily_cap_usd, int(p.idle_grace_s))))
    out.append(("strict_identity", "INFO", "on" if p.strict_identity else "OFF (auto-start would not require datacenter, cloud, image digest and network volume)"))
    for name, val in (("expected_datacenter", p.expected_datacenter), ("expected_cloud", p.expected_cloud), ("expected_image_digest", p.expected_image_digest), ("network_volume_id", p.network_volume_id)):
        out.append((name, "PASS" if val else "NOT_CONFIGURED", "configured" if val else "not configured: this identity fact is NOT enforced"))
    out.append(("pod_replacement", "INFO", "automatic Pod creation, replacement and termination are not available in this version"))
    return out


def pod_checks(p: LifecyclePolicy, info: PodInfo) -> List[Check]:
    out: List[Check] = list(identity_checks(p, info))
    if info.cost_per_hr is None:
        out.append(("price", "UNREADABLE", "the Pod's hourly price could not be read"))
    elif info.cost_per_hr <= p.rate_ceiling_per_hour + 1e-9:
        out.append(("price", "PASS", "$%.3f/h is within the ceiling $%.3f/h" % (info.cost_per_hr, p.rate_ceiling_per_hour)))
    else:
        out.append(("price", "FAIL", "$%.3f/h is above the ceiling $%.3f/h" % (info.cost_per_hr, p.rate_ceiling_per_hour)))
    out.append(("pod_state", "INFO", "status %s (a start needs EXITED)" % info.status[:20]))
    return out


def main(argv: Optional[Sequence[str]] = None, control: Optional[PodControl] = None, environ: Optional[Mapping[str, str]] = None, out=None) -> int:
    out = out or sys.stdout
    ap = argparse.ArgumentParser(prog="python -m worker.pod_policy_check", description="Read-only check of a GPU lifecycle policy against the real Pod.")
    ap.add_argument("policy"); ap.add_argument("--offline", action="store_true"); ap.add_argument("--list-fields", action="store_true"); ap.add_argument("--json", action="store_true")
    try:
        a = ap.parse_args(argv)
    except SystemExit:
        return 2
    if a.offline and a.list_fields:                                        # contradictory: listing fields IS a request to RunPod
        msg = "--list-fields needs ONE read-only request to RunPod, so it cannot be combined with --offline (which makes no network request). Use one of them. Nothing was requested."
        print(json.dumps({"ok": False, "error": "conflicting_options", "reason": msg}) if a.json else "FAIL options: " + msg, file=out)
        return 2
    env = os.environ if environ is None else environ
    try:
        p = load_policy(a.policy)
    except PolicyError as e:
        print(json.dumps({"ok": False, "error": "policy_invalid", "reason": str(e)[:200]}) if a.json else "FAIL policy_file: %s" % str(e)[:200], file=out)
        return 2
    ctl = control
    if not a.offline and ctl is None:
        ctl = RunPodRestControl(environ=env)
    if a.list_fields:
        try:
            names = ctl.get_field_names(p.approved_pod_id)                   # type: ignore[union-attr]
        except PodControlError as e:
            print("FAIL pod_read: %s (%s)" % (str(e)[:160], e.kind), file=out); return 1
        print(json.dumps({"fields": names}) if a.json else "Pod record field names (no values):\n  " + "\n  ".join(names), file=out)
        return 0
    checks = policy_checks(p, env, online=not a.offline)
    if not a.offline:
        try:
            checks += pod_checks(p, ctl.get(p.approved_pod_id))              # type: ignore[union-attr]  (ONE read-only GET)
        except PodControlError as e:
            checks.append(("pod_read", "FAIL", "%s (%s)" % (str(e)[:160], e.kind)))
    bad = [n for n, s, _ in checks if s in BLOCKING or (s == "FAIL")]
    if a.json:
        print(json.dumps({"ok": not bad, "online": not a.offline, "checks": [{"check": n, "status": s, "detail": d} for n, s, d in checks], "blocking": bad}), file=out)
    else:
        for n, s, d in checks:
            print("[%s] %s%s" % (s, n, (": " + d) if d else ""), file=out)
        print("RESULT: %s%s" % ("PASS" if not bad else "FAIL", "" if not bad else " (" + ", ".join(bad) + ")") + ("  [offline: the Pod itself was NOT checked]" if a.offline else ""), file=out)
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
