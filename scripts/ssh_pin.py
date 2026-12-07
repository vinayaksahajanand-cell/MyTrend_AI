"""Owner tool (offline, reads one local PUBLIC key file, contacts nothing): turns the Pod's ssh-ed25519 host PUBLIC key into the three policy fields to pin.

  py -3.12 scripts/ssh_pin.py --public-key-file ssh_host_ed25519_key.pub

Get the public key from the Pod yourself (for example in the RunPod web terminal: `cat /etc/ssh/ssh_host_ed25519_key.pub`, and `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` to compare the
fingerprint it prints with the one this tool prints). Never paste or save a PRIVATE key anywhere: this tool refuses a file that looks like one.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from worker import ssh_pin  # noqa: E402


def main(argv=None, out=None) -> int:
    out = out or sys.stdout
    ap = argparse.ArgumentParser(description="Compute the SSH host key pin for the lifecycle policy (offline).")
    ap.add_argument("--public-key-file", required=True)
    try:
        a = ap.parse_args(argv)
    except SystemExit:
        return 2
    try:
        with open(a.public_key_file, "r", encoding="utf-8", errors="replace") as fh:
            text = fh.read(4096)
    except OSError:
        print("cannot read the file", file=out); return 1
    if "PRIVATE KEY" in text:
        print("refused: this looks like a PRIVATE key. Only the .pub file is needed; do not keep or share the private one.", file=out); return 2
    try:
        kt, pub = ssh_pin.parse_public_line(text.splitlines()[0] if text.strip() else "")
    except ssh_pin.PinError as e:
        print("refused: %s" % e, file=out); return 1
    fp = ssh_pin.fingerprint(pub)
    print("fingerprint: %s" % fp, file=out)
    print("Compare it with `ssh-keygen -lf` on the Pod. Policy fields to add:", file=out)
    print(json.dumps({"ssh_host_key_type": kt, "ssh_host_key_public": pub, "ssh_host_key_fingerprint": fp}, indent=2), file=out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
