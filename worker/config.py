"""Limits for the local job core (owner-approved 2026-11-30, provisional). Standard library only."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Limits:
    max_image_bytes: int = 10 * 1024 * 1024      # image maximum: 10 MB
    min_side_px: int = 256                        # image dimensions: 256-4096 px per side
    max_side_px: int = 4096
    max_template_seconds: float = 10.0            # template duration: at most 10 s
    job_timeout_s: int = 240                      # per-job timeout (measured jobs took 21-52 s)
    max_active_per_user: int = 2                  # queued + processing jobs per user
    max_attempts: int = 2                         # a job runs at most twice (retries only for infrastructure faults)
    lease_s: int = 300                            # a worker owns a job this long unless it sends heartbeats; must exceed job_timeout_s
    heartbeat_s: float = 30.0
    orphan_upload_age_s: int = 3600               # an upload that no job references is deleted after this age
    max_job_age_s: int = 24 * 3600                # backstop: a job not finished after this age is failed and its photo deleted (CLAUDE.md: within 24 h)
    workdir_grace_s: int = 60                     # extra time before a work folder of a dead worker is removed

    def __post_init__(self) -> None:
        if self.lease_s <= self.job_timeout_s:
            raise ValueError("lease_s must be larger than job_timeout_s")
        if self.heartbeat_s <= 0 or self.heartbeat_s >= self.lease_s:
            raise ValueError("heartbeat_s must be positive and smaller than lease_s")
        for name in ("max_image_bytes", "min_side_px", "max_side_px", "job_timeout_s", "max_active_per_user", "max_attempts", "max_job_age_s"):
            if getattr(self, name) < 1:
                raise ValueError(name + " must be at least 1")
        if self.min_side_px > self.max_side_px:
            raise ValueError("min_side_px must not exceed max_side_px")
        if self.max_template_seconds <= 0:
            raise ValueError("max_template_seconds must be positive")


ENHANCER_MODELS = ("gfpgan_1.4",)        # models already in the 13 verified manifest models; a new one needs a manifest entry first


@dataclass(frozen=True)
class Enhancer:
    """Optional FaceFusion face enhancer for ONE-person templates whose face is larger than the swapper's native 256 px (the swapper alone leaves such a face softer than the footage).
    `blend` is FaceFusion's --face-enhancer-blend (1 to 100): how much of the enhanced face replaces the swapped one. The flags are the ones used on the Pod in the earlier sharpness
    sessions: `--processors face_swapper face_enhancer --face-enhancer-model gfpgan_1.4 --face-enhancer-blend 80`. Default (no enhancer) leaves every command unchanged."""
    model: str = "gfpgan_1.4"
    blend: int = 80

    def __post_init__(self) -> None:
        if self.model not in ENHANCER_MODELS:
            raise ValueError("invalid enhancer model")
        if isinstance(self.blend, bool) or not isinstance(self.blend, int) or not 1 <= self.blend <= 100:
            raise ValueError("invalid enhancer blend (1 to 100)")


FACE_ORDERS = ("left-right", "right-left", "top-bottom", "bottom-top", "small-large", "large-small", "best-worst", "worst-best")


@dataclass(frozen=True)
class FaceSlot:
    """Which face of a TWO-PERSON template one source photo is swapped onto. FaceFusion's headless command has no per-face source mapping, so each person is a separate pass that
    follows one face with its reference-face tracking: the faces of the reference frame are ordered by `order`, the one at `position` becomes the reference, and faces similar to it
    (within `distance`) are swapped in every frame. Defaults are FaceFusion's own: frame 0, distance 0.3. UNVERIFIED on a real run until the duo test on a Pod."""
    order: str = "left-right"
    position: int = 0
    reference_frame: int = 0
    distance: float = 0.3

    def __post_init__(self) -> None:
        if self.order not in FACE_ORDERS:
            raise ValueError("invalid face order")
        for name, lo, hi in (("position", 0, 9), ("reference_frame", 0, 100000)):
            v = getattr(self, name)
            if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
                raise ValueError("invalid face slot %s" % name)
        if isinstance(self.distance, bool) or not isinstance(self.distance, (int, float)) or not 0.0 <= float(self.distance) <= 1.0:
            raise ValueError("invalid face slot distance")
