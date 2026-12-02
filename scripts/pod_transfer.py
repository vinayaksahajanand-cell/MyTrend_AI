"""Robust file transfer to and from a Pod over the SSH COMMAND channel (a fallback for scp/sftp, which stalled or reset on some hosts).
NOT RUN AGAINST A POD YET: built and tested with a fake ssh only (scripts/tests/fake_ssh.py).

  py -3.12 -I scripts/pod_transfer.py up   --host H --port P [--key K] --to /remote/dir  file [file ...]
  py -3.12 -I scripts/pod_transfer.py down --host H --port P [--key K] --to local_dir     /remote/file [/remote/file ...]
  py -3.12 -I scripts/pod_transfer.py down-dir --host H --port P [--key K] --remote-dir /remote/dir --glob '*.mp4' --to local_dir
  py -3.12 -I scripts/pod_transfer.py selftest

How it works: bytes go through `ssh ... "cat > file.part"` (upload) or `ssh ... "tail -c +N file"` (download), so a dropped connection RESUMES from the
bytes already stored instead of starting over. A transfer that makes no progress for --stall seconds is killed and retried. Every file is checked by
SHA-256 against the other side BEFORE it gets its final name; a mismatch restarts that file from zero. At most --retries attempts per file and an
optional overall --deadline (seconds); it never loops forever.
Safety: never overwrites a local file whose content differs (an identical file is skipped); a remote file is only replaced by a complete, verified
upload (the partial file is <name>.part and is moved into place last); paths are limited to [A-Za-z0-9_./-]; it deletes nothing.
The image gate stays: any file with an image extension is first checked with consent_validate.py preflight (participant mode, CLAUDE.md allowlist);
a blocked image stops the whole call BEFORE any connection is made (exit 3).
Exit codes: 0 all files OK, 1 a transfer failed, 2 usage or unsafe path, 3 image gate refused."""
import argparse, fnmatch, hashlib, os, re, shlex, subprocess, sys, tempfile, threading, time

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
SAFE = re.compile(r"^[A-Za-z0-9_./-]+$")
IMG_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".heic", ".tif", ".tiff"}
CHUNK = 256 * 1024


class Cfg:
    def __init__(self, ssh=("ssh",), host="", port=22, key="", retries=4, stall=30.0, deadline=0.0, quiet=False):
        self.ssh, self.host, self.port, self.key, self.retries, self.stall, self.quiet = list(ssh), host, port, key, retries, stall, quiet
        self.t_end = (time.time() + deadline) if deadline else None

    def expired(self):
        return self.t_end is not None and time.time() > self.t_end


def say(cfg, msg):
    if not cfg.quiet: print(msg, flush=True)


def ssh_argv(cfg, remote_cmd):
    a = cfg.ssh + ["-p", str(cfg.port)]
    if cfg.key: a += ["-i", cfg.key]
    a += ["-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new", "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=3", "-o", "ConnectTimeout=20",
          "root@" + cfg.host, remote_cmd]
    return a


def remote(cfg, cmd, timeout=40):
    try:
        r = subprocess.run(ssh_argv(cfg, cmd), capture_output=True, timeout=timeout)
        return r.returncode, r.stdout
    except subprocess.TimeoutExpired:
        return 124, b""


def sha_local(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
    return h.hexdigest()


def remote_size(cfg, p):
    rc, o = remote(cfg, "if [ -f %s ]; then stat -c %%s %s; else echo -1; fi" % (p, p))
    try: n = int(o.decode().strip())
    except ValueError: return None
    return n if rc == 0 and n >= 0 else None


def remote_sha(cfg, p):
    rc, o = remote(cfg, "sha256sum %s" % p, timeout=120)
    m = re.match(r"^([0-9a-f]{64})\s", o.decode(errors="replace"))
    return m.group(1) if rc == 0 and m else None


def safe_path(p):
    return bool(SAFE.match(p)) and ".." not in p


def _stream(cfg, argv, writer_fn, mode):
    """Run argv; writer_fn(proc, progress) feeds stdin (mode 'up') or consumes stdout (mode 'down'). Kill on stall. Returns True on a clean exit."""
    progress = {"t": time.time(), "n": 0, "done": False, "err": None}
    p = subprocess.Popen(argv, stdin=subprocess.PIPE if mode == "up" else subprocess.DEVNULL, stdout=subprocess.PIPE if mode == "down" else subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    th = threading.Thread(target=writer_fn, args=(p, progress), daemon=True); th.start()
    try:
        while True:
            rc = p.poll()
            if rc is not None: break
            if time.time() - progress["t"] > cfg.stall or cfg.expired():
                p.kill(); p.wait(); th.join(5); return False
            time.sleep(0.05)
        th.join(10)
        return rc == 0 and progress["err"] is None and progress["done"]
    finally:
        for s in (p.stdin, p.stdout):
            try:
                if s: s.close()
            except Exception:
                pass


def upload_file(cfg, local, rdir):
    name = os.path.basename(local); rpath = rdir.rstrip("/") + "/" + name; part = rpath + ".part"
    if not (safe_path(rpath) and SAFE.match(name)): say(cfg, "REFUSED unsafe path: %s" % rpath); return 2
    total = os.path.getsize(local); lh = sha_local(local)
    if remote_sha(cfg, rpath) == lh: say(cfg, "SKIP  up   %s (identical file already on the Pod)" % name); return 0
    remote(cfg, "mkdir -p %s" % rdir)
    fresh = False
    for attempt in range(1, cfg.retries + 1):
        if cfg.expired(): say(cfg, "FAIL  up   %s: overall deadline reached" % name); return 1
        have = 0 if fresh else (remote_size(cfg, part) or 0)
        if have > total: have = 0
        if have < total or total == 0:     # total == 0: run the loop once so the empty .part exists and can be verified and moved
            def feed(proc, pr, off=have):
                try:
                    with open(local, "rb") as f:
                        f.seek(off)
                        while True:
                            b = f.read(CHUNK)
                            if not b: break
                            proc.stdin.write(b); proc.stdin.flush(); pr["n"] += len(b); pr["t"] = time.time()
                    proc.stdin.close(); pr["done"] = True; pr["t"] = time.time()
                except Exception as e:
                    pr["err"] = e
            ok = _stream(cfg, ssh_argv(cfg, "cat %s %s" % (">>" if have else ">", part)), feed, "up")
            say(cfg, "      up   %s attempt %d: %s (from byte %d of %d)" % (name, attempt, "sent" if ok else "interrupted", have, total))
        fresh = False
        rs = remote_sha(cfg, part)
        if rs == lh:
            rc, _ = remote(cfg, "mv -f %s %s" % (part, rpath))
            if rc == 0 and remote_sha(cfg, rpath) == lh:
                say(cfg, "OK    up   %s -> %s (%d bytes, %d attempt%s)" % (name, rpath, total, attempt, "" if attempt == 1 else "s")); return 0
        elif rs is not None and remote_size(cfg, part) == total:
            fresh = True   # COMPLETE but wrong content: start over from zero (never resume from corrupt data). An incomplete part file is simply resumed.
    say(cfg, "FAIL  up   %s: not verified after %d attempts (nothing was moved into place)" % (name, cfg.retries)); return 1


def download_file(cfg, rpath, ldir):
    name = os.path.basename(rpath); final = os.path.join(ldir, name); part = final + ".part"
    if not (safe_path(rpath) and SAFE.match(name)): say(cfg, "REFUSED unsafe path: %s" % rpath); return 2
    rs = remote_sha(cfg, rpath); rsize = remote_size(cfg, rpath)
    if rs is None or rsize is None: say(cfg, "FAIL  down %s: not found on the Pod" % rpath); return 1
    if os.path.exists(final):
        if sha_local(final) == rs: say(cfg, "SKIP  down %s (identical file already here)" % name); return 0
        say(cfg, "REFUSED %s already exists with different content (never overwritten)" % final); return 1
    os.makedirs(ldir, exist_ok=True); fresh = False
    for attempt in range(1, cfg.retries + 1):
        if cfg.expired(): say(cfg, "FAIL  down %s: overall deadline reached" % name); return 1
        have = 0 if (fresh or not os.path.exists(part)) else os.path.getsize(part)
        if have > rsize: have = 0
        if have < rsize or rsize == 0:     # rsize == 0: run once so the empty .part exists and can be verified and renamed
            def pull(proc, pr, off=have):
                try:
                    with open(part, "ab" if off else "wb") as f:
                        while True:
                            b = proc.stdout.read(CHUNK)
                            if not b: break
                            f.write(b); f.flush(); pr["n"] += len(b); pr["t"] = time.time()
                    pr["done"] = True
                except Exception as e:
                    pr["err"] = e
            ok = _stream(cfg, ssh_argv(cfg, "tail -c +%d %s" % (have + 1, rpath)), pull, "down")
            say(cfg, "      down %s attempt %d: %s (from byte %d of %d)" % (name, attempt, "received" if ok else "interrupted", have, rsize))
        fresh = False
        if os.path.exists(part) and os.path.getsize(part) == rsize:
            if sha_local(part) == rs:
                os.rename(part, final); say(cfg, "OK    down %s -> %s (%d bytes, %d attempt%s)" % (name, final, rsize, attempt, "" if attempt == 1 else "s")); return 0
            fresh = True
    say(cfg, "FAIL  down %s: not verified after %d attempts (no final file was written)" % (name, cfg.retries)); return 1


def gate_images(files):
    """Image files must pass the consent_validate preflight, one per call; returns the first refusal message or None. No connection is made before this."""
    for f in files:
        if os.path.splitext(f)[1].lower() in IMG_EXT:
            r = subprocess.run([sys.executable, "-I", os.path.join(HERE, "consent_validate.py"), "preflight", "--mode", "participant", "--files", f], cwd=ROOT, capture_output=True, text=True)
            if r.returncode != 0: return "IMAGE GATE REFUSED %s: %s" % (f, " ".join(r.stdout.split())[:200])
    return None


def split_cmd(s):
    """Split an ssh program command line; on Windows keep backslashes and strip one pair of surrounding quotes from each token."""
    toks = shlex.split(s, posix=(os.name != "nt"))
    return [t[1:-1] if len(t) >= 2 and t[0] == t[-1] and t[0] in "\"'" else t for t in toks]


def main(argv):
    ap = argparse.ArgumentParser(prog="pod_transfer.py")
    ap.add_argument("cmd", choices=["up", "down", "down-dir", "selftest"])
    ap.add_argument("files", nargs="*")
    ap.add_argument("--host"); ap.add_argument("--port", type=int, default=22); ap.add_argument("--key", default="")
    ap.add_argument("--ssh", default="ssh", help="the ssh program (default ssh); tests pass a fake")
    ap.add_argument("--to"); ap.add_argument("--remote-dir"); ap.add_argument("--glob", default="*")
    ap.add_argument("--retries", type=int, default=4); ap.add_argument("--stall", type=float, default=30.0); ap.add_argument("--deadline", type=float, default=0.0)
    a = ap.parse_args(argv)
    if a.cmd == "selftest": return selftest()
    if not a.host or not a.to or not (1 <= a.retries <= 10): print("need --host and --to; --retries 1-10"); return 2
    cfg = Cfg(split_cmd(a.ssh), a.host, a.port, a.key, a.retries, a.stall, a.deadline)
    rc = 0
    if a.cmd == "up":
        if not a.files: print("no files"); return 2
        for f in a.files:
            if not os.path.isfile(f): print("local file missing: %s" % f); return 2
        g = gate_images(a.files)
        if g: print(g); return 3
        for f in a.files: rc = max(rc, upload_file(cfg, f, a.to))
    elif a.cmd == "down":
        if not a.files: print("no files"); return 2
        for f in a.files: rc = max(rc, download_file(cfg, f, a.to))
    else:
        if not a.remote_dir or not safe_path(a.remote_dir): print("need a safe --remote-dir"); return 2
        c, o = remote(cfg, "ls -1 %s" % a.remote_dir)
        if c != 0: print("FAIL  could not list %s" % a.remote_dir); return 1
        names = [n for n in o.decode(errors="replace").split() if fnmatch.fnmatch(n, a.glob) and SAFE.match(n)]
        if not names: print("FAIL  no file in %s matches %s" % (a.remote_dir, a.glob)); return 1
        for n in sorted(names): rc = max(rc, download_file(cfg, a.remote_dir.rstrip("/") + "/" + n, a.to))
    return rc


# ------------------------------------------------------------------ self-test (fake ssh, temp folders only)
def selftest():
    fake = os.path.join(HERE, "tests", "fake_ssh.py"); passed = failed = 0

    def rd(path):
        with open(path, "rb") as fh: return fh.read()

    def wr(path, data):
        with open(path, "wb") as fh: fh.write(data if isinstance(data, bytes) else data.encode("utf-8"))

    tmp = tempfile.mkdtemp(prefix="podxfer_"); n_case = [0]

    def check(label, ok):
        nonlocal passed, failed
        if ok: passed += 1; print("  PASS:", label)
        else: failed += 1; print("  FAIL:", label)

    def env(**kw):
        n_case[0] += 1; d = os.path.join(tmp, "c%d" % n_case[0]); os.makedirs(d)
        for k in [k for k in os.environ if k.startswith("FAKE_")]: del os.environ[k]
        os.environ["FAKE_ROOT"] = os.path.join(d, "remote"); os.environ["FAKE_STATE"] = os.path.join(d, "state"); os.makedirs(os.environ["FAKE_ROOT"])
        for k, v in kw.items(): os.environ["FAKE_" + k] = str(v)
        return d

    def cfg(**kw):
        return Cfg([sys.executable, "-I", fake], "h", 22, "", kw.get("retries", 4), kw.get("stall", 3.0), kw.get("deadline", 0.0), quiet=True)

    def blob(d, name, size):
        p = os.path.join(d, name); wr(p, os.urandom(size)); return p

    def log():
        p = os.path.join(os.environ["FAKE_STATE"], "log.txt"); return rd(p).decode().splitlines() if os.path.exists(p) else []

    def rfile(p): return os.path.join(os.environ["FAKE_ROOT"], p.lstrip("/"))

    print("################ U  upload")
    d = env(); f = blob(d, "a.bin", 700_000)
    check("clean upload: exit 0, remote content identical, no .part left", upload_file(cfg(), f, "/w/lab/in") == 0 and rd(rfile("/w/lab/in/a.bin")) == rd(f) and not os.path.exists(rfile("/w/lab/in/a.bin.part")))
    check("uploading the same file again is a SKIP (no data command sent)", upload_file(cfg(), f, "/w/lab/in") == 0 and sum(1 for l in log() if l.startswith("CMD cat >")) == 1)
    d = env(DROP_AFTER=300_000); f = blob(d, "b.bin", 900_000)
    check("connection reset after 300 kB: the retry RESUMES and the file arrives intact", upload_file(cfg(), f, "/w/lab/in") == 0 and rd(rfile("/w/lab/in/b.bin")) == rd(f))
    check("the resume appended (cat >>) instead of starting over", any(l.startswith("CMD cat >> ") for l in log()) and sum(1 for l in log() if l.startswith("CMD cat > ")) == 1)
    d = env(STALL_AFTER=200_000); f = blob(d, "c.bin", 800_000); t0 = time.time()
    check("a stalled transfer is killed after the stall limit and resumed (finished in under 40 s)", upload_file(cfg(stall=2.0), f, "/w/lab/in") == 0 and time.time() - t0 < 40 and rd(rfile("/w/lab/in/c.bin")) == rd(f))
    d = env(CORRUPT=1); f = blob(d, "d.bin", 500_000)
    check("bytes corrupted in transit: caught by the hash check, restarted from zero, final file correct", upload_file(cfg(), f, "/w/lab/in") == 0 and rd(rfile("/w/lab/in/d.bin")) == rd(f) and sum(1 for l in log() if l.startswith("CMD cat > ")) == 2)
    d = env(DROP_AFTER=1000, FAULT_COUNT=99); f = blob(d, "e.bin", 400_000)
    check("a link that always drops: gives up after exactly 3 attempts (exit 1), nothing moved into the final name", upload_file(cfg(retries=3), f, "/w/lab/in") == 1 and not os.path.exists(rfile("/w/lab/in/e.bin")) and sum(1 for l in log() if l.startswith("CMD cat")) == 3)
    d = env(STALL_AFTER=1000, FAULT_COUNT=99); f = blob(d, "f.bin", 400_000); t0 = time.time()
    check("the overall deadline stops a stalling link early (exit 1 in under 30 s)", upload_file(cfg(retries=10, stall=5.0, deadline=6.0), f, "/w/lab/in") == 1 and time.time() - t0 < 30)
    d = env(); f = blob(d, "g.bin", 1000); os.makedirs(rfile("/w/lab/in"), exist_ok=True); wr(rfile("/w/lab/in/g.bin"), b"old different content")
    check("an existing DIFFERENT remote file is replaced only by a complete verified upload", upload_file(cfg(), f, "/w/lab/in") == 0 and rd(rfile("/w/lab/in/g.bin")) == rd(f))
    d = env(); f = blob(d, "bad name.bin", 100)
    check("a file name with a space is refused (exit 2) and nothing is sent", upload_file(cfg(), f, "/w/lab/in") == 2 and not log())
    check("a remote directory with '..' is refused (exit 2)", upload_file(cfg(), blob(d, "h.bin", 100), "/w/../etc") == 2)

    d = env(); f = blob(d, "empty_up.bin", 0)
    check("an EMPTY file uploads (exit 0), arrives empty and no .part is left", upload_file(cfg(), f, "/w/lab/in") == 0 and os.path.exists(rfile("/w/lab/in/empty_up.bin")) and os.path.getsize(rfile("/w/lab/in/empty_up.bin")) == 0 and not os.path.exists(rfile("/w/lab/in/empty_up.bin.part")))
    check("uploading the empty file again is a SKIP", upload_file(cfg(), f, "/w/lab/in") == 0)
    print("################ D  download")
    d = env(); src = rfile("/w/lab/out/v.bin"); os.makedirs(os.path.dirname(src)); wr(src, os.urandom(800_000)); ld = os.path.join(d, "local")
    check("clean download: exit 0, identical content, no .part left", download_file(cfg(), "/w/lab/out/v.bin", ld) == 0 and rd(os.path.join(ld, "v.bin")) == rd(src) and not os.path.exists(os.path.join(ld, "v.bin.part")))
    check("downloading again is a SKIP", download_file(cfg(), "/w/lab/out/v.bin", ld) == 0 and sum(1 for l in log() if l.startswith("CMD tail")) == 1)
    d = env(DROP_AFTER=300_000); src = rfile("/w/lab/out/w.bin"); os.makedirs(os.path.dirname(src)); wr(src, os.urandom(900_000)); ld = os.path.join(d, "local")
    check("connection reset after 300 kB: the retry RESUMES (tail -c +N with N > 1) and the file is intact", download_file(cfg(), "/w/lab/out/w.bin", ld) == 0 and rd(os.path.join(ld, "w.bin")) == rd(src) and any(re.match(r"^CMD tail -c \+(\d+) ", l) and int(re.match(r"^CMD tail -c \+(\d+) ", l).group(1)) > 1 for l in log()))
    d = env(STALL_AFTER=200_000); src = rfile("/w/lab/out/x.bin"); os.makedirs(os.path.dirname(src)); wr(src, os.urandom(800_000)); ld = os.path.join(d, "local"); t0 = time.time()
    check("a stalled download is killed and resumed (under 40 s), file intact", download_file(cfg(stall=2.0), "/w/lab/out/x.bin", ld) == 0 and time.time() - t0 < 40 and rd(os.path.join(ld, "x.bin")) == rd(src))
    d = env(CORRUPT=1); src = rfile("/w/lab/out/y.bin"); os.makedirs(os.path.dirname(src)); wr(src, os.urandom(500_000)); ld = os.path.join(d, "local")
    check("corrupted download: hash mismatch, restarted from zero, final file correct", download_file(cfg(), "/w/lab/out/y.bin", ld) == 0 and rd(os.path.join(ld, "y.bin")) == rd(src))
    d = env(DROP_AFTER=1000, FAULT_COUNT=99); src = rfile("/w/lab/out/z.bin"); os.makedirs(os.path.dirname(src)); wr(src, os.urandom(300_000)); ld = os.path.join(d, "local")
    check("a link that always drops: exit 1 after exactly 3 attempts and NO final file is written (only a .part may remain)", download_file(cfg(retries=3), "/w/lab/out/z.bin", ld) == 1 and not os.path.exists(os.path.join(ld, "z.bin")) and sum(1 for l in log() if l.startswith("CMD tail")) == 3)
    d = env(); src = rfile("/w/lab/out/empty_dn.bin"); os.makedirs(os.path.dirname(src)); wr(src, b""); ld = os.path.join(d, "local")
    check("an EMPTY remote file downloads (exit 0), arrives empty and no .part is left (the quick session's models_downloaded_this_session.txt case)", download_file(cfg(), "/w/lab/out/empty_dn.bin", ld) == 0 and os.path.exists(os.path.join(ld, "empty_dn.bin")) and os.path.getsize(os.path.join(ld, "empty_dn.bin")) == 0 and not os.path.exists(os.path.join(ld, "empty_dn.bin.part")))
    check("downloading the empty file again is a SKIP", download_file(cfg(), "/w/lab/out/empty_dn.bin", ld) == 0)
    d = env(); src = rfile("/w/lab/out/o.bin"); os.makedirs(os.path.dirname(src)); wr(src, b"remote content"); ld = os.path.join(d, "local"); os.makedirs(ld); wr(os.path.join(ld, "o.bin"), b"my own local file")
    check("an existing local file with DIFFERENT content is never overwritten (exit 1)", download_file(cfg(), "/w/lab/out/o.bin", ld) == 1 and rd(os.path.join(ld, "o.bin")) == b"my own local file")
    check("a missing remote file: exit 1, nothing created locally", download_file(cfg(), "/w/lab/out/nope.bin", os.path.join(d, "l2")) == 1 and not os.path.exists(os.path.join(d, "l2", "nope.bin")))
    d = env(); od = rfile("/w/lab/out2"); os.makedirs(od)
    for nme in ("A.mp4", "B.mp4", "notes.txt"): wr(os.path.join(od, nme), os.urandom(5000))
    ld = os.path.join(d, "local"); rc = main(["down-dir", "--host", "h", "--ssh", '"%s" -I "%s"' % (sys.executable, fake), "--remote-dir", "/w/lab/out2", "--glob", "*.mp4", "--to", ld, "--stall", "3"])
    check("down-dir with --glob '*.mp4' fetches exactly the two videos and not the text file", rc == 0 and sorted(os.listdir(ld)) == ["A.mp4", "B.mp4"])
    rc = main(["down-dir", "--host", "h", "--ssh", '"%s" -I "%s"' % (sys.executable, fake), "--remote-dir", "/w/lab/out2", "--glob", "*.avi", "--to", os.path.join(d, "l3")])
    check("down-dir with no match: exit 1 (an empty download is never reported as success)", rc == 1)

    print("################ G  the image gate and the command line")
    d = env(); md = os.path.join(d, "CLAUDE.md"); okimg = blob(d, "P003_ok.jpg", 3000); sd = os.path.join(d, "consent"); os.makedirs(sd); okp = os.path.join(sd, "P003_ok.jpg"); wr(okp, rd(okimg))
    sha = hashlib.sha256(rd(okp)).hexdigest()
    wr(md, "# dummy\n\n## Source-image allowlist: three-source sharpness test (2026-11-28)\n\n`SRCIMG_STATUS=ACTIVE`\n`SRCIMG code=P003 name=img_ok.jpg sha256=%s adult_18plus=confirmed`\n\n## Other\n" % sha)
    os.environ["MYTREND_CLAUDE_MD"] = md; os.environ["MYTREND_SELFIE_DIR"] = sd
    cli = ["up", "--host", "h", "--ssh", '"%s" -I "%s"' % (sys.executable, fake), "--to", "/w/lab/selfies", "--stall", "3"]
    other = os.path.join(sd, "P004_other.jpg"); wr(other, b"not listed anywhere")
    rc = main(cli + [other]); check("an image that is not allowed: exit 3 and NO connection was made (the fake ssh log is empty)", rc == 3 and not log())
    rc = main(cli + [okp, other]); check("one allowed image plus one blocked image in a call: the whole call is refused (exit 3), nothing sent", rc == 3 and not log())
    rc = main(cli + [okp]); check("the allowed image passes the gate and is uploaded intact (exit 0)", rc == 0 and rd(rfile("/w/lab/selfies/P003_ok.jpg")) == rd(okp))
    txt = os.path.join(d, "notes.txt"); wr(txt, b"plain file"); rc = main(cli + [txt]); check("a non-image file is not gated and uploads (exit 0)", rc == 0)
    wr(md, rd(md).decode("utf-8").replace("SRCIMG_STATUS=ACTIVE", "SRCIMG_STATUS=EXPIRED"))
    os.makedirs(rfile("/w/lab/selfies"), exist_ok=True); os.remove(rfile("/w/lab/selfies/P003_ok.jpg")); n0 = len(log())
    rc = main(cli + [okp]); check("when the allowlist status is EXPIRED the same image is refused again (exit 3), no new connection", rc == 3 and len(log()) == n0)
    for k in ("MYTREND_CLAUDE_MD", "MYTREND_SELFIE_DIR"): os.environ.pop(k, None)
    check("a missing local file is exit 2", main(["up", "--host", "h", "--to", "/w", os.path.join(d, "nope.bin")]) == 2)
    check("--retries 0 is refused (exit 2)", main(["up", "--host", "h", "--to", "/w", "--retries", "0", txt]) == 2)
    check("no --host is refused (exit 2)", main(["up", "--to", "/w", txt]) == 2)
    print("=== TOTAL: %d passed, %d failed" % (passed, failed)); return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
