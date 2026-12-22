#!/usr/bin/env python3
"""Checks the build context of the xseg_2 / xseg_3 model layer BEFORE `docker build` (offline, stdlib only, changes nothing).
    py -3.12 -I infra/docker/model-layer-xseg-many/verify_context.py
The two .onnx files are NOT in git (*.onnx is ignored on purpose): copy them into models/ from out/facefusion_quality_v7/models/ or from the official
releases named in README.md, then run this. Exit 0 = all four files and both manifests are exactly the recorded ones."""
import hashlib, os, sys, zlib

HERE = os.path.dirname(os.path.abspath(__file__))
EXPECT = {"xseg_2": ("cd9a0879eaf43841d765472cf1f8c330dbf9dcb03da0eace93e95f3bcc399042", "1cae7137", 70324286),
          "xseg_3": ("48ccd7e8541e159a5a754ec9e62df2f12065f7df8f9af842c1750342c6533559", "e99b694c", 70327709)}


def rows(name):
    with open(os.path.join(HERE, "manifests", name), encoding="utf-8") as fh:
        return {l.split()[1]: l.split()[0] for l in fh if len(l.split()) == 2}


def main():
    bad = []
    sha, crc = rows("MANIFEST.sha256"), rows("MANIFEST.crc")
    if len(sha) != 15 or len(crc) != 15:
        bad.append("manifests must have 15 rows (found %d / %d)" % (len(sha), len(crc)))
    for n, (want_sha, want_crc, size) in EXPECT.items():
        onnx, h = os.path.join(HERE, "models", n + ".onnx"), os.path.join(HERE, "models", n + ".hash")
        if not os.path.isfile(onnx):
            bad.append("%s.onnx is missing (copy it into models/, see README.md)" % n); continue
        with open(onnx, "rb") as fh:
            data = fh.read()
        got_sha, got_crc = hashlib.sha256(data).hexdigest(), "%08x" % (zlib.crc32(data) & 0xffffffff)
        if len(data) != size or got_sha != want_sha or got_crc != want_crc:
            bad.append("%s.onnx differs from the recorded file" % n)
        if not os.path.isfile(h):
            bad.append("%s.hash is missing or wrong" % n)
        else:
            with open(h, "rb") as fh:
                if fh.read().decode().strip() != want_crc:
                    bad.append("%s.hash is missing or wrong" % n)
        if sha.get(n + ".onnx") != want_sha or crc.get(n + ".onnx") != want_crc:
            bad.append("manifest row for %s does not match" % n)
    print("\n".join(("FAIL " + b) for b in bad) if bad else "OK: xseg_2 and xseg_3 and the 15-row manifests match the recorded values")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
