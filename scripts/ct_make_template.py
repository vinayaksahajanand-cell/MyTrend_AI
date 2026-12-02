#!/usr/bin/env python
"""Casual & Trending evaluation: build the SYNTHETIC multi-cut test template CT3 (CPU only, ffmpeg only, stdlib only).

Why: the project has no multi-cut footage with audio that it controls, and local tools cannot generate realistic people.
So CT3 is an EDIT we construct ourselves from footage already in the project (the female02 source, a single
dancer, internal test use only) with GENERATED test audio, so it needs no stock licence research and no music licence.
It exercises the video-edit side of short-form content: beat-synced hard cuts, punch-in zoom cuts, an animated zoom punch,
a white-flash transition, a speed change, a sticker overlapping the face edge and a caption bar, plus a stereo audio track.

Output (all NEW; the script refuses to overwrite anything):
  templates/ct3_synth_multicut_1080.mp4        1080x1920, 30 fps constant, 300 frames, H.264 + AAC (git-ignored folder)
  notes/ct_eval/ct3_ground_truth.json          cut frames, shots, flash/speed/overlay frames, click times
  notes/ct_eval/ct3_expected_face_map.json     per-frame face boxes DERIVED from the female02 face map through the edit math
                                               (expected, not detected: validate against the detection-only run on the Pod)
Audio: 120 BPM synthetic kick + off-beat hat + drone, plus a 2.5 kHz 24 ms "click" exactly at every internal cut, so that
audio/video sync can be verified objectively after a swap (scripts/ct_edit_check.py).
Only the video edit is a "template" here; this is NOT a product template. Synthetic edit of existing footage = internal test only.
usage: py -3.12 -I scripts/ct_make_template.py
"""
import json, os, subprocess, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "templates", "source", "8751975-uhd_2160_4096_24fps.mp4")   # female02 source, 2160x4096, 24 fps
MAP = os.path.join(ROOT, "notes", "face_maps", "female02_1080.json")                   # face boxes of the 1080p template window
OUT_V = os.path.join(ROOT, "templates", "ct3_synth_multicut_1080.mp4")
OUT_DIR = os.path.join(ROOT, "notes", "ct_eval")
OUT_T = os.path.join(OUT_DIR, "ct3_ground_truth.json")
OUT_M = os.path.join(OUT_DIR, "ct3_expected_face_map.json")
FPS, WIN_START = 30, 1.0     # female02_1080 = source window 1.0-11.0 s at 30 fps: template frame n <-> source time 1.0 + n/30

# beat grid: 120 BPM, a beat = 15 frames; shots start on beats. src = first female02_1080 frame used (all inside face-visible ranges 30-94 and 111-299)
SHOTS = [
    dict(n=45, src=111, z=1.0, note="medium, original framing"),
    dict(n=30, src=40,  z=1.5, note="punch-in cut on the face (profile turning to 3/4)"),
    dict(n=30, src=160, z=1.0, punch=0.3, note="medium with an animated zoom punch (1.30x to 1.00x over 8 frames)"),
    dict(n=30, src=200, z=1.6, sticker=True, note="close-up with a sticker box overlapping the face edge"),
    dict(n=30, src=230, z=1.0, bar=True, note="medium with a caption bar"),
    dict(n=30, src=65,  z=1.3, bar=True, flash_out=2, note="medium-close; white flash out at the end"),
    dict(n=45, src=120, z=1.25, flash_in=3, note="after the flash; reuses footage at a different framing"),
    dict(n=60, src=260, z=1.0, slow=True, note="20 frames at 1x then 20 source frames at 0.5x (step speed change, not a smooth ramp)"),
]
BAR = dict(x=0, y=1640, w=1080, h=120)
STICKER = 150


def sh(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(r.stderr[-600:])
    return r


def main():
    for p in (OUT_V, OUT_T, OUT_M):
        if os.path.exists(p):
            print("REFUSING: exists", p); sys.exit(2)
    for p in (SRC, MAP):
        if not os.path.exists(p):
            print("missing input:", p); sys.exit(2)
    os.makedirs(OUT_DIR, exist_ok=True)
    fm = json.load(open(MAP)); face = {int(k) for k in fm["bbox"]}
    bbox = {int(k): v for k, v in fm["bbox"].items()}

    # ---- geometry of every output frame (shot, source frame, zoom, window origin) + validation against the face map
    frames, cuts, shots_truth, out0 = [], [], [], 0
    segs = []        # one ffmpeg segment per shot (the last shot has two: normal speed, then slow)
    for si, s in enumerate(SHOTS):
        n, src, z = s["n"], s["src"], s["z"]
        if s.get("slow"):
            parts = [(20, src, 1), (20, src + 20, 2)]       # (source frames, first source frame, repeat factor)
        else:
            parts = [(n, src, 1)]
        srcs = []
        for cnt, first, rep in parts:
            for j in range(cnt * rep):
                srcs.append(first + j // rep)
        assert len(srcs) == n, (si, len(srcs), n)
        bad = [f for f in srcs if f not in face]
        if bad:
            raise SystemExit("shot %d uses frames without a detectable face: %s" % (si + 1, bad[:5]))
        cx = sum((bbox[f][0] + bbox[f][2]) / 2 for f in srcs) / n
        cy = sum((bbox[f][1] + bbox[f][3]) / 2 for f in srcs) / n
        if s.get("punch"):
            origin = None            # animated: zoom about the face centre (cx, cy)
        else:
            w, h = 1080 / z, 1920 / z
            origin = (min(max(cx - w / 2, 0), 1080 - w), min(max(cy - h / 2, 0), 1920 - h))
        for k, f in enumerate(srcs):
            zk = z + (s["punch"] * max(0.0, 1 - k / 8.0) if s.get("punch") else 0.0)
            x1, y1, x2, y2 = bbox[f]
            if origin is None:
                ox, oy = cx * (zk - 1) / zk, cy * (zk - 1) / zk       # origin in 1080p coordinates for a zoom about (cx, cy)
            else:
                ox, oy = origin
            b = [round((x1 - ox) * zk), round((y1 - oy) * zk), round((x2 - ox) * zk), round((y2 - oy) * zk)]
            frames.append(dict(shot=si + 1, out=out0 + k, src=f, zoom=round(zk, 3), bbox=b))
        # the face must stay fully inside the picture with a margin in every frame of the shot
        for fr in frames[out0:out0 + n]:
            b = fr["bbox"]
            if b[0] < 20 or b[1] < 20 or b[2] > 1060 or b[3] > 1900:
                raise SystemExit("shot %d: face leaves the frame at output frame %d: %s" % (si + 1, fr["out"], b))
        if si > 0:
            cuts.append(out0)
        shots_truth.append(dict(shot=si + 1, out_start=out0, frames=n, src_start=src, zoom=z,
                                punch=s.get("punch"), note=s["note"]))
        segs.append(dict(shot=s, parts=parts, origin=origin, cx=cx, cy=cy, out0=out0))
        out0 += n
    assert out0 == 300, out0

    # overlays (positions derived from the face geometry so the sticker really overlaps the face edge)
    st_frames = [fr for fr in frames if fr["shot"] == 4]
    sx = round(sum(fr["bbox"][0] for fr in st_frames) / len(st_frames)) - STICKER // 2
    sy = round(sum((fr["bbox"][1] + fr["bbox"][3]) / 2 for fr in st_frames) / len(st_frames)) - STICKER // 2
    st_first = min(fr["out"] for fr in st_frames); st_last = max(fr["out"] for fr in st_frames)
    bar_frames = [fr for fr in frames if fr["shot"] in (5, 6)]
    bar_first, bar_last = min(fr["out"] for fr in bar_frames), max(fr["out"] for fr in bar_frames)
    for fr in bar_frames:
        if fr["bbox"][3] > BAR["y"] - 20:
            raise SystemExit("caption bar would touch the face at output frame %d" % fr["out"])

    # flash frames: white fade-out at the end of shot 6, white fade-in at the start of shot 7
    s6 = next(t for t in shots_truth if t["shot"] == 6); s7 = next(t for t in shots_truth if t["shot"] == 7)
    flash_out = list(range(s6["out_start"] + s6["frames"] - 2, s6["out_start"] + s6["frames"]))
    flash_in = list(range(s7["out_start"], s7["out_start"] + 3))
    slow_from = next(t for t in shots_truth if t["shot"] == 8)["out_start"] + 20

    # ---- audio: 120 BPM synthetic beat + a 2.5 kHz click at every internal cut
    cut_times = [round(c / FPS, 4) for c in cuts]
    kick = "0.8*sin(2*PI*(48+90*exp(-35*mod(t,0.5)))*mod(t,0.5))*exp(-9*mod(t,0.5))"
    hat = "0.22*(random(0)*2-1)*exp(-70*mod(t+0.25,0.5))"
    pad = "0.07*sin(2*PI*110*t)+0.04*sin(2*PI*165*t)"
    clicks = "+".join("0.45*between(t,%s,%s+0.024)*sin(2*PI*2500*(t-%s))" % (c, c, c) for c in cut_times)
    expr = "clip((%s)+(%s)+(%s)+(%s),-0.95,0.95)" % (kick, hat, pad, clicks)
    aud = "aevalsrc=exprs='%s|%s':s=44100:d=10" % (expr, expr)

    # ---- ffmpeg graph: one UHD input per segment (separate -ss windows), crop to 2160x3840, zoom, window, flashes
    args = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-n"]
    fc, labels, idx = [], [], 0
    for sg in segs:
        s = sg["shot"]; z = s["z"]
        for pi, (cnt, first, rep) in enumerate(sg["parts"]):
            ts = WIN_START + first / FPS
            args += ["-ss", "%.4f" % ts, "-t", "%.4f" % (cnt / FPS + 0.15), "-i", SRC]
            chain = "[%d:v]fps=%d,trim=end_frame=%d,setpts=PTS-STARTPTS" % (idx, FPS, cnt)
            if rep == 2:
                chain += ",setpts=2.0*PTS,fps=%d,trim=end_frame=%d" % (FPS, cnt * 2)
            chain += ",crop=2160:3840:0:0"
            if s.get("punch"):
                f = "(1+%s*max(0\\,1-n/8))" % s["punch"]
                chain += (",scale=w='trunc(1080*%s/2)*2':h='trunc(1920*%s/2)*2':eval=frame:flags=lanczos"
                          ",crop=1080:1920:x='min(max(0\\,%.1f*(iw/1080-1))\\,iw-1080)':y='min(max(0\\,%.1f*(ih/1920-1))\\,ih-1920)'"
                          % (f, f, sg["cx"], sg["cy"]))
            else:
                zw, zh = round(1080 * z / 2) * 2, round(1920 * z / 2) * 2
                ox, oy = sg["origin"]
                chain += ",scale=%d:%d:flags=lanczos,crop=1080:1920:%d:%d" % (zw, zh, round(ox * z), round(oy * z))
            n_out = cnt * rep
            if s.get("flash_in") and pi == 0:
                chain += ",fade=t=in:s=0:n=%d:c=white" % s["flash_in"]
            if s.get("flash_out"):
                chain += ",fade=t=out:s=%d:n=%d:c=white" % (n_out - s["flash_out"], s["flash_out"])
            chain += ",setsar=1,format=yuv420p[v%d]" % idx
            fc.append(chain); labels.append("[v%d]" % idx); idx += 1
    boxes = ("drawbox=x=%d:y=%d:w=%d:h=%d:color=yellow@0.9:t=fill:enable='between(n\\,%d\\,%d)',"
             "drawbox=x=%d:y=%d:w=%d:h=%d:color=black@0.55:t=fill:enable='between(n\\,%d\\,%d)'"
             % (sx, sy, STICKER, STICKER, st_first, st_last, BAR["x"], BAR["y"], BAR["w"], BAR["h"], bar_first, bar_last))
    fc.append("%sconcat=n=%d:v=1:a=0,%s[vout]" % ("".join(labels), len(labels), boxes))
    args += ["-f", "lavfi", "-i", aud, "-filter_complex", ";".join(fc), "-map", "[vout]", "-map", "%d:a" % idx,
             "-frames:v", "300", "-r", str(FPS), "-c:v", "libx264", "-crf", "14", "-preset", "slow", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-t", "10", "-movflags", "+faststart", OUT_V]
    sh(args)

    # ---- ground truth and the derived (expected) face map. Frames where the white flash covers the face are not claimed.
    no_face = {flash_out[-1], flash_in[0]}
    ft = [fr["out"] for fr in frames if fr["out"] not in no_face]
    json.dump({"template": os.path.basename(OUT_V), "frames": 300, "face_frames": ft,
               "bbox": {str(fr["out"]): fr["bbox"] for fr in frames if fr["out"] not in no_face},
               "source": "DERIVED from notes/face_maps/female02_1080.json through the CT3 edit geometry (expected, not detected)",
               "why": "synthetic multi-cut template; validate against a detection-only run before trusting it"},
              open(OUT_M, "w"))
    json.dump({"template": os.path.basename(OUT_V), "fps": FPS, "frames": 300, "duration_s": 10.0,
               "bpm": 120, "cut_frames": cuts, "cut_times_s": cut_times, "shots": shots_truth,
               "flash_frames": {"fade_out_to_white": flash_out, "fade_in_from_white": flash_in},
               "speed_change": {"normal_until_frame": slow_from, "half_speed_from_frame": slow_from, "note": "each source frame repeated twice"},
               "overlays": {"sticker": {"rect_xywh": [sx, sy, STICKER, STICKER], "frames": [st_first, st_last], "overlaps_face_edge": True},
                            "caption_bar": {"rect_xywh": [BAR["x"], BAR["y"], BAR["w"], BAR["h"]], "frames": [bar_first, bar_last]}},
               "audio": {"codec": "aac", "sample_rate": 44100, "channels": 2, "click_hz": 2500, "click_ms": 24,
                         "click_times_s": cut_times, "synthetic": True},
               "source_footage": "templates/source/8751975-uhd_2160_4096_24fps.mp4 (female02 source; internal test only)"},
              open(OUT_T, "w"), indent=1)
    print("built", OUT_V)
    print("cuts at frames", cuts, "| flash frames", flash_out + flash_in, "| speed change at", slow_from)
    print("sticker rect", [sx, sy, STICKER, STICKER], "frames", st_first, "-", st_last, "| caption bar frames", bar_first, "-", bar_last)
    print("derived face map: %d of 300 frames; face height px: min %d max %d" % (
        len(ft), min(fr["bbox"][3] - fr["bbox"][1] for fr in frames), max(fr["bbox"][3] - fr["bbox"][1] for fr in frames)))


if __name__ == "__main__":
    main()
