#!/usr/bin/env python
"""extra1 verification (CPU only): the 3 PRIVATE_TEST_ONLY outputs. See CLAUDE.md (extra1 exception).
1. files exist, SHA-256 equals the Pod's list;
2. DETECT output -> per-frame face map (scripts/build_face_map.py) -> notes/extra1/face_map.json (new file);
3. Tests A and B: structure vs the target (size, frames, fps), checker v2 with that face map (every detected face frame swapped),
   audio/edit checks (scripts/ct_edit_check.py: audio present, duration, loudness, timing).
Writes nothing else. Exit 0 only if everything passes. It cannot judge identity, sunglasses or blending: that is for human review.
usage: py -3.12 -I scripts/extra1_verify.py
"""
import hashlib, os, re, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import verify_swap as v
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "out", "extra1"); LOGS = os.path.join(ROOT, "notes", "extra1_logs")
TARGET = os.path.join(ROOT, "templates", "source", "deseart_car_sample.mp4")
FILES = {"DETECT": "PRIVATE_TEST_ONLY_detect_deseart_car_sample.mp4",
         "A": "PRIVATE_TEST_ONLY_A_img_rohit_on_deseart_car_sample.mp4",
         "B": "PRIVATE_TEST_ONLY_B_img_Virat_Kohli_on_deseart_car_sample.mp4"}
MAP = os.path.join(ROOT, "notes", "extra1", "face_map.json")
ok_all = True

def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""): h.update(c)
    return h.hexdigest()

pod = {}
lp = os.path.join(LOGS, "outputs_sha256.txt")
if os.path.exists(lp):
    for l in open(lp):
        m = re.match(r"^([0-9a-f]{64})\s+\*?(.+?)\s*$", l)
        if m: pod[m.group(2)] = m.group(1)
for k, n in FILES.items():
    p = os.path.join(OUT, n)
    if not os.path.exists(p): print("%-6s MISSING" % k); ok_all = False; continue
    match = pod.get(n) == sha(p)
    print("%-6s present, hash %s" % (k, "MATCH" if match else "MISMATCH/NO LIST")); ok_all &= match
if not ok_all: print("VERDICT: NOT VERIFIED"); sys.exit(1)

if not os.path.exists(MAP):
    r = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "scripts", "build_face_map.py"), TARGET, os.path.join(OUT, FILES["DETECT"]), MAP], capture_output=True, text=True)
    print("face map:", (r.stdout or r.stderr).strip()[-200:])
    if r.returncode: print("VERDICT: NOT VERIFIED (face map failed)"); sys.exit(1)
face, fm = v.load_face_map(MAP)
t = v.probe(TARGET)
print("target: %dx%d, %d frames, %.0f fps; detected face frames: %d of %d" % (t["w"], t["h"], t["frames"], t["fps"], len(face), t["frames"]))
for k in ("A", "B"):
    p = os.path.join(OUT, FILES[k]); o = v.probe(p)
    prob = [x for x in ("w", "h", "frames") if t[x] != o[x]]
    vals = v.changed_fractions(TARGET, p, t["w"], t["h"]); r = v.evaluate(vals, face, o["fps"])
    st = "PASS" if (not prob and r["status"] == "PASS") else "FAIL"; ok_all &= st == "PASS"
    print("Test %s: checker v2 %s | structure %s | unswapped face frames %d (longest run %d) of %d | no-face frames changed %d"
          % (k, st, "OK" if not prob else prob, r["unswapped_face_frames"], r["longest_run"], r["counted"], r["excluded_but_changed"]))
    e = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "scripts", "ct_edit_check.py"), TARGET, p, "--label", "extra1_" + k], capture_output=True, text=True)
    for line in e.stdout.splitlines():
        if re.search(r"VE5|VE3|VE1|EDIT COMPAT", line): print("   " + line.strip()[:170])
    ok_all &= e.returncode == 0
print("VERDICT: %s (objective checks only; identity, sunglasses, hand occlusion and blending need human review)" % ("PASS" if ok_all else "FAIL"))
sys.exit(0 if ok_all else 1)
