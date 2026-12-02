#!/usr/bin/env python
"""Writes the one-template registry for the GPU performance jobs (worker format, worker/templates.py) from the label-baked template made by worker/prep_template.py.
Nothing is invented: size, frame count and fps are READ from the file with ffprobe (decoded frame count), the hash is computed, the label region is the one printed by the
bake step. Refuses to overwrite.
usage: py -3.12 -I scripts/perf_make_registry.py --template templates/perf/male02_1080_labelled.mp4 --label-region 670 1768 378 120 --out out/perf_pkg/templates_perf.json"""
import argparse, hashlib, json, os, subprocess, sys


def probe(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries", "stream=width,height,nb_read_frames,r_frame_rate", "-of", "json", path],
                       capture_output=True, text=True, check=True)
    s = json.loads(r.stdout)["streams"][0]
    num, den = s["r_frame_rate"].split("/")
    return int(s["width"]), int(s["height"]), int(s["nb_read_frames"]), float(num) / float(den)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--template", required=True); ap.add_argument("--label-region", required=True, nargs=4, type=int, metavar=("X", "Y", "W", "H"))
    ap.add_argument("--out", required=True); ap.add_argument("--id", default="male02_1080_labelled"); ap.add_argument("--mask", default="box", choices=["box", "occlusion"])
    a = ap.parse_args(argv)
    if os.path.exists(a.out):
        print("REFUSED: %s exists (never overwritten)" % a.out); return 2
    w, h, frames, fps = probe(a.template)
    sha = hashlib.sha256(open(a.template, "rb").read()).hexdigest()
    entry = {"id": a.id, "file": os.path.basename(a.template), "sha256": sha, "frames": frames, "fps": fps, "width": w, "height": h, "mask": a.mask,
             "label_region": a.label_region, "note": "performance validation: male02 1080p cut with the AI label baked in (Option B); THIRD-PARTY footage, private technical testing only"}
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "w", encoding="utf-8", newline="\n") as fh:
        json.dump({"_note": "Registry for scripts/perf_worker_jobs.py. files_root on the Pod is /workspace/lab/templates.", "templates": [entry]}, fh, indent=2); fh.write("\n")
    print(json.dumps(entry)); return 0


if __name__ == "__main__":
    sys.exit(main())
