"""Runs INSIDE the worker image (FaceFusion interpreter). CPU only. TEMPLATE-ONLY: reads one template video, needs no photo, swaps nothing, writes only JSON. Written 2026-12-21.

For every frame it asks FaceFusion's own detector for the faces, then does what the worker does for a two-person job (face selector mode "one" + order, no tracker, detector score `score`):
the face FIRST in the slot's order is the one that gets that slot's photo. It compares that pick with the two real people of the frame (the two best detections at the lower `floor`):
  left person = the one whose box starts further left, right person = the other.  Slot 1 should pick the left person, slot 2 the right person.
Pass 1 runs on the template itself, so its prediction is exact. Pass 2 runs on pass 1's OUTPUT (a swapped face scores differently), which a template cannot show: the pass-2 line is an approximation.

  python slot_check.py <job.json>      job: {"video", "out", "orders": ["left-right", "right-left"], "score": 0.5, "floor": 0.15, "stride": 1}
"""
import json
import os
import sys

import cv2

sys.path.insert(0, "/repo")
sys.path.insert(0, "/repo/quality")
import quality_core as qc  # noqa: E402
from count_faces import init_facefusion  # noqa: E402


def main(job):
    gm, face_store = init_facefusion(job.get("floor", 0.15), "cpu")
    cap = cv2.VideoCapture(job["video"])
    stride = int(job.get("stride", 1))
    rows, n = [], 0
    while True:
        ok, F = cap.read()
        if not ok:
            break
        if n % stride == 0:
            face_store.clear_faces()
            fs = gm([F])
            rows.append({"frame": n, "faces": [{"box": [float(v) for v in f.bounding_box], "det": round(float(f.score_set["detector"]), 3)} for f in fs]})
        n += 1
    cap.release()
    doc = {"video": job["video"], "frames": n, "stride": stride, "score": job.get("score", 0.5), "floor": job.get("floor", 0.15), "orders": job.get("orders", ["left-right", "right-left"]),
           "rows": rows}
    doc["summary"] = qc.slot_summary(rows, doc["orders"], doc["score"])
    os.makedirs(os.path.dirname(job["out"]), exist_ok=True)
    with open(job["out"], "w") as f:
        json.dump(doc, f)
    print("slot check done: %d frames; %s" % (len(rows), json.dumps(doc["summary"])), flush=True)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    main(json.load(open(sys.argv[1])))
