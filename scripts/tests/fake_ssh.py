"""FAKE ssh for tests (no network, no Pod). Usage like ssh: fake_ssh.py <any ssh options...> root@host '<remote command>'.
The 'remote' file system is the folder in $FAKE_ROOT (a remote path /a/b lives at $FAKE_ROOT/a/b). It understands only the few commands the
transfer tools send. Fault injection (applies to the first $FAKE_FAULT_COUNT data transfers, default 1; counter kept in $FAKE_STATE):
  FAKE_DROP_AFTER=N   after N bytes the 'connection' is reset (exit 255)      FAKE_STALL_AFTER=N  after N bytes it hangs for 600 s
  FAKE_CORRUPT=1      the first byte of the data is flipped
$FAKE_POD_ID is what the Pod-identity command prints. Every command is appended to $FAKE_LOG (default $FAKE_STATE/log.txt)."""
import hashlib, os, re, shlex, sys, time

root = os.environ["FAKE_ROOT"]; state = os.environ.get("FAKE_STATE", root + "_state"); os.makedirs(state, exist_ok=True)
cmd = sys.argv[-1]
with open(os.environ.get("FAKE_LOG", os.path.join(state, "log.txt")), "a") as lf:
    lf.write("CMD " + cmd + "\n")


def real(p):
    return os.path.join(root, p.lstrip("/"))


def bump(name):
    f = os.path.join(state, name); n = int(open(f).read()) if os.path.exists(f) else 0
    open(f, "w").write(str(n + 1)); return n


drop = int(os.environ.get("FAKE_DROP_AFTER", "-1")); stall = int(os.environ.get("FAKE_STALL_AFTER", "-1")); corrupt = os.environ.get("FAKE_CORRUPT") == "1"
fault_n = int(os.environ.get("FAKE_FAULT_COUNT", "1"))


def faulty():
    return bump("data_calls") < fault_n


def out(b):
    sys.stdout.buffer.write(b); sys.stdout.buffer.flush()


if "RUNPOD_POD_ID" in cmd:
    if os.environ.get("FAKE_POD_ID"):
        out((os.environ["FAKE_POD_ID"] + "\n").encode())
    sys.exit(0)
m = re.match(r"^mkdir -p (.+)$", cmd)
if m:
    for p in shlex.split(m.group(1)): os.makedirs(real(p), exist_ok=True)
    sys.exit(0)
if cmd.startswith("chmod "):
    sys.exit(0)
m = re.match(r"^if \[ -f (\S+) \]; then stat -c %s (\S+); else echo -1; fi$", cmd)
if m:
    p = real(m.group(1)); out((str(os.path.getsize(p)) if os.path.isfile(p) else "-1").encode() + b"\n"); sys.exit(0)
m = re.match(r"^sha256sum (.+)$", cmd)
if m:
    rc = 0
    for p in shlex.split(m.group(1)):
        rp = real(p)
        if os.path.isfile(rp): out(("%s  %s\n" % (hashlib.sha256(open(rp, "rb").read()).hexdigest(), p)).encode())
        else: sys.stderr.write("sha256sum: %s: No such file or directory\n" % p); rc = 1
    sys.exit(rc)
m = re.match(r"^mv -f (\S+) (\S+)$", cmd)
if m:
    os.replace(real(m.group(1)), real(m.group(2))); sys.exit(0)
m = re.match(r"^ls -1 (\S+)$", cmd)
if m:
    d = real(m.group(1))
    if not os.path.isdir(d): sys.exit(2)
    out(("\n".join(sorted(os.listdir(d))) + "\n").encode()); sys.exit(0)
m = re.match(r"^cat (>>?) (\S+)$", cmd)
if m:
    f = open(real(m.group(2)), "ab" if m.group(1) == ">>" else "wb"); fault = faulty(); total = 0; first = True
    while True:
        chunk = sys.stdin.buffer.read(65536)
        if not chunk: break
        if corrupt and fault and first: chunk = bytes([chunk[0] ^ 0xFF]) + chunk[1:]
        first = False
        if fault and drop >= 0 and total + len(chunk) > drop:
            f.write(chunk[:drop - total]); f.flush(); f.close(); sys.exit(255)
        f.write(chunk); f.flush(); total += len(chunk)
        if fault and stall >= 0 and total >= stall: time.sleep(600)
    f.close(); sys.exit(0)
m = re.match(r"^tail -c \+(\d+) (\S+)$", cmd)
if m:
    p = real(m.group(2))
    if not os.path.isfile(p): sys.exit(1)
    fault = faulty(); total = 0; first = True
    with open(p, "rb") as f:
        f.seek(int(m.group(1)) - 1)
        while True:
            chunk = f.read(65536)
            if not chunk: break
            if corrupt and fault and first: chunk = bytes([chunk[0] ^ 0xFF]) + chunk[1:]
            first = False
            if fault and drop >= 0 and total + len(chunk) > drop:
                out(chunk[:drop - total]); sys.exit(255)
            out(chunk); total += len(chunk)
            if fault and stall >= 0 and total >= stall: time.sleep(600)
    sys.exit(0)
m = re.match(r"^cd (\S+) && python3 -m zipfile -e (\S+) \.$", cmd)      # Gate 2A: extract the uploaded worker package on the fake Pod
if m:
    import zipfile
    try:
        zipfile.ZipFile(os.path.join(real(m.group(1)), m.group(2))).extractall(real(m.group(1)))
    except Exception as exc:
        sys.stderr.write("fake_ssh: zip extraction failed: %s\n" % exc); sys.exit(1)
    sys.exit(0)
m = re.match(r"^cd (\S+) && mkdir -p _incoming && T=_incoming/lab_bundle\.tar && ", cmd)         # bundle upload: the Pod-side unpack (same rules as scripts/pod_bundle.py command unpack)
if m:
    import tarfile
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
    import pod_bundle
    lab = real(m.group(1)); os.makedirs(os.path.join(lab, "_incoming"), exist_ok=True)
    with tarfile.open(os.path.join(lab, "_incoming", "lab_bundle.tar")) as t:
        mem = t.getmembers(); bad = pod_bundle.validate_up_members([(x.name, x.isreg()) for x in mem])
        if bad:
            out(("UNPACK_REFUSED_%d\n" % bad).encode()); sys.exit(9)
        for x in mem:
            dst = os.path.join(lab, x.name); os.makedirs(os.path.dirname(dst), exist_ok=True)
            with t.extractfile(x) as f, open(dst, "wb") as g: g.write(f.read())
    out(b"UNPACK_OK\n"); sys.exit(0)
m = re.match(r"^cd (\S+) && mkdir -p _incoming && F='out_movie logs_movie' && ", cmd)            # bundle download: the Pod-side pack
if m:
    import tarfile
    lab = real(m.group(1)); os.makedirs(os.path.join(lab, "_incoming"), exist_ok=True)
    with tarfile.open(os.path.join(lab, "_incoming", "results_bundle.tar"), "w") as t:
        for name in ("out_movie", "logs_movie", "logs_movie_batch.txt"):
            if os.path.exists(os.path.join(lab, name)): t.add(os.path.join(lab, name), arcname=name)
    out(b"PACK_OK\n"); sys.exit(0)
sys.stderr.write("fake_ssh: unsupported command: %s\n" % cmd); sys.exit(127)
