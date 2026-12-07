"""Standalone, single-shot Pod readiness probe (Stage C2.6, Phase 0). Runs the EXISTING GpuReadiness checks once against ONE Pod you already started yourself, prints the result and exits.
It has no database, no RunPod API call, no controller, no loop, no retry and no way to start, stop, create or edit a Pod. Its only network traffic (with --run) is the pinned SSH of GpuReadiness.

  py -3.12 scripts/readiness_probe.py --policy <private policy.json> --check
        offline: validates the policy and says whether a Pod COULD pass (pin, boot-identity attestation, manifest, required models, agent file). Contacts nothing.
  py -3.12 scripts/readiness_probe.py --policy <private policy.json> --run --host <Pod public IP> --port <public SSH port> --provider-boot <the Pod record's startedAt (or lastStartedAt) value> [--max-seconds 300]
        ONE readiness run over the pinned SSH transport (StrictHostKeyChecking=yes, only the key pinned in the policy, ed25519 only), then the controller's independent evidence check.

Exit codes: 0 ready and the evidence confirmed; 1 not ready (the problems are printed; a transient problem is NOT retried); 2 bad usage or policy; 3 host key mismatch (fatal); 4 the wall-clock limit was reached and the local ssh was killed.
The probe changes NO readiness rule: with require_provider_boot_id true (the default) and provider_boot_id_verified false it stops at the static check and never opens SSH. There is no override flag.
Models come from MODEL_MANIFEST_SHA / MODEL_MANIFEST_CRC (default: the repository's verified manifest); the required models from TEMPLATES_JSON and TEMPLATES_ROOT (both must be set).
Output never contains the host, the port, a key, a key path or any command output.
"""
import argparse
import os
import sys
import threading

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from scripts.gpu_controller import expected_sha_from_env, make_ready_check   # noqa: E402
from worker import ssh_pin                                                    # noqa: E402
from worker.gpu_readiness import Cancelled, ReadyKey                          # noqa: E402
from worker.pod_control import BOOT_RE, PodInfo                               # noqa: E402
from worker.pod_lifecycle import PolicyError, load_policy                     # noqa: E402


def main(argv=None, environ=None, out=None, ready_factory=None, run_factory=None) -> int:
    environ = os.environ if environ is None else environ
    out = out or sys.stdout
    ap = argparse.ArgumentParser(description="Single-shot Pod readiness probe (one run, then exit).")
    ap.add_argument("--policy", required=True)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--run", action="store_true")
    ap.add_argument("--host")
    ap.add_argument("--port", type=int)
    ap.add_argument("--provider-boot")
    ap.add_argument("--max-seconds", type=float, default=300.0)
    try:
        a = ap.parse_args(argv)
    except SystemExit:
        return 2
    if a.check == a.run:
        print("choose exactly one of --check or --run", file=out); return 2
    if not 10.0 <= a.max_seconds <= 900.0:
        print("--max-seconds must be between 10 and 900", file=out); return 2
    try:
        policy = load_policy(a.policy)
    except PolicyError as e:
        print("policy refused: %s" % str(e)[:200], file=out); return 2
    if policy.auto_start_enabled:
        print("refused: auto_start_enabled is true. The probe is for a Pod you started yourself; set it to false.", file=out); return 2
    g = (ready_factory or make_ready_check)(policy, environ, run_factory)
    static = g.start_problems()
    if a.check:
        print("policy valid (pod %s). SSH host key %s; boot identity: %s; model manifest %s. Nothing was contacted." %
              (policy.approved_pod_id, "pinned" if policy.ssh_host_key_public else "NOT pinned",
               "required and attested by the owner" if policy.require_provider_boot_id and policy.provider_boot_id_verified else ("required but UNVERIFIED" if policy.require_provider_boot_id else "not required (in-Pod token only)"),
               "readable (%d models)" % len(expected_sha_from_env(environ)) if expected_sha_from_env(environ) else "NOT readable"), file=out)
        if static:
            print("A Pod could NOT pass readiness with this setup yet: " + "; ".join(static), file=out)
        return 1 if static else 0
    if a.host is None or a.port is None:
        print("--run needs --host and --port (the Pod's public SSH address, from the console)", file=out); return 2
    if a.provider_boot is not None and not BOOT_RE.fullmatch(a.provider_boot):
        print("--provider-boot is malformed", file=out); return 2
    if static:                                                                  # the same static refusal the controller applies: no SSH is opened
        print("NOT READY (static): " + "; ".join(static), file=out); return 1
    try:
        ssh_pin.known_hosts_line(a.host, a.port, policy.ssh_host_key_public)   # validates host and port; the value is never printed
    except ssh_pin.PinError:
        print("--host or --port is malformed", file=out); return 2
    key = ReadyKey(0, 0, policy.approved_pod_id, a.provider_boot, a.host, a.port)
    info = PodInfo(policy.approved_pod_id, "RUNNING", a.host, a.port)
    cancel = threading.Event()
    timer = threading.Timer(a.max_seconds, cancel.set)
    timer.daemon = True
    timer.start()
    try:
        res = g.run_check(key, info, cancel=cancel)                              # ONE run: no loop, no retry
    except Cancelled:
        print("STOPPED: the wall-clock limit of %.0f s was reached; the local ssh process was killed (a remote command is not guaranteed to have stopped)." % a.max_seconds, file=out); return 4
    except Exception as e:
        print("NOT READY: the probe failed unexpectedly (%s)" % type(e).__name__, file=out); return 1
    finally:
        timer.cancel()
    if res.status != "ready":
        print("NOT READY (%s): %s" % (res.status, "; ".join(res.problems) or "no detail"), file=out)
        if res.status == "fatal":
            print("The Pod's SSH host key does not match the pin. Do not retry; stop the Pod in the console.", file=out); return 3
        return 1
    bad = g.verify(res, key)
    if bad:
        print("NOT READY: the evidence was NOT confirmed independently: " + "; ".join(bad), file=out); return 1
    print("READY (this single run): %d models verified against the manifest, evidence confirmed independently. This does not attest the provider boot identity; that stays your decision." % res.evidence["models_checked"], file=out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
