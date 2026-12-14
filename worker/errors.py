"""Error taxonomy. Every failure has an internal code and a fixed, user-safe message.
User-facing text never contains file paths, host names, tool names, stack traces or infrastructure details; the internal detail string is stored
for operators only and is never part of a public view."""
from __future__ import annotations

from enum import Enum


class Code(str, Enum):
    BAD_IMAGE = "BAD_IMAGE"
    IMAGE_TOO_LARGE = "IMAGE_TOO_LARGE"
    IMAGE_DIMENSIONS = "IMAGE_DIMENSIONS"
    UNSUPPORTED_TYPE = "UNSUPPORTED_TYPE"
    AGE_NOT_CONFIRMED = "AGE_NOT_CONFIRMED"
    UNKNOWN_TEMPLATE = "UNKNOWN_TEMPLATE"
    TOO_MANY_JOBS = "TOO_MANY_JOBS"
    INVALID_REQUEST = "INVALID_REQUEST"
    NO_FACE = "NO_FACE"
    TIMEOUT = "TIMEOUT"
    RUNNER_FAILED = "RUNNER_FAILED"
    OUTPUT_INVALID = "OUTPUT_INVALID"
    PROVENANCE_FAILED = "PROVENANCE_FAILED"
    STORAGE_ERROR = "STORAGE_ERROR"
    WORKER_LOST = "WORKER_LOST"
    TEMPLATE_INVALID = "TEMPLATE_INVALID"
    INPUT_MISSING = "INPUT_MISSING"
    EXPIRED = "EXPIRED"
    INTERNAL = "INTERNAL"
    MODEL_INVALID = "MODEL_INVALID"
    DISPATCH_FAILED = "DISPATCH_FAILED"
    NO_FACE_2 = "NO_FACE_2"
    SAME_PHOTO = "SAME_PHOTO"
    CONSENT_NOT_CONFIRMED = "CONSENT_NOT_CONFIRMED"


_GENERIC = "We couldn't create your video this time. Please try again in a little while."
# code -> (user message, retryable by the system, category shown to the app: "photo" = user can fix it, "service" = our side)
_TABLE = {
    Code.BAD_IMAGE: ("We couldn't read that photo. Please upload a clear JPEG or PNG photo.", False, "photo"),
    Code.IMAGE_TOO_LARGE: ("That photo is too large. Please upload a photo of 10 MB or less.", False, "photo"),
    Code.IMAGE_DIMENSIONS: ("That photo's size is not supported. Please use a photo between 256 and 4096 pixels on each side.", False, "photo"),
    Code.UNSUPPORTED_TYPE: ("Only JPEG and PNG photos are supported.", False, "photo"),
    Code.AGE_NOT_CONFIRMED: ("Please confirm that you are 18 or older and that the photo shows you.", False, "photo"),
    Code.UNKNOWN_TEMPLATE: ("That template is not available.", False, "photo"),
    Code.TOO_MANY_JOBS: ("You already have videos in progress. Please wait for one to finish.", False, "photo"),
    Code.INVALID_REQUEST: ("We couldn't process that request.", False, "photo"),
    Code.NO_FACE: ("We couldn't find a clear face in your photo. Please try a front-facing photo with good light.", False, "photo"),
    Code.TIMEOUT: (_GENERIC, True, "service"),
    Code.RUNNER_FAILED: (_GENERIC, True, "service"),
    Code.OUTPUT_INVALID: (_GENERIC, False, "service"),
    Code.PROVENANCE_FAILED: (_GENERIC, False, "service"),
    Code.STORAGE_ERROR: (_GENERIC, True, "service"),
    Code.WORKER_LOST: (_GENERIC, True, "service"),
    Code.TEMPLATE_INVALID: (_GENERIC, False, "service"),
    Code.INPUT_MISSING: ("Your photo is no longer available. Please upload it again.", False, "photo"),
    Code.EXPIRED: ("This request took too long and was cancelled. Please try again.", False, "service"),
    Code.INTERNAL: (_GENERIC, False, "service"),
    Code.MODEL_INVALID: (_GENERIC, False, "service"),
    Code.NO_FACE_2: ("We couldn't find a clear face in the second photo. Please try a front-facing photo with good light.", False, "photo"),
    Code.SAME_PHOTO: ("Please upload two different photos, one for each person.", False, "photo"),
    Code.CONSENT_NOT_CONFIRMED: ("Please confirm that you are 18 or older and that you own this photo or have permission from the person shown.", False, "photo"),
    Code.DISPATCH_FAILED: (_GENERIC, False, "service"),      # no worker claimed the job after every dispatch (see worker/dispatch.py)
}


class JobError(Exception):
    """Carries a Code and an INTERNAL detail (never shown to users)."""

    def __init__(self, code: Code, detail: str = "", reason: str = "") -> None:
        super().__init__("%s: %s" % (code.value, detail))
        self.code = code
        self.detail = detail
        self.reason = reason            # OPTIONAL short text that is safe for the worker log: built only from fixed words and numbers, never from a path, host or free text


def user_message(code: Code) -> str:
    return _TABLE[code][0]


def is_retryable(code: Code) -> bool:
    return _TABLE[code][1]


def category(code: Code) -> str:
    return _TABLE[code][2]
