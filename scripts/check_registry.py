#!/usr/bin/env python3
"""Read-only check of a template registry with the worker's OWN parser: names every entry the worker would refuse and why.
The worker's log only says `TemplateSyncError code=registry_invalid` (the reason is hidden on purpose); this prints it.

  python scripts/check_registry.py <registry.json> [--pin <sha256>] [--max-seconds 10|15]

--max-seconds: the template length limit of the worker IMAGE you run (images built before 2026-12-11 allow 10 s, newer ones 15 s; default 15).
--pin: the endpoint's TEMPLATES_REGISTRY_SHA256; the file's own hash is compared with it.
No network, nothing is written. Exit 0 = the worker accepts every entry, 1 = at least one problem, 2 = unreadable file or bad arguments."""
import argparse
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from worker.config import Limits  # noqa: E402
from worker.templates import TemplateRegistry  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("registry")
    ap.add_argument("--pin")
    ap.add_argument("--max-seconds", type=float, default=15.0)
    a = ap.parse_args(argv)
    try:
        raw = open(a.registry, "rb").read()
        doc = json.loads(raw.decode("utf-8"))
        entries = doc["templates"]
        if not isinstance(entries, list):
            raise TypeError("templates is not a list")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print("cannot read the registry: %s: %s" % (type(exc).__name__, exc))
        return 2
    sha = hashlib.sha256(raw).hexdigest()
    print("file sha256: " + sha)
    bad = 0
    if a.pin:
        ok = sha == a.pin.strip().lower()
        print("pin %s the file" % ("MATCHES" if ok else "does NOT match"))
        bad += 0 if ok else 1
    limits = Limits(max_template_seconds=a.max_seconds)
    seen = {}
    for i, e in enumerate(entries):
        name = e.get("id", "<entry %d>") if isinstance(e, dict) else "<entry %d>" % i
        try:
            TemplateRegistry.from_document({"templates": [e]}, os.getcwd(), limits)
            dur = float(e["frames"]) / float(e["fps"])
            print("  ok       %-30s %5.2f s  %sx%s  faces=%s" % (name, dur, e["width"], e["height"], e.get("faces", 1)))
        except (ValueError, KeyError, TypeError, AttributeError, ZeroDivisionError) as exc:
            bad += 1
            print("  REFUSED  %-30s %s: %s" % (name, type(exc).__name__, exc))
        if isinstance(e, dict) and "id" in e:
            if e["id"] in seen:
                bad += 1
                print("  REFUSED  %-30s duplicate id (entries %d and %d)" % (name, seen[e["id"]], i))
            seen.setdefault(e["id"], i)
    print("%d entries, %d problem(s) with --max-seconds %g. The worker refuses the WHOLE registry if any entry is refused." % (len(entries), bad, a.max_seconds))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
