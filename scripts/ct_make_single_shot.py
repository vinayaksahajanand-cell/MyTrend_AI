#!/usr/bin/env python
"""Casual & Trending evaluation: single-shot controls CT1 and CT2 (CPU only, ffmpeg only, stdlib only).

CT1 = templates/female02_1080.mp4 + generated test audio    (same performer and footage as the synthetic multi-cut CT3, so
                                                             CT1 vs CT3 isolates the effect of the EDIT on the swap)
CT2 = templates/male02_1080.mp4   + generated test audio    (second performer; its hand-across-the-mouth stretch is the
                                                             closest stand-in we have for a cup or hand at the mouth)
The VIDEO stream is copied bit-for-bit (no re-encode), so face-swap results stay comparable with Session 5. Only the audio is new:
the same synthetic 120 BPM beat as CT3 plus 2.5 kHz click marks at 2, 4, 6 and 8 s for objective sync checks. No music licence involved.
These are NOT casual-street or cafe footage (the project has none); they are stand-ins that keep the single-shot case in the matrix.
Refuses to overwrite. Output: templates/ct1_female02_audio_1080.mp4, templates/ct2_male02_audio_1080.mp4,
notes/ct_eval/ct1_ground_truth.json, notes/ct_eval/ct2_ground_truth.json.
usage: py -3.12 -I scripts/ct_make_single_shot.py
"""
import json, os, subprocess, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JOBS = [("ct1_female02_audio_1080.mp4", "female02_1080.mp4", "ct1_ground_truth.json"),
        ("ct2_male02_audio_1080.mp4", "male02_1080.mp4", "ct2_ground_truth.json")]
CLICKS = [2.0, 4.0, 6.0, 8.0]


def audio_source(click_times):
    kick = "0.8*sin(2*PI*(48+90*exp(-35*mod(t,0.5)))*mod(t,0.5))*exp(-9*mod(t,0.5))"
    hat = "0.22*(random(0)*2-1)*exp(-70*mod(t+0.25,0.5))"
    pad = "0.07*sin(2*PI*110*t)+0.04*sin(2*PI*165*t)"
    clicks = "+".join("0.45*between(t,%s,%s+0.024)*sin(2*PI*2500*(t-%s))" % (c, c, c) for c in click_times)
    expr = "clip((%s)+(%s)+(%s)+(%s),-0.95,0.95)" % (kick, hat, pad, clicks)
    return "aevalsrc=exprs='%s|%s':s=44100:d=10" % (expr, expr)


def main():
    outdir = os.path.join(ROOT, "notes", "ct_eval"); os.makedirs(outdir, exist_ok=True)
    for out, src, truth in JOBS:
        o = os.path.join(ROOT, "templates", out); s = os.path.join(ROOT, "templates", src); t = os.path.join(outdir, truth)
        if os.path.exists(o) or os.path.exists(t):
            print("REFUSING: exists", out); sys.exit(2)
        if not os.path.exists(s):
            print("missing", s); sys.exit(2)
        r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-n", "-i", s, "-f", "lavfi", "-i", audio_source(CLICKS),
                            "-map", "0:v:0", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "44100",
                            "-t", "10", "-movflags", "+faststart", o], capture_output=True, text=True)
        if r.returncode:
            print("ffmpeg failed:", r.stderr[-400:]); sys.exit(1)
        json.dump({"template": out, "source_video": src, "fps": 30, "frames": 300, "duration_s": 10.0, "cut_frames": [],
                   "audio": {"codec": "aac", "sample_rate": 44100, "channels": 2, "click_hz": 2500, "click_ms": 24,
                             "click_times_s": CLICKS, "synthetic": True},
                   "note": "single shot, video stream copied unchanged from the Session 5 template"}, open(t, "w"), indent=1)
        print("built", out)


if __name__ == "__main__":
    main()
