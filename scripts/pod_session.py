#!/usr/bin/env python
"""Helper for the owner's Pod approval file used by the RemotePodRunner (worker/remote_pod.py). The file is the owner's written approval of ONE Pod session; Claude writes it only after the owner
has given the Pod id, the rate, the cost cap and an explicit go (see docs/REMOTE_POD_RUNNER.md). It lives in out/pod_session/ (git-ignored) and is read again before every job.

  py -3.12 scripts/pod_session.py template                     print an example (placeholders; it does NOT validate: fill in the real values)
  py -3.12 scripts/pod_session.py check [FILE]                 validate the file and show the session limits and the cost ESTIMATE so far. No network.
  py -3.12 scripts/pod_session.py link-models [FILE]           (Network Volume Pods) point FaceFusion's models folder at /workspace/mytrend_models on the approved Pod, using the same safe
                                                               rmdir-only/ln -s step as the lifecycle manager (SshPodPrep.link_cmd): it never overwrites, deletes or hides data. Run it ONCE per new Pod,
                                                               BEFORE preflight. Needs a running, approved Pod; changes nothing but that one link.
  py -3.12 scripts/pod_session.py preflight [FILE]             connect to the approved Pod, upload ONLY the agent (and verify_swap.py), run the read-only readiness check. NEEDS a running, approved Pod.
                                                               Also compares the CRC32 of every required model on the Pod (its <name>.hash file) with the verified manifest (MODEL_MANIFEST_SHA /
                                                               MODEL_MANIFEST_CRC, default infra_models/facefusion-3.9.2/); without a usable manifest it refuses (exit 2) instead of answering READY.
Exit codes: 0 ok, 1 not ready or invalid, 2 usage.  Nothing here starts, stops or pays for a Pod."""
import json
import os
import sys
import time

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, REPO)
DEFAULT = os.path.join(REPO, "out", "pod_session", "approval.json")

TEMPLATE = {
    "approved_pod_id": "<pod id from the console, lowercase letters and digits>",
    "host": "<IP from 'SSH over exposed TCP'>",
    "port": 0,
    "key_path": "C:/Users/<you>/.ssh/id_ed25519",
    "rate_per_hour": 0.59,
    "cost_cap_usd": 0.25,
    "deploy_epoch": "<Unix seconds of the Pod's Deploy time; see docs/REMOTE_POD_RUNNER.md for the one-line command>",
    "no_new_job_after_s": 1200,
    "hard_stop_s": 1500,
    "max_jobs": 3,
    "remote_cleanup": True,
    "note": "<what the owner approved, in the owner's words>",
}


DEFAULT_MANIFEST_DIR = os.path.join(REPO, "infra_models", "facefusion-3.9.2")
PERSISTENT_MODELS_DIR = "/workspace/mytrend_models"          # on the Network Volume (verified 13 models, Phase 1B persistence test 2026-12-07)


def link_models(session, run=None, models_dir=PERSISTENT_MODELS_DIR):
    """Link FaceFusion's models folder to the persistent models folder on the Pod. Returns a list of problems ([] = linked). Reuses the lifecycle manager's step: only `mkdir -p`, `rmdir`
    (fails on a non-empty folder) and `ln -s` (never -f); a wrong link or a non-empty folder is left alone and reported."""
    import subprocess
    from worker.pod_control import PodControlError
    from worker.pod_lifecycle import LifecyclePolicy, SshPodPrep
    prep = SshPodPrep(run=run or subprocess.run, timeout_s=60.0)
    try:
        return prep.link_models(session, LifecyclePolicy(session.approved_pod_id, session.key_path, models_dir=models_dir))
    except PodControlError as exc:
        return [str(exc)]


def manifest_from_env(environ):
    """The verified model manifest (name -> (sha256, crc32)) the Pod's models are compared with. Environment first (the same names the worker uses), else the repository's manifest. Raises ValueError
    when it cannot be read or is empty: a readiness answer without the CRC comparison would be weaker than the worker's own check at job time."""
    from worker.models import parse_manifest
    sha = environ.get("MODEL_MANIFEST_SHA") or os.path.join(DEFAULT_MANIFEST_DIR, "MANIFEST.sha256")
    crc = environ.get("MODEL_MANIFEST_CRC") or os.path.join(DEFAULT_MANIFEST_DIR, "MANIFEST.crc")
    if not (os.path.isfile(sha) and os.path.isfile(crc)):
        raise ValueError("the model manifest files were not found (MODEL_MANIFEST_SHA / MODEL_MANIFEST_CRC)")
    manifest = parse_manifest(sha, crc)
    if not manifest:
        raise ValueError("the model manifest is empty or unreadable")
    return manifest


def make_readiness(session, guard, registry, environ, channel_factory=None, agent_files=None):
    """The readiness check of `preflight`: the same PodReadiness the worker uses, WITH the verified manifest so the Pod's model CRCs are compared. Every model the registry needs must be in the manifest."""
    from worker.models import required_for_registry
    from worker.remote_pod import PodReadiness, SshChannel
    manifest = manifest_from_env(environ)
    missing = [n for n in required_for_registry(registry) if n not in manifest]
    if missing:
        raise ValueError("required models are not in the manifest: " + ", ".join(missing))
    return PodReadiness(lambda: session, channel_factory or (lambda sess: SshChannel(sess)), guard, registry, agent_files, manifest=manifest)


def main(argv):
    if not argv or argv[0] not in ("template", "check", "preflight", "link-models"):
        print(__doc__); return 2
    if argv[0] == "template":
        print(json.dumps(TEMPLATE, indent=2)); return 0
    path = argv[1] if len(argv) > 1 else DEFAULT
    from worker.remote_pod import PodSessionError, SessionGuard, load_session
    try:
        s = load_session(path)
    except PodSessionError as exc:
        print("NOT APPROVED: %s" % exc); return 1
    g = SessionGuard()
    e = g.elapsed(s)
    ok, why = g.allows_new_job(s)
    print("approval OK for Pod %s at %s:%d" % (s.approved_pod_id, s.host, s.port))
    print("  rate $%.2f/h, cap $%.2f, max %d job(s), no new job after %d s, hard stop %d s" % (s.rate_per_hour, s.cost_cap_usd, s.max_jobs, s.no_new_job_after_s, s.hard_stop_s))
    print("  Pod time so far %.0f s, ESTIMATED cost so far $%.3f (an estimate: the bill comes from RunPod)" % (e, g.estimate(s)))
    print("  a new job would %s (%s)" % ("be allowed" if ok else "be REFUSED", why))
    if argv[0] == "check":
        return 0 if ok else 1
    if argv[0] == "link-models":
        if not ok:
            print("NOT LINKED: the session does not allow work now (%s)" % why); return 1
        problems = link_models(s)
        print("MODELS LINKED: FaceFusion's models folder points to %s" % PERSISTENT_MODELS_DIR if not problems else "NOT LINKED: " + "; ".join(problems))
        return 0 if not problems else 1
    from worker.templates import TemplateRegistry
    reg_path, root = os.environ.get("TEMPLATES_JSON"), os.environ.get("TEMPLATES_ROOT")
    if not reg_path or not root:
        print("preflight needs TEMPLATES_JSON and TEMPLATES_ROOT (the registry the worker will use)"); return 2
    try:                                                                       # BEFORE any connection: the manifest must be usable
        readiness = make_readiness(s, g, TemplateRegistry.load(reg_path, root), os.environ)
    except ValueError as exc:
        print("NOT CHECKED: %s" % exc); return 2
    print("  model CRC32 comparison: ON (%d models in the verified manifest)" % len(readiness.manifest))
    r = readiness.check()
    print("READY" if r.ok else "NOT READY: " + "; ".join(r.problems))
    return 0 if r.ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
