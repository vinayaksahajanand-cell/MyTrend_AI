"""Test helpers: synthetic images (no imaging library; no real face data), a fake clock and a ready-made environment."""
from __future__ import annotations

import hashlib
import os
import shutil
import struct
import tempfile
import unittest
import zlib

from worker.config import Limits
from worker.core import Worker
from worker.costlog import CostLog
from worker.fakes import FakeChecker, FakeDecoder, FakeFinalizer, FakeModelPreflight, FakeRunner
from worker.jobs import JobStore
from worker.janitor import Janitor
from worker.service import JobService
from worker.storage import LocalStorage
from worker.templates import Template, TemplateRegistry


def make_png(w: int, h: int, pad: int = 0) -> bytes:
    def chunk(t: bytes, d: bytes) -> bytes:
        c = struct.pack(">I", len(d)) + t + d
        return c + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + b"\x80\x80\x80" * w for _ in range(min(h, 8)))     # only a few rows: the validator reads headers, not pixels
    body = chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + (chunk(b"tEXt", b"k\x00" + b"x" * pad) if pad else b"")
    return b"\x89PNG\r\n\x1a\n" + body + chunk(b"IEND", b"")


def make_jpeg(w: int, h: int, pad: int = 0, seed: int = 0) -> bytes:
    """Structurally valid JPEG markers (SOI, APP0, SOF0 with the given size, SOS, data, EOI). Not decodable: only the structure validator reads it."""
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    sof = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, h, w, 1) + b"\x01\x11\x00"
    sos = b"\xff\xda" + struct.pack(">H", 8) + b"\x01\x01\x00\x00\x3f\x00"
    data = hashlib.sha256(str(seed).encode()).digest() * 4 + b"\x11" * pad
    data = data.replace(b"\xff", b"\xfe")
    return b"\xff\xd8" + app0 + sof + sos + data + b"\xff\xd9"


def wb(path, data=b""):
    with open(path, "wb") as fh:
        fh.write(data)


class FakeClock:
    def __init__(self, t: float = 1_000_000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, s: float) -> None:
        self.t += s


SMALL = Limits(job_timeout_s=2, lease_s=10, heartbeat_s=0.05, max_attempts=2, max_active_per_user=2, orphan_upload_age_s=100, max_job_age_s=1000, workdir_grace_s=5)


class Env:
    """Temp folders + store + storage + registry (two tiny templates with real hashes) + fakes."""

    def __init__(self, limits: Limits = SMALL, runner=None, checker=None, finalizer=None, rate=0.59) -> None:
        self.root = tempfile.mkdtemp(prefix="wk_test_")
        self.clock = FakeClock()
        self.limits = limits
        self.files = os.path.join(self.root, "templates"); os.makedirs(self.files)
        tpls = {}
        for tid, mask in (("t_occ", "occlusion"), ("t_box", "box")):
            data = b"template-" + tid.encode() * 50
            with open(os.path.join(self.files, tid + ".mp4"), "wb") as fh:
                fh.write(data)
            tpls[tid] = Template(tid, tid + ".mp4", hashlib.sha256(data).hexdigest(), 100, 25.0, 720, 1280, mask)
        self.registry = TemplateRegistry(tpls, self.files, limits)
        self.store = JobStore(":memory:", limits, self.clock)
        self.storage = LocalStorage(os.path.join(self.root, "storage"))
        self.work = os.path.join(self.root, "work")
        self.costpath = os.path.join(self.root, "cost.jsonl")
        self.runner = runner or FakeRunner("ok")
        self.checker = checker or FakeChecker(True)
        self.finalizer = finalizer or FakeFinalizer()
        self.service = JobService(self.store, self.storage, self.registry, limits)
        self.worker = Worker(self.store, self.storage, self.registry, self.runner, self.checker, self.finalizer, self.work, limits,
                             CostLog(self.costpath, rate), "wtest", self.clock, decoder=FakeDecoder(), models=FakeModelPreflight())
        self.janitor = Janitor(self.store, self.storage, self.work, limits, self.clock)

    def submit(self, user="u1", tpl="t_occ", seed=0, w=800, h=1000):
        return self.service.submit(user, tpl, make_jpeg(w, h, seed=seed), True)

    def other_worker(self, name="wother", **kw) -> Worker:
        return Worker(self.store, self.storage, self.registry, kw.get("runner", self.runner), self.checker, self.finalizer, self.work, self.limits,
                      CostLog(self.costpath, 0.59), name, self.clock, decoder=FakeDecoder(), models=FakeModelPreflight())

    def uploads(self):
        return [k for k, _ in self.storage.list_keys("uploads")]

    def outputs(self):
        return [k for k, _ in self.storage.list_keys("outputs")]

    def workdirs(self):
        return os.listdir(self.work) if os.path.isdir(self.work) else []

    def close(self) -> None:
        self.store.close(); shutil.rmtree(self.root, ignore_errors=True)


class EnvTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.env = Env()
        self.addCleanup(self.env.close)
