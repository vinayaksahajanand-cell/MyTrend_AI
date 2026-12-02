"""Test doubles: a fake FaceFusion runner, output checker and finalizer. No GPU, no FaceFusion, no ffmpeg."""
from __future__ import annotations

import shutil
import time
from typing import Callable, List, Union

from .checks import OutputChecker
from .errors import Code, JobError
from .decode import DecodeChecker
from .models import ModelCheck
from .provenance import Finalizer, Provenance, ProvenanceSpec
from .runner import RunResult, Runner, RunnerFailure, RunnerTimeout, RunSpec


class Crash(BaseException):
    """Simulates the worker process dying: derives from BaseException so the worker's 'except Exception' handlers do not catch it."""


class FakeRunner(Runner):
    """behavior: one name or a list (consumed one per call, the last one repeats):
    ok | fail | no_face | timeout | hang | no_output | exception | crash | a callable(spec) -> RunResult"""

    def __init__(self, behavior: Union[str, List, Callable] = "ok", processing_seconds: float = 1.5, sleep_s: float = 0.0) -> None:
        self.behaviors = list(behavior) if isinstance(behavior, list) else [behavior]
        self.processing_seconds, self.sleep_s = processing_seconds, sleep_s
        self.calls: List[RunSpec] = []
        self.source_existed: List[bool] = []

    def run(self, spec: RunSpec) -> RunResult:
        import os
        self.calls.append(spec)
        self.source_existed.append(os.path.isfile(spec.source_path))
        b = self.behaviors.pop(0) if len(self.behaviors) > 1 else self.behaviors[0]
        if callable(b):
            return b(spec)
        if self.sleep_s:
            time.sleep(min(self.sleep_s, spec.timeout_s))
        if b == "ok":
            with open(spec.output_path, "wb") as fh:
                fh.write(b"FAKEMP4" + spec.job_id.encode())
            return RunResult(self.processing_seconds, "processing succeeded")
        if b == "fail":
            raise RunnerFailure(Code.RUNNER_FAILED, "fake failure in /secret/internal/path on host gpu-node-7")
        if b == "no_face":
            raise RunnerFailure(Code.NO_FACE, "fake: no face")
        if b == "timeout":
            raise RunnerTimeout("fake timeout")
        if b == "hang":
            time.sleep(spec.timeout_s)
            raise RunnerTimeout("fake hang")
        if b == "no_output":
            return RunResult(self.processing_seconds, "")
        if b == "exception":
            raise RuntimeError("boom at /internal/path/worker.py line 7")
        if b == "crash":
            raise Crash("worker died")
        raise ValueError("unknown fake behavior " + str(b))


class FakeChecker(OutputChecker):
    def __init__(self, ok: bool = True) -> None:
        self.ok, self.calls = ok, 0

    def check(self, template, template_path: str, output_path: str, job_id: str) -> None:
        self.calls += 1
        if not self.ok:
            raise JobError(Code.OUTPUT_INVALID, "fake check failed")


class FakeFinalizer(Finalizer):
    def __init__(self, label: bool = True, meta: bool = True, write: bool = True) -> None:
        self.label, self.meta, self.write, self.specs = label, meta, write, []

    def finalize(self, src_path: str, dst_path: str, spec: ProvenanceSpec) -> Provenance:
        self.specs.append(spec)
        if self.write:
            shutil.copyfile(src_path, dst_path)
        return Provenance(self.label, self.meta, "fake")


class FakeDecoder(DecodeChecker):
    def __init__(self, ok: bool = True) -> None:
        self.ok, self.calls = ok, []

    def check(self, path: str, kind: str, width: int, height: int) -> None:
        self.calls.append((kind, width, height))
        if not self.ok:
            raise JobError(Code.BAD_IMAGE, "fake decode failure")


class FakeModelPreflight:
    def __init__(self, ok: bool = True, problems=None) -> None:
        self.ok, self.problems, self.calls = ok, list(problems or ["fake model problem"]), 0

    def check(self) -> ModelCheck:
        self.calls += 1
        return ModelCheck(self.ok, [] if self.ok else list(self.problems), 1, 0)
