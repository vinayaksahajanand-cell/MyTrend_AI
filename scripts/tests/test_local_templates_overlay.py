"""Unit tests of scripts/local_templates_overlay.py with synthetic registries (no real template, no photo, no network)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import local_templates_overlay as ov  # noqa: E402


def entry(id, faces=None, active=None, sha="a" * 63 + "1", **kw):
    e = {"id": id, "file": id + ".mp4", "sha256": sha, "frames": 100, "fps": 25, "width": 720, "height": 1280, "mask": "box"}
    if faces: e["faces"] = faces
    if active is not None: e["active"] = active
    e.update(kw)
    return e


class TestEligibility(unittest.TestCase):
    def test_only_active_and_listed_entries_are_eligible(self):
        reg = {"templates": [entry("a"), entry("b", active=False), entry("c"), entry("d")]}
        cat = {"templates": {"a": {"title": "A"}, "b": {"title": "B"}, "d": {"title": "D", "listed": False}}}      # c has no catalog entry, d is unlisted, b is inactive
        self.assertEqual([e["id"] for e, _ in ov.eligible(reg, cat)], ["a"])


class TestMerge(unittest.TestCase):
    def test_a_file_level_restriction_is_carried_onto_every_entry_of_that_file(self):
        restricted = ({"_note": "Third-party footage: private technical testing only.", "templates": [entry("r1", note="plain note"), entry("r2")]}, {"templates": {"r1": {"title": "R1"}, "r2": {"title": "R2"}}})
        clean = ({"_note": "Own footage.", "templates": [entry("c1")]}, {"templates": {"c1": {"title": "C1"}}})
        reg, _cat, _ = ov.merge([("out/r", *restricted), ("web/data/dev", *clean)])
        by = {t["id"]: t for t in reg["templates"]}
        self.assertTrue(all(ov.RESTRICTED.search(by[i]["note"]) for i in ("r1", "r2")))               # the production review would still withhold them
        self.assertNotIn("note", by["c1"])                                                            # an unrestricted file is left alone

    def test_merges_sources_in_order_with_private_first_and_a_note_on_private_descriptions(self):
        dev = ({"templates": [entry("mock_solo_1")]}, {"templates": {"mock_solo_1": {"title": "Mock", "sort": 10}}})
        priv = ({"templates": [entry("real_solo_1"), entry("real_duo_1", faces=2)]},
                {"templates": {"real_solo_1": {"title": "Private test: solo", "description": "Private technical test only.", "sort": 20}, "real_duo_1": {"title": "Private test: duo", "slot_labels": ["Left", "Right"], "sort": 10}}})
        reg, cat, report = ov.merge([("web/data/dev (mock templates)", *dev), ("out/pod_session (private real templates)", *priv)])
        self.assertEqual([t["id"] for t in reg["templates"]], ["mock_solo_1", "real_solo_1", "real_duo_1"])
        self.assertEqual(list(cat["templates"]), ["real_duo_1", "real_solo_1", "mock_solo_1"])          # catalog sorted by the API's own `sort`: private (sort - 100) before mock
        self.assertTrue(cat["templates"]["real_solo_1"]["description"].endswith("(a sample clip)."))
        self.assertNotIn("Localhost overlay", cat["templates"]["mock_solo_1"].get("description", ""))      # the mock entry is not touched
        self.assertEqual(len(report), 2)

    def test_the_same_id_with_the_same_facts_is_merged_once_and_different_facts_stop_the_merge(self):
        a = ({"templates": [entry("x")]}, {"templates": {"x": {"title": "X"}}})
        same = ({"templates": [entry("x")]}, {"templates": {"x": {"title": "X again"}}})
        reg, cat, _ = ov.merge([("out/a", *a), ("out/b", *same)])
        self.assertEqual(len(reg["templates"]), 1); self.assertEqual(cat["templates"]["x"]["title"], "X")
        diff = ({"templates": [entry("x", sha="b" * 63 + "2")]}, {"templates": {"x": {"title": "X"}}})
        with self.assertRaises(ValueError):
            ov.merge([("out/a", *a), ("out/c", *diff)])

    def test_inactive_unlisted_and_catalog_less_entries_are_never_added(self):
        src = ({"templates": [entry("ok"), entry("off", active=False), entry("nocat")]}, {"templates": {"ok": {"title": "OK"}, "off": {"title": "Off"}}})
        reg, cat, report = ov.merge([("out/a", *src)])
        self.assertEqual([t["id"] for t in reg["templates"]], ["ok"]); self.assertEqual(list(cat["templates"]), ["ok"])
        self.assertEqual(report[0][3], ["off", "nocat"])                                                  # reported as not eligible


if __name__ == "__main__":
    unittest.main()
