#!/usr/bin/env python3
"""Build the GPU worker image LOCALLY, in the documented stages, from a clean tracked tree, with the git commit written into the image labels.

    py -3.12 -I scripts/release/build_worker_image.py                    # dry run: checks + the exact docker commands, builds nothing
    py -3.12 -I scripts/release/build_worker_image.py --run              # builds all three stages locally (needs Docker)
    py -3.12 -I scripts/release/build_worker_image.py --run --test       # ... and runs the offline image test on the result
    py -3.12 -I scripts/release/build_worker_image.py --stage code       # only one stage: code | models | many | all (default)

Stages (tag T = YYYYMMDD-<git sha7>[-suffix]; the deployable image is plain T):
  code    infra/docker/Dockerfile.worker with its REQUIRED build args (pinned FaceFusion runtime base, runpod, psycopg)   -> mytrend-worker:T-code
  models  infra/docker/Dockerfile.worker-models: the 13 verified models, copied from the git-ignored infra_models/ folder -> mytrend-worker:T-models13
  many    infra/docker/model-layer-xseg-many: xseg_2 + xseg_3 and the 15-row manifests (needed by the mask occlusion_many) -> mytrend-worker:T

Why this exists: a plain `docker build` of Dockerfile.worker (the old behaviour of this script) uses python:3.12-slim and makes a 179 MB image with no FaceFusion.
Refuses a dirty tree or untracked Dockerfile inputs (unless --allow-dirty, which adds -dirty to the tag; the release gate refuses such a tag) and refuses a tag that
already exists locally. It NEVER pushes, switches an endpoint, starts a Pod or touches a server: those are separate, owner-approved steps (docs/RELEASE_PIPELINE.md).
"""
import argparse
import datetime
import importlib.util
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import release_check as rc  # noqa: E402

IMAGE = "mytrend-worker"
BASE_IMAGE = ("ghcr.io/vinayaksahajanand-cell/mytrend-facefusion-runtime:3.9.2-cuda13.2.1"
              "@sha256:5594bebdaede27c9a92ed530611794eef469c62d859060a72cb674d24b8ca900")
RUNPOD_VERSION = "2.2.1"
PSYCOPG_VERSION = "3.3.9"
STAGES = ("code", "models", "many")
LAYER_DIR = "infra/docker/model-layer-xseg-many"
MODELS_PROBE = "infra_models/facefusion-3.9.2/2dfan4.onnx"           # present only where the git-ignored verified models live
XSEG_SOURCES = ("out/facefusion_quality_v7/models",)                 # where the two xseg files were downloaded (git-ignored)


def find_models_root(repo, explicit=None):
    """The checkout that holds the git-ignored infra_models/ folder: --models-root, this tree, or the main checkout of the same repository."""
    cands = [explicit] if explicit else []
    cands.append(repo)
    common = rc.git(repo, "rev-parse", "--git-common-dir", check=False).strip()
    if common:
        cands.append(os.path.dirname(os.path.abspath(os.path.join(repo, common))))
    for c in cands:
        if c and os.path.isfile(os.path.join(c, MODELS_PROBE)):
            return os.path.abspath(c)
    return None


def find_xseg_source(repo, models_root):
    for base in (repo, models_root):
        for rel in XSEG_SOURCES:
            d = os.path.join(base or "", rel)
            if base and os.path.isfile(os.path.join(d, "xseg_2.onnx")) and os.path.isfile(os.path.join(d, "xseg_3.onnx")):
                return d
    return None


def _labels(full, now):
    return ["--label", "org.opencontainers.image.revision=" + full,
            "--label", "org.opencontainers.image.created=" + now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "--label", "org.opencontainers.image.source=mytrend_AI@" + full]


def plan(repo, ref="HEAD", suffix="", allow_dirty=False, today=None, stages=STAGES, base=BASE_IMAGE, models_root=None, now=None):
    """Returns (ok, lines, steps). steps = [{name, tag, argv, cwd}]. Pure apart from reading git and looking at files; runs no docker."""
    stages = tuple(s for s in STAGES if s in stages)
    sha = rc.git(repo, "rev-parse", "--short=7", ref).strip()
    full = rc.git(repo, "rev-parse", ref).strip()
    day = (today or datetime.date.today()).strftime("%Y%m%d")
    now = now or datetime.datetime.now(datetime.timezone.utc)
    dirty = [r for r in rc.check_clean(repo) if r[0] == rc.FAIL] + [r for r in rc.check_image_inputs(repo, ref) if r[0] == rc.FAIL]
    tag = "%s-%s" % (day, sha) + (("-" + suffix) if suffix else "")
    lines = []
    if dirty:
        if not allow_dirty:
            lines += ["REFUSED: %s - %s" % (n, d) for _, n, d in dirty]
            lines.append("Commit (or move away) the listed work on a release branch first, or pass --allow-dirty for a throw-away local image.")
            return False, lines, None
        tag += "-dirty"
        lines.append("WARNING: building from a dirty tree; the tag ends in -dirty and the release gate will refuse it.")
    code_tag, m13_tag, final_tag = "%s:%s-code" % (IMAGE, tag), "%s:%s-models13" % (IMAGE, tag), "%s:%s" % (IMAGE, tag)
    steps = []
    if "code" in stages:
        steps.append({"name": "code", "tag": code_tag, "cwd": repo, "argv": [
            "docker", "build", "-f", "infra/docker/Dockerfile.worker", "-t", code_tag, *_labels(full, now),
            "--build-arg", "BASE=" + base, "--build-arg", "INSTALL_RUNPOD=1", "--build-arg", "RUNPOD_VERSION=" + RUNPOD_VERSION,
            "--build-arg", "PSYCOPG_VERSION=" + PSYCOPG_VERSION, "."]})
    if "models" in stages:
        root = find_models_root(repo, models_root)
        if root is None:
            lines.append("REFUSED: the verified models were not found (looked for %s in this tree and in the main checkout); pass --models-root <folder that holds infra_models/>." % MODELS_PROBE)
            return False, lines, None
        steps.append({"name": "models", "tag": m13_tag, "cwd": repo, "argv": [
            "docker", "build", "-f", os.path.join(repo, "infra/docker/Dockerfile.worker-models"), "--build-arg", "WORKER_IMAGE=" + code_tag,
            "-t", m13_tag, *_labels(full, now), root]})
    if "many" in stages:
        steps.append({"name": "many", "tag": final_tag, "cwd": os.path.join(repo, LAYER_DIR), "argv": [
            "docker", "build", "-f", "Dockerfile.worker-models-many", "--build-arg", "WORKER_IMAGE=" + m13_tag, "-t", final_tag, *_labels(full, now), "."]})
    lines.append("tag T = %s ; commit %s ; stages: %s" % (tag, full, ", ".join(stages)))
    for s in steps:
        lines.append("  [%s] -> %s" % (s["name"], s["tag"]))
        lines.append("      " + " ".join(s["argv"]))
    return True, lines, steps


def prepare_xseg(repo, models_root, run):
    """Makes sure the two git-ignored xseg .onnx files are in the layer's models/ folder and match the recorded hashes. Returns (ok, message)."""
    spec = importlib.util.spec_from_file_location("verify_context", os.path.join(repo, LAYER_DIR, "verify_context.py"))
    vc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(vc)
    dest = os.path.join(repo, LAYER_DIR, "models")
    missing = [n for n in ("xseg_2.onnx", "xseg_3.onnx") if not os.path.isfile(os.path.join(dest, n))]
    if missing:
        src = find_xseg_source(repo, find_models_root(repo, models_root))
        if src is None:
            return False, "the model files %s are missing in %s and no source folder was found (see %s/README.md)" % (", ".join(missing), LAYER_DIR + "/models", LAYER_DIR)
        if not run:
            return True, "would copy %s from %s (git-ignored) and verify the hashes" % (", ".join(missing), src)
        for n in missing:
            shutil.copyfile(os.path.join(src, n), os.path.join(dest, n))
    rcode = vc.main()
    return rcode == 0, "verify_context " + ("OK" if rcode == 0 else "FAILED")


def image_exists(tag):
    p = subprocess.run(["docker", "image", "inspect", tag], capture_output=True, text=True)
    return p.returncode == 0


def test_command(repo, steps):
    names = [s["name"] for s in steps]
    final = steps[-1]
    code = next((s["tag"] for s in steps if s["name"] == "code"), None)
    cmd = [sys.executable, "-I", os.path.join(repo, "scripts/test_worker_image.py"), "--image", final["tag"], "--prod", "--runpod-version", RUNPOD_VERSION, "--baked",
           "--models", "15" if "many" in names else "13"]
    if code:
        cmd += ["--base-image", code]
    return cmd


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--ref", default="HEAD")
    ap.add_argument("--suffix", default="")
    ap.add_argument("--stage", default="all", choices=("all",) + STAGES)
    ap.add_argument("--base", default=BASE_IMAGE, help="the FaceFusion runtime base image (default: the pinned digest)")
    ap.add_argument("--models-root", help="folder that holds the git-ignored infra_models/ (default: this tree, then the main checkout)")
    ap.add_argument("--allow-dirty", action="store_true")
    ap.add_argument("--run", action="store_true", help="really run docker build (local only)")
    ap.add_argument("--test", action="store_true", help="after the build, run scripts/test_worker_image.py on the result (offline)")
    a = ap.parse_args(argv)
    stages = STAGES if a.stage == "all" else (a.stage,)
    ok, lines, steps = plan(rc.REPO, a.ref, a.suffix, a.allow_dirty, stages=stages, base=a.base, models_root=a.models_root)
    print("\n".join(lines))
    if not ok:
        return 1
    problems = []
    for s in steps:
        if a.run and image_exists(s["tag"]):
            problems.append("the tag %s already exists locally; use --suffix for a new one (nothing is overwritten)" % s["tag"])
    if a.run:
        made = set()
        for s in steps:
            for arg in s["argv"]:
                if arg.startswith("WORKER_IMAGE=") and arg.split("=", 1)[1] not in made and not image_exists(arg.split("=", 1)[1]):
                    problems.append("stage %s needs the image %s, which does not exist locally (run the earlier stage first)" % (s["name"], arg.split("=", 1)[1]))
            made.add(s["tag"])
    if "many" in stages:
        okx, msg = prepare_xseg(rc.REPO, a.models_root, a.run)
        print("xseg files: " + msg)
        if not okx:
            problems.append(msg)
    if problems:
        print("\n".join("REFUSED: " + p for p in problems))
        return 1
    if not a.run:
        print("\nDRY RUN: nothing built. Add --run to build locally. This script never pushes.")
        return 0
    for s in steps:
        print("\n== building stage %s -> %s" % (s["name"], s["tag"]), flush=True)
        r = subprocess.call(s["argv"], cwd=s["cwd"])
        if r != 0:
            print("STAGE %s FAILED (exit %d); later stages were not run." % (s["name"], r))
            return r
    print("\nBUILT: " + ", ".join(s["tag"] for s in steps) + "  (local only, not pushed)")
    if a.test:
        cmd = test_command(rc.REPO, steps)
        print("\n== offline image test: " + " ".join(cmd), flush=True)
        return subprocess.call(cmd, cwd=rc.REPO)
    return 0


if __name__ == "__main__":
    sys.exit(main())
