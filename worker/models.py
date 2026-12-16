"""Model preflight (R2). READ-ONLY: it never starts FaceFusion, never opens a network connection, never writes, renames or deletes a file.
Why it exists: FaceFusion 3.9.2 has no flag that forbids downloads. On every run it pings the download URLs, DELETES a model whose CRC32 does not match
its .hash file, and downloads a missing one. The worker therefore verifies every required model BEFORE it claims a job, and refuses to claim when
anything is wrong (so no job attempt is consumed and nothing is deleted or fetched behind our back).
Checks per model: .onnx and .hash exist; the .hash text equals CRC32 of the .onnx (FaceFusion's own format, 8 lowercase hex digits); SHA-256 equals the
verified manifest. The expensive hashing runs once; later checks only re-stat the files (size and mtime) and re-hash when either changed. (A file
rewritten with identical size and a restored mtime would not be noticed until the next process start: stated limit.)"""
from __future__ import annotations

import hashlib
import os
import zlib
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Tuple

# Superset of what the swapper-only command needs (detector, landmarkers, recogniser, face classifier, the three content-analyser models, the swapper).
# To be confirmed on the Pod: a model in this list that FaceFusion does not touch is harmless; one it needs but we do not check would show up as a fatal
# "validating ..." line which the runner classifies as MODEL_INVALID.
BASE_REQUIRED = ("yoloface_8n", "2dfan4", "fan_68_5", "arcface_w600k_r50", "fairface", "nsfw_1", "nsfw_2", "nsfw_3", "hyperswap_1a_256")
OCCLUSION_REQUIRED = ("xseg_1",)
OCCLUSION_MANY_REQUIRED = ("xseg_1", "xseg_2", "xseg_3")      # the occluder "many" runs all three; a template or a part with mask "occlusion_many"
REGION_REQUIRED = ("bisenet_resnet_34",)        # the face-region mask (a template or a part with mask "region")


def required_for(masks: Iterable[str], enhancer_models: Iterable[str] = ()) -> List[str]:
    out = list(BASE_REQUIRED)
    wanted = set(masks)
    if "occlusion" in wanted:
        out += list(OCCLUSION_REQUIRED)
    if "occlusion_many" in wanted:
        out += [m for m in OCCLUSION_MANY_REQUIRED if m not in out]
    if "region" in set(masks):
        out += list(REGION_REQUIRED)
    for m in enhancer_models:                                   # a template with a face enhancer also needs that model (and its .hash)
        if m not in out:
            out.append(m)
    return out


def required_for_registry(registry) -> List[str]:
    """Every model the ACTIVE templates of a registry need: the base set, xseg_1 for an occlusion mask (xseg_1, xseg_2 and xseg_3 for "occlusion_many"), and the enhancer models of templates that use one."""
    tpls = [registry.get(t) for t in registry.ids()]
    parts = [s for t in tpls for s in (t.segments or ())]
    return required_for([t.mask for t in tpls] + [s.mask for s in parts], [t.enhancer.model for t in tpls if t.enhancer] + [s.enhancer.model for s in parts if s.enhancer])


def parse_manifest(sha_path: str, crc_path: str) -> Dict[str, Tuple[str, str]]:
    """name -> (sha256, crc32) from the verified manifests (`<hash>  <name>.onnx` per line, as written by sha256sum / the CRC record)."""
    sha, crc = {}, {}
    with open(sha_path, encoding="utf-8") as fh:
        for line in fh:
            parts = line.split()
            if len(parts) == 2 and len(parts[0]) == 64:
                sha[parts[1].rsplit(".onnx", 1)[0]] = parts[0].lower()
    with open(crc_path, encoding="utf-8") as fh:
        for line in fh:
            parts = line.split()
            if len(parts) == 2 and len(parts[0]) == 8:
                crc[parts[1].rsplit(".onnx", 1)[0]] = parts[0].lower()
    return {n: (sha[n], crc[n]) for n in sha if n in crc}


def file_hashes(path: str) -> Tuple[str, str]:
    h = hashlib.sha256(); c = 0
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk); c = zlib.crc32(chunk, c)
    return h.hexdigest(), "%08x" % (c & 0xFFFFFFFF)


@dataclass
class ModelCheck:
    ok: bool
    problems: List[str] = field(default_factory=list)
    checked: int = 0
    rehashed: int = 0


class ModelPreflight:
    def __init__(self, models_dir: str, manifest: Dict[str, Tuple[str, str]], required: Iterable[str]) -> None:
        self.models_dir, self.manifest, self.required = models_dir, dict(manifest), list(required)
        self._cache: Dict[str, Tuple] = {}

    def check(self) -> ModelCheck:
        res = ModelCheck(True)
        for name in self.required:
            res.checked += 1
            onnx = os.path.join(self.models_dir, name + ".onnx"); hfile = os.path.join(self.models_dir, name + ".hash")
            if name not in self.manifest:
                res.problems.append("%s: not in the verified manifest" % name); continue
            try:
                so, sh = os.stat(onnx), os.stat(hfile)
            except FileNotFoundError:
                res.problems.append("%s: model or .hash file missing" % name); self._cache.pop(name, None); continue
            sig = (so.st_size, so.st_mtime_ns, sh.st_size, sh.st_mtime_ns)
            if self._cache.get(name) == sig:
                continue
            want_sha, want_crc = self.manifest[name]
            try:
                sha, crc = file_hashes(onnx)
                with open(hfile, encoding="utf-8", errors="replace") as fh:
                    hash_text = fh.read().strip().lower()
            except OSError:
                res.problems.append("%s: unreadable" % name); self._cache.pop(name, None); continue
            res.rehashed += 1
            if sha != want_sha:
                res.problems.append("%s: SHA-256 differs from the verified manifest" % name); self._cache.pop(name, None)
            elif crc != want_crc or hash_text != want_crc:
                res.problems.append("%s: CRC32 / .hash file does not match" % name); self._cache.pop(name, None)
            else:
                self._cache[name] = sig
        res.ok = not res.problems
        return res


class ModelCheckFailed(Exception):
    def __init__(self, problems: List[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems
