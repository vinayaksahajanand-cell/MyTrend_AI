#!/usr/bin/env bash
# Builds infra_models/facefusion-3.9.2/ FRESH from FaceFusion's public releases (the same URLs fetch_models.sh and FaceFusion itself use) when the
# original verified folder from the PC is not available. READ THIS FIRST:
#   * Each .onnx is checked against the .hash file published in the SAME release (CRC32). That catches damaged or incomplete downloads.
#     It is NOT an independent record: it does not prove the files equal the models verified earlier on the PC.
#   * The MANIFEST.sha256 / MANIFEST.crc written here are therefore NEW records, made on this machine on the date in FRESH_MANIFEST_NOTE.txt.
#   * A file that fails is renamed *.BAD (never deleted) and the script stops. Nothing is pushed or uploaded by this script.
# usage (run from the project root):  bash infra/docker/make_fresh_models.sh
set -u
DEST=${DEST:-infra_models/facefusion-3.9.2}
declare -A TAG=( [2dfan4]=3.0.0 [fan_68_5]=3.0.0 [arcface_w600k_r50]=3.0.0 [bisenet_resnet_34]=3.0.0 [fairface]=3.0.0 [kim_vocal_2]=3.0.0 [gfpgan_1.4]=3.0.0 [yoloface_8n]=3.0.0 [xseg_1]=3.1.0 [hyperswap_1a_256]=3.3.0 [nsfw_1]=3.3.0 [nsfw_2]=3.3.0 [nsfw_3]=3.3.0 )
mkdir -p "$DEST" || exit 1
crc32_of() { python3 -c 'import sys,zlib
c=0
with open(sys.argv[1],"rb") as f:
    for b in iter(lambda: f.read(1<<20), b""): c=zlib.crc32(b,c)
print("%08x" % (c & 0xFFFFFFFF))' "$1"; }
hash_of() { tr -d '\r\n ' < "$1" | tr A-F a-f; }
: > "$DEST/MANIFEST.sha256.new"; : > "$DEST/MANIFEST.crc.new"; n=0
for name in $(printf '%s\n' "${!TAG[@]}" | sort); do
  tag=${TAG[$name]}; base="https://github.com/facefusion/facefusion-assets/releases/download/models-$tag/$name"
  if [ -f "$DEST/$name.onnx" ] && [ -f "$DEST/$name.hash" ] && [ "$(crc32_of "$DEST/$name.onnx")" = "$(hash_of "$DEST/$name.hash")" ]; then echo "ok (already present) $name"; continue; fi
  for ext in hash onnx; do
    curl -sSL --fail -m 900 -o "$DEST/$name.$ext.part" "$base.$ext" || { echo "DOWNLOAD FAILED: $name.$ext"; rm -f "$DEST/$name.$ext.part"; exit 4; }
  done
  want=$(hash_of "$DEST/$name.hash.part"); have=$(crc32_of "$DEST/$name.onnx.part")
  if [ "$want" = "$have" ]; then mv "$DEST/$name.onnx.part" "$DEST/$name.onnx"; mv "$DEST/$name.hash.part" "$DEST/$name.hash"; echo "verified $name ($have)"
  else mv "$DEST/$name.onnx.part" "$DEST/$name.onnx.BAD"; mv "$DEST/$name.hash.part" "$DEST/$name.hash.BAD"; echo "CRC MISMATCH: $name (kept as .BAD)"; exit 5; fi
done
for name in $(printf '%s\n' "${!TAG[@]}" | sort); do
  printf '%s  %s.onnx\n' "$(sha256sum "$DEST/$name.onnx" | cut -d' ' -f1)" "$name" >> "$DEST/MANIFEST.sha256.new"
  printf '%s  %s.onnx\n' "$(hash_of "$DEST/$name.hash")" "$name" >> "$DEST/MANIFEST.crc.new"; n=$((n + 1))
done
mv "$DEST/MANIFEST.sha256.new" "$DEST/MANIFEST.sha256"; mv "$DEST/MANIFEST.crc.new" "$DEST/MANIFEST.crc"
printf 'FRESH manifests created %s on %s from the FaceFusion public releases; each model checked only against the .hash published in the same release (CRC32).\nNot an independent record of the models verified earlier on the PC.\n' "$(date -u +%Y-%m-%dT%H:%MZ)" "$(hostname)" > "$DEST/FRESH_MANIFEST_NOTE.txt"
echo "FRESH_MODELS_OK $n models and 2 new manifests in $DEST"
