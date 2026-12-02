#!/usr/bin/env bash
# SHARPNESS-TEST COPY of infra/docker/fetch_models.sh (docs/SHARPNESS_TEST_PLAN.md section 6): identical except that the tag table also
# knows the four enhancers codeformer, gpen_bfr_512, gpen_bfr_1024 and restoreformer_plus_plus (all release models-3.0.0). The image's own
# copy refuses unknown names, so this copy is uploaded to /workspace/lab instead of rebuilding the image. Every file is still verified
# against the PC manifests (SHA-256 and CRC) before it is placed. NOT RUN: the four models have not been downloaded to the PC yet.
# Method A: fetch the FaceFusion models from the public GitHub release URLs FaceFusion itself uses, verify every file against
# manifests copied from the PC (never invented here), and only then place them in the models folder.
# usage: fetch_models.sh <MANIFEST.sha256> <MANIFEST.crc>      (names listed in the manifest only)
# A file that is already present and verified is skipped. A file that fails is renamed *.BAD (never deleted) and the script stops.
SHA=$1; CRC=$2; DEST=${MODELS_DIR:-/opt/facefusion/.assets/models}
[ -f "$SHA" ] && [ -f "$CRC" ] || { echo "usage: fetch_models.sh <MANIFEST.sha256> <MANIFEST.crc>"; exit 2; }
declare -A TAG=( [codeformer]=3.0.0 [gpen_bfr_512]=3.0.0 [gpen_bfr_1024]=3.0.0 [restoreformer_plus_plus]=3.0.0 [2dfan4]=3.0.0 [fan_68_5]=3.0.0 [arcface_w600k_r50]=3.0.0 [bisenet_resnet_34]=3.0.0 [fairface]=3.0.0 [kim_vocal_2]=3.0.0 [gfpgan_1.4]=3.0.0 [yoloface_8n]=3.0.0 [xseg_1]=3.1.0 [hyperswap_1a_256]=3.3.0 [nsfw_1]=3.3.0 [nsfw_2]=3.3.0 [nsfw_3]=3.3.0 )
mkdir -p "$DEST"; n_ok=0
while read -r want file; do
  [ -z "$file" ] && continue; name=${file%.onnx}; tag=${TAG[$name]}
  [ -n "$tag" ] || { echo "REFUSED: $name is not a known FaceFusion model"; exit 3; }
  crc=$(awk -v f="$file" '$2==f {print $1}' "$CRC"); [ -n "$crc" ] || { echo "REFUSED: no CRC record for $file"; exit 3; }
  if [ -f "$DEST/$file" ] && [ "$(sha256sum "$DEST/$file" | cut -d' ' -f1)" = "$want" ] && [ "$(cat "$DEST/$name.hash" 2>/dev/null | tr -d '\n')" = "$crc" ]; then
    echo "ok (already present) $file"; n_ok=$((n_ok + 1)); continue; fi
  for ext in hash onnx; do
    [ -e "$DEST/$name.$ext" ] && mv -n "$DEST/$name.$ext" "$DEST/$name.$ext.OLD.$(date -u +%H%M%S)"
    curl -sSL --fail -m 600 -o "$DEST/$name.$ext.part" "https://github.com/facefusion/facefusion-assets/releases/download/models-$tag/$name.$ext" || { echo "DOWNLOAD FAILED: $name.$ext"; exit 4; }
  done
  have=$(sha256sum "$DEST/$name.onnx.part" | cut -d' ' -f1); hc=$(tr -d '\n' < "$DEST/$name.hash.part")
  if [ "$have" = "$want" ] && [ "$hc" = "$crc" ]; then mv "$DEST/$name.onnx.part" "$DEST/$file"; mv "$DEST/$name.hash.part" "$DEST/$name.hash"; echo "verified $file"; n_ok=$((n_ok + 1))
  else mv "$DEST/$name.onnx.part" "$DEST/$name.onnx.BAD"; mv "$DEST/$name.hash.part" "$DEST/$name.hash.BAD"; echo "HASH MISMATCH: $file (kept as .BAD)"; exit 5; fi
done < "$SHA"
echo "FETCH_MODELS_OK $n_ok files verified into $DEST"
