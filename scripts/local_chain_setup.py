#!/usr/bin/env python
"""One-time local setup for the API <-> worker chain on THIS computer (no GPU, no Pod, no account, no cost, nothing uploaded). Idempotent: running it again refreshes the generated files.
usage:  py -3.12 scripts/local_chain_setup.py            then follow docs/LOCAL_WORKER_INTEGRATION.md
Writes ONLY under out/local_chain/ (git-ignored): stand-in template clips for the ids of web/data/dev/registry.json (tiny generated test patterns, NOT real templates), a worker registry with their
real SHA-256, and two env files with NO secrets: worker.env (the worker's paths) and api.env (overrides for the API: shared SQLite file, shared storage folder, loopback notifier)."""
import hashlib
import json
import os
import shutil
import subprocess
import sys

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
OUT = os.path.join(REPO, "out", "local_chain")
DEV_REGISTRY = os.path.join(REPO, "web", "data", "dev", "registry.json")
PORT = int(os.environ.get("LOCAL_WORKER_PORT", "8899"))


def make_clip(path: str, frames: int, fps: float) -> bool:
    """A tiny test pattern (ffmpeg, if present). The stand-in worker never decodes a template, so a missing ffmpeg only means a placeholder file."""
    ff = shutil.which("ffmpeg")
    if ff:
        r = subprocess.run([ff, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=160x284:rate=%s" % fps, "-frames:v", str(frames), "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "veryfast", path], capture_output=True)
        if r.returncode == 0 and os.path.getsize(path) > 0:
            return True
    with open(path, "wb") as fh:
        fh.write(b"stand-in template placeholder " + os.path.basename(path).encode())
    return False


def main() -> int:
    with open(DEV_REGISTRY, encoding="utf-8") as fh:
        dev = json.load(fh)
    tdir = os.path.join(OUT, "templates")
    os.makedirs(tdir, exist_ok=True)
    for sub in ("storage", "work"):
        os.makedirs(os.path.join(OUT, sub), exist_ok=True)
    entries, real_clips = [], 0
    for t in dev["templates"]:
        fn = t["id"] + ".mp4"                     # the stand-in worker reads the file NAME: mock_fail_* ids reproduce the failed-job screens
        real_clips += make_clip(os.path.join(tdir, fn), min(int(t["frames"]), 60), float(t["fps"]))
        with open(os.path.join(tdir, fn), "rb") as fh:
            sha = hashlib.sha256(fh.read()).hexdigest()
        e = {k: t[k] for k in ("id", "frames", "fps", "width", "height", "mask") if k in t}
        e.update(file=fn, sha256=sha)
        if t.get("faces") == 2:
            e["faces"] = 2
        entries.append(e)
    with open(os.path.join(OUT, "registry.json"), "w", encoding="utf-8") as fh:
        json.dump({"_note": "STAND-IN registry for the local chain: generated test patterns, not real templates. Same ids as web/data/dev/registry.json.", "templates": entries}, fh, indent=1)
    fwd = lambda p: p.replace("\\", "/")             # forward slashes: valid for Python, Node and every env-file parser
    db, storage = fwd(os.path.join(OUT, "jobs.sqlite")), fwd(os.path.join(OUT, "storage"))
    sample = os.path.join(REPO, "docs", "API_HANDOFF", "mock_server", "sample_mock_video.mp4")
    with open(os.path.join(OUT, "worker.env"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(["STORE_BACKEND=sqlite", "JOBS_DB_PATH=" + db, "STORAGE_BACKEND=local", "LOCAL_STORAGE_DIR=" + storage, "TEMPLATES_JSON=" + fwd(os.path.join(OUT, "registry.json")),
                            "TEMPLATES_ROOT=" + fwd(tdir), "WORK_DIR=" + fwd(os.path.join(OUT, "work")), "COST_LOG=" + fwd(os.path.join(OUT, "cost_log.jsonl")), "SAMPLE_VIDEO=" + fwd(sample), ""]))
    with open(os.path.join(OUT, "api.env"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(["# overrides for the API (no secrets): job state and storage shared with the local worker; the worker is told over loopback only", "API_STORE=sqlite", "JOBS_DB_PATH=" + db,
                            "LOCAL_STORAGE_DIR=" + storage, "WORKER_NOTIFIER=local-http", "WORKER_NOTIFY_URL=http://127.0.0.1:%d/" % PORT, ""]))
    print("local chain prepared in %s" % OUT)
    print("  templates: %d (%d generated clips, %d placeholders)" % (len(entries), real_clips, len(entries) - real_clips))
    print("  sample video for the stand-in render: %s (%s)" % (sample, "found" if os.path.isfile(sample) else "MISSING"))
    print("  next: see docs/LOCAL_WORKER_INTEGRATION.md (start the worker, then the API with `npm run dev:chain` in web/)")
    return 0 if os.path.isfile(sample) else 1


if __name__ == "__main__":
    sys.exit(main())
