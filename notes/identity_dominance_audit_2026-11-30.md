# Source-identity dominance in the movie face swaps: audit and experiment plan (2026-11-30)

AUDIT ONLY. No Pod, upload, model download, render, permission change or pipeline change. Existing M2/M3 results are untouched.
Evidence sources: (a) my own viewing of the M2/M3 contact sheets (`out/movie_analysis/`, 5 frames per clip, qualitative); (b) the FaceFusion 3.9.2 source at the pinned commit `decc6c9d...` (from `docs/INFRA_DESIGN.md`), read from the public repository by a helper agent, so the code facts below are a second-hand reading that I have not checked line by line (the Pod's own copy in `/opt/facefusion` can confirm them with a read-only grep); (c) the flag list recorded in `notes/facefusion_flags.txt` and the ledger/session notes. FaceFusion itself is not installed on this PC.

## 1. How the current pipeline gets identity (what the code does)
- Swapper: `hyperswap_1a_256` (256x256 crop, template `arcface_128`). The source person enters ONLY as one 512-number ArcFace embedding (`arcface_w600k_r50`, source face warped to 112x112, L2-normalised). No source pixels reach the swapper. The generator is driven by the target crop; the embedding steers the identity.
- `--face-swapper-weight` exists (help text: "degree of weight applied to the face") and our M2/M3 runs did NOT set it, so the default 0.5 was used. Per the source: weight w becomes `w' = interp(w, [0,1], [0.35,-0.35])` and `embedding = source*(1-w') + target_embedding*w'`. So 0.5 = pure source embedding (no target mixing), 0.0 = 65% source + 35% target, 1.0 = 135% source minus 35% target (pushes away from the movie face). Higher weight therefore does increase source identity strength; it is a linear embedding blend, not a trained control.
- Mask: default `--face-mask-types box`, blur 0.3, padding 0, so the box covers the whole 256 crop, feathered (about 19 px at the edges); the swapped crop is pasted back with only this crop mask (plus xseg occlusion in M2). The rest of the head outside the crop stays target. (My earlier assumption that the box covers only an inner part is not what the code says.)
- Pixel boost (default 256x256 = off): tiles the crop into several 256 tiles and swaps each; it adds detail, not a different identity transfer.
- Several source images: `-s a b c` averages the faces' embeddings (plain mean; the mean of unit vectors is NOT re-normalised, so its length is below 1, which weakens the identity slightly unless the weight compensates). Only the largest face of each image is used.
- Enhancers: not used in M2/M3. (In earlier Config B runs gfpgan_1.4 blend 80 was used; enhancers pull faces toward a generic face and can reduce likeness, so keep them out.)
- Alignment of the source: standard 5-point warp to the ArcFace template; nothing in the code loses data here beyond the 112x112 embedding crop. Source images: P003 524x585 px, P002 552x742 px, both adequate for 112x112 crops.
- Resolution/compositing: M2 face about 360-420 px, swapped at 256 and resized back; M3 about 340-390 px. Upscaling a 256 crop to about 400 px softens but does not change identity.

## 2. Why the output keeps the movie character (ranked by confidence)
1. **Embedding-only identity transfer (high).** ArcFace embeddings encode "who" for recognition, not full facial geometry; the generator keeps the target's skull outline, hairline, forehead, jaw width and expression from its target path. In the sheets: M3 keeps Tony Stark's head shape, hairline, forehead and ear region while eyes, nose, mouth and beard look like the source; M2 keeps Nana's head shape and forehead width. This is a model-architecture ceiling, shared by every ArcFace-conditioned swapper.
2. **No push beyond the source embedding (medium-high).** Weight left at the default (pure source); the model never leaned further toward the source. This is the only identity-strength control the existing model offers.
3. **One source photo = one pose, one lighting (medium).** The embedding carries the photo's pose and lighting bias; averaging several photos of the same person usually gives a more stable identity (but needs more images and the mean-not-renormalised caveat above).
4. **Mask feathering and paste-back (low-medium).** The feathered 19 px border blends source and target near the face edge; it softens the contour but is not the main cause. Occlusion mask (M2) only removes hands/objects, so it does not matter for identity.
5. **Enhancer, pixel boost, resolution (low).** Enhancer off in M2/M3; pixel boost and resolution affect detail, not identity.
Not tested: whether the movie characters' faces simply sit close to the sources in embedding space; nothing in this audit measured it (see section 5).

## 3. What can be tested with the EXISTING model (hyperswap_1a_256, nothing new to download)
- A. `--face-swapper-weight` 0.5 -> 0.75 -> 1.0 (one flag; risk: extrapolated embeddings can caricature or add artifacts).
- B. Several photos of the same person averaged (needs additional images and a new permission; renders cost the same).
- C. Mask settings: box blur/padding changes (tighter or looser contour). Low expected gain.
- D. Pixel boost 512 (detail only; tests that it does NOT change identity; low priority).
Same checkpoint, same clip, same source, one variable at a time.

## 4. What needs a different model or architecture
- Other ArcFace-embedding swappers in the same FaceFusion (new downloads; same ceiling in principle, but different generators weigh identity differently): `hyperswap_1b_256`, `hyperswap_1c_256`, `inswapper_128` (128 px, softer), `simswap_unofficial_512`, `ghost_1/2/3_256` and `hififace_unofficial_256` (use cross-face converters; ghost_3 and the others also appear in the licence ledger as unverified).
- Image-conditioned swappers: `blendswap_256` and `uniface_256` take the source IMAGE frame, not an embedding, so more source appearance can reach the output; usually weaker pose/expression fidelity and untested in this project.
- Per-identity trained models (the Deep Swapper family, LoRA or DeepFaceLab style): strongest likeness but need training per person, so not viable for a one-selfie product at this stage.
- A diffusion or other generation route: out of scope for the MVP (slow, off-plan).
Licence labels remain as recorded in `docs/MODEL_LICENSE_LEDGER.md`; nothing here is a licensing claim.

## 5. Controlled experiment plan (nothing run)
Fixed: M2 cut (and M3 cut as a second check), P003 (M2) and P002 (M3) as in the last test, swapper only, same detector/selector (`one`, `large-small`), same masks as before (M2 occlusion on, M3 off), libx264 q90, same frames.
Baseline: the existing outputs `out/movie/M2_P003_rohit.mp4` and `M3_P002_virat.mp4` (default weight 0.5). They are reused, not re-rendered.
Phase A (existing model, weight only): W75 = `--face-swapper-weight 0.75`, W100 = `--face-swapper-weight 1.0`, on M2 and M3 = 4 renders.
Phase B (only if A is not enough; needs model downloads and your approval): one model per run on M2 only: `hyperswap_1b_256`, `hyperswap_1c_256`, `simswap_unofficial_512`, `blendswap_256`, 4 renders.
Phase C (only with extra photos): 2 to 3 photos of the same adult person, averaged, M2 only, 1 render.
Measurements (the local tools do not exist yet and need a package install, see section 7):
- **Identity similarity:** ArcFace cosine similarity of output face crops (sampled frames) against the source photo and against the template face, per run: score S = sim(out, source) minus sim(out, template). Limit: it uses the same encoder the swapper is steered by, so it is biased toward success; it needs an independent check, hence also the next two.
- **Geometry:** 68-point landmark ratios (eye distance/face width, nose width, mouth width, jaw width, eye-nose-mouth proportions) of output vs source vs template on frontal-ish frames (`2dfan4` is on this PC).
- **Expression preservation:** landmark-derived mouth opening and eyebrow height per frame, correlation between template and output.
- **Temporal consistency:** frame-to-frame embedding similarity and landmark jitter; the existing flicker metric can be reused.
- **Naturalness and artifacts:** blind human rating (you, 1-5, labels hidden) plus my frame review; the swap checker (`verify_swap.py`) for coverage.
Rule: a configuration counts as an improvement only if identity similarity AND naturalness both improve against the baseline on both clips, with expression correlation not worse. A gain in sharpness or my own preference does not count.

## 6. Expected benefit and trade-offs
- Weight 0.75-1.0: expected moderate gain in likeness, no extra render cost, no download. Trade-off: above about 0.8 the embedding is extrapolated away from the movie face, which can produce caricature, odd skin tone/lighting or flicker; the effect on jaw and skull shape will be limited by the architecture ceiling (section 2).
- Other swappers: unknown, could be better or worse; new downloads and ledger rows; image-based models may lose expression fidelity.
- Multiple photos: more stable likeness across poses; needs more images and consent of the same adult; slightly lower embedding length (compensate with weight).
- A truly dominant identity, including skull and jaw geometry, probably needs a per-identity trained model; not realistic for a selfie-only product.

## 7. GPU and runtime estimate (labelled estimates from the last session's measured times)
Measured last session: M2 render 51.5 s, M3 render 20.8 s on an A40; whole session about 17-18 min including upload (about 4 min for the first batch), model fetch about 30 s, two batches and download.
- Phase A (4 renders: 2 x about 52 s, 2 x about 21 s = about 2.5 min of rendering): session about 15-18 min = about $0.15-$0.18 at $0.59/hr (if a fresh Pod is used and uploads are repeated; less if only the two sources and the cuts are uploaded).
- Phase B (4 M2 renders at about 50-80 s each, plus model downloads about 2-4 min): about 20-25 min = about $0.20-$0.25.
- Phase C: about 12-15 min = about $0.12-$0.15.
- Local CPU analysis needs `numpy`, `onnxruntime` (and an image library) installed on the PC (not installed; asks your approval); the ArcFace, 2dfan4 and detector models are already on this PC in `infra_models/facefusion-3.9.2/` (no download).
Approvals needed before any of it: install the Python packages on the PC; a new source-image permission (P003/P002 are EXPIRED; politician images stay excluded); a Pod and cost cap; for Phase B the new model downloads; for Phase C the extra photos with the adult confirmation.

## 8. Recommendation
Most likely to make the uploaded person's identity substantially more dominant while keeping the clip's expressions and movements: first test `--face-swapper-weight` 0.75 and 1.0 on the existing hyperswap model (Phase A), because it is the only identity-strength control the model has, is free of downloads, and leaves pose and expression to the movie frames. Expect a noticeable gain, not a complete one, until a different generator or per-identity training is used; averaging several photos of the person is the best second step. Before spending GPU, take a CPU baseline measurement on the existing M2/M3 outputs (identity similarity and landmark geometry) so that "too much of the movie character" is a number, not an impression.
