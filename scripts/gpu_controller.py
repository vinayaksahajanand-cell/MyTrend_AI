"""Entry point of the hosted GPU controller (Stage C2.3). NOT started by anything in this repository; the owner runs it deliberately, later.

  py -3.12 scripts/gpu_controller.py --policy <policy.json> --check            offline: validates the policy and that the settings exist; contacts nothing
  py -3.12 scripts/gpu_controller.py --policy <policy.json> --run [--interval 10] [--max-ticks N]

Settings come from the environment, by NAME only (values are never printed): GPU_LEDGER_DATABASE_URL (PostgreSQL role mytrend_controller) and RUNPOD_API_KEY.
In this stage the program REFUSES a policy with auto_start_enabled=true: it can never start a Pod. With auto_stop_enabled=true, --run may STOP the one approved Pod when no session owns it
(or at idle / budget end). Readiness (pinned SSH host key, agent install, GPU/FaceFusion/model checks, model SHA-256, Pod boot identity; background thread) is implemented but UNVERIFIED
against a real Pod. The controller does not start a Pod that could not become ready (no pin, provider boot identity unattested, manifest or required-model list unavailable).
Template registry for the required-model list: TEMPLATES_JSON and TEMPLATES_ROOT (both must be set; no default).
"""
import argparse
import os
import secrets
import socket
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from worker.gpu_controller import HostedGpuController                       # noqa: E402
from worker.gpu_ledger import GpuLedgerError, PostgresGpuLedger, postgres_demand   # noqa: E402
from worker.gpu_readiness import GpuReadiness                                 # noqa: E402
from worker.pod_control import RunPodRestControl                             # noqa: E402
from worker.pod_lifecycle import PolicyError, load_policy                    # noqa: E402

DSN_VAR, KEY_VAR = "GPU_LEDGER_DATABASE_URL", "RUNPOD_API_KEY"
DEFAULT_MANIFEST_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "infra_models", "facefusion-3.9.2")


def manifest_paths(environ):
    return (environ.get("MODEL_MANIFEST_SHA") or os.path.join(DEFAULT_MANIFEST_DIR, "MANIFEST.sha256"), environ.get("MODEL_MANIFEST_CRC") or os.path.join(DEFAULT_MANIFEST_DIR, "MANIFEST.crc"))


def manifest_from_env(environ):
    """The verified manifest (MODEL_MANIFEST_SHA / MODEL_MANIFEST_CRC, else the repository's) as name -> (sha256, crc). Unreadable or empty gives {} = not ready."""
    from worker.models import parse_manifest
    sha, crc = manifest_paths(environ)
    try:
        return dict(parse_manifest(sha, crc)) if os.path.isfile(sha) and os.path.isfile(crc) else {}
    except Exception:
        return {}


def expected_sha_from_env(environ):
    return {n: v[0] for n, v in manifest_from_env(environ).items()}


def required_from_env(environ):
    """The models the ACTIVE templates need: from the template registry named by TEMPLATES_JSON and TEMPLATES_ROOT (both must be set: there is no default). [] = unavailable = not ready."""
    tj, tr = environ.get("TEMPLATES_JSON"), environ.get("TEMPLATES_ROOT")
    if not tj or not tr:
        return []
    try:
        from worker.config import Limits
        from worker.models import required_for_registry
        from worker.templates import TemplateRegistry
        return list(required_for_registry(TemplateRegistry.load(tj, tr, Limits())))
    except Exception:
        return []


def agent_files_default():
    from worker.remote_pod import default_agent_files
    return default_agent_files()


def make_ready_check(policy, environ, run_factory=None):
    """The readiness port of the controller (checks run in a background thread, over the pinned SSH transport only). Nothing here contacts anything until a session is initializing."""
    from worker.gpu_readiness import manifest_digest_of_files
    return GpuReadiness(policy, manifest=lambda: manifest_from_env(environ), manifest_digest=lambda: manifest_digest_of_files(*manifest_paths(environ)),
                        required=lambda: required_from_env(environ), agent_files=agent_files_default, run_factory=run_factory)


def holder_id() -> str:
    host = "".join(c for c in socket.gethostname() if c.isalnum())[:12] or "host"
    return ("ctl-%s-%d-%s" % (host, os.getpid(), secrets.token_hex(3)))[:64]


def main(argv=None, environ=None, out=None, ledger_factory=None, control_factory=None, sleep=time.sleep) -> int:
    environ = os.environ if environ is None else environ
    out = out or sys.stdout
    ap = argparse.ArgumentParser(description="Hosted GPU controller (never starts a Pod in this stage).")
    ap.add_argument("--policy", required=True)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--run", action="store_true")
    ap.add_argument("--interval", type=float, default=10.0)
    ap.add_argument("--max-ticks", type=int, default=0)
    try:
        a = ap.parse_args(argv)
    except SystemExit:
        return 2
    if a.check == a.run:
        print("choose exactly one of --check or --run", file=out); return 2
    if not 2.0 <= a.interval <= 15.0:
        print("--interval must be between 2 and 15 seconds (the lease must not expire between ticks)", file=out); return 2
    try:
        policy = load_policy(a.policy)
    except PolicyError as e:
        print("policy refused: %s" % str(e)[:200], file=out); return 1
    if policy.auto_start_enabled:
        print("refused: auto_start_enabled is true. This stage can never start a Pod; set it to false.", file=out); return 2
    dsn = environ.get(DSN_VAR, "")
    if not dsn.startswith(("postgresql://", "postgres://")):
        print("%s is not set to a postgresql:// URL" % DSN_VAR, file=out); return 1
    if a.check:
        probs = make_ready_check(policy, environ).start_problems()
        print("OK: policy valid (pod %s, auto_start off, auto_stop %s). %s is set; %s %s. SSH host key %s; model manifest %s. Provider boot identity: %s. Nothing was contacted." %
              (policy.approved_pod_id, "ON" if policy.auto_stop_enabled else "off", DSN_VAR, KEY_VAR, "is set" if environ.get(KEY_VAR) else "is NOT set",
               "pinned (%s)" % policy.ssh_host_key_fingerprint if policy.ssh_host_key_public else "NOT pinned: a started Pod would never be ready",
               "readable (%d models)" % len(expected_sha_from_env(environ)) if expected_sha_from_env(environ) else "NOT readable",
               "required and attested by the owner" if policy.require_provider_boot_id and policy.provider_boot_id_verified else ("required but UNVERIFIED" if policy.require_provider_boot_id else "not required (in-Pod token only)")),
              file=out)
        if probs:
            print("A Pod could NOT become ready with this setup yet (the controller will not start one): " + "; ".join(probs), file=out)
        return 0
    if not environ.get(KEY_VAR) and control_factory is None:
        print("%s is not set" % KEY_VAR, file=out); return 1
    try:
        ledger = (ledger_factory or PostgresGpuLedger)(dsn)
        control = (control_factory or (lambda: RunPodRestControl(key_env=KEY_VAR, timeout_s=20.0)))()
    except (GpuLedgerError, ValueError) as e:
        print("could not set up: %s" % type(e).__name__, file=out); return 1
    ctl = HostedGpuController(policy, ledger, control, postgres_demand(ledger) if hasattr(ledger, "demand") else (lambda: None), make_ready_check(policy, environ), holder=holder_id())
    last, n = None, 0
    try:
        while True:
            s = ctl.tick()
            key = (s["phase"], s["needs_attention"])
            if key != last:
                print("phase=%s%s" % (s["phase"], (" ATTENTION: " + s["needs_attention"]) if s["needs_attention"] else ""), file=out); last = key
            n += 1
            if a.max_ticks and n >= a.max_ticks:
                break
            sleep(a.interval)
    except KeyboardInterrupt:
        pass
    finally:
        ctl.close()                                                              # cancel the background readiness check (a thread that does not stop is reported, not hidden)
        ctl.lease.release()
        close = getattr(ledger, "close", None)
        if close:
            close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
