#!/usr/bin/env python
"""One-archive transfers to and from a Pod (built to cut the SSH-session overhead seen in the D1 test: 12 files up took 4.9 min and 16 files down 3 min, mostly per-file sessions).
NOT RUN AGAINST A POD YET: built and tested with a fake ssh and, for the shell commands, a real shell (scripts/tests/test_pod_bundle.py).

  py -3.12 -I scripts/pod_bundle.py pack --out bundle.tar --entry SRC=DEST [--entry SRC=DEST ...]
  py -3.12 -I scripts/pod_bundle.py remote unpack|pack --host H --port P [--key K] [--ssh "ssh"] [--lab /workspace/lab]
  py -3.12 -I scripts/pod_bundle.py unpack-results --tar results.tar --out-dir D --pass1-dir D --log-dir D
  py -3.12 -I scripts/pod_bundle.py command unpack|pack [--lab /workspace/lab]     (prints the exact remote shell command)

UPLOAD  : pack (PC) -> pod_transfer.py up (ONE file, resume + SHA-256 as before) -> remote unpack (Pod) -> the caller verifies every file by SHA-256.
DOWNLOAD: remote pack (Pod) -> pod_transfer.py down (ONE file) -> unpack-results (PC), which then verifies the finished videos against the Pod's outputs_sha256.txt.
Safety: DEST names are limited to selfies/ templates/ movie/ and top-level *.sh (letters, digits, . _ - only); the Pod refuses the whole archive if ANY member name is outside that set or
is not a regular file, BEFORE extracting anything; nothing is ever deleted; local unpacking refuses to overwrite an existing file, refuses unsafe member names or non-files, and writes
each file through a .part name. The image gate stays: pack runs the consent_validate.py preflight on every image entry, one file per call, BEFORE the archive is written (exit 3).
Exit codes: 0 ok, 1 a step failed, 2 usage or unsafe name, 3 image gate refused."""
import argparse, hashlib, os, re, shlex, subprocess, sys, tarfile

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
NAME = r"[A-Za-z0-9_][A-Za-z0-9_.-]*"
UP_ERE = r"^((selfies|templates|movie)/%s|%s\.sh)$" % (NAME, NAME)                      # POSIX ERE used by the Pod's grep
UP_RE = re.compile(UP_ERE)
DOWN_RE = re.compile(r"^(out_movie/(pass1/)?%s|logs_movie/%s|logs_movie_batch\.txt)$" % (NAME, NAME))
DOWN_DIRS = {"out_movie", "out_movie/pass1", "logs_movie"}
IMG_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".heic", ".tif", ".tiff"}
LAB = "/workspace/lab"


def _check_lab(lab):
    if not re.match(r"^/[A-Za-z0-9_./-]+$", lab) or ".." in lab:
        raise SystemExit("unsafe --lab path")
    return lab


def command(which, lab=LAB):
    """The exact remote shell command (no double quotes: it must survive any ssh/shell quoting). Tested against a real shell."""
    lab = _check_lab(lab)
    if which == "unpack":
        return ("cd %s && mkdir -p _incoming && T=_incoming/lab_bundle.tar && "
                "bad=$(( $(tar -tf $T | grep -Evc '%s') + $(tar -tvf $T | grep -vc '^-') )); "
                "if [ $bad = 0 ]; then tar -xf $T --no-same-owner && chmod +x *.sh && echo UNPACK_OK; else echo UNPACK_REFUSED_$bad; exit 9; fi") % (lab, UP_ERE)
    if which == "pack":
        return ("cd %s && mkdir -p _incoming && F='out_movie logs_movie' && { [ -f logs_movie_batch.txt ] && F=$F' logs_movie_batch.txt'; true; } && "
                "tar -cf _incoming/results_bundle.tar $F && echo PACK_OK") % lab
    raise SystemExit("unknown command %s" % which)


def sha_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def gate_image(path):
    r = subprocess.run([sys.executable, "-I", os.path.join(HERE, "consent_validate.py"), "preflight", "--mode", "participant", "--files", path], cwd=ROOT, capture_output=True, text=True)
    return None if r.returncode == 0 else ("IMAGE GATE REFUSED %s: %s" % (os.path.basename(path), (r.stdout + r.stderr).strip()[:300]))


def pack(entries, out):
    """entries = [(src, dest)]; writes a deterministic tar of regular files only. Returns its SHA-256."""
    seen = set()
    for src, dest in entries:
        if not UP_RE.match(dest):
            raise SystemExit("UNSAFE DEST NAME (exit 2): %s" % dest)
        if dest in seen:
            raise SystemExit("DUPLICATE DEST (exit 2): %s" % dest)
        seen.add(dest)
        if not os.path.isfile(src):
            raise SystemExit("MISSING FILE (exit 2): %s" % src)
    for src, dest in entries:                                        # the image gate FIRST, one file per call, before anything is written
        if os.path.splitext(src)[1].lower() in IMG_EXT or os.path.splitext(dest)[1].lower() in IMG_EXT:
            msg = gate_image(src)
            if msg:
                print(msg); sys.exit(3)
    if os.path.exists(out):
        raise SystemExit("REFUSING to overwrite %s (exit 2)" % out)
    tmp = out + ".part"
    with tarfile.open(tmp, "w", format=tarfile.PAX_FORMAT) as t:
        for src, dest in entries:
            ti = tarfile.TarInfo(dest); ti.size = os.path.getsize(src); ti.mtime = 0; ti.uid = ti.gid = 0; ti.uname = ti.gname = "root"
            ti.mode = 0o755 if dest.endswith(".sh") else 0o644
            with open(src, "rb") as f:
                t.addfile(ti, f)
    os.replace(tmp, out)
    return sha_file(out)


def validate_up_members(names_and_types):
    """What the Pod's unpack command enforces: every member a regular file with an allowed name. Returns the number of bad members."""
    return sum(1 for n, is_file in names_and_types if not (is_file and UP_RE.match(n)))


def unpack_results(tar_path, out_dir, pass1_dir, log_dir):
    """Validate EVERY member first, then place the files. Returns (placed, skipped). Raises SystemExit(2) on an unsafe member or an existing destination."""
    plan, skipped = [], []
    with tarfile.open(tar_path, "r") as t:
        for m in t.getmembers():
            n = m.name.rstrip("/")
            if m.isdir():
                if n not in DOWN_DIRS:
                    raise SystemExit("UNSAFE MEMBER (exit 2): directory %s" % m.name)
                continue
            if not m.isreg() or not DOWN_RE.match(n):
                raise SystemExit("UNSAFE MEMBER (exit 2): %s" % m.name)
            if n.startswith("out_movie/pass1/"):
                dest = (pass1_dir, os.path.basename(n)) if n.endswith(".mp4") else None
            elif n.startswith("out_movie/"):
                dest = (out_dir, os.path.basename(n)) if n.endswith(".mp4") else None
            else:
                dest = (log_dir, os.path.basename(n))
            if dest is None:
                skipped.append(n); continue
            plan.append((m, dest))
        for _, (d, b) in plan:
            if os.path.exists(os.path.join(d, b)):
                raise SystemExit("REFUSING to overwrite %s (exit 2)" % os.path.join(d, b))
        placed = []
        for m, (d, b) in plan:
            os.makedirs(d, exist_ok=True)
            final = os.path.join(d, b); part = final + ".part"
            with t.extractfile(m) as src, open(part, "wb") as dst:
                for chunk in iter(lambda: src.read(1 << 20), b""):
                    dst.write(chunk)
            os.replace(part, final); placed.append(final)
    return placed, skipped


def verify_outputs(out_dir, log_dir):
    """Same rule as movie_download.ps1: the Pod's outputs_sha256.txt lists at least one video, each is here with the same SHA-256, and no video here is missing from the list."""
    lst = os.path.join(log_dir, "outputs_sha256.txt"); report, ok = [], True
    if not os.path.isfile(lst):
        return False, ["MISSING: %s" % lst]
    pod = {}
    for line in open(lst, encoding="utf-8"):
        m = re.match(r"^([0-9a-f]{64})\s+\*?(.+?)\s*$", line)
        if m:
            pod[m.group(2)] = m.group(1)
    if not pod:
        return False, ["EMPTY LIST: the Pod's outputs_sha256.txt names no video"]
    for n, h in sorted(pod.items()):
        p = os.path.join(out_dir, n)
        if not os.path.isfile(p):
            ok = False; report.append("MISSING LOCALLY: %s" % n)
        elif sha_file(p) == h:
            report.append("OK       %s" % n)
        else:
            ok = False; report.append("MISMATCH %s" % n)
    for f in sorted(os.listdir(out_dir)) if os.path.isdir(out_dir) else []:
        if f.endswith(".mp4") and f not in pod:
            ok = False; report.append("NOT IN THE POD LIST: %s" % f)
    return ok, report


def run_remote(which, a):
    ssh = shlex.split(a.ssh, posix=False) if a.ssh else ["ssh"]
    ssh = [s.strip("\"'") for s in ssh]
    argv = ssh + ["-p", str(a.port), "-o", "StrictHostKeyChecking=accept-new", "-o", "BatchMode=yes"] + (["-i", a.key] if a.key else []) + ["root@" + a.host, command(which, a.lab)]
    r = subprocess.run(argv, capture_output=True, text=True, timeout=300)
    out = (r.stdout + r.stderr).strip()
    print(out)
    want = "UNPACK_OK" if which == "unpack" else "PACK_OK"
    return 0 if (r.returncode == 0 and want in r.stdout) else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pack"); p.add_argument("--out", required=True); p.add_argument("--entry", action="append", required=True)
    p = sub.add_parser("command"); p.add_argument("which", choices=["unpack", "pack"]); p.add_argument("--lab", default=LAB)
    p = sub.add_parser("remote"); p.add_argument("which", choices=["unpack", "pack"]); p.add_argument("--host", required=True); p.add_argument("--port", type=int, default=22)
    p.add_argument("--key", default=""); p.add_argument("--ssh", default="ssh"); p.add_argument("--lab", default=LAB)
    p = sub.add_parser("unpack-results"); p.add_argument("--tar", required=True); p.add_argument("--out-dir", required=True); p.add_argument("--pass1-dir", required=True); p.add_argument("--log-dir", required=True)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "command":
            print(command(a.which, a.lab)); return 0
        if a.cmd == "pack":
            ents = []
            for e in a.entry:
                if "=" not in e:
                    print("bad --entry (use SRC=DEST): %s" % e); return 2
                s, d = e.rsplit("=", 1); ents.append((s, d))
            print("BUNDLE %s sha256=%s entries=%d" % (a.out, pack(ents, a.out), len(ents))); return 0
        if a.cmd == "remote":
            _check_lab(a.lab); return run_remote(a.which, a)
        placed, skipped = unpack_results(a.tar, a.out_dir, a.pass1_dir, a.log_dir)
        for f in placed:
            print("placed %s" % f)
        for n in skipped:
            print("skipped (not a video; stays in the Pod's archive only): %s" % n)
        ok, rep = verify_outputs(a.out_dir, a.log_dir)
        print("\n".join(rep)); print("BUNDLE VERIFIED" if ok else "BUNDLE NOT VERIFIED")
        return 0 if ok else 1
    except SystemExit as e:
        if isinstance(e.code, str):
            print(e.code); return 3 if "IMAGE GATE" in e.code else 2
        raise


if __name__ == "__main__":
    sys.exit(main())
