"""Runner interface, the real FaceFusion command builder, and a hard-timeout process runner.

The command is the approved pipeline of scripts/pod_experiments/run_movie.sh: swapper only (no enhancer), hyperswap_1a_256, largest face first,
cuda, libx264 quality 90; mask per template ("occlusion" adds the occlusion mask with xseg_1, "box" is the box mask only, "region" adds the face-region mask without lips). No --face-swapper-weight and no
other tuning flag (the identity-dominance work is deferred). The command is a list (never a shell string), built only from paths the worker itself
created. It NEVER downloads a model: the worker must make sure the models exist (the image + verified fetch do that).

PIXEL BOOST 512 IS MANDATORY (owner requirement, 2026-12-02): every render, both passes of a two-person job, carries `--face-swapper-pixel-boost 512x512`. It is a
module constant, not a RunSpec field and not an environment setting, so no job, template or configuration can switch it off; the tests fail if it is missing.
NOTE FOR THE RECORD: before this change the worker command did NOT contain it (Gate 2A and the Pod runs D1 / quick session were rendered without it). Measured elsewhere
(Session 6 E3, three-source test): about +2 to +5 % processing time and +1.8 to +2.6 GiB GPU memory for 512x512; NOT yet measured through the worker on a GPU."""
from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from abc import ABC, abstractmethod
import dataclasses
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from .config import MASKS, Contact, Enhancer, FaceSlot, Segment
from .contact import merge_args
from .errors import Code, JobError
from .gpu import GpuSampler


@dataclass(frozen=True)
class RunSpec:
    job_id: str
    source_path: str
    template_path: str
    output_path: str
    mask: str            # "occlusion" | "box" | "region" | "occlusion_many"
    timeout_s: float
    temp_path: Optional[str] = None   # FaceFusion --temp-path: a per-job folder INSIDE the worker work folder (removed with it)
    source_path_2: Optional[str] = None            # a two-person template: the second person's photo (pass 2); None = the usual one-person job
    slots: Optional[Tuple[FaceSlot, ...]] = None   # a two-person template: which face each photo goes on (two slots)
    enhancer: Optional[Enhancer] = None            # a template with a face enhancer (a duo runs it in both passes); None = swapper only: the command is exactly the one of all earlier sessions
    mask_blur: Optional[float] = None              # per-template FaceFusion tuning (see worker/templates.py); None = no flag, the unchanged command
    mask_padding: Optional[Tuple[int, int, int, int]] = None
    detector_score: Optional[float] = None
    segments: Optional[Tuple[Segment, ...]] = None    # a template with parts: each part is cut out, rendered with its own settings and the parts are joined again (None = one render, the unchanged path)
    contact_paths: Optional[Dict[str, str]] = None    # a template with contact protection: {matte file name: verified path} (core.py fills it from TemplateRegistry.verify_contact)


@dataclass
class RunResult:
    processing_seconds: Optional[float] = None
    log_tail: str = ""   # internal only
    gpu_mem_peak_mib: Optional[float] = None
    gpu_util_peak_pct: Optional[float] = None


class RunnerTimeout(Exception):
    pass


class RunnerFailure(Exception):
    def __init__(self, code: Code = Code.RUNNER_FAILED, detail: str = "") -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


class Runner(ABC):
    cancel: Optional[threading.Event] = None   # set by the serverless runtime: when set, a running render is killed (worker shutdown)

    @abstractmethod
    def run(self, spec: RunSpec) -> RunResult: ...


REGION_MASK_REGIONS = ("skin", "left-eyebrow", "right-eyebrow", "left-eye", "right-eye", "nose")      # no "mouth", "upper-lip", "lower-lip"
SEGMENT_CRF = "12"             # the cut parts and the joined result are re-encoded at a high quality (FaceFusion's own output is quality 90 and is encoded again anyway)
PIXEL_BOOST = "512x512"        # mandatory in the standard rendering configuration (see the module docstring); never configurable per job


def build_facefusion_command(spec: RunSpec, python: str = "python") -> List[str]:
    if spec.mask not in MASKS:
        raise ValueError("mask must be 'box', 'occlusion', 'region' or 'occlusion_many'")
    processors = ["face_swapper", "face_enhancer"] if spec.enhancer else ["face_swapper"]
    enhancer_flags = ["--face-enhancer-model", spec.enhancer.model, "--face-enhancer-blend", str(spec.enhancer.blend)] if spec.enhancer else []
    cmd = [python, "facefusion.py", "headless-run", "-s", spec.source_path, "-t", spec.template_path, "-o", spec.output_path,
           "--processors"] + processors + ["--face-swapper-model", "hyperswap_1a_256", "--face-swapper-pixel-boost", PIXEL_BOOST] + enhancer_flags + [
           "--face-selector-mode", "one", "--face-selector-order", "large-small",
           "--execution-providers", "cuda", "--output-video-encoder", "libx264", "--output-video-quality", "90"]
    if spec.mask == "occlusion":
        cmd += ["--face-mask-types", "box", "occlusion", "--face-occluder-model", "xseg_1"]
    elif spec.mask == "occlusion_many":      # optional per template/part: the three XSeg models together (measured on CPU: leak on a motion-blurred hand -72 %, but less swap where only a strip of face shows)
        cmd += ["--face-mask-types", "box", "occlusion", "--face-occluder-model", "many"]
    elif spec.mask == "region":      # measured on CPU (HUG kiss frames): skin, brows, eyes and nose are swapped, the lips and mouth stay the original, so two faces that touch do not blend into a haze
        cmd += ["--face-mask-types", "box", "region", "--face-parser-model", "bisenet_resnet_34", "--face-mask-regions", *REGION_MASK_REGIONS]
    else:
        cmd += ["--face-mask-types", "box"]
    if spec.mask_blur is not None:
        cmd += ["--face-mask-blur", "%g" % spec.mask_blur]
    if spec.mask_padding is not None:
        cmd += ["--face-mask-padding"] + [str(v) for v in spec.mask_padding]
    if spec.detector_score is not None:
        cmd += ["--face-detector-score", "%g" % spec.detector_score]
    if spec.temp_path:
        cmd += ["--temp-path", spec.temp_path]
    return cmd


def _selector_flags(slot: FaceSlot) -> List[str]:
    if slot.mode == "position":       # select by position: the first face of `order` in every frame (no reference frame, no distance); see FaceSlot
        return ["--face-selector-mode", "one", "--face-selector-order", slot.order]
    return ["--face-selector-mode", "reference", "--face-selector-order", slot.order, "--reference-face-position", str(slot.position),
            "--reference-frame-number", str(slot.reference_frame), "--reference-face-distance", "%g" % slot.distance]


def build_duo_commands(spec: RunSpec, python: str = "python", intermediate: Optional[str] = None) -> List[List[str]]:
    """The two passes of a two-person job: pass 1 swaps photo 1 onto the face of slot 1 of the TEMPLATE and writes an intermediate video; pass 2 swaps photo 2 onto the face of slot 2
    of that intermediate video and writes the final output. Everything but the face selection (swapper, model, mask, encoder, quality) is identical to the one-person command, which
    is untouched. The intermediate path is a per-job file inside the work folder."""
    if spec.source_path_2 is None or spec.slots is None or len(spec.slots) != 2:
        raise ValueError("a two-person job needs a second photo and two face slots")
    inter = intermediate or (spec.output_path + ".pass1.mp4")
    tmp = (lambda n: os.path.join(spec.temp_path, n)) if spec.temp_path else (lambda n: None)
    one = RunSpec(spec.job_id, spec.source_path, spec.template_path, inter, spec.mask, spec.timeout_s, tmp("pass1"), enhancer=spec.enhancer, mask_blur=spec.mask_blur, mask_padding=spec.mask_padding, detector_score=spec.detector_score)      # the enhancer (if the template has one) runs in BOTH passes:
    two = RunSpec(spec.job_id, spec.source_path_2, inter, spec.output_path, spec.mask, spec.timeout_s, tmp("pass2"), enhancer=spec.enhancer, mask_blur=spec.mask_blur, mask_padding=spec.mask_padding, detector_score=spec.detector_score)    # each pass sharpens the face it has just swapped (same face selection)
    out = []
    for sp, slot in ((one, spec.slots[0]), (two, spec.slots[1])):
        c = build_facefusion_command(sp, python)
        i = c.index("--face-selector-mode")
        assert c[i:i + 4] == ["--face-selector-mode", "one", "--face-selector-order", "large-small"]
        out.append(c[:i] + _selector_flags(slot) + c[i + 4:])
    return out


def build_contact_commands(spec: RunSpec, out_1: str, out_2: str, python: str = "python") -> List[List[str]]:
    """The two INDEPENDENT passes of a part with contact protection: pass 1 swaps photo 1 onto the face of slot 1 and pass 2 swaps photo 2 onto the face of slot 2, BOTH on the original part clip
    (`spec.template_path`), each writing its own video; worker/contact.py then merges them into the original with the mattes. Everything but the output path and the source photo is the same as in
    build_duo_commands, so both passes have exactly the settings of a normal part."""
    if spec.source_path_2 is None or spec.slots is None or len(spec.slots) != 2:
        raise ValueError("a two-person job needs a second photo and two face slots")
    tmp = (lambda n: os.path.join(spec.temp_path, n)) if spec.temp_path else (lambda n: None)
    out = []
    for src, dst, slot, name in ((spec.source_path, out_1, spec.slots[0], "pass1"), (spec.source_path_2, out_2, spec.slots[1], "pass2")):
        one = RunSpec(spec.job_id, src, spec.template_path, dst, spec.mask, spec.timeout_s, tmp(name), enhancer=spec.enhancer, mask_blur=spec.mask_blur, mask_padding=spec.mask_padding, detector_score=spec.detector_score)
        c = build_facefusion_command(one, python)
        i = c.index("--face-selector-mode")
        assert c[i:i + 4] == ["--face-selector-mode", "one", "--face-selector-order", "large-small"]
        out.append(c[:i] + _selector_flags(slot) + c[i + 4:])
    return out


def _kill_tree(proc: subprocess.Popen, grace_s: float = 10.0) -> None:
    """Terminate the process and everything it started (FaceFusion starts ffmpeg children)."""
    if os.name == "posix":
        try:
            pgid = os.getpgid(proc.pid)
        except OSError:
            return
        try:
            os.killpg(pgid, signal.SIGTERM)
        except OSError:
            pass
        try:
            proc.wait(timeout=grace_s)
        except subprocess.TimeoutExpired:
            pass
        try:
            os.killpg(pgid, signal.SIGKILL)
        except OSError:
            pass
    else:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
    try:
        proc.wait(timeout=grace_s)
    except subprocess.TimeoutExpired:
        proc.kill()


class RunnerCancelled(Exception):
    """The worker is shutting down: the render was stopped on purpose (the process tree was killed)."""


def run_command_with_timeout(cmd: Sequence[str], cwd: Optional[str], timeout_s: float, grace_s: float = 10.0, cancel: Optional[threading.Event] = None) -> Tuple[int, str, bool]:
    """Run cmd (no shell) and return (returncode, last 4000 chars of output, timed_out). On timeout the whole process tree is killed.
    Output goes to a temp file (no pipe that could fill and block the child)."""
    fd, log_path = tempfile.mkstemp(prefix="worker_log_")
    try:
        with os.fdopen(fd, "wb") as log:
            kwargs = {}
            if os.name == "posix":
                kwargs["start_new_session"] = True
            else:
                kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
            proc = subprocess.Popen(list(cmd), cwd=cwd, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **kwargs)
            timed_out = cancelled = False
            deadline = time.monotonic() + max(0.0, timeout_s)
            while True:                                        # short slices so a shutdown request (cancel event) is noticed within about half a second
                left = deadline - time.monotonic()
                try:
                    proc.wait(timeout=max(0.0, min(0.5, left)) if cancel is not None else max(0.0, left))
                    break
                except subprocess.TimeoutExpired:
                    if cancel is not None and cancel.is_set():
                        cancelled = True
                    elif time.monotonic() >= deadline:
                        timed_out = True
                    else:
                        continue
                    _kill_tree(proc, grace_s)
                    break
            if cancelled:
                raise RunnerCancelled()
        with open(log_path, "rb") as fh:
            data = fh.read()
        tail = data[-4000:].decode("utf-8", "replace").replace("\r", "\n")
        return (proc.returncode if proc.returncode is not None else -1), tail, timed_out
    finally:
        try:
            os.remove(log_path)
        except OSError:
            pass


_PROC_RE = re.compile(r"succeeded in ([0-9.]+) seconds")
# From the FaceFusion 3.9.2 source (second-hand reading, NOT yet confirmed on a real run): the swapper's pre_process logs "no source face detected!"
# (exit 1, before any frame extraction). Confirm the exact text in the approved Gate 2A test before relying on it.
DEFAULT_NO_FACE_MARKERS = ("no source face detected",)
# Model validation failures (FaceFusion then DELETES the corrupt file and a later run would download again): fatal, never retried, operator alert.
MODEL_FAILURE_MARKERS = ("validating hash", "validating source", "deleting corrupt source")


class FaceFusionRunner(Runner):
    """Runs the real command (python = the FaceFusion venv interpreter, for example /opt/ffenv/bin/python; cwd = the FaceFusion folder).
    exec_fn is injectable so tests never start FaceFusion. Classification of a failed run, in this order: model-validation text -> MODEL_INVALID;
    no-face marker -> NO_FACE; exit code 2 (FaceFusion argument/pre-check failure) -> INTERNAL; anything else -> RUNNER_FAILED (retryable).
    The per-job temp folder (spec.temp_path) and any partial output are removed after success, failure and kill."""

    def __init__(self, ff_dir: str, python: str = "python", exec_fn: Callable = run_command_with_timeout,
                 no_face_markers: Sequence[str] = DEFAULT_NO_FACE_MARKERS, sampler_factory: Callable[[], GpuSampler] = GpuSampler, ffmpeg: str = "ffmpeg") -> None:
        self.ff_dir, self.python, self.exec_fn, self.no_face_markers = ff_dir, python, exec_fn, tuple(no_face_markers)
        self.ffmpeg = ffmpeg                                   # only used for a template with parts (cut and join)
        self.sampler_factory = sampler_factory

    def command(self, spec: RunSpec) -> List[str]:
        return build_facefusion_command(spec, self.python)

    def commands(self, spec: RunSpec) -> List[List[str]]:
        return build_duo_commands(spec, self.python, self._intermediate(spec)) if spec.source_path_2 is not None else [self.command(spec)]

    @staticmethod
    def _intermediate(spec: RunSpec) -> str:
        return os.path.join(spec.temp_path, "pass1.mp4") if spec.temp_path else spec.output_path + ".pass1.mp4"

    def _one_pass(self, cmd: List[str], timeout_s: float, out_path: str, no_face_code: Code) -> str:
        """Run ONE FaceFusion command and classify its end. Returns the log tail; raises RunnerTimeout / RunnerFailure (the partial output is discarded first)."""
        try:
            if self.cancel is not None:
                rc, tail, timed_out = self.exec_fn(cmd, self.ff_dir, timeout_s, cancel=self.cancel)
            else:
                rc, tail, timed_out = self.exec_fn(cmd, self.ff_dir, timeout_s)
        except RunnerCancelled:
            self._discard_partial(out_path)
            raise RunnerFailure(Code.WORKER_LOST, "worker shutting down, render stopped")      # retryable: the job goes back to the queue
        if timed_out:
            self._discard_partial(out_path)
            raise RunnerTimeout("render exceeded %.0f s" % timeout_s)
        if rc != 0:
            self._discard_partial(out_path)
            low = tail.lower()
            if any(m in low for m in MODEL_FAILURE_MARKERS):
                raise RunnerFailure(Code.MODEL_INVALID, "FaceFusion rejected a model file: " + tail[-300:])
            if any(m.lower() in low for m in self.no_face_markers):
                raise RunnerFailure(no_face_code, tail[-300:])
            if rc == 2:
                raise RunnerFailure(Code.INTERNAL, "FaceFusion argument or pre-check failure (exit 2): " + tail[-300:])
            raise RunnerFailure(Code.RUNNER_FAILED, "exit code %s: %s" % (rc, tail[-300:]))
        if not os.path.isfile(out_path) or os.path.getsize(out_path) == 0:
            raise RunnerFailure(Code.OUTPUT_INVALID, "no output file")
        return tail

    def run(self, spec: RunSpec) -> RunResult:
        duo = spec.source_path_2 is not None
        for p in (spec.source_path, spec.template_path) + ((spec.source_path_2,) if duo else ()):
            if not os.path.isfile(p):
                raise RunnerFailure(Code.INPUT_MISSING, "missing input file")
        if os.path.exists(spec.output_path):
            raise RunnerFailure(Code.INTERNAL, "output path already exists")        # never overwrite
        if spec.segments:
            return self._run_segments(spec)
        if spec.temp_path:
            os.makedirs(spec.temp_path, exist_ok=True)
        inter = self._intermediate(spec) if duo else None
        if inter and os.path.exists(inter):
            raise RunnerFailure(Code.INTERNAL, "intermediate path already exists")
        sampler = self.sampler_factory().start()
        deadline = time.monotonic() + spec.timeout_s
        try:
            seconds, tail = self._passes(spec, deadline)
            peak_mem, peak_util = sampler.stop()
            return RunResult(processing_seconds=sum(seconds) if seconds else None, log_tail=tail[-500:], gpu_mem_peak_mib=peak_mem, gpu_util_peak_pct=peak_util)
        finally:
            sampler.stop()
            if inter:
                self._discard_partial(inter)
            if spec.temp_path:
                shutil.rmtree(spec.temp_path, ignore_errors=True)

    def _passes(self, spec: RunSpec, deadline: float) -> Tuple[List[float], str]:
        """The one or two FaceFusion passes of ONE render (a whole template, or one part of it). Returns (FaceFusion's own processing seconds per pass, last log tail)."""
        duo = spec.source_path_2 is not None
        cmds = self.commands(spec)
        inter = self._intermediate(spec) if duo else None
        seconds: List[float] = []
        tail = ""
        for n, cmd in enumerate(cmds):
            out_path = inter if (duo and n == 0) else spec.output_path
            left = deadline - time.monotonic()
            if left <= 0:
                raise RunnerTimeout("render exceeded %.0f s" % spec.timeout_s)
            tail = self._one_pass(cmd, left, out_path, Code.NO_FACE_2 if n == 1 else Code.NO_FACE)    # pass 2 = the SECOND photo: its own error code
            m = _PROC_RE.findall(tail)
            if m:
                seconds.append(float(m[-1]))
        return seconds, tail

    # ---- a template with parts (segments): cut each part out, render it with its own settings, join the parts and put the template's sound back ----
    def _exec(self, cmd: List[str], timeout_s: float) -> Tuple[int, str, bool]:
        try:
            if self.cancel is not None:
                return self.exec_fn(cmd, self.ff_dir, timeout_s, cancel=self.cancel)
            return self.exec_fn(cmd, self.ff_dir, timeout_s)
        except RunnerCancelled:
            raise RunnerFailure(Code.WORKER_LOST, "worker shutting down, render stopped")      # retryable: the job goes back to the queue

    def _ffmpeg(self, args: List[str], deadline: float, what: str, timeout_s: float) -> None:
        left = deadline - time.monotonic()
        if left <= 0:
            raise RunnerTimeout("render exceeded %.0f s" % timeout_s)
        rc, tail, timed_out = self._exec([self.ffmpeg, "-v", "error", "-y"] + args, left)
        if timed_out:
            raise RunnerTimeout("render exceeded %.0f s" % timeout_s)
        if rc != 0:
            raise RunnerFailure(Code.RUNNER_FAILED, "%s failed (exit %s): %s" % (what, rc, tail[-200:]))

    @staticmethod
    def _slot_in_part(slot: FaceSlot, seg: Segment) -> FaceSlot:
        """The slot as FaceFusion sees it inside the part's own clip: a reference frame is a number of the WHOLE template, so the part's first frame is subtracted (kept inside the part)."""
        if slot.mode != "reference":
            return slot
        return dataclasses.replace(slot, reference_frame=min(max(slot.reference_frame - seg.start, 0), seg.end - seg.start - 1))

    def segment_spec(self, spec: RunSpec, seg: Segment, index: int, clip: str, out: str, work: str) -> RunSpec:
        duo = spec.source_path_2 is not None
        if duo and seg.face_slots is None:
            raise RunnerFailure(Code.INTERNAL, "a part of a two-person template has no face slots")
        slots = tuple(self._slot_in_part(s, seg) for s in seg.face_slots) if duo else None
        return RunSpec(spec.job_id, spec.source_path, clip, out, seg.mask, spec.timeout_s, os.path.join(work, "ff%d" % index), spec.source_path_2, slots, seg.enhancer,
                       seg.mask_blur, seg.mask_padding, seg.detector_score)

    @staticmethod
    def cut_args(template: str, seg: Segment, clip: str) -> List[str]:
        """Frames start to end-1 of the template, frame-exact: the labelled template is a constant frame rate from time 0 (the Publish step makes it so), so the frame NUMBER is the position."""
        return ["-i", template, "-vf", "select='between(n\\,%d\\,%d)',setpts=N/FRAME_RATE/TB" % (seg.start, seg.end - 1), "-an", "-c:v", "libx264", "-crf", SEGMENT_CRF, "-preset", "veryfast",
                "-pix_fmt", "yuv420p", clip]

    def _contact_part(self, spec: RunSpec, sub: RunSpec, seg: Segment, index: int, clip: str, out: str, work: str, deadline: float) -> Tuple[List[float], str]:
        """A part with contact protection (see worker/contact.py): two independent passes on the original part clip, then one merge through the two mattes."""
        c: Contact = seg.contact
        paths = spec.contact_paths or {}
        m1, m2 = paths.get(c.matte_for_photo(1).file), paths.get(c.matte_for_photo(2).file)
        if not m1 or not m2:
            raise RunnerFailure(Code.TEMPLATE_INVALID, "the matte files of a contact part are missing")
        out_1, out_2 = os.path.join(work, "part%d_c1.mp4" % index), os.path.join(work, "part%d_c2.mp4" % index)
        seconds: List[float] = []
        tail = ""
        for n, (cmd, op) in enumerate(zip(build_contact_commands(sub, out_1, out_2, self.python), (out_1, out_2))):
            left = deadline - time.monotonic()
            if left <= 0:
                raise RunnerTimeout("render exceeded %.0f s" % spec.timeout_s)
            tail = self._one_pass(cmd, left, op, Code.NO_FACE_2 if n == 1 else Code.NO_FACE)
            m = _PROC_RE.findall(tail)
            if m:
                seconds.append(float(m[-1]))
        self._ffmpeg(merge_args(clip, out_1, out_2, m1, m2, out), deadline, "merging part %d" % (index + 1), spec.timeout_s)
        if not os.path.isfile(out) or os.path.getsize(out) == 0:
            raise RunnerFailure(Code.OUTPUT_INVALID, "no output file")
        return seconds, tail

    def _run_segments(self, spec: RunSpec) -> RunResult:
        work = spec.temp_path or (spec.output_path + ".parts")
        os.makedirs(work, exist_ok=True)
        sampler = self.sampler_factory().start()
        deadline = time.monotonic() + spec.timeout_s
        outs: List[str] = []
        try:
            seconds: List[float] = []
            tail = ""
            for i, seg in enumerate(spec.segments):
                clip, out = os.path.join(work, "part%d_in.mp4" % i), os.path.join(work, "part%d_out.mp4" % i)
                self._ffmpeg(self.cut_args(spec.template_path, seg, clip), deadline, "cutting part %d" % (i + 1), spec.timeout_s)
                sub = self.segment_spec(spec, seg, i, clip, out, work)
                if sub.temp_path:
                    os.makedirs(sub.temp_path, exist_ok=True)
                try:
                    if seg.contact is not None:
                        sec, tail = self._contact_part(spec, sub, seg, i, clip, out, work, deadline)
                    else:
                        sec, tail = self._passes(sub, deadline)
                finally:
                    self._discard_partial(clip)
                    inter = self._intermediate(sub) if sub.source_path_2 is not None else None
                    if inter:
                        self._discard_partial(inter)
                    for extra in ("part%d_c1.mp4" % i, "part%d_c2.mp4" % i):
                        self._discard_partial(os.path.join(work, extra))
                    if sub.temp_path:
                        shutil.rmtree(sub.temp_path, ignore_errors=True)
                seconds += sec
                outs.append(out)
            listing = os.path.join(work, "parts.txt")
            with open(listing, "w", encoding="utf-8", newline="\n") as fh:
                for o in outs:
                    fh.write("file '%s'\n" % o.replace("\\", "/").replace("'", "'\\''"))
            self._ffmpeg(["-f", "concat", "-safe", "0", "-i", listing, "-i", spec.template_path, "-map", "0:v:0", "-map", "1:a?", "-c:v", "libx264", "-crf", SEGMENT_CRF, "-preset", "veryfast",
                          "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart", spec.output_path], deadline, "joining the parts", spec.timeout_s)
            if not os.path.isfile(spec.output_path) or os.path.getsize(spec.output_path) == 0:
                raise RunnerFailure(Code.OUTPUT_INVALID, "no output file")
            peak_mem, peak_util = sampler.stop()
            return RunResult(processing_seconds=sum(seconds) if seconds else None, log_tail=tail[-500:], gpu_mem_peak_mib=peak_mem, gpu_util_peak_pct=peak_util)
        except BaseException:
            self._discard_partial(spec.output_path)
            raise
        finally:
            sampler.stop()
            shutil.rmtree(work, ignore_errors=True)

    @staticmethod
    def _discard_partial(path: str) -> None:
        try:
            os.remove(path)
        except OSError:
            pass
