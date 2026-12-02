#!/usr/bin/env python
"""Self-test of verify_swap.py (v2) against known successful, known failed and synthetic partial-swap cases.
CPU-only. Synthetic videos are built from existing files with ffmpeg into a temp folder and deleted afterwards.
usage: py -3.12 -I scripts/verify_swap_selftest.py [--save notes/session5_review/checker_v2_selftest.txt]
Exit code 0 only if every case behaves as expected.
"""
import os, shutil, subprocess, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import verify_swap as v

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
P = lambda *a: os.path.join(ROOT, *a)
tmp = tempfile.mkdtemp()
lines = []


def log(s):
    print(s); lines.append(s)


def run(tmpl, out, mapname=None):
    t, o = v.probe(tmpl), v.probe(out)
    face = v.load_face_map(P("notes", "face_maps", mapname + ".json"))[0] if mapname else None
    structure_ok = all(t[k] == o[k] for k in ("w", "h", "frames"))
    r = v.evaluate(v.changed_fractions(tmpl, out, t["w"], t["h"]), face, o["fps"])
    return ("PASS" if (structure_ok and r["status"] == "PASS") else "FAIL"), r


def splice(tmpl, swapped, out, a, b):
    """Output = swapped video, except frames [a, b) replaced by the unchanged template frames."""
    vf = ("[0:v]trim=start_frame=0:end_frame=%d,setpts=PTS-STARTPTS[x];"
          "[1:v]trim=start_frame=%d:end_frame=%d,setpts=PTS-STARTPTS[y];"
          "[0:v]trim=start_frame=%d,setpts=PTS-STARTPTS[z];[x][y][z]concat=n=3:v=1:a=0" % (a, a, b, b))
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", swapped, "-i", tmpl,
                    "-filter_complex", vf, "-c:v", "libx264", "-crf", "14", "-r", "30", out], check=True)


cases = []   # (name, expected, template, output, map)
f_t, m_t = P("templates", "female02_1080.mp4"), P("templates", "male02_1080.mp4")
f_o, m_o = P("out", "session5", "s6_B_female02_1080.mp4"), P("out", "session5", "s2_B_male02_1080.mp4")
cases += [
    ("S5 female02 selfie6 (good swap, face map)", "PASS", f_t, f_o, "female02_1080"),
    ("S5 female02 selfie8 (good swap, face map)", "PASS", f_t, P("out", "session5", "s8_B_female02_1080.mp4"), "female02_1080"),
    ("S5 male02 selfie2 (good swap, face map)", "PASS", m_t, m_o, "male02_1080"),
    ("S5 male02 selfie28 (good swap, face map)", "PASS", m_t, P("out", "session5", "s28_B_male02_1080.mp4"), "male02_1080"),
    ("S4 car template, failed run (10 of 300 swapped)", "FAIL", P("templates", "new01_1080_10s_upscaled.mp4"),
     P("out", "session4", "s2_B_1080up.mp4"), "new01_1080_10s_upscaled"),
    ("S4 car template, selector-one variant", "PASS", P("templates", "new01_1080_10s_upscaled.mp4"),
     P("out", "session4", "s2_B_1080up_selectorone.mp4"), "new01_1080_10s_upscaled"),
    ("S3 clip01 selfie2 (no map, v1 behaviour)", "PASS", P("templates", "clip01_1080.mp4"), P("out", "session3", "s2_B_1080.mp4"), None),
]
# negative controls: the template re-encoded = no swap at all
for name, t, mp in (("female02", f_t, "female02_1080"), ("male02", m_t, "male02_1080")):
    ctrl = os.path.join(tmp, "ctrl_%s.mp4" % name)
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", t, "-c:v", "libx264", "-crf", "18", ctrl], check=True)
    cases.append(("control: %s re-encoded, no swap" % name, "FAIL", t, ctrl, mp))
# synthetic partial failures (female02 selfie6 output with template frames spliced back in)
for label, a, b, exp in (("first half unswapped (frames 0-149)", 0, 150, "FAIL"),
                         ("20 consecutive face frames unswapped (frames 120-139)", 120, 140, "FAIL"),
                         ("5 frames unswapped (frames 120-124): tolerated glitch", 120, 125, "PASS")):
    sp = os.path.join(tmp, "sp_%d_%d.mp4" % (a, b))
    splice(f_t, f_o, sp, a, b)
    cases.append(("synthetic female02: %s" % label, exp, f_t, sp, "female02_1080"))

bad = 0
log("verify_swap.py v2 self-test")
for name, exp, t, o, mp in cases:
    got, r = run(t, o, mp)
    ok = got == exp
    bad += 0 if ok else 1
    log("%-4s expected=%s got=%s | face_frames=%d excluded=%d unswapped_face_frames=%d longest_run=%d | %s"
        % ("OK" if ok else "BAD", exp, got, r["counted"], r["excluded_no_face"], r["unswapped_face_frames"], r["longest_run"], name))
shutil.rmtree(tmp, ignore_errors=True)
log("RESULT: %s" % ("all %d cases behave as expected" % len(cases) if bad == 0 else "%d case(s) WRONG" % bad))
if "--save" in sys.argv:
    path = sys.argv[sys.argv.index("--save") + 1]
    if os.path.exists(path):
        print("not saving: %s exists" % path)
    else:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "w").write("\n".join(lines) + "\n")
sys.exit(1 if bad else 0)
