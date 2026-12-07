"""SSH host-key pinning helpers (Stage C2.4): pure functions, no network, no file access, no dependency on the rest of the worker.

The owner pins the Pod's ED25519 host key in the lifecycle policy (ssh_host_key_type, ssh_host_key_public, ssh_host_key_fingerprint). The controller then connects with
StrictHostKeyChecking=yes against a per-call known_hosts file that holds ONLY that key (worker/gpu_readiness.py): a different key is a hard failure, never "accept new".
Only public material is handled here. A private key never enters this module.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import re
import struct
from typing import Tuple

KEY_TYPE = "ssh-ed25519"
_B64 = re.compile(r"^[A-Za-z0-9+/]{60,100}={0,2}$")                     # an ed25519 public blob is 51 bytes = 68 base64 characters
_FP = re.compile(r"^SHA256:[A-Za-z0-9+/]{43}$")
_HOST = re.compile(r"^[A-Za-z0-9.\-]{1,100}$")


class PinError(ValueError):
    """The pin is malformed or inconsistent. The text never contains key material."""


def blob(public_b64: str) -> bytes:
    """The decoded public key blob, checked to be exactly an ssh-ed25519 key (type string + 32 key bytes)."""
    if not isinstance(public_b64, str) or not _B64.fullmatch(public_b64):
        raise PinError("the SSH host key is not a valid base64 public key")
    try:
        raw = base64.b64decode(public_b64, validate=True)
    except (binascii.Error, ValueError):
        raise PinError("the SSH host key is not valid base64") from None
    t = KEY_TYPE.encode()
    prefix = struct.pack(">I", len(t)) + t + struct.pack(">I", 32)
    if len(raw) != len(prefix) + 32 or not raw.startswith(prefix):
        raise PinError("the SSH host key is not an ssh-ed25519 public key")
    return raw


def fingerprint(public_b64: str) -> str:
    """OpenSSH style fingerprint: SHA256:<unpadded base64 of the SHA-256 of the key blob>."""
    return "SHA256:" + base64.b64encode(hashlib.sha256(blob(public_b64)).digest()).decode().rstrip("=")


def validate(key_type, public_b64, fp) -> str:
    """All three values must be given, the type must be ssh-ed25519, the key well formed, and the fingerprint must be the one of that key (the owner checked it by eye: a typo in either value is caught)."""
    if key_type != KEY_TYPE:
        raise PinError("ssh_host_key_type must be ssh-ed25519")
    if not isinstance(fp, str) or not _FP.fullmatch(fp):
        raise PinError("ssh_host_key_fingerprint is missing or malformed")
    if fingerprint(public_b64) != fp:
        raise PinError("ssh_host_key_fingerprint does not match ssh_host_key_public")
    return fp


def parse_public_line(line: str) -> Tuple[str, str]:
    """From a line of a .pub file ('ssh-ed25519 AAAA... comment') to (type, base64). The comment is dropped."""
    parts = (line or "").strip().split()
    if len(parts) < 2 or parts[0] != KEY_TYPE:
        raise PinError("not an ssh-ed25519 public key line")
    blob(parts[1])
    return parts[0], parts[1]


def known_hosts_line(host: str, port: int, public_b64: str) -> str:
    """The one line of the per-call known_hosts file: the bracketed [host]:port form, so the key is bound to this address and port only."""
    if not isinstance(host, str) or not _HOST.fullmatch(host) or isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise PinError("host or port is malformed")
    blob(public_b64)
    return "[%s]:%d %s %s\n" % (host, port, KEY_TYPE, public_b64)
