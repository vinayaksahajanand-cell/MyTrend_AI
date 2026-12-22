# Extra model layer: xseg_2 + xseg_3 (for the optional mask `occlusion_many`)

Adds the two extra occluders to a worker image that already holds the 13 verified models (`infra/docker/Dockerfile.worker-models`). The 13 stay untouched; the manifests grow to 15 rows. **Local build only; pushing the result needs the owner's approval.** Created 2026-12-22 (Session 1).

Why: `occlusion_many` needs `xseg_1`, `xseg_2` and `xseg_3`. Without this layer a 13-model image reports "xseg_2: not in the verified manifest" and cannot run those templates (the API flag `ADMIN_WORKER_MANY_MASK` is on).

## Build (Git Bash: `MSYS_NO_PATHCONV=1`; Windows path style for the context)
0. Easiest: `py -3.12 -I scripts/release/build_worker_image.py --run --test` does steps 1 to 5 below (copies the two model files from `out/facefusion_quality_v7/models/`, verifies them, builds all stages locally, runs the offline test). The manual steps follow.
1. Build the code image and the 13-model image first (`docs/RELEASE_PIPELINE.md` section 5).
2. Put the two model files into `models/` (they are git-ignored on purpose): copy from `out/facefusion_quality_v7/models/` or download from the official releases below.
3. `py -3.12 -I infra/docker/model-layer-xseg-many/verify_context.py` must print OK.
4. `cd infra/docker/model-layer-xseg-many && docker build -f Dockerfile.worker-models-many --build-arg WORKER_IMAGE=<the 13-model image> -t mytrend-worker:<new tag> .`
5. `py -3.12 -I scripts/test_worker_image.py --image <new tag> --prod --runpod-version 2.2.1 --baked --models 15 --base-image <the code image>`

## Provenance
| File | Source | Bytes | SHA-256 | CRC32 (= .hash) |
|---|---|---|---|---|
| xseg_2.onnx | github.com/facefusion/facefusion-assets, release `models-3.1.0` | 70,324,286 | cd9a0879eaf43841d765472cf1f8c330dbf9dcb03da0eace93e95f3bcc399042 | 1cae7137 |
| xseg_3.onnx | same repo, release `models-3.2.0` | 70,327,709 | 48ccd7e8541e159a5a754ec9e62df2f12065f7df8f9af842c1750342c6533559 | e99b694c |

The release tags and names match FaceFusion 3.9.2's own table (`facefusion/face_masker.py`). The files and the 15-row manifests are byte-identical to those in the image `proud-nod-test-20261218b` (local `sls-repair-2`).

## Licence (informational; not legal advice)
FaceFusion 3.9.2 declares both as vendor DeepFaceLab, licence GPL-3.0, 2021 (same as `xseg_1`, already shipped); not checked at the upstream repository. Commercial use: unknown, open question how GPL-3.0 applies to model weights in a hosted service (`docs/MODEL_LICENSE_LEDGER.md`). Review before any public service.

## Verified 2026-12-22
Image `mytrend-worker:20261222-af53f6b-many` (source commit af53f6b): 15 of 15 models pass SHA-256 and CRC32; `scripts/test_worker_image.py --prod --baked` 20 of 21 with the old hard-coded 13 (the one failure was that count: 15 matched, 30 files, 0 problems); worker `ModelPreflight` for `occlusion_many`: ok, 12 models re-hashed; the 13-model image fails the same check.
