"""Submission service (the part a future API calls): validate -> store the upload -> create the job. Local, no network.
Order: validation first, then the upload is stored, then the job row is created; if creation fails or the job is a duplicate, the just-stored upload is
deleted again. A crash between 'stored' and 'created' leaves an unreferenced upload that the janitor deletes (orphan sweep), so photos never linger."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Dict, Optional

from .config import Limits
from .errors import Code, JobError
from .jobs import new_job_id, public_view
from .store_api import JobStoreBase
from .storage import Storage, StorageError
from .templates import TemplateRegistry
from .validation import extension_for, validate_image

USER_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


@dataclass
class SubmitResult:
    job_id: str
    created: bool          # False: an identical job already exists and its id is returned (no second GPU job)
    status: Dict


class JobService:
    def __init__(self, store: JobStoreBase, storage: Storage, registry: TemplateRegistry, limits: Optional[Limits] = None) -> None:
        self.store, self.storage, self.registry = store, storage, registry
        self.limits = limits or store.limits

    def submit(self, user_id: str, template_id: str, image_bytes: bytes, age_confirmed, image_bytes_2: Optional[bytes] = None, age_confirmed_2=None) -> SubmitResult:
        """Raises JobError with a user-facing Code (message via errors.user_message) on any rejection. A TWO-PERSON template (faces == 2) needs a second photo AND a second explicit
        18+ confirmation (every person whose face is used must be an adult); a one-person template refuses a second photo. The two photos must differ."""
        if not isinstance(user_id, str) or not USER_RE.fullmatch(user_id):
            raise JobError(Code.INVALID_REQUEST, "bad user id")
        if age_confirmed is not True:                                   # strict: the 18+ confirmation must be an explicit True
            raise JobError(Code.AGE_NOT_CONFIRMED, "18+ confirmation missing")
        if not isinstance(template_id, str) or not self.registry.is_available(template_id):
            raise JobError(Code.UNKNOWN_TEMPLATE, "template %r" % (template_id,))
        duo = self.registry.get(template_id).faces == 2
        if duo:
            if image_bytes_2 is None:
                raise JobError(Code.INVALID_REQUEST, "this template needs two photos")
            if age_confirmed_2 is not True:
                raise JobError(Code.AGE_NOT_CONFIRMED, "18+ confirmation for the second person missing")
        elif image_bytes_2 is not None or age_confirmed_2 is not None:
            raise JobError(Code.INVALID_REQUEST, "this template takes one photo")
        kind, _w, _h = validate_image(image_bytes, self.limits)
        sha = hashlib.sha256(bytes(image_bytes)).hexdigest()
        if duo:
            kind2, _w2, _h2 = validate_image(image_bytes_2, self.limits)
            sha2 = hashlib.sha256(bytes(image_bytes_2)).hexdigest()
            if sha2 == sha:
                raise JobError(Code.SAME_PHOTO, "both photos are identical")
            idem = hashlib.sha256(("%s|%s|%s|%s" % (user_id, template_id, sha, sha2)).encode()).hexdigest()
        else:
            idem = hashlib.sha256(("%s|%s|%s" % (user_id, template_id, sha)).encode()).hexdigest()
        job_id = new_job_id()
        key = "uploads/%s.%s" % (job_id, extension_for(kind))
        key2 = "uploads/%s_2.%s" % (job_id, extension_for(kind2)) if duo else None
        stored = []
        try:
            self.storage.put_bytes(key, bytes(image_bytes))
            stored.append(key)
            if duo:
                self.storage.put_bytes(key2, bytes(image_bytes_2))
                stored.append(key2)
        except StorageError:
            for k in stored:
                self._drop(k)
            raise JobError(Code.STORAGE_ERROR, "could not store upload")
        try:
            real_id, created = self.store.create(job_id, user_id, template_id, idem, key, key2)
        except BaseException:
            for k in stored:
                self._drop(k)
            raise
        if not created:
            for k in stored:
                self._drop(k)                                            # duplicate: keep only the original upload(s)
        row = self.store.get(real_id)
        return SubmitResult(real_id, created, public_view(row))

    def status(self, job_id: str, user_id: str) -> Optional[Dict]:
        row = self.store.get_for_user(job_id, user_id)
        return public_view(row) if row else None

    def _drop(self, key: str) -> None:
        try:
            self.storage.delete(key)
        except StorageError:
            pass       # the janitor's orphan sweep will retry
