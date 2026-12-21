"""Template sync: the worker fetches its templates from the storage interface at start-up (so they stay OUT of the Docker image) and verifies every file's
SHA-256 against the registry before it can be used.

Storage layout (flat keys; both backends share the key validator):  templates/registry.json  and  templates/<file>.mp4  (the registry entry's "file" is the flat name).
Safety rules
- A file reaches its final path only after its SHA-256 matches the registry (download to a temp name in the same folder, hash, atomic rename); a temp file is always removed.
- A cached file is re-hashed at start and reused only when it matches (a warm worker or network volume downloads nothing); a corrupted cache file is replaced or removed.
- One bad template (missing, corrupted, unavailable) is EXCLUDED and reported; the others stay usable. If the registry is missing/invalid/unavailable, or NO template is
  usable, the start-up fails with TemplateSyncError(code): a worker with nothing to render must not accept jobs.
- Transient storage errors are retried (3 attempts, short back-off); "not found" is not retried.
- Optional pin: the registry's own SHA-256 can be fixed in the configuration (TEMPLATES_REGISTRY_SHA256) so a tampered registry in storage is refused.
- Error codes are fixed words (no keys, paths or storage details). Inactive templates are not fetched."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

from .config import Limits
from .storage import Storage, StorageError, StorageNotFound
from .templates import TemplateRegistry

log = logging.getLogger("worker.template_sync")
REGISTRY_KEY = "templates/registry.json"
MAX_REGISTRY_BYTES = 1 << 20
MAX_TEMPLATE_BYTES = 100 * (1 << 20)
FILE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}\.mp4$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")


class TemplateSyncError(Exception):
    """code: registry_missing | registry_invalid | registry_hash_mismatch | storage_unavailable | no_usable_templates"""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass
class SyncResult:
    registry: TemplateRegistry
    downloaded: List[str] = field(default_factory=list)
    cached: List[str] = field(default_factory=list)
    unavailable: Dict[str, str] = field(default_factory=dict)      # template id -> file_missing | hash_mismatch | storage_unavailable | too_large | bad_file_name | contact_file_missing
    lazy: bool = False                                             # TEMPLATES_FETCH=lazy: only the registry was fetched; the files come per job (TemplateFetcher)

    def summary(self) -> Dict:
        if self.lazy:
            return {"source": "storage", "mode": "lazy", "entries": len(self.registry.ids()), "unavailable": dict(sorted(self.unavailable.items()))}
        return {"source": "storage", "loaded": len(self.downloaded) + len(self.cached), "downloaded": len(self.downloaded), "cached": len(self.cached),
                "unavailable": dict(sorted(self.unavailable.items()))}


def _rm(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _get_with_retries(storage: Storage, key: str, dest: str, attempts: int, sleep: Callable[[float], None], deadline: Optional[Tuple[float, Callable[[], float]]] = None) -> None:
    """`deadline` = (absolute time, clock): no NEW attempt starts after it (a request already running is not interrupted). None = no limit (the start-up sync)."""
    for i in range(attempts):
        if deadline is not None and i > 0 and deadline[1]() >= deadline[0]:
            raise StorageError("fetch deadline passed")
        _rm(dest)
        try:
            storage.get_file(key, dest)
            return
        except StorageNotFound:
            raise
        except StorageError:
            if i == attempts - 1:
                raise
            sleep(min(2.0 ** i, 5.0))


def _sync_contact_files(storage: Storage, cache_dir: str, t, attempts: int, sleep: Callable[[float], None], deadline: Optional[Tuple[float, Callable[[], float]]] = None) -> str:
    """The matte files of a template with contact protection (flat .mp4 names next to the template files): cached files are re-hashed, the others are downloaded, hashed and moved into place the
    same way as a template file. Returns "" when every file is there and verified, otherwise a fixed reason word (the template is then unavailable, never half-usable)."""
    for cf in t.contact_files():
        if not FILE_NAME_RE.fullmatch(cf.file):
            return "bad_file_name"
        final = os.path.join(cache_dir, cf.file)
        if os.path.isfile(final):
            if os.path.getsize(final) <= MAX_TEMPLATE_BYTES and _sha256(final) == cf.sha256:
                continue
            _rm(final)
        part = os.path.join(cache_dir, ".dl-" + secrets.token_hex(6))
        try:
            try:
                _get_with_retries(storage, "templates/" + cf.file, part, attempts, sleep, deadline)
            except StorageNotFound:
                return "contact_file_missing"
            except StorageError:
                return "storage_unavailable"
            if os.path.getsize(part) > MAX_TEMPLATE_BYTES:
                return "too_large"
            if _sha256(part) != cf.sha256:
                return "hash_mismatch"
            os.replace(part, final)
        finally:
            _rm(part)
    return ""


def fetch_template_file(storage: Storage, cache_dir: str, t, attempts: int, sleep: Callable[[float], None],
                        deadline: Optional[Tuple[float, Callable[[], float]]] = None) -> Tuple[str, str, Optional[Tuple[int, float]]]:
    """The video file of ONE template, with every safeguard of the start-up sync: flat-name check, size cap, retries, download to a temp name, SHA-256 against the registry entry,
    atomic rename (a file reaches its final path only after its hash matched), and a corrupted cache file is removed, never kept.
    Returns (reason, how, signature): reason "" when the file is there and verified, otherwise a fixed word (bad_file_name | file_missing | storage_unavailable | too_large |
    hash_mismatch); how "cached" or "downloaded"; signature = (size, mtime) taken BEFORE hashing (handed to the registry so the first job does not hash again)."""
    if not FILE_NAME_RE.fullmatch(t.file):
        return "bad_file_name", "", None
    final = os.path.join(cache_dir, t.file)
    if os.path.isfile(final):
        st = os.stat(final)
        if st.st_size <= MAX_TEMPLATE_BYTES and _sha256(final) == t.sha256:
            return "", "cached", (st.st_size, st.st_mtime)
        _rm(final)                                                       # corrupted or wrong cache file: never keep it at the final path
    part = os.path.join(cache_dir, ".dl-" + secrets.token_hex(6))
    try:
        try:
            _get_with_retries(storage, "templates/" + t.file, part, attempts, sleep, deadline)
        except StorageNotFound:
            return "file_missing", "", None
        except StorageError:
            return "storage_unavailable", "", None
        if os.path.getsize(part) > MAX_TEMPLATE_BYTES:
            return "too_large", "", None
        pst = os.stat(part)                                              # signature before hashing; a rename keeps size and mtime
        if _sha256(part) != t.sha256:
            return "hash_mismatch", "", None
        os.replace(part, final)                                          # verified: only now does it appear at its final path
        return "", "downloaded", (pst.st_size, pst.st_mtime)
    finally:
        _rm(part)


def sync_templates(storage: Storage, cache_dir: str, limits: Optional[Limits] = None, *, registry_sha256: Optional[str] = None,
                   sleep: Callable[[float], None] = time.sleep, attempts: int = 3, registry_key: str = REGISTRY_KEY, lazy: bool = False) -> SyncResult:
    """lazy=False (default, TEMPLATES_FETCH=eager): fetch and verify EVERY active template now. lazy=True: fetch and check only the registry; the files are fetched per job by
    TemplateFetcher (nothing is downloaded or hashed here, so the cold start no longer grows with the number of published templates)."""
    if registry_sha256 is not None and not SHA_RE.fullmatch(registry_sha256):
        raise ValueError("registry_sha256 must be 64 lowercase hex digits")
    cache_dir = os.path.abspath(cache_dir)
    os.makedirs(cache_dir, exist_ok=True)
    for name in os.listdir(cache_dir):                                   # leftovers of an interrupted earlier start
        if name.startswith(".dl-"):
            _rm(os.path.join(cache_dir, name))
    # ---- registry
    tmp = os.path.join(cache_dir, ".dl-registry-" + secrets.token_hex(4))
    try:
        try:
            _get_with_retries(storage, registry_key, tmp, attempts, sleep)
        except StorageNotFound:
            raise TemplateSyncError("registry_missing")
        except StorageError:
            raise TemplateSyncError("storage_unavailable")
        if os.path.getsize(tmp) > MAX_REGISTRY_BYTES:
            raise TemplateSyncError("registry_invalid")
        with open(tmp, "rb") as fh:
            raw = fh.read()
    finally:
        _rm(tmp)
    if registry_sha256 is not None and hashlib.sha256(raw).hexdigest() != registry_sha256:
        raise TemplateSyncError("registry_hash_mismatch")
    try:
        full = TemplateRegistry.from_document(json.loads(raw.decode("utf-8")), cache_dir, limits)
    except (ValueError, KeyError, TypeError, AttributeError):             # includes bad JSON, bad entries, duplicate ids, over-long templates, unsafe paths
        raise TemplateSyncError("registry_invalid")
    # ---- files
    res = SyncResult(registry=full)
    if lazy:
        usable_l = {}
        for t in full.active_templates():
            if FILE_NAME_RE.fullmatch(t.file):
                usable_l[t.id] = t
            else:
                res.unavailable[t.id] = "bad_file_name"                  # decided from the entry alone, no storage access
        if not usable_l:
            log.error("no usable template", extra={"event": "template_sync_failed", "unavailable": dict(sorted(res.unavailable.items()))})
            raise TemplateSyncError("no_usable_templates")
        if res.unavailable:
            log.warning("some templates are unavailable", extra={"event": "template_sync_partial", "unavailable": dict(sorted(res.unavailable.items()))})
        res.registry, res.lazy = TemplateRegistry(usable_l, cache_dir, limits), True
        log.info("templates ready", extra={"event": "template_sync_ok", "mode": "lazy", "entries": len(usable_l)})
        return res
    usable = {}
    sigs = {}                                                            # id -> (size, mtime) taken BEFORE the file was hashed: handed to the registry so the first job does not hash again
    for t in full.active_templates():
        reason, how, sig = fetch_template_file(storage, cache_dir, t, attempts, sleep)
        if reason:
            res.unavailable[t.id] = reason
            continue
        (res.cached if how == "cached" else res.downloaded).append(t.id)
        usable[t.id] = t
        sigs[t.id] = sig
    for tid in sorted(usable):                                           # a template with contact protection also needs its matte files
        reason = _sync_contact_files(storage, cache_dir, usable[tid], attempts, sleep) if usable[tid].contact_files() else ""
        if reason:
            res.unavailable[tid] = reason
            del usable[tid]
            sigs.pop(tid, None)
            res.cached = [x for x in res.cached if x != tid]
            res.downloaded = [x for x in res.downloaded if x != tid]
    if res.unavailable:
        log.warning("some templates are unavailable", extra={"event": "template_sync_partial", "unavailable": dict(sorted(res.unavailable.items()))})
    if not usable:
        log.error("no usable template", extra={"event": "template_sync_failed", "unavailable": dict(sorted(res.unavailable.items()))})
        raise TemplateSyncError("no_usable_templates")
    res.registry = TemplateRegistry(usable, cache_dir, limits)
    for tid, (size, mtime) in sigs.items():
        res.registry.mark_verified(usable[tid], size, mtime)
    log.info("templates ready", extra={"event": "template_sync_ok", "downloaded": len(res.downloaded), "cached": len(res.cached)})
    return res


class TemplateFetcher:
    """TEMPLATES_FETCH=lazy: fetches the files of the template a job needs (the video and, with contact protection, its matte files) into the cache folder, once per worker.
    Same checks as the start-up sync (see fetch_template_file); a per-template lock makes two concurrent jobs for one template fetch it once. The registry's own verify() and
    verify_contact() at job time stay the final check; this class only makes sure the verified files are in place."""

    def __init__(self, storage: Storage, cache_dir: str, registry: TemplateRegistry, *, attempts: int = 3, deadline_s: float = 60.0,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic) -> None:
        self.storage, self.cache_dir, self.registry = storage, os.path.abspath(cache_dir), registry
        self.attempts, self.deadline_s, self._sleep, self._clock = attempts, deadline_s, sleep, clock
        self._guard = threading.Lock()
        self._locks: Dict[str, threading.Lock] = {}
        self._downloaded: List[str] = []
        self._cached: List[str] = []
        self._failed: Dict[str, str] = {}
        os.makedirs(self.cache_dir, exist_ok=True)

    def _lock_for(self, tid: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(tid, threading.Lock())

    def ensure(self, t) -> str:
        """"" when the template's files are present and verified, otherwise a fixed reason word (bad_file_name | file_missing | storage_unavailable | too_large | hash_mismatch |
        contact_file_missing). Never raises for a storage or hash problem. The whole fetch gets `deadline_s`: no new attempt starts after it."""
        with self._lock_for(t.id):
            deadline = (self._clock() + self.deadline_s, self._clock)
            reason, how, sig = fetch_template_file(self.storage, self.cache_dir, t, self.attempts, self._sleep, deadline)
            if not reason and t.contact_files():
                reason = _sync_contact_files(self.storage, self.cache_dir, t, self.attempts, self._sleep, deadline)
            with self._guard:
                if reason:
                    self._failed[t.id] = reason
                    return reason
                self._failed.pop(t.id, None)
                (self._cached if how == "cached" else self._downloaded).append(t.id)
            if sig is not None:
                self.registry.mark_verified(t, sig[0], sig[1])           # the next verify() does not hash the same bytes again
            return ""

    def summary(self) -> Dict:
        with self._guard:
            return {"fetched": len(self._downloaded), "reused": len(self._cached), "failed": dict(sorted(self._failed.items()))}


def publish_templates(storage: Storage, registry_json_path: str, files_root: str, limits: Optional[Limits] = None) -> List[str]:
    """Operator/test helper: verify every active template of a local registry (hash, limits, flat names) and put the files and then the registry into storage.
    The registry goes LAST, so a reader never sees a registry that points at files not uploaded yet. Returns the published ids."""
    reg = TemplateRegistry.load(registry_json_path, files_root, limits)
    ids = []
    for t in reg.active_templates():
        if not FILE_NAME_RE.fullmatch(t.file):
            raise ValueError("template file name must be flat: " + t.id)
        reg.verify(t)
        storage.put_file("templates/" + t.file, reg.path(t))
        for name, path in reg.verify_contact(t).items():
            storage.put_file("templates/" + name, path)
        ids.append(t.id)
    storage.put_file(REGISTRY_KEY, registry_json_path)
    return ids
