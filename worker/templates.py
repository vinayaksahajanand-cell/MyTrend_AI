"""Template registry: one JSON entry per template; the worker refuses a template whose file hash differs or whose duration exceeds the limit.
Mask setting per template (owner decision 2026-11-30): "occlusion" = box + occlusion mask (needs xseg_1); "box" = box mask only."""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from typing import Dict, Optional, Tuple

from .config import Enhancer, FaceSlot, Limits
from .errors import Code, JobError

ID_RE = re.compile(r"^[a-z0-9_]{1,40}$")


@dataclass(frozen=True)
class Template:
    id: str
    file: str                 # path relative to files_root
    sha256: str
    frames: int
    fps: float
    width: int
    height: int
    mask: str                 # "occlusion" | "box"
    active: bool = True
    face_map: Optional[str] = None
    note: str = ""
    label_region: Optional[Tuple[int, int, int, int]] = None   # (x, y, w, h) of the AI label baked into this template file (Option B); None = not baked
    faces: int = 1                                              # 1 = one person (the default, unchanged); 2 = a duo: TWO source photos, one per dancer
    face_slots: Optional[Tuple[FaceSlot, ...]] = None           # duo only: which face each photo goes on (default: left dancer = photo 1, right dancer = photo 2)
    enhancer: Optional[Enhancer] = None                         # one-person templates only: add FaceFusion's face enhancer (None = swapper only, the default and the unchanged command)

    @property
    def duration_s(self) -> float:
        return self.frames / self.fps


ENHANCER_KEYS = {"model", "blend"}


def _parse_enhancer(e: dict, faces: int):
    """The optional `enhancer` entry of a registry template: {"model": "gfpgan_1.4", "blend": 1-100}. One-person templates only (the enhancer has never run on a two-person job)."""
    raw = e.get("enhancer")
    if raw is None:
        return None
    if faces != 1:
        raise ValueError("enhancer is only supported for one-person templates")
    if not isinstance(raw, dict) or set(raw) - ENHANCER_KEYS:
        raise ValueError("enhancer must be an object with only: model, blend")
    return Enhancer(**raw)


SLOT_KEYS = {"order", "position", "reference_frame", "distance", "mode"}


def _parse_faces(e: dict):
    """(faces, face_slots) from a registry entry. A one-person entry (the default) must not carry slots; a duo gets the left/right default when it names none."""
    faces = e.get("faces", 1)
    if isinstance(faces, bool) or faces not in (1, 2):
        raise ValueError("faces must be 1 or 2")
    raw = e.get("face_slots")
    if faces == 1:
        if raw is not None:
            raise ValueError("face_slots only belong to a two-person template")
        return 1, None
    if raw is None:
        return 2, (FaceSlot(position=0), FaceSlot(position=1))
    if not isinstance(raw, list) or len(raw) != 2 or any(not isinstance(x, dict) or set(x) - SLOT_KEYS for x in raw):
        raise ValueError("face_slots must be a list of two objects with only: order, position, reference_frame, distance, mode")
    return 2, tuple(FaceSlot(**x) for x in raw)


class TemplateRegistry:
    def __init__(self, templates: Dict[str, Template], files_root: str, limits: Optional[Limits] = None) -> None:
        self.limits = limits or Limits()
        self.files_root = os.path.abspath(files_root)
        self._t = dict(templates)
        self._verified: Dict[str, Tuple[int, float]] = {}      # id -> (size, mtime) of the file when its hash was last checked
        for t in self._t.values():
            self._check_entry(t)

    def _check_entry(self, t: Template) -> None:
        if not ID_RE.fullmatch(t.id) or not re.fullmatch(r"[0-9a-f]{64}", t.sha256) or t.mask not in ("occlusion", "box"):
            raise ValueError("invalid template entry: %s" % t.id)
        if t.fps <= 0 or t.frames < 1 or t.width < 1 or t.height < 1:
            raise ValueError("invalid template numbers: %s" % t.id)
        if t.duration_s > self.limits.max_template_seconds + 1e-9:
            raise ValueError("template %s is %.2f s, the maximum is %.1f s" % (t.id, t.duration_s, self.limits.max_template_seconds))
        if t.faces not in (1, 2) or isinstance(t.faces, bool):
            raise ValueError("faces must be 1 or 2: %s" % t.id)
        if t.faces == 1 and t.face_slots is not None:
            raise ValueError("face_slots only belong to a two-person template: %s" % t.id)
        if t.enhancer is not None and t.faces != 1:
            raise ValueError("enhancer is only supported for one-person templates: %s" % t.id)
        if t.faces == 2 and (t.face_slots is None or len(t.face_slots) != 2 or t.face_slots[0] == t.face_slots[1]):
            raise ValueError("a two-person template needs two different face slots: %s" % t.id)
        if t.label_region is not None:
            x, y, w, h = t.label_region
            if min(x, y) < 0 or min(w, h) < 1 or x + w > t.width or y + h > t.height:
                raise ValueError("label region outside the frame: %s" % t.id)
        if os.path.isabs(t.file) or ".." in t.file.replace("\\", "/").split("/"):
            raise ValueError("template file must be a relative path inside the files root: %s" % t.id)

    @classmethod
    def load(cls, json_path: str, files_root: str, limits: Optional[Limits] = None) -> "TemplateRegistry":
        with open(json_path, "r", encoding="utf-8") as fh:
            doc = json.load(fh)
        return cls.from_document(doc, files_root, limits)

    @classmethod
    def from_document(cls, doc: dict, files_root: str, limits: Optional[Limits] = None) -> "TemplateRegistry":
        items = {}
        for e in doc["templates"]:
            faces, slots = _parse_faces(e)
            t = Template(id=e["id"], file=e["file"], sha256=e["sha256"], frames=int(e["frames"]), fps=float(e["fps"]), width=int(e["width"]), height=int(e["height"]),
                         mask=e["mask"], active=bool(e.get("active", True)), face_map=e.get("face_map"), note=e.get("note", ""),
                         label_region=tuple(int(v) for v in e["label_region"]) if e.get("label_region") else None, faces=faces, face_slots=slots, enhancer=_parse_enhancer(e, faces))
            if t.id in items:
                raise ValueError("duplicate template id: " + t.id)
            items[t.id] = t
        return cls(items, files_root, limits)

    def active_templates(self):
        return [t for t in sorted(self._t.values(), key=lambda t: t.id) if t.active]

    def ids(self):
        return sorted(t.id for t in self._t.values() if t.active)

    def is_available(self, template_id: str) -> bool:
        t = self._t.get(template_id)
        return bool(t and t.active)

    def get(self, template_id: str) -> Template:
        t = self._t.get(template_id)
        if t is None or not t.active:
            raise JobError(Code.TEMPLATE_INVALID, "unknown or inactive template %r" % (template_id,))
        return t

    def path(self, t: Template) -> str:
        p = os.path.abspath(os.path.join(self.files_root, *t.file.replace("\\", "/").split("/")))
        if os.path.commonpath([self.files_root, p]) != self.files_root:
            raise JobError(Code.TEMPLATE_INVALID, "template path escapes the files root")
        return p

    def mark_verified(self, t: Template, size: int, mtime: float) -> None:
        """Record that this template's file was hash-checked (by the caller, e.g. the start-up template sync) while it had this size and mtime. The signature must be
        taken BEFORE the hashing started, so a file replaced during or after the check no longer matches and verify() hashes it again. Saves the second hashing pass
        of the first job after a cold start; it trusts nothing the old cache did not already trust (size and mtime)."""
        if t.id in self._t:
            self._verified[t.id] = (size, mtime)

    def verify(self, t: Template) -> str:
        """Hash the template file (cached while size and mtime stay the same) and return its path; JobError(TEMPLATE_INVALID) on any mismatch."""
        p = self.path(t)
        try:
            st = os.stat(p)
        except OSError:
            raise JobError(Code.TEMPLATE_INVALID, "template file missing: " + t.id)
        sig = (st.st_size, st.st_mtime)
        if self._verified.get(t.id) != sig:
            h = hashlib.sha256()
            with open(p, "rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    h.update(chunk)
            if h.hexdigest() != t.sha256:
                raise JobError(Code.TEMPLATE_INVALID, "template hash mismatch: " + t.id)
            self._verified[t.id] = sig
        return p
