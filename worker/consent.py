"""Production photo-consent gate (MVP user declaration). NOT the development allowlist (worker/allowlist_gate, CLAUDE.md): that one covers owner-approved test photos only and
is never consulted here.

The API stores, in the same transaction as the job, one record per person (public.photo_consent): the SHA-256 of the uploaded photo, that the user confirmed 18+ and
"I own this face or have permission from the person shown", and the id of the consent wording the client showed. Before ANY render the worker re-hashes the photo bytes
it is about to use and requires a matching record for every slot. Anything missing, mismatched, or with an unknown wording version fails the job (CONSENT_NOT_CONFIRMED,
not retryable). Fails closed: a lookup error also stops the job (the store's own error handling decides retry); there is no "assume consent" path.
No ID verification, liveness or paid check is involved: this is a declaration record, nothing more."""
from __future__ import annotations

import hashlib
from typing import Callable, Dict, Iterable, List, Sequence

from .errors import Code, JobError


class ConsentGate:
    def __init__(self, lookup: Callable[[str], List[dict]], accepted_wording: Iterable[str]) -> None:
        self.lookup = lookup
        self.accepted = frozenset(w for w in accepted_wording if w)
        if not self.accepted:
            raise ValueError("ConsentGate needs at least one accepted wording version (CONSENT_WORDING_VERSIONS)")

    def check(self, job_id: str, photo_paths: Sequence[str]) -> None:
        recs: Dict[int, dict] = {int(r["slot"]): r for r in self.lookup(job_id)}
        if len(recs) != len(photo_paths):
            raise JobError(Code.CONSENT_NOT_CONFIRMED, "consent records do not match the number of photos")
        for slot, path in enumerate(photo_paths, start=1):
            r = recs.get(slot)
            if r is None or not r.get("adult_confirmed") or not r.get("rights_confirmed"):
                raise JobError(Code.CONSENT_NOT_CONFIRMED, "no confirmation recorded for photo %d" % slot)
            if r.get("wording_version") not in self.accepted:
                raise JobError(Code.CONSENT_NOT_CONFIRMED, "unknown consent wording version for photo %d" % slot)
            h = hashlib.sha256()
            with open(path, "rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    h.update(chunk)
            if h.hexdigest() != r.get("photo_sha256"):
                raise JobError(Code.CONSENT_NOT_CONFIRMED, "photo %d does not match its recorded confirmation" % slot)
