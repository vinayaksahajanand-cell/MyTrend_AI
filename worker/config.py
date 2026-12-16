"""Limits for the local job core (owner-approved 2026-11-30, provisional). Standard library only."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple


@dataclass(frozen=True)
class Limits:
    max_image_bytes: int = 10 * 1024 * 1024      # image maximum: 10 MB
    min_side_px: int = 256                        # image dimensions: 256-4096 px per side
    max_side_px: int = 4096
    max_template_seconds: float = 15.0            # template duration: at most 15 s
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


SLOT_MODES = ("reference", "position")
FACE_ORDERS = ("left-right", "right-left", "top-bottom", "bottom-top", "small-large", "large-small", "best-worst", "worst-best")


@dataclass(frozen=True)
class FaceSlot:
    """Which face of a TWO-PERSON template one source photo is swapped onto. FaceFusion's headless command has no per-face source mapping, so each person is a separate pass that
    follows one face with its reference-face tracking: the faces of the reference frame are ordered by `order`, the one at `position` becomes the reference, and faces similar to it
    (within `distance`) are swapped in every frame. Defaults are FaceFusion's own: frame 0, distance 0.3. UNVERIFIED on a real run until the duo test on a Pod.

    `mode` (added 2026-12-10, default "reference" = everything above, unchanged): "position" selects the person by WHERE the face is instead of by who it looks like: FaceFusion's
    `--face-selector-mode one --face-selector-order <order>` swaps the FIRST face of the order in every frame (pass 1 usually `left-right` = the leftmost face, pass 2 `right-left` = the rightmost).
    There is no reference frame and no distance, so a face that turns away from the camera (which moves its embedding out of the reference distance) is still the same left or right face. The price: if
    only one face is found in a frame, that face is taken, even if it is the other person's. Measured on CPU with scripts/duo_face_tune.py (see docs/DUO_TEMPLATES.md section 7); NOT yet run on a GPU."""
    order: str = "left-right"
    position: int = 0
    reference_frame: int = 0
    distance: float = 0.3
    mode: str = "reference"

    def __post_init__(self) -> None:
        if self.mode not in SLOT_MODES:
            raise ValueError("invalid face slot mode")
        if self.order not in FACE_ORDERS:
            raise ValueError("invalid face order")
        for name, lo, hi in (("position", 0, 9), ("reference_frame", 0, 100000)):
            v = getattr(self, name)
            if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
                raise ValueError("invalid face slot %s" % name)
        if isinstance(self.distance, bool) or not isinstance(self.distance, (int, float)) or not 0.0 <= float(self.distance) <= 1.0:
            raise ValueError("invalid face slot distance")
        if abs(float(self.distance) * 20 - round(float(self.distance) * 20)) > 1e-6:
            raise ValueError("invalid face slot distance: FaceFusion 3.9.2 only accepts multiples of 0.05 (facefusion/choices.py reference_face_distance_range), anything else fails the render")
        if self.mode == "position" and (self.position, self.reference_frame, float(self.distance)) != (0, 0, 0.3):
            raise ValueError("a position-mode face slot only uses the order: position, reference_frame and distance must be left out")


MASKS = ("box", "occlusion", "region", "occlusion_many")      # "occlusion_many" (2026-12-16, optional, never the default) = box + FaceFusion's occluder "many" (xseg_1+xseg_2+xseg_3, the pixel is face only if all three agree): fewer swapped-face pixels on a MOTION-BLURRED hand, but less swap where only a strip of face shows; needs xseg_2 and xseg_3 in the image; "region" = box + FaceFusion's face-region mask WITHOUT the lips and mouth (so two faces in a kiss do not blend at the lips); needs bisenet_resnet_34 (in the 13 verified models)
MAX_SEGMENTS = 6
MIN_SEGMENT_FRAMES = 6


CONTACT_PERSONS = ("A", "B")
CONTACT_FILE_RE = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}\.mp4$"


@dataclass(frozen=True)
class ContactFile:
    """One file of a contact pack in the template storage (a matte video): a flat .mp4 name and its SHA-256, checked like a template file."""
    file: str
    sha256: str

    def __post_init__(self) -> None:
        import re
        if not isinstance(self.file, str) or not re.fullmatch(CONTACT_FILE_RE, self.file) or not isinstance(self.sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", self.sha256):
            raise ValueError("invalid contact file: a flat .mp4 name and a 64-digit lowercase SHA-256")


@dataclass(frozen=True)
class Contact:
    """CONTACT PROTECTION of one part of a TWO-PERSON template (two faces that touch, overlap and separate, e.g. a kiss). The part is rendered as two INDEPENDENT passes on the original part clip and
    merged into it through one matte per person (white = use the swapped pixel); see worker/contact.py and scripts/contact_pack.py. `matte_a` / `matte_b` belong to the tracked persons A and B of the
    pack, `photo1` says which of them photo 1 goes on (photo 2 goes on the other). Added 2026-12-15, run on CPU only, NOT yet on a GPU."""
    photo1: str
    matte_a: ContactFile
    matte_b: ContactFile

    def __post_init__(self) -> None:
        if self.photo1 not in CONTACT_PERSONS:
            raise ValueError("contact photo1 must be A or B")
        if not isinstance(self.matte_a, ContactFile) or not isinstance(self.matte_b, ContactFile) or self.matte_a.file == self.matte_b.file:
            raise ValueError("a contact needs two different matte files")

    def files(self) -> Tuple[ContactFile, ContactFile]:
        return (self.matte_a, self.matte_b)

    def matte_for_photo(self, n: int) -> ContactFile:
        """The matte of the person photo n (1 or 2) is swapped onto."""
        first = self.matte_a if self.photo1 == "A" else self.matte_b
        second = self.matte_b if self.photo1 == "A" else self.matte_a
        return first if n == 1 else second


@dataclass(frozen=True)
class Segment:
    """One PART of a template with its own render settings, for a clip whose people change sides, turn away or kiss (one setting cannot suit all of it). The registry lists the parts in
    order; together they cover the template's frames exactly (the first starts at 0, each starts where the one before ended, the last ends at the template's frame count). `end` is EXCLUSIVE.
    A key the registry leaves out of a part is inherited from the template entry (the loader fills it in), so every field here is the final value for that part.
    `face_slots[].reference_frame` is a frame NUMBER OF THE WHOLE TEMPLATE (what the admin preview shows); the runner turns it into the frame inside the part's own clip.
    Added 2026-12-14. Run only on CPU so far, NOT yet on a GPU."""
    start: int
    end: int
    mask: str = "box"
    face_slots: Optional[Tuple[FaceSlot, ...]] = None
    enhancer: Optional[Enhancer] = None
    mask_blur: Optional[float] = None
    mask_padding: Optional[Tuple[int, int, int, int]] = None
    detector_score: Optional[float] = None
    contact: Optional[Contact] = None            # contact protection of a two-person part (None = the normal chained passes, the default and the unchanged command)

    def __post_init__(self) -> None:
        for name in ("start", "end"):
            v = getattr(self, name)
            if isinstance(v, bool) or not isinstance(v, int) or v < 0:
                raise ValueError("invalid segment %s" % name)
        if self.end - self.start < MIN_SEGMENT_FRAMES:
            raise ValueError("a template part must be at least %d frames long" % MIN_SEGMENT_FRAMES)
        if self.mask not in MASKS:
            raise ValueError("invalid segment mask")
        if self.face_slots is not None and (len(self.face_slots) != 2 or self.face_slots[0] == self.face_slots[1]):
            raise ValueError("a two-person part needs two different face slots")
        if self.contact is not None and (self.face_slots is None or not isinstance(self.contact, Contact)):
            raise ValueError("contact protection only belongs to a part of a two-person template")
