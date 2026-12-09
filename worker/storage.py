"""Storage interface and a local-folder implementation (owner decision 2026-11-30: replace with S3-compatible storage (DigitalOcean Spaces) later without touching the job core).
The job core only knows opaque keys of the form uploads/<24 hex>.<jpg|png> (a duo's second photo: uploads/<24 hex>_2.<jpg|png>) and outputs/<24 hex>.mp4; the template sync (template_sync.py) also reads templates/<flat name>.(mp4|json). Keys are validated strictly, so a key can never
escape the storage root. Writes are atomic (temp file + rename) and files are created private (0600 where the OS supports it)."""
from __future__ import annotations

import os
import re
import secrets
import shutil
from abc import ABC, abstractmethod
from typing import List, Tuple

KEY_RE = re.compile(r"^(uploads/[0-9a-f]{24}(_2)?\.(jpg|png|mp4)|outputs/[0-9a-f]{24}\.(jpg|png|mp4)|templates/[A-Za-z0-9][A-Za-z0-9_.-]{0,99}\.(json|mp4))$")


class StorageError(Exception):
    pass


class StorageNotFound(StorageError):
    pass


def validate_key(key: str) -> str:
    if not isinstance(key, str) or not KEY_RE.fullmatch(key):
        raise StorageError("invalid storage key")
    return key


class Storage(ABC):
    @abstractmethod
    def put_bytes(self, key: str, data: bytes) -> None: ...

    @abstractmethod
    def put_file(self, key: str, src_path: str) -> None: ...

    @abstractmethod
    def get_file(self, key: str, dest_path: str) -> None: ...

    @abstractmethod
    def delete(self, key: str) -> bool: ...          # idempotent; True if something was removed

    @abstractmethod
    def exists(self, key: str) -> bool: ...

    @abstractmethod
    def list_keys(self, prefix: str) -> List[Tuple[str, float]]: ...   # (key, last-modified epoch seconds)


class LocalStorage(Storage):
    def __init__(self, root: str) -> None:
        self.root = os.path.abspath(root)
        os.makedirs(self.root, exist_ok=True)
        for sub in ("uploads", "outputs", "templates"):
            os.makedirs(os.path.join(self.root, sub), exist_ok=True)

    def _path(self, key: str) -> str:
        validate_key(key)
        p = os.path.abspath(os.path.join(self.root, *key.split("/")))
        if os.path.commonpath([self.root, p]) != self.root:
            raise StorageError("invalid storage key")
        return p

    @staticmethod
    def _private(path: str) -> None:
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass

    def _tmp(self, final: str) -> str:
        return os.path.join(os.path.dirname(final), ".tmp-" + secrets.token_hex(6))

    def put_bytes(self, key: str, data: bytes) -> None:
        final = self._path(key); tmp = self._tmp(final)
        try:
            with open(tmp, "wb") as fh:
                fh.write(data); fh.flush(); os.fsync(fh.fileno())
            self._private(tmp); os.replace(tmp, final)
        except OSError as exc:
            self._rm(tmp); raise StorageError("write failed") from exc

    def put_file(self, key: str, src_path: str) -> None:
        final = self._path(key); tmp = self._tmp(final)
        try:
            shutil.copyfile(src_path, tmp); self._private(tmp); os.replace(tmp, final)
        except OSError as exc:
            self._rm(tmp); raise StorageError("write failed") from exc

    def get_file(self, key: str, dest_path: str) -> None:
        src = self._path(key)
        if not os.path.isfile(src):
            raise StorageNotFound("not found")
        try:
            shutil.copyfile(src, dest_path); self._private(dest_path)
        except OSError as exc:
            raise StorageError("read failed") from exc

    @staticmethod
    def _rm(path: str) -> None:
        try:
            os.remove(path)
        except OSError:
            pass

    def delete(self, key: str) -> bool:
        p = self._path(key)
        try:
            os.remove(p)
            return True
        except FileNotFoundError:
            return False
        except OSError as exc:
            raise StorageError("delete failed") from exc

    def exists(self, key: str) -> bool:
        return os.path.isfile(self._path(key))

    def list_keys(self, prefix: str) -> List[Tuple[str, float]]:
        if prefix not in ("uploads", "outputs"):
            raise StorageError("invalid prefix")
        d = os.path.join(self.root, prefix); out = []
        for name in sorted(os.listdir(d)):
            key = prefix + "/" + name
            if KEY_RE.fullmatch(key) and os.path.isfile(os.path.join(d, name)):
                out.append((key, os.path.getmtime(os.path.join(d, name))))
        return out
