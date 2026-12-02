#!/usr/bin/env python
"""Duo (two-person) render check, CPU only, ffmpeg/ffprobe + Python standard library. NOT RUN on real output yet.

What it answers (machine part; the owner's eyes decide the rest):
  1. Is the final video technically sound? Same size and frame rate as the template, same length (within 0.15 s), H.264 video, audio kept (and which codec).
  2. Did the right dancer change in the right pass? The frame is split at --split (default 0.5: left dancer = left part, right dancer = right part). For each step the share of PIXELS
     that changed strongly (luma difference > 24, far above re-encode noise) is measured per frame in the left and the right part:
       step 1  template -> pass 1 : only the LEFT part should change   (photo 1 on dancer 1)
       step 2  pass 1   -> final  : only the RIGHT part should change  (photo 2 on dancer 2)
       overall template -> final  : BOTH parts should change
     A step that changes both parts equally means the tracking leaked onto the wrong dancer (or the dancers cross the split line); a step that changes nothing means no face was found.
  This is a position test, not an identity test: it cannot tell WHO is on the face. Look at the review sheet. Dancers that cross the split line need --split changed or an eye check.
Writes (NEW files only, refuses to overwrite): <out-dir>/duo_review_sheet.png (rows: template, pass 1, final), <out-dir>/duo_regions.csv (per frame), <out-dir>/duo_verify.txt (this report).

usage: py -3.12 -I scripts/duo_verify.py --template T.mp4 --pass1 P1.mp4 --final F.mp4 --out-dir DIR [--split 0.5] [--threshold 24] [--min-share 0.0005] [--ratio 4]
Exit code 0 = every machine check passed, 1 = a check failed, 2 = bad usage or an unreadable file.
"""
import argparse, csv, json, os, shutil, subprocess, sys, tempfile


class _Stop(Exception):
    pass


def run(cmd, cwd=None):
    return subprocess.run(cmd, capture_output=True, text=True, cwd=cwd)


def probe(path):
    r = run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name,width,height,r_frame_rate,nb_frames,duration", "-show_entries", "format=duration", "-of", "json", path])
    if r.returncode != 0:
        raise SystemExit("cannot read %s: %s" % (path, r.stderr.strip()[:200]))
    j = json.loads(r.stdout)
    v = next((s for s in j["streams"] if s["codec_type"] == "video"), None)
    a = next((s for s in j["streams"] if s["codec_type"] == "audio"), None)
    if not v:
        raise SystemExit("no video stream in %s" % path)
    num, den = v["r_frame_rate"].split("/")
    return {"w": int(v["width"]), "h": int(v["height"]), "fps": float(num) / float(den), "vcodec": v["codec_name"], "acodec": a["codec_name"] if a else None,
            "duration": float(j["format"]["duration"])}


def region_shares(a, b, split, threshold, tmp, tag):
    """Per frame: share of pixels that changed strongly in the left part and in the right part (0..1). Files are written into tmp and read back."""
    lf, rf = "L_%s.txt" % tag, "R_%s.txt" % tag
    fc = ("[0:v][1:v]blend=all_mode=difference,extractplanes=y,lut=y='gt(val\\,%d)*255',split[l][r];"
          "[l]crop=iw*%s:ih:0:0,signalstats,metadata=print:key=lavfi.signalstats.YAVG:file=%s[lo];"
          "[r]crop=iw-iw*%s:ih:iw*%s:0,signalstats,metadata=print:key=lavfi.signalstats.YAVG:file=%s[ro]" % (threshold, split, lf, split, split, rf))
    r = run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", a, "-i", b, "-filter_complex", fc, "-map", "[lo]", "-f", "null", "-", "-map", "[ro]", "-f", "null", "-"], cwd=tmp)
    if r.returncode != 0:
        raise SystemExit("ffmpeg failed on the region measure: %s" % r.stderr.strip()[:300])

    def read(name):
        out = []
        for line in open(os.path.join(tmp, name), encoding="utf-8"):
            if "YAVG=" in line:
                out.append(float(line.split("YAVG=")[1]) / 255.0)
        return out
    left, right = read(lf), read(rf)
    n = min(len(left), len(right))
    return left[:n], right[:n]


def mean(x):
    return sum(x) / len(x) if x else 0.0


def contact_sheet(files, out, duration, tmp, tiles=6, height=220):
    rows = []
    for k, f in enumerate(files):
        png = os.path.join(tmp, "row%d.png" % k)
        r = run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", f, "-vf", "fps=%d/%f,scale=-2:%d,tile=%dx1" % (tiles, max(duration, 0.1), height, tiles), "-frames:v", "1", png])
        if r.returncode != 0 or not os.path.exists(png):
            raise SystemExit("cannot build the review sheet: %s" % r.stderr.strip()[:200])
        rows.append(png)
    args = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
    for p in rows:
        args += ["-i", p]
    args += ["-filter_complex", "".join("[%d]" % i for i in range(len(rows))) + "vstack=inputs=%d" % len(rows), out]
    r = run(args)
    if r.returncode != 0:
        raise SystemExit("cannot stack the review sheet: %s" % r.stderr.strip()[:200])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--template", required=True); ap.add_argument("--pass1", required=True); ap.add_argument("--final", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--split", type=float, default=0.5); ap.add_argument("--threshold", type=int, default=24)
    ap.add_argument("--min-share", type=float, default=0.0005); ap.add_argument("--ratio", type=float, default=4.0)
    a = ap.parse_args(argv)
    a.template, a.pass1, a.final, a.out_dir = (os.path.abspath(x) for x in (a.template, a.pass1, a.final, a.out_dir))   # ffmpeg runs in a temp folder: relative paths would break
    if not (0.1 <= a.split <= 0.9) or not (1 <= a.threshold <= 100) or a.min_share <= 0 or a.ratio < 1:
        print("bad numeric option"); return 2
    for p in (a.template, a.pass1, a.final):
        if not os.path.isfile(p):
            print("missing file: %s" % p); return 2
    outs = {n: os.path.join(a.out_dir, n) for n in ("duo_review_sheet.png", "duo_regions.csv", "duo_verify.txt")}
    if any(os.path.exists(p) for p in outs.values()):
        print("REFUSING: %s already holds duo_verify outputs" % a.out_dir); return 2
    os.makedirs(a.out_dir, exist_ok=True)
    pt, p1, pf = probe(a.template), probe(a.pass1), probe(a.final)
    tmp = tempfile.mkdtemp(prefix="duo_verify_")
    lines, ok = [], True

    def check(label, passed, detail=""):
        nonlocal ok
        ok = ok and passed
        lines.append("%s  %s%s" % ("PASS" if passed else "FAIL", label, ("  [" + detail + "]") if detail else ""))
    try:
        check("final has the template's size", (pf["w"], pf["h"]) == (pt["w"], pt["h"]), "%dx%d vs %dx%d" % (pf["w"], pf["h"], pt["w"], pt["h"]))
        check("pass 1 has the template's size", (p1["w"], p1["h"]) == (pt["w"], pt["h"]), "%dx%d" % (p1["w"], p1["h"]))
        check("final has the template's frame rate", abs(pf["fps"] - pt["fps"]) < 0.01, "%.3f vs %.3f fps" % (pf["fps"], pt["fps"]))
        check("final has the template's length (within 0.15 s)", abs(pf["duration"] - pt["duration"]) <= 0.15, "%.2f s vs %.2f s" % (pf["duration"], pt["duration"]))
        check("final video is H.264", pf["vcodec"] == "h264", pf["vcodec"])
        if pt["acodec"]:
            check("audio of the template is kept in the final", pf["acodec"] is not None, "final audio: %s" % pf["acodec"])
            lines.append("NOTE  final audio codec is '%s' (the worker's finalizer converts it to AAC for phones; FaceFusion itself writes FLAC)" % pf["acodec"])
        else:
            lines.append("NOTE  the template has no audio")
        if (p1["w"], p1["h"]) != (pt["w"], pt["h"]) or (pf["w"], pf["h"]) != (pt["w"], pt["h"]):
            lines.append("SKIPPED  the changed-region measure and the review sheet (the three videos must have the same size)")
            ok = False
            raise _Stop()
        s1l, s1r = region_shares(a.template, a.pass1, a.split, a.threshold, tmp, "s1")
        s2l, s2r = region_shares(a.pass1, a.final, a.split, a.threshold, tmp, "s2")
        sol, sor = region_shares(a.template, a.final, a.split, a.threshold, tmp, "so")
        m = {k: mean(v) for k, v in (("s1l", s1l), ("s1r", s1r), ("s2l", s2l), ("s2r", s2r), ("sol", sol), ("sor", sor))}
        eps = 1e-9
        lines.append("changed-pixel share (mean over frames, in %%): step1 left %.3f right %.3f | step2 left %.3f right %.3f | overall left %.3f right %.3f  (%d frames)" % (
            m["s1l"] * 100, m["s1r"] * 100, m["s2l"] * 100, m["s2r"] * 100, m["sol"] * 100, m["sor"] * 100, len(s1l)))
        check("step 1 (photo 1) changed the LEFT part", m["s1l"] >= a.min_share, "%.3f%% >= %.3f%%" % (m["s1l"] * 100, a.min_share * 100))
        check("step 1 left the RIGHT part alone", m["s1r"] <= m["s1l"] / a.ratio + eps, "right %.3f%% <= left/%g" % (m["s1r"] * 100, a.ratio))
        check("step 2 (photo 2) changed the RIGHT part", m["s2r"] >= a.min_share, "%.3f%% >= %.3f%%" % (m["s2r"] * 100, a.min_share * 100))
        check("step 2 left the LEFT part alone (pass 1's dancer was not touched again)", m["s2l"] <= m["s2r"] / a.ratio + eps, "left %.3f%% <= right/%g" % (m["s2l"] * 100, a.ratio))
        check("overall: BOTH parts differ from the template", m["sol"] >= a.min_share and m["sor"] >= a.min_share, "left %.3f%%, right %.3f%%" % (m["sol"] * 100, m["sor"] * 100))
        with open(outs["duo_regions.csv"], "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh); w.writerow(["frame", "step1_left", "step1_right", "step2_left", "step2_right", "overall_left", "overall_right"])
            for i in range(min(len(s1l), len(s2l), len(sol))):
                w.writerow([i, "%.5f" % s1l[i], "%.5f" % s1r[i], "%.5f" % s2l[i], "%.5f" % s2r[i], "%.5f" % sol[i], "%.5f" % sor[i]])
        contact_sheet([a.template, a.pass1, a.final], outs["duo_review_sheet.png"], pt["duration"], tmp)
        lines.append("review sheet (rows: template, pass 1, final; look at BOTH faces in every column): %s" % outs["duo_review_sheet.png"])
        lines.append("INDICATIVE ONLY: a position test, not an identity test. The owner's eyes decide whether each dancer carries the right face.")
    except _Stop:
        pass
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    lines.append("MACHINE CHECKS: %s" % ("ALL PASSED" if ok else "AT LEAST ONE FAILED"))
    text = "\n".join(lines)
    open(outs["duo_verify.txt"], "w", encoding="utf-8").write(text + "\n")
    print(text)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
