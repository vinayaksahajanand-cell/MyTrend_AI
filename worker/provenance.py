"""AI provenance and label (design requirement from CLAUDE.md: a visible "AI Generated" label and provenance metadata on EVERY output; the label can never
be removed by any tier). The worker refuses to complete a job unless its Finalizer reports BOTH the visible label and the metadata as applied and the
final file exists.

Two finalizers:
- LabelBakedFinalizer (Option B, preferred by the owner, to be validated before it becomes permanent): the label is baked into the TEMPLATE once, during
  template preparation (worker/prep_template.py). Per job, the swap output is only remuxed with metadata (stream copy: no second encode, no quality loss).
  The visible label is then VERIFIED, not assumed: the label region of the output must equal the same region of the (labelled) template within a
  tolerance measured on real FaceFusion output; if the swap ever touched the label, or the template was not labelled, the job fails instead of shipping.
- FfmpegFinalizer (Option A, fallback): overlays a label PNG on every output (second encode), with the label scaled to the video width.
Metadata is plain MP4 tags (easy to strip); the visible label is the protected part."""
from __future__ import annotations

import json
import os
import subprocess
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

REQUIRED_METADATA_KEYS = ("ai_generated", "generator", "source_template", "job_id", "created_utc")
Region = Tuple[int, int, int, int]


@dataclass(frozen=True)
class ProvenanceSpec:
    job_id: str
    template_id: str
    created_utc: str            # ISO 8601, e.g. 2026-11-30T06:50:09Z
    generator: str = "Mytrend_AI"
    template_path: Optional[str] = None          # the labelled template file (Option B verification)
    label_region: Optional[Region] = None        # (x, y, w, h) of the baked label in that template
    frames: Optional[int] = None                 # the template's real frame count and fps (from the hash-verified registry): the output is cut to exactly this length
    fps: Optional[float] = None


@dataclass
class Provenance:
    ai_label_applied: bool
    metadata_applied: bool
    detail: str = ""


def metadata_pairs(spec: ProvenanceSpec) -> Dict[str, str]:
    return {"ai_generated": "true", "generator": spec.generator, "source_template": spec.template_id, "job_id": spec.job_id, "created_utc": spec.created_utc}


def metadata_args(spec: ProvenanceSpec) -> List[str]:
    out: List[str] = []
    for k, v in metadata_pairs(spec).items():
        out += ["-metadata", "%s=%s" % (k, v)]
    return out


def _default_text_exec(cmd):
    return subprocess.run(cmd, capture_output=True, text=True)


def _default_bytes_exec(cmd):
    return subprocess.run(cmd, capture_output=True)


def read_tags(ffprobe: str, path: str, exec_fn: Callable) -> Dict[str, str]:
    r = exec_fn([ffprobe, "-v", "error", "-show_entries", "format_tags", "-of", "json", path])
    if r.returncode != 0:
        return {}
    tags = json.loads(r.stdout or "{}").get("format", {}).get("tags", {}) or {}
    return {k.lower(): str(v) for k, v in tags.items()}


def region_stats(ffmpeg: str, template: str, output: str, region: Region, raw_exec: Callable, max_extra_frames: int = 0, max_fewer_frames: int = 0) -> Tuple[float, float, int]:
    """Luma of the region in every frame of both files: (mean over frames of the per-frame mean absolute difference, worst frame, frames compared).
    An output with up to `max_extra_frames` frames MORE, or up to `max_fewer_frames` frames FEWER, than the template (a re-encode, and a duo's two passes, can add or drop a frame or two)
    is compared over the frames both files have; a bigger difference still raises ValueError. Raises ValueError if a file cannot be read or the frame counts differ."""
    x, y, w, h = region
    def grab(path):
        # Frame for frame: `passthrough` keeps ffmpeg from inventing frames to fill a late start (a template whose video starts 0.083 s late would otherwise decode to 2 extra
        # frames and every later frame would be compared against a frame that is two positions off). Older ffmpeg builds only know -vsync.
        for flag in (["-fps_mode", "passthrough"], ["-vsync", "0"], []):
            r = raw_exec([ffmpeg, "-v", "error", "-i", path, "-vf", "crop=%d:%d:%d:%d,format=gray" % (w, h, x, y)] + flag + ["-f", "rawvideo", "-"])
            if r.returncode == 0 and r.stdout:
                return r.stdout
        raise ValueError("cannot read region of " + os.path.basename(path))
    a, b = grab(template), grab(output)
    fsz = w * h
    if len(a) % fsz or len(b) % fsz or not (len(a) - max_fewer_frames * fsz <= len(b) <= len(a) + max_extra_frames * fsz):
        raise ValueError("frame counts differ (%d vs %d frames)" % (len(a) // fsz, len(b) // fsz))
    n_a, n_b = len(a) // fsz, len(b) // fsz
    n = min(n_a, n_b)                                            # an output with FEWER frames is compared over the frames both files have (within max_fewer_frames)
    diff = lambda i, off: sum(abs(p - q) for p, q in zip(a[i * fsz:(i + 1) * fsz], b[(i + off) * fsz:(i + off + 1) * fsz])) / fsz
    # The output may start a few frames late (a re-encode can hold the first frame): pick the alignment (0..max_extra_frames) that matches best on a sample, then judge EVERY frame at it.
    # Only the position is searched; the label must still be intact in every frame at that position, so a missing or damaged label fails exactly as before.
    best = 0
    room = min(max_extra_frames, n_b - n)                        # only positions where EVERY compared frame still has an output frame (a position past the end would compare nothing and look perfect)
    if room > 0:
        samp = list(range(0, n, 7)) or [0]
        best = min(range(room + 1), key=lambda off: (sum(diff(i, off) for i in samp) / len(samp), off))
    region_stats.last_offset = best
    means = [diff(i, best) for i in range(n)]
    region_stats.last_means = means                # for the failure message only (which frames are off)
    region_stats.last_pair = (a, b, fsz)
    return sum(means) / n, max(means), n


class Finalizer(ABC):
    @abstractmethod
    def finalize(self, src_path: str, dst_path: str, spec: ProvenanceSpec) -> Provenance: ...


class LabelBakedFinalizer(Finalizer):
    """Option B. tolerance = largest accepted per-frame mean absolute luma difference (0-255) between template and output inside the label region."""

    def __init__(self, tolerance: float = 6.0, ffmpeg: str = "ffmpeg", ffprobe: str = "ffprobe", exec_fn: Optional[Callable] = None, raw_exec_fn: Optional[Callable] = None, max_extra_frames: int = 10, max_fewer_frames: int = 10) -> None:
        self.tolerance, self.ffmpeg, self.ffprobe, self.max_extra_frames, self.max_fewer_frames = tolerance, ffmpeg, ffprobe, max_extra_frames, max_fewer_frames
        self.exec_fn, self.raw_exec = exec_fn or _default_text_exec, raw_exec_fn or _default_bytes_exec

    def build_command(self, src: str, dst: str, spec: ProvenanceSpec) -> List[str]:
        return [self.ffmpeg, "-v", "error", "-y", "-i", src, "-map", "0", "-c", "copy", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart+use_metadata_tags"] + (["-t", "%.4f" % ((spec.frames - 0.5) / spec.fps)] if spec.frames and spec.fps else []) + metadata_args(spec) + [dst]

    def finalize(self, src_path: str, dst_path: str, spec: ProvenanceSpec) -> Provenance:
        if not spec.template_path or not spec.label_region:
            return Provenance(False, False, "template is not label-baked (no label region)")
        r = self.exec_fn(self.build_command(src_path, dst_path, spec))
        if r.returncode != 0 or not os.path.isfile(dst_path) or os.path.getsize(dst_path) == 0:
            return Provenance(False, False, "remux failed")
        tags = read_tags(self.ffprobe, dst_path, self.exec_fn)
        meta_ok = all(tags.get(k) == v for k, v in metadata_pairs(spec).items())
        try:
            mean, worst, n = region_stats(self.ffmpeg, spec.template_path, dst_path, spec.label_region, self.raw_exec, self.max_extra_frames, self.max_fewer_frames)
        except ValueError as exc:
            return Provenance(False, meta_ok, "label check failed: %s" % exc)
        label_ok = worst <= self.tolerance
        ms = getattr(region_stats, "last_means", [])
        shift = ""
        if not label_ok and getattr(region_stats, "last_pair", None):                       # failure message only: does the output match the template better when shifted by a few frames?
            a, b, fsz = region_stats.last_pair
            n_a = len(a) // fsz; res = []
            for off in (-3, -2, -1, 1, 2, 3):
                idx = [i for i in range(n_a) if 0 <= i + off < len(b) // fsz][::6]               # every 6th frame: enough to see the trend, cheap
                if idx:
                    res.append((sum(sum(abs(p - q) for p, q in zip(a[i * fsz:(i + 1) * fsz], b[(i + off) * fsz:(i + off + 1) * fsz])) / fsz for i in idx) / len(idx), off))
            base = sum(ms[::6]) / max(1, len(ms[::6]))
            shift = "; sampled mean at offset 0: %.2f, by offset (output frame = template frame + k): %s" % (base, ", ".join("%+d: %.2f" % (o, m) for m, o in sorted(res)[:3]))
        bad = [i for i, v in enumerate(ms) if v > self.tolerance]
        where = "; frames over tolerance: %d, first at %s, last at %s, worst at %s; first 6 means %s" % (
            len(bad), bad[0] if bad else "-", bad[-1] if bad else "-", ms.index(worst) if ms else "-", [round(v, 1) for v in ms[:6]]) + ("; last 4 means %s" % [round(v, 1) for v in ms[-4:]]) + shift if not label_ok else ""
        return Provenance(label_ok, meta_ok, "label region: mean diff %.2f, worst frame %.2f over %d frames (tolerance %.1f, output offset %d)%s%s"
                          % (mean, worst, n, self.tolerance, getattr(region_stats, "last_offset", 0), where, "" if meta_ok else "; metadata not found after writing"))


class FfmpegFinalizer(Finalizer):
    """Option A (fallback): overlay a label PNG on the whole video (second H.264 encode, CRF 17); the label is scaled to width_fraction of the video width."""

    def __init__(self, label_png: str, ffmpeg: str = "ffmpeg", ffprobe: str = "ffprobe", margin_px: int = 24, width_fraction: float = 0.30,
                 exec_fn: Optional[Callable] = None) -> None:
        self.label_png, self.ffmpeg, self.ffprobe, self.margin, self.fraction = label_png, ffmpeg, ffprobe, margin_px, width_fraction
        self.exec_fn = exec_fn or _default_text_exec

    def video_width(self, path: str) -> Optional[int]:
        r = self.exec_fn([self.ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width", "-of", "csv=p=0", path])
        try:
            return int(r.stdout.strip().split(",")[0]) if r.returncode == 0 else None
        except ValueError:
            return None

    def build_command(self, src: str, dst: str, spec: ProvenanceSpec, label_width: Optional[int] = None) -> List[str]:
        if label_width:
            graph = "[1:v]scale=%d:-1[lbl];[0:v][lbl]overlay=main_w-overlay_w-%d:main_h-overlay_h-%d[v]" % (label_width, self.margin, self.margin)
        else:
            graph = "[0:v][1:v]overlay=main_w-overlay_w-%d:main_h-overlay_h-%d[v]" % (self.margin, self.margin)
        return ([self.ffmpeg, "-v", "error", "-y", "-i", src, "-i", self.label_png, "-filter_complex", graph, "-map", "[v]", "-map", "0:a?",
                 "-c:v", "libx264", "-crf", "17", "-preset", "medium", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart+use_metadata_tags"]
                + metadata_args(spec) + [dst])

    def finalize(self, src_path: str, dst_path: str, spec: ProvenanceSpec) -> Provenance:
        if not os.path.isfile(self.label_png):
            return Provenance(False, False, "label image missing")
        vw = self.video_width(src_path)
        label_w = max(32, int(vw * self.fraction)) if vw else None
        r = self.exec_fn(self.build_command(src_path, dst_path, spec, label_w))
        if r.returncode != 0 or not os.path.isfile(dst_path) or os.path.getsize(dst_path) == 0:
            return Provenance(False, False, "ffmpeg failed")
        tags = read_tags(self.ffprobe, dst_path, self.exec_fn)
        meta_ok = all(tags.get(k) == v for k, v in metadata_pairs(spec).items())
        return Provenance(True, meta_ok, "" if meta_ok else "metadata not found after writing")
