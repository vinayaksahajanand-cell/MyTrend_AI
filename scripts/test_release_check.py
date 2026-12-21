"""Tests for scripts/release/release_check.py and build_worker_image.py. Builds tiny throw-away git repos; touches nothing else.
Run: py -3.12 -I scripts/test_release_check.py -v"""
import datetime
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts", "release"))
import build_worker_image as bw  # noqa: E402
import release_check as rc  # noqa: E402

DOCKERFILE = "FROM scratch\nCOPY worker/*.py /app/\nCOPY scripts/verify_swap.py /app/\n"
DOCKERIGNORE = "*\n!worker/*.py\n!scripts/verify_swap.py\n"


def sh(repo, *args):
    subprocess.run(["git", "-C", repo] + list(args), check=True, capture_output=True, text=True)


def put(repo, rel, text="x\n"):
    p = os.path.join(repo, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(text)


def make_repo(branch="release/test"):
    d = tempfile.mkdtemp(prefix="relchk_")
    sh(d, "init", "-q", "-b", branch)
    sh(d, "config", "user.email", "t@example.invalid")
    sh(d, "config", "user.name", "t")
    put(d, "infra/docker/Dockerfile.worker", DOCKERFILE)
    put(d, "infra/docker/Dockerfile.worker.dockerignore", DOCKERIGNORE)
    put(d, "worker/a.py")
    put(d, "scripts/verify_swap.py")
    put(d, "docs/FEATURE_FLAGS.md", "# flags\n")
    put(d, "infra/release/deny_paths.txt", "out/*\nquality_benchmarks/*\n*.env\n")
    put(d, "infra/release/known_tracked_media.txt", "")
    sh(d, "add", "-A")
    sh(d, "commit", "-q", "-m", "base")
    return d


def states(results, name):
    return [r[0] for r in results if r[1].startswith(name)]


class ReleaseCheckTests(unittest.TestCase):
    def test_clean_tree_passes_clean_and_inputs(self):
        d = make_repo()
        self.assertEqual(states(rc.check_clean(d), "R2"), [rc.PASS])
        self.assertEqual(states(rc.check_image_inputs(d, "HEAD"), "R3"), [rc.PASS])

    def test_untracked_copy_source_fails(self):                      # the exact repair.py / count_faces.py situation
        d = make_repo()
        put(d, "worker/repair.py")
        self.assertEqual(states(rc.check_clean(d), "R2"), [rc.FAIL])
        r = rc.check_image_inputs(d, "HEAD")
        self.assertIn(rc.FAIL, states(r, "R3"))
        self.assertIn("worker/repair.py", r[0][2])

    def test_modified_deploy_file_fails_but_docs_do_not(self):
        d = make_repo()
        put(d, "docs/FEATURE_FLAGS.md", "# changed\n")
        self.assertEqual(states(rc.check_clean(d), "R2"), [rc.PASS])
        put(d, "worker/a.py", "changed\n")
        self.assertEqual(states(rc.check_clean(d), "R2"), [rc.FAIL])

    def test_copy_source_not_allowed_by_dockerignore_fails(self):
        d = make_repo()
        put(d, "infra/docker/Dockerfile.worker", DOCKERFILE + "COPY scripts/count_faces.py /app/\n")
        put(d, "scripts/count_faces.py")
        sh(d, "add", "-A")
        sh(d, "commit", "-q", "-m", "x")
        r = rc.check_image_inputs(d, "HEAD")
        self.assertIn(rc.FAIL, states(r, "R3"))
        self.assertTrue(any("dockerignore" in x[2] for x in r))

    def test_star_does_not_cross_folders(self):                      # worker/*.py must not pick up worker/tests/x.py
        d = make_repo()
        put(d, "worker/tests/test_x.py")
        self.assertEqual(states(rc.check_image_inputs(d, "HEAD"), "R3"), [rc.PASS])
        put(d, "worker/new.py")
        self.assertIn(rc.FAIL, states(rc.check_image_inputs(d, "HEAD"), "R3"))

    def test_deny_path_in_tree_fails(self):
        d = make_repo()
        put(d, "quality_benchmarks/report.md")
        sh(d, "add", "-A")
        sh(d, "commit", "-q", "-m", "bench")
        self.assertEqual(states(rc.check_deny(d, "HEAD"), "R4"), [rc.FAIL])

    def test_gitkeep_and_example_env_are_allowed(self):
        d = make_repo()
        put(d, "out/.gitkeep", "")
        put(d, "web/.env.example", "A=1\n")
        sh(d, "add", "-A")
        sh(d, "commit", "-q", "-m", "ok")
        self.assertEqual(states(rc.check_deny(d, "HEAD"), "R4"), [rc.PASS])

    def test_new_media_fails_known_media_only_warns(self):
        d = make_repo()
        put(d, "templates/old.mp4", "v")
        put(d, "infra/release/known_tracked_media.txt", "templates/old.mp4\n")
        sh(d, "add", "-A")
        sh(d, "commit", "-q", "-m", "old")
        self.assertEqual(states(rc.check_media(d, "HEAD"), "R5"), [rc.WARN])
        put(d, "templates/new.mp4", "v")
        sh(d, "add", "-A")
        sh(d, "commit", "-q", "-m", "new")
        self.assertIn(rc.FAIL, states(rc.check_media(d, "HEAD"), "R5"))

    def test_product_assets_in_frontend_are_not_media_failures(self):
        d = make_repo()
        put(d, "frontend/public/hero.jpg", "v")
        sh(d, "add", "-A")
        sh(d, "commit", "-q", "-m", "asset")
        self.assertEqual(states(rc.check_media(d, "HEAD"), "R5"), [rc.PASS])

    def test_production_commit_must_be_contained(self):
        d = make_repo()
        prod = rc.git(d, "rev-parse", "HEAD").strip()
        put(d, "worker/b.py")
        sh(d, "add", "-A")
        sh(d, "commit", "-q", "-m", "next")
        self.assertEqual(states(rc.check_production(d, "HEAD", prod), "R8"), [rc.PASS])
        sh(d, "checkout", "-q", "-b", "other", prod)
        put(d, "worker/c.py")
        sh(d, "add", "-A")
        sh(d, "commit", "-q", "-m", "other")
        main_sha = rc.git(d, "rev-parse", "release/test").strip()
        self.assertEqual(states(rc.check_production(d, "HEAD", main_sha), "R8"), [rc.FAIL])

    def test_feature_branch_is_refused(self):
        d = make_repo(branch="feature/experiment")
        self.assertEqual(states(rc.check_ref(d, "HEAD")[0], "R1"), [rc.FAIL])
        self.assertEqual(states(rc.check_ref(d, "nope")[0], "R1"), [rc.FAIL])

    def test_the_ref_decides_not_the_checked_out_branch(self):       # checking release/stable from a feature worktree must work
        d = make_repo(branch="release/stable")
        sh(d, "checkout", "-q", "-b", "feature/work")
        self.assertEqual(states(rc.check_ref(d, "release/stable")[0], "R1"), [rc.PASS])
        self.assertEqual(states(rc.check_ref(d, "HEAD")[0], "R1"), [rc.FAIL])

    def test_image_tag_rules(self):
        sha = "ab12cd3" + "0" * 33
        self.assertEqual(states(rc.check_tag("20261221-ab12cd3", sha), "R9"), [rc.PASS])
        self.assertEqual(states(rc.check_tag("proud-nod-test-20261218b", sha), "R9"), [rc.FAIL])
        self.assertEqual(states(rc.check_tag("20261221-ffffff0", sha), "R9"), [rc.FAIL])
        self.assertEqual(states(rc.check_tag("20261221-ab12cd3-dirty", sha), "R9"), [rc.FAIL])

    def test_real_repo_defaults_are_off(self):                       # R7 on this very repository
        self.assertIn(states(rc.check_defaults(ROOT), "R7")[0], (rc.PASS, rc.WARN))
        self.assertNotIn(rc.FAIL, states(rc.check_defaults(ROOT), "R7"))

    def test_real_repo_every_setting_name_is_documented(self):
        self.assertEqual(states(rc.check_flags(ROOT), "R6"), [rc.PASS])


class BuildPlanTests(unittest.TestCase):
    DAY = datetime.date(2026, 12, 21)

    def test_clean_tree_gives_commit_tag_and_labels_without_push(self):
        d = make_repo()
        ok, lines, argv = bw.plan(d, today=self.DAY)
        self.assertTrue(ok)
        sha = rc.git(d, "rev-parse", "--short=7", "HEAD").strip()
        self.assertIn("mytrend-worker:20261221-" + sha, argv)
        self.assertTrue(any(a.startswith("org.opencontainers.image.revision=") for a in argv))
        self.assertNotIn("push", argv)
        self.assertEqual(argv[:2], ["docker", "build"])

    def test_dirty_tree_is_refused_unless_allowed(self):
        d = make_repo()
        put(d, "worker/repair.py")
        ok, lines, argv = bw.plan(d, today=self.DAY)
        self.assertFalse(ok)
        self.assertIsNone(argv)
        ok, lines, argv = bw.plan(d, allow_dirty=True, today=self.DAY)
        self.assertTrue(ok)
        self.assertTrue(any(a.endswith("-dirty") for a in argv))


if __name__ == "__main__":
    unittest.main()
