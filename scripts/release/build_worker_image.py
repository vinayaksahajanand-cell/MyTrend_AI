#!/usr/bin/env python3
"""Build the worker image LOCALLY from a clean, tracked tree, with the git commit written into the image labels.

    py -3.12 -I scripts/release/build_worker_image.py                # dry run: prints the checks and the exact docker command
    py -3.12 -I scripts/release/build_worker_image.py --run          # builds locally (needs Docker); NEVER pushes

Why: the images proud-nod-test-20261218a/b were built from an uncommitted working tree and carry no commit label, so nobody can rebuild
or audit them. This script refuses a dirty tree (unless --allow-dirty, which adds -dirty to the tag; such a tag is refused by the release
gate) and names the image YYYYMMDD-<git sha7>. It does not edit Dockerfile.worker, push to GHCR, switch an endpoint or touch RunPod:
those are separate, owner-approved steps (docs/RELEASE_PIPELINE.md).
"""
import argparse
import datetime
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import release_check as rc  # noqa: E402

IMAGE = "mytrend-worker"
BASE_ARGS = ()


def plan(repo, ref="HEAD", suffix="", allow_dirty=False, today=None):
    """Returns (ok, lines, argv). Pure apart from reading git."""
    sha = rc.git(repo, "rev-parse", "--short=7", ref).strip()
    full = rc.git(repo, "rev-parse", ref).strip()
    day = (today or datetime.date.today()).strftime("%Y%m%d")
    dirty = [r for r in rc.check_clean(repo) if r[0] == rc.FAIL] + [r for r in rc.check_image_inputs(repo, ref) if r[0] == rc.FAIL]
    tag = "%s-%s" % (day, sha) + (("-" + suffix) if suffix else "")
    lines = []
    if dirty:
        if not allow_dirty:
            lines += ["REFUSED: %s - %s" % (n, d) for _, n, d in dirty]
            lines.append("Commit (or move away) the listed work on a release branch first, or pass --allow-dirty for a throw-away local image.")
            return False, lines, None
        tag += "-dirty"
        lines.append("WARNING: building from a dirty tree; tag ends in -dirty and the release gate will refuse it.")
    argv = ["docker", "build", "-f", "infra/docker/Dockerfile.worker", "-t", "%s:%s" % (IMAGE, tag),
            "--label", "org.opencontainers.image.revision=" + full,
            "--label", "org.opencontainers.image.created=" + datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "--label", "org.opencontainers.image.source=mytrend_AI@" + full, "."]
    lines.append("image tag: %s:%s (commit %s)" % (IMAGE, tag, full))
    lines.append("command  : " + " ".join(argv))
    return True, lines, argv


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--ref", default="HEAD")
    ap.add_argument("--suffix", default="")
    ap.add_argument("--allow-dirty", action="store_true")
    ap.add_argument("--run", action="store_true", help="really run docker build (local only)")
    a = ap.parse_args(argv)
    ok, lines, cmd = plan(rc.REPO, a.ref, a.suffix, a.allow_dirty)
    print("\n".join(lines))
    if not ok:
        return 1
    if not a.run:
        print("\nDRY RUN: nothing built. Add --run to build locally. This script never pushes.")
        return 0
    return subprocess.call(cmd, cwd=rc.REPO)


if __name__ == "__main__":
    sys.exit(main())
