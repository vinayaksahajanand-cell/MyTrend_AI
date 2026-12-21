#!/usr/bin/env python3
"""Per-frame face counter for the optional one-frame repair (worker/repair.py). Runs inside the worker image with the FaceFusion interpreter (cwd = the FaceFusion folder).

  count_faces.py <video> --out <result.json> [--score S] [--frames 3,7,172] [--providers cuda|cpu]

For every frame (or only the listed frames) it asks FaceFusion's own face finder (the one the swap uses: detector, landmarks, same NMS) how many faces it finds at the detector
score S and writes {"frames": <frames in the video>, "score": S, "counts": {"<frame>": <faces>, ...}} to --out. Frames are decoded in order and the unlisted ones are skipped, so
the numbering is exact (no seeking). The result goes to a file, never to stdout, because FaceFusion prints its own messages. Exit 0 = a complete result was written.
Standard library at import time; cv2 and FaceFusion are imported only when it runs, so the pure helpers can be tested anywhere."""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import List, Optional

FF_DIR = os.environ.get("FACEFUSION_DIR", "/opt/facefusion")
MAX_FRAMES = 100000


def parse_frames(text: Optional[str]) -> Optional[List[int]]:
    """'3,7,172' -> [3, 7, 172] (sorted, unique, non-negative). None or '' -> None (all frames). Anything else is an error, never a silent default."""
    if text is None or text == "":
        return None
    out = set()
    for part in text.split(","):
        part = part.strip()
        if not part.isdigit():
            raise ValueError("--frames must be a comma-separated list of frame numbers")
        n = int(part)
        if n >= MAX_FRAMES:
            raise ValueError("a frame number is out of range")
        out.add(n)
    return sorted(out)


def result_document(total: int, score: float, counts: dict) -> dict:
    return {"frames": int(total), "score": float(score), "counts": {str(int(k)): int(v) for k, v in sorted(counts.items())}}


def init_facefusion(score: float, providers: str):
    """The same set-up as scripts/contact_pack.py: FaceFusion's argument defaults with only the detector score and the execution provider set, then the four face models checked."""
    sys.path.insert(0, FF_DIR)
    os.chdir(FF_DIR)
    from facefusion import state_manager
    from facefusion.args import apply_args
    from facefusion.program import create_program
    argv = ["headless-run", "-s", "/dev/null", "-t", "/dev/null", "-o", "/dev/null", "--execution-providers", providers, "--face-detector-score", "%g" % score]
    apply_args(vars(create_program().parse_args(argv)), state_manager.init_item)
    from facefusion import face_classifier, face_detector, face_landmarker, face_recognizer
    for m in (face_detector, face_landmarker, face_recognizer, face_classifier):
        if not m.pre_check():
            raise SystemExit("a FaceFusion model is missing (the worker image has them)")
    from facefusion import face_store
    from facefusion.face_creator import get_many_faces
    return get_many_faces, face_store


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--out", required=True)
    ap.add_argument("--score", type=float, default=0.5, help="FaceFusion's own default detector score is 0.5")
    ap.add_argument("--frames", default="")
    ap.add_argument("--providers", default="cpu", choices=("cpu", "cuda"))
    a = ap.parse_args(argv)
    if not 0.05 <= a.score <= 0.95:
        raise SystemExit("--score must be between 0.05 and 0.95")
    want = parse_frames(a.frames)
    video = os.path.abspath(a.video)                     # FaceFusion changes the working directory: resolve before init
    out = os.path.abspath(a.out)
    import cv2
    get_many_faces, face_store = init_facefusion(a.score, a.providers)
    cap = cv2.VideoCapture(video)
    if not cap.isOpened():
        raise SystemExit("cannot open the video")
    wanted = set(want) if want is not None else None
    counts, i = {}, 0
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        if wanted is None or i in wanted:
            face_store.clear_faces()
            counts[i] = len(get_many_faces([frame]))
        i += 1
    cap.release()
    if i == 0:
        raise SystemExit("the video has no frames")
    if wanted is not None and not wanted.issubset(counts):
        raise SystemExit("a requested frame is beyond the end of the video")
    tmp = out + ".part"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(result_document(i, a.score, counts), fh)
    os.replace(tmp, out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
