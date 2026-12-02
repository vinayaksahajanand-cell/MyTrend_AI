"""Photo decode pre-check (R3), CPU only, no new package: ffprobe/ffmpeg are already in the worker image.
validate_image() reads headers only; this step makes sure the pixels really decode BEFORE any GPU time is spent: one video stream, the expected codec
(mjpeg for JPEG, png for PNG), exactly one frame (animated PNG is refused), the probed size equals the header size, and `ffmpeg -v error ... -f null -`
finishes with exit code 0 and NO error output (strict: a damaged photo that ffmpeg only warns about is also refused; the user can retake it).
Only files that already passed the JPEG/PNG magic-byte check are given to ffmpeg."""
from __future__ import annotations

import json
import subprocess
from abc import ABC, abstractmethod
from typing import Callable, Optional

from .errors import Code, JobError

_CODEC = {"jpeg": "mjpeg", "png": "png"}


class DecodeChecker(ABC):
    @abstractmethod
    def check(self, path: str, kind: str, width: int, height: int) -> None:
        """Return normally if the photo decodes; raise JobError(BAD_IMAGE, detail) otherwise."""


class FfmpegDecodeChecker(DecodeChecker):
    def __init__(self, ffmpeg: str = "ffmpeg", ffprobe: str = "ffprobe", timeout_s: float = 20.0, exec_fn: Optional[Callable] = None) -> None:
        self.ffmpeg, self.ffprobe, self.timeout_s = ffmpeg, ffprobe, timeout_s
        self.exec_fn = exec_fn or (lambda cmd, timeout: subprocess.run(cmd, capture_output=True, text=True, timeout=timeout))

    def probe_command(self, path: str):
        return [self.ffprobe, "-v", "error", "-count_frames", "-show_entries", "stream=codec_type,codec_name,width,height,nb_read_frames", "-of", "json", path]

    def decode_command(self, path: str):
        return [self.ffmpeg, "-v", "error", "-i", path, "-frames:v", "1", "-f", "null", "-"]

    def _run(self, cmd):
        try:
            return self.exec_fn(cmd, self.timeout_s)
        except subprocess.TimeoutExpired:
            raise JobError(Code.BAD_IMAGE, "decode check timed out")
        except OSError as exc:
            raise JobError(Code.INTERNAL, "decoder tool not available: %s" % type(exc).__name__)

    def check(self, path: str, kind: str, width: int, height: int) -> None:
        if kind not in _CODEC:
            raise JobError(Code.UNSUPPORTED_TYPE, "kind %r" % (kind,))
        r = self._run(self.probe_command(path))
        if r.returncode != 0:
            raise JobError(Code.BAD_IMAGE, "ffprobe failed: " + (r.stderr or "")[-200:])
        try:
            streams = json.loads(r.stdout or "{}").get("streams", [])
        except ValueError:
            raise JobError(Code.BAD_IMAGE, "ffprobe output unreadable")
        if len(streams) != 1 or streams[0].get("codec_type") != "video":
            raise JobError(Code.BAD_IMAGE, "expected exactly one video stream, got %d" % len(streams))
        s = streams[0]
        if s.get("codec_name") != _CODEC[kind]:
            raise JobError(Code.BAD_IMAGE, "codec %r does not match %s" % (s.get("codec_name"), kind))
        if (s.get("width"), s.get("height")) != (width, height):
            raise JobError(Code.BAD_IMAGE, "decoded size %sx%s differs from header %dx%d" % (s.get("width"), s.get("height"), width, height))
        if str(s.get("nb_read_frames")) != "1":
            raise JobError(Code.BAD_IMAGE, "image has %s frames (animated images are not accepted)" % s.get("nb_read_frames"))
        r = self._run(self.decode_command(path))
        if r.returncode != 0 or (r.stderr or "").strip():
            raise JobError(Code.BAD_IMAGE, "decode errors: " + (r.stderr or "")[-200:])
