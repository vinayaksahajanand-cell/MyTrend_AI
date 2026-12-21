#!/usr/bin/env python3
"""Offline release gate for Mytrend_AI (stdlib only; contacts nothing; prints names and paths, never values).

    py -3.12 -I scripts/release/release_check.py                       # check the working tree + HEAD
    py -3.12 -I scripts/release/release_check.py --ref release/stable  # check a ref (tree checks use that ref)
    py -3.12 -I scripts/release/release_check.py --image-tag 20261221-ab12cd3 --production-ref 7e58837

Exit code 0 = no FAIL (WARN lines are listed), 1 = at least one FAIL. It is a gate for a RELEASE: run it before building an image or
deploying. It does not build, push, deploy or change anything.

Checks
  R1 ref          the ref exists; the branch name is shown (a release is cut from release/* or main, never from feature/*)
  R2 clean        no modified or untracked files in the deploy paths (worker, image scripts, Dockerfiles, web, frontend/src, SQL)
  R3 image inputs every file the worker Dockerfile COPYs is tracked in git (an untracked COPY source builds an image nobody can rebuild)
  R4 deny paths   no experiment/benchmark/env file inside the release tree
  R5 media        no NEW tracked video/model/photo file (the old ones are a known, owner-level issue: infra/release/known_tracked_media.txt)
  R6 flags        every ADMIN_WORKER_* and worker env name found in the code is documented in docs/FEATURE_FLAGS.md
  R7 defaults     experimental worker switches default to OFF (config_from_env with an empty environment)
  R8 production   (--production-ref) the release ref contains the commit that production runs
  R9 image tag    (--image-tag) tag looks like YYYYMMDD-<git sha7>[-suffix] and its sha is the ref's sha
"""
import argparse
import fnmatch
import os
import re
import subprocess
import sys

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
DEPLOY_PATHS = ("worker/", "scripts/verify_swap.py", "scripts/count_faces.py", "infra/docker/", "infra/sql/", "web/", "frontend/src/", "frontend/package.json")
MEDIA_RE = re.compile(r"\.(mp4|mov|mkv|webm|avi|m4v|wmv|onnx|pth|pt|safetensors|ckpt|mp3|wav|m4a|aac|flac|ogg|jpg|jpeg)$", re.I)
MEDIA_OK_PREFIXES = ("frontend/", "web/", "docs/", "worker/assets/")          # product assets and documentation screenshots
TAG_RE = re.compile(r"^(\d{8})-([0-9a-f]{7})(-[a-z0-9][a-z0-9.]*)?$")
PASS, WARN, FAIL = "PASS", "WARN", "FAIL"


def _read(path, **kw):
    with open(path, encoding="utf-8", **kw) as fh:
        return fh.read()


def git(repo, *args, check=True):
    p = subprocess.run(["git", "-C", repo] + list(args), capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and p.returncode != 0:
        raise RuntimeError("git %s failed: %s" % (" ".join(args), p.stderr.strip()[:200]))
    return p.stdout


def tree_files(repo, ref):
    return [l for l in git(repo, "ls-tree", "-r", "--name-only", ref).splitlines() if l]


def read_lines(path):
    if not os.path.isfile(path):
        return []
    return [l.strip() for l in _read(path).splitlines() if l.strip() and not l.strip().startswith("#")]


def check_ref(repo, ref):
    try:
        sha = git(repo, "rev-parse", "--verify", ref + "^{commit}").strip()
    except RuntimeError:
        return [(FAIL, "R1 ref", "ref %r does not exist" % ref)], None
    branch = git(repo, "rev-parse", "--abbrev-ref", ref, check=False).strip()      # the ref being released, not whatever is checked out now
    note = "ref %s = %s (branch %s)" % (ref, sha[:7], branch)
    if branch.startswith("feature/") or branch.startswith("wip"):
        return [(FAIL, "R1 ref", note + " - never release from an experimental branch")], sha
    return [(PASS, "R1 ref", note)], sha


def check_clean(repo):
    out = git(repo, "status", "--porcelain", "--untracked-files=all")
    bad_mod, bad_new = [], []
    for line in out.splitlines():
        code, path = line[:2], line[3:].strip().strip('"')
        if not path.startswith(DEPLOY_PATHS):
            continue
        (bad_new if code == "??" else bad_mod).append(path)
    if bad_mod or bad_new:
        det = "modified: %s | untracked: %s" % (", ".join(bad_mod[:8]) or "none", ", ".join(bad_new[:8]) or "none")
        return [(FAIL, "R2 clean", "deploy paths have uncommitted work (%d modified, %d untracked): %s" % (len(bad_mod), len(bad_new), det))]
    return [(PASS, "R2 clean", "no modified or untracked file in the deploy paths")]


def _glob(path, pattern):
    """Docker-style glob: `*` does not cross a folder boundary (fnmatch's would)."""
    return path.count("/") == pattern.count("/") and fnmatch.fnmatch(path, pattern)


def _file_at(repo, ref, rel):
    """File content at a ref (None if absent). ref=None reads the working tree."""
    if ref is None:
        path = os.path.join(repo, rel)
        return _read(path) if os.path.isfile(path) else None
    p = subprocess.run(["git", "-C", repo, "show", "%s:%s" % (ref, rel)], capture_output=True, text=True, encoding="utf-8", errors="replace")
    return p.stdout if p.returncode == 0 else None


def dockerfile_copy_sources(repo, ref=None, dockerfile="infra/docker/Dockerfile.worker"):
    text = _file_at(repo, ref, dockerfile)
    if text is None:
        return None
    srcs = []
    for line in text.splitlines():
        m = re.match(r"\s*COPY\s+(?:--\S+\s+)*(.+?)\s+(\S+)\s*$", line)
        if m:
            srcs.extend(m.group(1).split())
    return srcs


def check_image_inputs(repo, ref):
    srcs = dockerfile_copy_sources(repo, ref)
    if srcs is None:
        return [(WARN, "R3 image inputs", "infra/docker/Dockerfile.worker not found")]
    tracked = set(tree_files(repo, ref))
    missing = []
    for s in srcs:
        if any(ch in s for ch in "*?["):
            found = [f for f in tracked if _glob(f, s)]
            on_disk = [os.path.relpath(os.path.join(dp, fn), repo).replace(os.sep, "/") for dp, _, fns in os.walk(os.path.join(repo, os.path.dirname(s) or ".")) for fn in fns if _glob(os.path.relpath(os.path.join(dp, fn), repo).replace(os.sep, "/"), s)]
            missing.extend(sorted(set(on_disk) - tracked))
            if not found:
                missing.append(s + " (no tracked file matches)")
        elif s not in tracked:
            missing.append(s)
    ign = _file_at(repo, ref, "infra/docker/Dockerfile.worker.dockerignore") or ""
    allow = [l.strip()[1:] for l in ign.splitlines() if l.strip().startswith("!")]
    not_allowed = [s for s in srcs if not any(_glob(s, a) for a in allow)]
    msgs = []
    if missing:
        msgs.append((FAIL, "R3 image inputs", "COPY sources not tracked in %s: %s" % (ref, ", ".join(missing[:10]))))
    if not_allowed:
        msgs.append((FAIL, "R3 image inputs", "COPY sources not allowed by Dockerfile.worker.dockerignore (the build would fail): %s" % ", ".join(not_allowed)))
    return msgs or [(PASS, "R3 image inputs", "all %d COPY sources of Dockerfile.worker are tracked and allowed" % len(srcs))]


def check_deny(repo, ref):
    deny = read_lines(os.path.join(repo, "infra/release/deny_paths.txt"))
    hits = []
    for f in tree_files(repo, ref):
        if f.endswith((".example", ".gitkeep")):
            continue
        if any(fnmatch.fnmatch(f, d) or fnmatch.fnmatch(os.path.basename(f), d) for d in deny):
            hits.append(f)
    if hits:
        return [(FAIL, "R4 deny paths", "%d file(s) of an experiment/benchmark/env area are in the release tree, first: %s" % (len(hits), ", ".join(hits[:6])))]
    return [(PASS, "R4 deny paths", "none of the %d deny patterns matches a tracked file" % len(deny))]


def check_media(repo, ref):
    known = set(read_lines(os.path.join(repo, "infra/release/known_tracked_media.txt")))
    cur = [f for f in tree_files(repo, ref) if MEDIA_RE.search(f) and not f.startswith(MEDIA_OK_PREFIXES)]
    new = sorted(set(cur) - known)
    old = sorted(set(cur) & known)
    msgs = []
    if new:
        msgs.append((FAIL, "R5 media", "%d NEW tracked media/model/photo file(s): %s" % (len(new), ", ".join(new[:6]))))
    if old:
        msgs.append((WARN, "R5 media", "%d known tracked media files (private test footage in a repository readable without credentials; owner decision pending)" % len(old)))
    return msgs or [(PASS, "R5 media", "no tracked media outside product assets")]


ENV_NAME = re.compile(r"\b(ADMIN_WORKER_[A-Z0-9_]+)\b")
WORKER_ENV_CALL = re.compile(r"(?:_flag|_num|_choice|_sha_list)\(\s*environ\s*,\s*\"([A-Z][A-Z0-9_]{3,})\"|environ\.get\(\s*\"([A-Z][A-Z0-9_]{3,})\"")


def code_names(repo):
    names = set()
    for root in ("web/lib", "web/app", "frontend/src"):
        for dp, _, fns in os.walk(os.path.join(repo, root)):
            for fn in fns:
                if fn.endswith((".ts", ".tsx", ".mjs", ".js")):
                    try:
                        names.update(ENV_NAME.findall(_read(os.path.join(dp, fn), errors="replace")))
                    except OSError:
                        pass
    p = os.path.join(repo, "worker/serverless.py")
    if os.path.isfile(p):
        for a, b in WORKER_ENV_CALL.findall(_read(p)):
            names.add(a or b)
    return names


def check_flags(repo):
    doc = os.path.join(repo, "docs/FEATURE_FLAGS.md")
    if not os.path.isfile(doc):
        return [(FAIL, "R6 flags", "docs/FEATURE_FLAGS.md is missing")]
    text = _read(doc)
    names = code_names(repo)
    missing = sorted(n for n in names if n not in text)
    if missing:
        return [(FAIL, "R6 flags", "%d setting name(s) read by the code are not in docs/FEATURE_FLAGS.md: %s" % (len(missing), ", ".join(missing[:12])))]
    return [(PASS, "R6 flags", "all %d setting names found in the code are documented" % len(names))]


EXPERIMENTAL_OFF = ("output_repair", "output_repair_pad_after")


def check_defaults(repo):
    code = ("import sys, json; sys.path.insert(0, %r); from worker import serverless; "
            "c = serverless.config_from_env({'MYTREND_ENV': 'development'}); print(json.dumps({k: c.get(k) for k in %r}))") % (repo, EXPERIMENTAL_OFF)
    p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=repo)
    if p.returncode != 0:
        return [(WARN, "R7 defaults", "could not load worker/serverless.py (%s)" % (p.stderr.strip().splitlines() or ["unknown"])[-1][:120])]
    import json
    vals = json.loads(p.stdout.strip().splitlines()[-1])
    on = [k for k, v in vals.items() if v]
    missing = [k for k in EXPERIMENTAL_OFF if k not in vals or vals[k] is None]
    if on:
        return [(FAIL, "R7 defaults", "experimental switches ON by default: %s" % ", ".join(on))]
    if missing:
        return [(WARN, "R7 defaults", "switch not present in this tree: %s (fine if the feature is not in this release)" % ", ".join(missing))]
    return [(PASS, "R7 defaults", "experimental worker switches default to OFF: %s" % ", ".join(EXPERIMENTAL_OFF))]


def check_production(repo, ref, prod):
    p = subprocess.run(["git", "-C", repo, "merge-base", "--is-ancestor", prod, ref], capture_output=True, text=True)
    if p.returncode == 0:
        return [(PASS, "R8 production", "%s contains production commit %s" % (ref, prod))]
    if p.returncode == 1:
        return [(FAIL, "R8 production", "%s does NOT contain production commit %s (a deploy would drop what production runs)" % (ref, prod))]
    return [(WARN, "R8 production", "could not compare with %s: %s" % (prod, p.stderr.strip()[:100]))]


def check_tag(tag, sha):
    m = TAG_RE.match(tag)
    if not m:
        return [(FAIL, "R9 image tag", "tag %r is not YYYYMMDD-<sha7>[-suffix]" % tag)]
    if sha and not sha.startswith(m.group(2)):
        return [(FAIL, "R9 image tag", "tag sha %s is not the ref's sha %s" % (m.group(2), sha[:7]))]
    if m.group(3) and "dirty" in m.group(3):
        return [(FAIL, "R9 image tag", "a -dirty tag must never be released")]
    return [(PASS, "R9 image tag", "tag %s matches the ref" % tag)]


def run_checks(repo, ref="HEAD", production_ref=None, image_tag=None, tree_clean=True):
    results, sha = check_ref(repo, ref)
    if sha is None:
        return results
    if tree_clean:
        results += check_clean(repo)
    results += check_image_inputs(repo, ref) + check_deny(repo, ref) + check_media(repo, ref) + check_flags(repo) + check_defaults(repo)
    if production_ref:
        results += check_production(repo, ref, production_ref)
    if image_tag:
        results += check_tag(image_tag, sha)
    return results


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--ref", default="HEAD")
    ap.add_argument("--repo", default=REPO)
    ap.add_argument("--production-ref")
    ap.add_argument("--image-tag")
    ap.add_argument("--skip-clean", action="store_true", help="skip R2 (for checking a ref other than the working tree)")
    a = ap.parse_args(argv)
    res = run_checks(a.repo, a.ref, a.production_ref, a.image_tag, tree_clean=not a.skip_clean)
    for st, name, det in res:
        print("%-4s %-16s %s" % (st, name, det))
    fails = sum(1 for r in res if r[0] == FAIL)
    print("\nRESULT: %s (%d fail, %d warn)" % ("NOT READY" if fails else "OK", fails, sum(1 for r in res if r[0] == WARN)))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
