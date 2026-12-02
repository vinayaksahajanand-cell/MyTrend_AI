#!/usr/bin/env bash
# Read-only list of the FaceFusion model files on the Pod, for the licence ledger. Changes nothing, deletes nothing.
# usage: model_manifest.sh            -> name, size in bytes, modification time, and the 8-byte .hash (CRC32) content
#        SHA=1 model_manifest.sh      -> additionally sha256 of every .onnx (about 2 GB of reading, roughly 10-20 s)
# Also warns if a model that is NOT part of the approved Session 6 scope is present on the disk.
D=${MODELS_DIR:-${FF:-/workspace/facefusion}/.assets/models}
if [ ! -d "$D" ]; then echo "NO MODEL DIRECTORY: $D"; exit 0; fi
echo "# file | bytes | mtime_utc | crc32_from_.hash | sha256"
for f in "$D"/*.onnx; do
  [ -f "$f" ] || continue
  b=$(basename "$f"); h=$(cat "${f%.onnx}.hash" 2>/dev/null | tr -d '\n')
  sz=$(stat -c%s "$f"); mt=$(date -u -d "@$(stat -c%Y "$f")" +%FT%TZ)
  if [ -n "$SHA" ]; then sh=$(sha256sum "$f" | cut -d' ' -f1); else sh=-; fi
  echo "$b | $sz | $mt | ${h:--} | $sh"
done
for pat in 'ghost_*' 'live_portrait*' 'hyperswap_1b*' 'hyperswap_1c*' 'xseg_2*' 'xseg_3*' 'inswapper*'; do
  for f in "$D"/$pat; do [ -e "$f" ] && echo "WARNING: not in the approved Session 6 scope but present on disk: $(basename "$f")"; done
done
exit 0
