"""Contact protection for a part of a two-person template (a kiss, a hug: two faces that touch, overlap and separate).

A part with `contact` is rendered differently from the normal two chained passes:
  1. pass 1 swaps photo 1 onto its face of the ORIGINAL part clip and pass 2 swaps photo 2 onto its face of the SAME original clip (not of pass 1's output, so the second pass never
     has to find a face that the first pass has already changed);
  2. the two results are merged into the original with one MATTE per person (white = use the swapped pixel, black = keep the original pixel). The mattes were made once, offline, by
     scripts/contact_pack.py (it follows each person with a face TRACK that survives a hidden face, protects the original lips and the overlapping nose/mouth boundary, lets the face
     nearer the camera win where two faces overlap, and applies the owner's keyframe corrections for hands and other objects) and are stored with the template, so every customer render
     of the same published template reuses them.
The merge is one ffmpeg command; the mattes and the original are the same length (the part's own frames). Standard library only."""
from __future__ import annotations

from typing import List

PERSON_NAMES = ("A", "B")


def merge_args(original: str, swapped_1: str, swapped_2: str, matte_1: str, matte_2: str, out: str, crf: str = "12") -> List[str]:
    """ffmpeg arguments (after `ffmpeg -v error -y`) that put photo 1's swap (through matte_1) and photo 2's swap (through matte_2) into the original clip.
    All five inputs are converted to planar RGB first (a matte is a grey video, so its three channels are equal) and the result is encoded again at a high quality."""
    graph = ("[0:v]format=gbrp[o];[1:v]format=gbrp[s1];[2:v]format=gbrp[s2];[3:v]format=gbrp[m1];[4:v]format=gbrp[m2];"
             "[o][s1][m1]maskedmerge[t];[t][s2][m2]maskedmerge,format=yuv420p[v]")
    return ["-i", original, "-i", swapped_1, "-i", swapped_2, "-i", matte_1, "-i", matte_2, "-filter_complex", graph, "-map", "[v]", "-an",
            "-c:v", "libx264", "-crf", crf, "-preset", "veryfast", "-pix_fmt", "yuv420p", out]
