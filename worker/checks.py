"""Output validation hook. The real checker wraps scripts/verify_swap.py (structure + per-frame change; exit code 0 = PASS) without modifying it; the
command runner is injectable so tests never need ffmpeg or media. A failed check becomes OUTPUT_INVALID (not retried: a bad swap is rarely transient).
If the template has a face map (a JSON built by scripts/build_face_map.py), it is passed with --face-map so that frames where the template itself has no
detectable face are excluded instead of counted as failures; without one, every frame counts (fine for clips with a face in every frame, like M2/M3)."""
from __future__ import annotations

import os
import re
import subprocess
from abc import ABC, abstractmethod
from typing import Callable, List, Optional

from .errors import Code, JobError
from .templates import Template


DEFAULT_FRAME_TOLERANCE = 10          # frames the output may have MORE or FEWER than the template (0.4 s at 24 fps); the size must still match exactly


class OutputChecker(ABC):
    @abstractmethod
    def check(self, template: Template, template_path: str, output_path: str, job_id: str) -> None:
        """Return normally when the output is acceptable; raise JobError(OUTPUT_INVALID, detail) otherwise."""


_RE_UNSWAPPED = re.compile(r"frames=(\d+) counted=(\d+) excluded_no_face=\d+ unswapped_face_frames=(\d+) \(([\d.]+)%\) longest_unswapped_run=(\d+) \(starts frame (\d+)\)")
_RE_LIMITS = re.compile(r"limits=share<=([\d.]+)%,run<=(\d+)")
_RE_PROBLEMS = (
    (re.compile(r"^PROBLEM: (w|h|frames) differs: template (\d+) vs output (\d+)$"), lambda m: "%s differs (template %s, output %s)" % ({"w": "width", "h": "height", "frames": "frame count"}[m.group(1)], m.group(2), m.group(3))),
    (re.compile(r"^PROBLEM: fps differs: ([\d.]+) vs ([\d.]+)$"), lambda m: "fps differs (template %s, output %s)" % (m.group(1), m.group(2))),
    (re.compile(r"^PROBLEM: duration differs: ([\d.]+) vs ([\d.]+)$"), lambda m: "length differs (template %s s, output %s s)" % (m.group(1), m.group(2))),
    (re.compile(r"^PROBLEM: template has (\d+) frames but (\d+) were expected$"), lambda m: "template has %s frames, registry says %s" % (m.group(1), m.group(2))),
    (re.compile(r"^PROBLEM: measured (\d+) frames but output has (\d+)$"), lambda m: "measured %s frames, output has %s" % (m.group(1), m.group(2))),
)


def check_reason(stdout: str) -> str:
    """A short reason for the worker LOG, rebuilt from verify_swap's own output. Only fixed words and numbers can get through: every part is matched by a strict pattern and
    re-written from its captured digits, so a path, a host or any free text in the script's output can never reach the log. Empty when nothing matched."""
    parts = []
    for line in (stdout or "").splitlines():
        line = line.strip()
        m = _RE_UNSWAPPED.search(line)
        if m:
            lim = _RE_LIMITS.search(line)
            parts.append("unswapped %s of %s frames (%s%%), longest run %s from frame %s%s" % (m.group(3), m.group(2), m.group(4), m.group(5), m.group(6),
                                                                                     ", limits %s%% and %s in a row" % (lim.group(1), lim.group(2)) if lim else ""))
            continue
        for rx, fmt in _RE_PROBLEMS:
            m = rx.match(line)
            if m:
                parts.append(fmt(m))
                break
    return "; ".join(parts)[:240]


class VerifySwapChecker(OutputChecker):
    def __init__(self, script_path: str, python: str = "python", timeout_s: float = 120.0, exec_fn: Optional[Callable] = None,
                 face_map_root: Optional[str] = None, fast: bool = False, frame_tolerance: int = DEFAULT_FRAME_TOLERANCE,
                 max_unswapped_share: Optional[float] = None, max_unswapped_run: Optional[int] = None) -> None:
        """fast=True runs verify_swap.py with --fast: no decoding frame-count probes (the template is hash-verified and its frame count comes from the registry; the
        output's real decoded frame count is taken from the comparison pass). Same checks and verdicts; measured 15.9 s -> 8.7 s on a 10 s 1080p pair. The production
        worker turns it on; the default stays off so every other caller behaves exactly as before."""
        self.script_path, self.python, self.timeout_s, self.face_map_root, self.fast = script_path, python, timeout_s, face_map_root, fast
        self.frame_tolerance = max(0, int(frame_tolerance))
        # how much of the clip may be unchanged before the output is called an unswapped render. Left as None the script's own limits apply (5% and 15 frames in a row).
        # Without a face map, a duo scene where a person turns their back or a face is hidden has frames that cannot be swapped, so the production worker sets looser limits.
        self.max_unswapped_share, self.max_unswapped_run = max_unswapped_share, max_unswapped_run
        self.exec_fn = exec_fn or (lambda cmd, timeout: subprocess.run(cmd, capture_output=True, text=True, timeout=timeout))

    def command(self, template_path: str, output_path: str, job_id: str, face_map: Optional[str] = None, expect_frames: Optional[int] = None,
                fast: Optional[bool] = None, legacy: bool = False) -> List[str]:
        cmd = [self.python, "-I", self.script_path, template_path, output_path, "--label", job_id]
        if face_map:
            cmd += ["--face-map", face_map]
        if self.fast if fast is None else fast:
            if legacy or self.frame_tolerance <= 0:
                cmd += ["--fast", "--allow-extra-frames", "3"]      # the options an older verify_swap.py knows: only extra frames, never fewer
            else:
                cmd += ["--fast", "--frame-tolerance", str(self.frame_tolerance)]      # a re-encode or a two-pass render can add or drop a few frames; the size must still match
            if expect_frames is not None:
                cmd += ["--expect-frames", str(int(expect_frames))]
        if not legacy:
            if self.max_unswapped_share is not None:
                cmd += ["--max-unswapped-share", "%g" % self.max_unswapped_share]
            if self.max_unswapped_run is not None:
                cmd += ["--max-unswapped-run", str(int(self.max_unswapped_run))]
        return cmd

    def _face_map_path(self, template: Template) -> Optional[str]:
        if not template.face_map:
            return None
        if self.face_map_root is None:
            raise JobError(Code.TEMPLATE_INVALID, "template %s has a face map but no face_map_root is configured" % template.id)
        p = os.path.abspath(os.path.join(self.face_map_root, *template.face_map.replace("\\", "/").split("/")))
        if os.path.commonpath([os.path.abspath(self.face_map_root), p]) != os.path.abspath(self.face_map_root) or not os.path.isfile(p):
            raise JobError(Code.TEMPLATE_INVALID, "face map missing or outside its root for template %s" % template.id)
        return p

    def check(self, template: Template, template_path: str, output_path: str, job_id: str) -> None:
        fm = self._face_map_path(template)
        try:
            r = self.exec_fn(self.command(template_path, output_path, job_id, fm, template.frames), self.timeout_s)
            skew = lambda x: self.fast and x.returncode == 2 and "unrecognized arguments" in (getattr(x, "stderr", "") or "")
            if skew(r):
                # version skew only: an older verify_swap.py that does not know --frame-tolerance. Try the options it does know; if it does not know --fast either,
                # run it the slow, original way instead of failing every job.
                r = self.exec_fn(self.command(template_path, output_path, job_id, fm, template.frames, legacy=True), self.timeout_s)
                if skew(r):
                    r = self.exec_fn(self.command(template_path, output_path, job_id, fm, fast=False, legacy=True), self.timeout_s)
        except subprocess.TimeoutExpired:
            raise JobError(Code.OUTPUT_INVALID, "output check timed out", "output check timed out")
        if r.returncode != 0:
            raise JobError(Code.OUTPUT_INVALID, "verify_swap exit %s: %s" % (r.returncode, (r.stdout or "")[-300:]),
                           check_reason(r.stdout or "") or "output check failed (exit %d)" % int(r.returncode))
