"""One-frame repair of the rendered output (OPTIONAL, off unless OUTPUT_REPAIR_FRAMES=1; see docs/FRAME_REPAIR.md).

The problem it covers: on a close-up kiss a single frame of an otherwise good render can come out wrong (measured on the real GPU render of rk_sunset_hug: frame 172 of 245, the other
person's beard on her chin, and the face finder sees ONE face where the template has two). The frames on both sides are fine, so the bad frame is replaced by the picture BETWEEN its two
neighbours: the motion-compensated middle frame (ffmpeg minterpolate, fed the two frames before and the two after), or the plain average when that is not possible.

How a frame counts as bad (the face finder is FaceFusion's own, run by scripts/count_faces.py with the template's detector score):
  1. count the faces in every frame of the OUTPUT; candidates = frames with fewer faces than there are people (photos);
  2. count the faces of the TEMPLATE on those frames only; bad = candidates where the output has fewer faces than the template (a person who has turned away in the template is not a defect);
  3. only ISOLATED bad frames are repaired: a run of two or more bad frames and a frame at the very start or end are left alone, more than `max_frames` repairs in one output means
     nothing is repaired, and more than `max_candidates` suspicious frames means a systematic problem, so nothing is touched.
After the splice the repaired frames are counted again and the output must still have exactly the same number of frames; otherwise the repair is thrown away and the ORIGINAL file is kept.
OPTIONAL `pad_after` (0 or 1, default 0): the frame AFTER a repaired one can carry a defect the face counter cannot see (measured on the real render: frame 173 had 2 faces but a grey smudge on her lip, which
the interpolated 172 inherited). With 1, such a frame is replaced together with its bad neighbour: the PAIR is built from the good frames on both sides (k-1 and k+2, one third and two thirds of the way,
context k-2 and k+3). This is a trade, not a detection: a good next frame is changed slightly (36-40 dB against the real frame, 2 faces kept on all 16 measured frames), so it only runs when a repair already
fired. It needs good frames on both sides and never falls back to the plain average (that ghosts); if the pair cannot be built the bad frame is repaired alone, as without the option.

Safety rules: `FrameRepairer.repair` never raises and never leaves a half-written file: any error, timeout, shortage of time or failed check returns a report and the original output is untouched.
The picture never leaves YUV: frames are decoded to raw yuv420p, the repaired frame is raw bytes too, and the result is encoded again with the source's own colour tags (the FaceFusion output is
tagged bt709/tv; a round trip through RGB would shift that frame's colour). Audio is copied. The re-encode is libx264 crf 8, preset veryfast (one extra generation at high quality: 50.7 dB PSNR against the source on the real footage; about 3 s per 41 frames).
The raw frames are declared to carry the source's colour tags (measured on ffmpeg 9.1: without that every frame came out with a systematic brightness/colour error, 39.5 dB PSNR
against the source instead of 48.4 dB at the same file size; ffmpeg 6.1.1 in the worker image did not show it, the code is right on both).
The colour tags are given to x264 directly (ffmpeg's own primaries/transfer options are dropped by libx264 in recent ffmpeg) and the new file's size, frame rate and tags are read back and must equal the
source's; if they do not, the repair is thrown away. A flat synthetic picture loses one brightness level per extra x264 generation (measured); real footage is measured in docs/FRAME_REPAIR.md.
Standard library only; ffmpeg and ffprobe are in the worker image."""
from __future__ import annotations

import json
import logging
import os
import subprocess
import tempfile
import time
from abc import ABC, abstractmethod
import shutil
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence, Tuple

log = logging.getLogger("worker.repair")

MINTERPOLATE = "minterpolate=fps=2:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1"
MINTERPOLATE_RUN = "minterpolate=fps=%d:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1"      # the same parameters; fps = (number of frames in the run) + 1
MAX_FRAMES_IN_FILE = 100000


class RepairError(Exception):
    """Internal: the repair step could not do what it set out to do. Never reaches the job; repair() turns it into a report."""


@dataclass(frozen=True)
class RepairConfig:
    max_frames: int = 3               # at most this many isolated frames are repaired in one output
    max_candidates: int = 12          # more frames than this with fewer faces than people = a systematic problem: touch nothing
    crf: str = "8"                    # measured on the real GPU window: 50.7 dB PSNR / SSIM 0.994 against the source for the untouched frames (crf 12: 48.5 dB, crf 5: 52.7 dB)
    preset: str = "veryfast"          # x264 preset of the one re-encode
    count_timeout_s: float = 150.0    # one counting run over a whole clip
    ffmpeg_timeout_s: float = 120.0   # the splice (decode + encode of the whole clip)
    step_timeout_s: float = 30.0      # one probe / one middle frame
    min_time_left_s: float = 45.0     # not enough job time left for the repair, the output check and the label: skip
    pad_after: int = 0                # 1 = also replace the frame after a repaired one (built together, see the module note); padded frames count against max_frames


@dataclass(frozen=True)
class CountResult:
    total: int
    counts: Dict[int, int]


@dataclass(frozen=True)
class Probe:
    width: int
    height: int
    fps: str                          # "24/1": passed back to ffmpeg exactly as ffprobe printed it
    tags: Tuple[Tuple[str, str], ...]  # ffmpeg option name -> value for the colour tags the source really has (empty = untagged)


@dataclass
class RepairReport:
    status: str                       # off | clean | repaired | skipped | reverted | error
    reason: str = ""                  # a fixed phrase, never a path or free text
    candidates: int = 0
    bad: Tuple[int, ...] = ()
    repaired: Tuple[int, ...] = ()
    left: Tuple[int, ...] = ()
    method: str = ""
    seconds: float = 0.0
    padded: Tuple[int, ...] = ()      # good-looking frames replaced together with a repaired one (pad_after); empty unless the option fired

    def summary(self) -> Dict:
        """Small, log-safe numbers and words only."""
        d = {"status": self.status, "candidates": self.candidates, "bad": list(self.bad[:12]), "repaired": list(self.repaired), "seconds": round(self.seconds, 2)}
        if self.reason:
            d["reason"] = self.reason
        if self.left:
            d["left"] = list(self.left[:12])
        if self.method:
            d["method"] = self.method
        if self.padded:
            d["padded"] = list(self.padded)
        return d


# ---------------------------------------------------------------------------------------------------------- planning (pure)
def group_runs(frames: Sequence[int]) -> List[List[int]]:
    """Consecutive frame numbers grouped: [4, 5, 9] -> [[4, 5], [9]]."""
    runs: List[List[int]] = []
    for f in sorted(set(frames)):
        if runs and f == runs[-1][-1] + 1:
            runs[-1].append(f)
        else:
            runs.append([f])
    return runs


def plan_repairs(bad: Sequence[int], total: int, cfg: RepairConfig) -> Tuple[List[int], List[int], str]:
    """-> (frames to repair, frames left alone, reason when nothing is repaired because of a limit). Only a SINGLE bad frame that has a good frame on BOTH sides is repaired: the middle
    frame is made from its two neighbours, so a run of two or more bad frames, or a bad frame at the very start or end, is left alone."""
    fix: List[int] = []
    left: List[int] = []
    for run in group_runs(bad):
        if len(run) == 1 and run[0] >= 1 and run[0] <= total - 2:
            fix.extend(run)
        else:
            left.extend(run)
    if len(fix) > cfg.max_frames:
        return [], sorted(set(left) | set(fix)), "too many isolated frames"
    return fix, left, ""


def plan_pads(fix: Sequence[int], bad: Sequence[int], total: int, max_frames: int) -> List[int]:
    """-> the repaired frames k whose NEXT frame k+1 is replaced with them (pad_after). Each needs good frames on both sides of the pair: k-1 and k+2 are the anchors, k-2 and k+3 the context for the
    interpolation, and k+1 itself must not be bad (a run of two is left alone, as without the option). The padded frames count against `max_frames`: the proven-bad frames come first."""
    bad_set = set(bad)
    pads: List[int] = []
    used = len(fix)
    for k in sorted(fix):
        if used >= max_frames:
            break
        around = (k - 2, k - 1, k + 1, k + 2, k + 3)
        if all(0 <= f <= total - 1 and f not in bad_set for f in around):
            pads.append(k)
            used += 1
    return pads


def parse_count_file(path: str, wanted: Optional[Sequence[int]]) -> CountResult:
    """Read scripts/count_faces.py's result strictly: anything unexpected is an error, never a guess."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError):
        raise RepairError("the face counter wrote no valid result")
    if not isinstance(doc, dict) or not isinstance(doc.get("frames"), int) or isinstance(doc.get("frames"), bool) or not 1 <= doc["frames"] <= MAX_FRAMES_IN_FILE:
        raise RepairError("the face counter result has no valid frame count")
    raw = doc.get("counts")
    if not isinstance(raw, dict):
        raise RepairError("the face counter result has no counts")
    counts: Dict[int, int] = {}
    for k, v in raw.items():
        if not isinstance(k, str) or not k.isdigit() or not isinstance(v, int) or isinstance(v, bool) or not 0 <= v <= 64 or int(k) >= doc["frames"]:
            raise RepairError("the face counter result is malformed")
        counts[int(k)] = v
    expect = set(wanted) if wanted is not None else set(range(doc["frames"]))
    if set(counts) != expect:
        raise RepairError("the face counter result does not cover the requested frames")
    return CountResult(doc["frames"], counts)


# ---------------------------------------------------------------------------------------------------------- face counter
class FaceCounter(ABC):
    @abstractmethod
    def count(self, video: str, score: Optional[float], frames: Optional[Sequence[int]] = None, timeout_s: float = 150.0) -> CountResult:
        """How many faces are in each requested frame (every frame when `frames` is None), and how many frames the video has. Raises RepairError on any failure."""


def _run(cmd: List[str], timeout: float, cwd: Optional[str] = None) -> "subprocess.CompletedProcess":
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd)


class SubprocessFaceCounter(FaceCounter):
    """scripts/count_faces.py run with the FaceFusion interpreter (cwd = the FaceFusion folder), on the same execution provider as the render."""

    def __init__(self, python: str, script: str, cwd: str, providers: str = "cuda", exec_fn: Optional[Callable] = None) -> None:
        self.python, self.script, self.cwd, self.providers = python, script, cwd, providers
        self.exec_fn = exec_fn or _run

    def count(self, video: str, score: Optional[float], frames: Optional[Sequence[int]] = None, timeout_s: float = 150.0) -> CountResult:
        with tempfile.TemporaryDirectory(prefix="fcount_") as d:
            out = os.path.join(d, "counts.json")
            cmd = [self.python, self.script, video, "--out", out, "--providers", self.providers]
            if score is not None:
                cmd += ["--score", "%g" % score]
            if frames is not None:
                cmd += ["--frames", ",".join(str(int(f)) for f in sorted(set(frames)))]
            try:
                r = self.exec_fn(cmd, timeout_s, self.cwd)
            except subprocess.TimeoutExpired:
                raise RepairError("the face counter timed out")
            if r.returncode != 0:
                raise RepairError("the face counter failed (exit %d)" % int(r.returncode))
            return parse_count_file(out, frames)


# ---------------------------------------------------------------------------------------------------------- the splice (ffmpeg)
_TAG_OPTIONS = (("color_space", "-colorspace"), ("color_primaries", "-color_primaries"), ("color_transfer", "-color_trc"), ("color_range", "-color_range"))
_NO_TAG = ("", "unknown", "unspecified", "reserved", "N/A")

# ffmpeg's own -color_primaries / -color_trc options are NOT honoured by libx264 in recent ffmpeg (measured: ffmpeg 9.1 wrote only the matrix and the range), so the same values are given to
# x264 directly, for the names that ffprobe and x264 spell the same way. Whatever the encoder really wrote is checked against the source afterwards (FfmpegSplicer.splice).
_X264_NAMES = {
    "-colorspace": ("colormatrix", frozenset({"bt709", "fcc", "bt470bg", "smpte170m", "smpte240m", "bt2020nc", "bt2020c"})),
    "-color_primaries": ("colorprim", frozenset({"bt709", "bt470m", "bt470bg", "smpte170m", "smpte240m", "film", "bt2020", "smpte428", "smpte431", "smpte432"})),
    "-color_trc": ("transfer", frozenset({"bt709", "smpte170m", "smpte240m", "linear", "log100", "iec61966-2-4", "bt1361e", "iec61966-2-1", "bt2020-10", "bt2020-12", "smpte2084",
                                          "smpte428", "arib-std-b67"})),
}


def x264_colour_params(tags: Sequence[Tuple[str, str]]) -> str:
    """'colormatrix=bt709:colorprim=bt709:transfer=bt709' for the tags x264 can be told directly; '' when there is nothing to say."""
    parts = []
    for opt, val in tags:
        known = _X264_NAMES.get(opt)
        if known and val in known[1]:
            parts.append("%s=%s" % (known[0], val))
    return ":".join(parts)


def parse_probe(stdout: str) -> Probe:
    try:
        s = json.loads(stdout)["streams"][0]
        w, h = int(s["width"]), int(s["height"])
        fps = str(s["r_frame_rate"])
    except (ValueError, KeyError, IndexError, TypeError):
        raise RepairError("ffprobe gave no usable video stream")
    if not (16 <= w <= 8192 and 16 <= h <= 8192) or w % 2 or h % 2:
        raise RepairError("the video size is not usable for a repair")
    num, _, den = fps.partition("/")
    if not (num.isdigit() and (den == "" or den.isdigit()) and int(num) > 0 and int(den or 1) > 0):
        raise RepairError("the video frame rate is not usable for a repair")
    tags = tuple((opt, str(s[key])) for key, opt in _TAG_OPTIONS if str(s.get(key, "")) not in _NO_TAG)
    return Probe(w, h, fps, tags)


class FfmpegSplicer:
    """Replaces the listed frames of a video with their middle frames and writes a new file with the same number of frames (audio copied)."""

    def __init__(self, cfg: RepairConfig, ffmpeg: str = "ffmpeg", ffprobe: str = "ffprobe", exec_fn: Optional[Callable] = None) -> None:
        self.cfg, self.ffmpeg, self.ffprobe = cfg, ffmpeg, ffprobe
        self.exec_fn = exec_fn or _run
        self.padded_done: Tuple[int, ...] = ()                      # the padded frames (k+1) the LAST splice really replaced; the caller reads it after splice()

    def probe(self, video: str) -> Probe:
        cmd = [self.ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
               "stream=width,height,r_frame_rate,color_space,color_range,color_transfer,color_primaries", "-of", "json", video]
        try:
            r = self.exec_fn(cmd, self.cfg.step_timeout_s, None)
        except subprocess.TimeoutExpired:
            raise RepairError("ffprobe timed out")
        if r.returncode != 0:
            raise RepairError("ffprobe failed")
        return parse_probe(r.stdout)

    # -- one middle frame
    def _interpolate(self, ctx: List[bytes], p: Probe) -> bytes:
        """ctx = the frames k-2, k-1, k+1, k+2 (raw yuv420p). They are fed one second apart and interpolated to two per second, so the fourth output frame sits exactly halfway between the
        two in the middle (the same method that was measured on the real GPU render)."""
        size = p.width * p.height * 3 // 2
        cmd = [self.ffmpeg, "-v", "error", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", "%dx%d" % (p.width, p.height), "-framerate", "1", "-i", "-",
               "-vf", MINTERPOLATE, "-f", "rawvideo", "-pix_fmt", "yuv420p", "-"]
        try:
            r = subprocess.run(cmd, input=b"".join(ctx), capture_output=True, timeout=self.cfg.step_timeout_s * 3)
        except subprocess.TimeoutExpired:
            raise RepairError("the motion interpolation timed out")
        if r.returncode != 0 or len(r.stdout) < 4 * size:
            raise RepairError("the motion interpolation failed")
        return r.stdout[3 * size:4 * size]

    @staticmethod
    def _same(a: bytes, b: bytes) -> bool:
        """An anchor frame must come out of the interpolation as it went in (measured: identical). Compared on every 29th byte; a mean difference of one level is the most that is accepted."""
        if not a or len(a) != len(b):
            return False
        sa, sb = a[::29], b[::29]
        return sum(abs(x - y) for x, y in zip(sa, sb)) <= len(sa)

    def _interpolate_run(self, ctx: List[bytes], n: int, p: Probe) -> List[bytes]:
        """ctx = [g0-1, g0, g1, g1+1] (raw yuv420p), g0 the good frame before a run of n replaced frames and g1 the good frame after it. Fed one second apart and interpolated to n+1 frames per
        second, the n replacements are output frames n+2 .. 2n+1 (one third and two thirds of the way for n = 2); output frames n+1 and 2(n+1) are g0 and g1 again and are checked."""
        size = p.width * p.height * 3 // 2
        want = 2 * (n + 1) + 1
        cmd = [self.ffmpeg, "-v", "error", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", "%dx%d" % (p.width, p.height), "-framerate", "1", "-i", "-",
               "-vf", MINTERPOLATE_RUN % (n + 1), "-f", "rawvideo", "-pix_fmt", "yuv420p", "-"]
        try:
            r = subprocess.run(cmd, input=b"".join(ctx), capture_output=True, timeout=self.cfg.step_timeout_s * 3)
        except subprocess.TimeoutExpired:
            raise RepairError("the motion interpolation timed out")
        if r.returncode != 0 or len(r.stdout) < want * size:
            raise RepairError("the motion interpolation failed")
        out = [r.stdout[i * size:(i + 1) * size] for i in range(want)]
        if not (self._same(out[n + 1], ctx[1]) and self._same(out[2 * (n + 1)], ctx[2])):
            raise RepairError("the motion interpolation did not keep the anchor frames")
        return out[n + 2:2 * n + 2]

    @staticmethod
    def _average(a: bytes, b: bytes) -> bytes:
        return bytes(((x + y + 1) >> 1) for x, y in zip(a, b))

    def _middle(self, k: int, total: int, avoid: Sequence[int], get: Callable[[int], bytes], p: Probe) -> Tuple[bytes, str]:
        """`avoid` = every frame found bad (repaired or not): a bad frame two places away is not used as context for the interpolation."""
        around_ok = k - 2 >= 0 and k + 2 <= total - 1 and (k - 2) not in avoid and (k + 2) not in avoid
        if around_ok:
            try:
                return self._interpolate([get(k - 2), get(k - 1), get(k + 1), get(k + 2)], p), "interpolated"
            except RepairError:
                log.warning("motion interpolation failed, using the average", extra={"event": "repair_interp_failed"})
        return self._average(get(k - 1), get(k + 1)), "averaged"

    # -- the whole file
    def splice(self, src: str, dst: str, total: int, fix: Sequence[int], avoid: Sequence[int], p: Probe, timeout_s: float, pads: Sequence[int] = ()) -> str:
        """Writes `dst` with the frames in `fix` replaced; returns the method used ("interpolated", "averaged" or a mix). Raises RepairError on any failure (the caller deletes `dst`).
        `pads` = frames k of `fix` whose next frame k+1 is replaced with them, built as a pair from the good frames k-1 and k+2 (pad_after); if a pair cannot be built that frame is repaired alone and
        `padded_done` (read afterwards) lists the frames k+1 that were really replaced."""
        size = p.width * p.height * 3 // 2
        fix_set, avoid_set, pair_set = set(fix), set(avoid), set(pads)
        methods = set()
        held: Dict[int, bytes] = {}
        done_pads: List[int] = []
        self.padded_done = ()
        errlog = tempfile.TemporaryFile()
        dec = subprocess.Popen([self.ffmpeg, "-v", "error", "-i", src, "-map", "0:v:0", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-"], stdout=subprocess.PIPE, stderr=errlog)
        raw_in = [opt_or_val for pair in p.tags for opt_or_val in pair]      # the raw frames are DECLARED to have the source's tags: without it ffmpeg 9.1 sees "unspecified" input and a tagged output and converts the colours
        enc_cmd = [self.ffmpeg, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", "%dx%d" % (p.width, p.height), "-framerate", p.fps] + raw_in + ["-i", "-", "-i", src,
                   "-map", "0:v", "-map", "1:a?", "-c:a", "copy", "-c:v", "libx264", "-crf", self.cfg.crf, "-preset", self.cfg.preset, "-pix_fmt", "yuv420p"]
        for opt, val in p.tags:
            enc_cmd += [opt, val]
        x264 = x264_colour_params(p.tags)
        if x264:
            enc_cmd += ["-x264-params", x264]
        enc_cmd += ["-movflags", "+faststart", dst]
        enc = subprocess.Popen(enc_cmd, stdin=subprocess.PIPE, stderr=errlog)
        frames: Dict[int, bytes] = {}
        nread = [0]

        def get(i: int) -> bytes:
            while nread[0] <= i:
                buf = dec.stdout.read(size)
                if len(buf) != size:
                    raise RepairError("the decoder ended before frame %d" % i)
                frames[nread[0]] = buf
                nread[0] += 1
            return frames[i]

        deadline = time.monotonic() + timeout_s
        try:
            for i in range(total):
                if time.monotonic() > deadline:
                    raise RepairError("the splice timed out")
                if i in held:
                    out = held.pop(i)                                  # the second frame of a pair; the decoder is already past it
                elif i in pair_set:
                    ctx = [get(i - 2), get(i - 1), get(i + 2), get(i + 3)]
                    try:
                        pair: Optional[List[bytes]] = self._interpolate_run(ctx, 2, p)
                    except RepairError:
                        log.warning("pair interpolation failed, repairing the frame alone", extra={"event": "repair_pad_failed"})
                        pair = None
                    if pair:
                        out = pair[0]
                        held[i + 1] = pair[1]
                        methods.add("interpolated")
                        done_pads.append(i + 1)
                    else:
                        out, how = self._middle(i, total, avoid_set, get, p)
                        methods.add(how)
                elif i in fix_set:
                    out, how = self._middle(i, total, avoid_set, get, p)
                    methods.add(how)
                else:
                    out = get(i)
                enc.stdin.write(out)
                frames.pop(i - 3, None)
            if dec.stdout.read(1):
                raise RepairError("the video has more frames than the counter saw")
            enc.stdin.close()
            if enc.wait(timeout=max(1.0, deadline - time.monotonic())) != 0 or dec.wait(timeout=10) != 0:
                raise RepairError("ffmpeg failed during the splice")
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RepairError("the splice failed (%s)" % type(exc).__name__)
        finally:
            for proc in (dec, enc):
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
            for pipe in (dec.stdout, enc.stdin):                          # a long-running worker must not leak one pipe per repair
                try:
                    if pipe is not None:
                        pipe.close()
                except OSError:
                    pass
            errlog.close()
        q = self.probe(dst)                                      # the new file must have the same size, frame rate and colour tags as the source, or a player would show that frame's colours differently
        if (q.width, q.height, q.fps, q.tags) != (p.width, p.height, p.fps, p.tags):
            raise RepairError("the splice changed the picture format")
        self.padded_done = tuple(done_pads)
        return "+".join(sorted(methods)) or "none"


# ---------------------------------------------------------------------------------------------------------- the repairer
class FrameRepairer:
    def __init__(self, counter: FaceCounter, cfg: Optional[RepairConfig] = None, splicer: Optional[FfmpegSplicer] = None, clock: Callable[[], float] = time.monotonic) -> None:
        self.counter, self.cfg, self.clock = counter, cfg or RepairConfig(), clock
        self.splicer = splicer or FfmpegSplicer(self.cfg)

    def repair(self, video: str, template: str, people: int, detector_score: Optional[float], time_left_s: float) -> RepairReport:
        """Repair isolated bad frames of `video` IN PLACE (atomic replace) and say what happened. Never raises; on anything unexpected the original file is untouched."""
        t0 = self.clock()
        try:
            rep = self._repair(video, template, people, detector_score, time_left_s, t0)
        except RepairError as exc:
            rep = RepairReport("error", str(exc)[:80])
        except Exception as exc:                                 # a bug must never cost the customer the render
            log.warning("frame repair crashed", extra={"event": "repair_crash", "error": type(exc).__name__})
            rep = RepairReport("error", "unexpected " + type(exc).__name__)
        rep.seconds = self.clock() - t0
        return rep

    def _repair(self, video: str, template: str, people: int, score: Optional[float], time_left_s: float, t0: float) -> RepairReport:
        cfg = self.cfg
        if people < 1:
            return RepairReport("skipped", "no people")
        if time_left_s < cfg.min_time_left_s:
            return RepairReport("skipped", "not enough time left")
        left_s = lambda: time_left_s - (self.clock() - t0) - cfg.min_time_left_s * 0.5          # keep half the minimum for the output check and the label

        def budget(want: float, floor: float) -> float:
            """The time this step may use: at most `want`, and the step is not started at all with less than `floor` left."""
            if left_s() < floor:
                raise RepairError("ran out of time")
            return min(want, left_s())

        out = self.counter.count(video, score, None, budget(cfg.count_timeout_s, 20.0))
        cand = [k for k, n in sorted(out.counts.items()) if n < people]
        if not cand:
            return RepairReport("clean")
        if len(cand) > cfg.max_candidates:
            return RepairReport("skipped", "many frames with fewer faces", len(cand))
        tpl = self.counter.count(template, score, cand, budget(cfg.count_timeout_s, 10.0))
        if tpl.total != out.total:
            return RepairReport("skipped", "frame counts differ", len(cand))
        bad = [k for k in cand if out.counts[k] < tpl.counts[k]]
        if not bad:
            return RepairReport("clean", "template has the same faces", len(cand))
        fix, left, why = plan_repairs(bad, out.total, cfg)
        if not fix:
            return RepairReport("skipped", why or "no isolated frame", len(cand), tuple(bad), (), tuple(left))
        pads = plan_pads(fix, bad, out.total, cfg.max_frames) if cfg.pad_after else []
        probe = self.splicer.probe(video)
        splice_s = budget(cfg.ffmpeg_timeout_s, 25.0)                         # the splice, then one more count of the repaired frames
        d = os.path.dirname(os.path.abspath(video))
        fd, dst = tempfile.mkstemp(prefix="repair_", suffix=".mp4", dir=d)
        os.close(fd)
        try:
            method = self.splicer.splice(video, dst, out.total, fix, bad, probe, splice_s, **({"pads": pads} if pads else {}))
            done = getattr(self.splicer, "padded_done", None)                 # the real splicer says which pairs it could build; a fake without the attribute did all of them
            padded = tuple(k + 1 for k in pads) if done is None or not pads else tuple(done)
            chk = self.counter.count(dst, score, sorted(set(fix) | set(padded)), budget(cfg.count_timeout_s, 10.0))
            if chk.total != out.total:
                return RepairReport("reverted", "frame count changed", len(cand), tuple(bad), (), tuple(left), method)
            if any(chk.counts[k] < tpl.counts[k] for k in fix):
                return RepairReport("reverted", "repaired frame still has fewer faces", len(cand), tuple(bad), (), tuple(left), method)
            if any(chk.counts[k] < min(out.counts[k], people) for k in padded):          # a padded frame had its faces before: it must not lose one
                return RepairReport("reverted", "a padded frame lost a face", len(cand), tuple(bad), (), tuple(left), method)
            shutil.copymode(video, dst)                                           # mkstemp makes a private file; the replacement keeps the original's permissions
            os.replace(dst, video)
            dst = ""
            return RepairReport("repaired", "", len(cand), tuple(bad), tuple(fix), tuple(left), method, padded=padded)
        finally:
            if dst and os.path.exists(dst):
                try:
                    os.remove(dst)
                except OSError:
                    pass
