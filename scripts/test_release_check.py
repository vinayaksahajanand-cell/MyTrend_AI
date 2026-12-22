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


def read_text(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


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
    NOW = datetime.datetime(2026, 12, 21, 10, 0, 0, tzinfo=datetime.timezone.utc)

    def plan(self, d, **kw):
        kw.setdefault("today", self.DAY)
        kw.setdefault("now", self.NOW)
        return bw.plan(d, **kw)

    def repo_with_models(self):
        d = make_repo()
        put(d, "infra_models/facefusion-3.9.2/2dfan4.onnx", "x")                      # the probe file (git-ignored in the real repository)
        return d

    def test_three_stages_with_required_build_args_and_no_push(self):
        d = self.repo_with_models()
        ok, lines, steps = self.plan(d)
        self.assertTrue(ok)
        sha = rc.git(d, "rev-parse", "--short=7", "HEAD").strip()
        full = rc.git(d, "rev-parse", "HEAD").strip()
        T = "mytrend-worker:20261221-" + sha
        self.assertEqual([s["name"] for s in steps], ["code", "models", "many"])
        self.assertEqual([s["tag"] for s in steps], [T + "-code", T + "-models13", T])       # the deployable image is the plain tag
        code = steps[0]["argv"]
        for want in ("BASE=" + bw.BASE_IMAGE, "INSTALL_RUNPOD=1", "RUNPOD_VERSION=" + bw.RUNPOD_VERSION, "PSYCOPG_VERSION=" + bw.PSYCOPG_VERSION):
            self.assertIn(want, code)
        self.assertIn("@sha256:", bw.BASE_IMAGE)                                              # pinned by digest, never a floating tag
        self.assertIn("WORKER_IMAGE=" + T + "-code", steps[1]["argv"])
        self.assertIn("WORKER_IMAGE=" + T + "-models13", steps[2]["argv"])
        for s in steps:
            self.assertEqual(s["argv"][:2], ["docker", "build"])
            self.assertIn("org.opencontainers.image.revision=" + full, s["argv"])
            self.assertNotIn("push", s["argv"])
            self.assertNotIn("--push", s["argv"])
        self.assertTrue(steps[1]["argv"][-1].replace("\\", "/").endswith(os.path.basename(d)))   # context = the folder that holds infra_models

    def test_code_build_args_are_all_declared_in_the_real_dockerfile(self):                # guards against drift between script and Dockerfile
        declared = set()
        for line in read_text(os.path.join(ROOT, "infra/docker/Dockerfile.worker")).splitlines():
            if line.startswith("ARG "):
                declared.add(line[4:].split("=")[0].strip())
        d = make_repo()
        ok, _, steps = self.plan(d, stages=("code",))
        used = {a.split("=")[0] for i, a in enumerate(steps[0]["argv"]) if i and steps[0]["argv"][i - 1] == "--build-arg"}
        self.assertTrue(used <= declared, used - declared)
        required = {"BASE", "INSTALL_RUNPOD", "RUNPOD_VERSION"}
        self.assertTrue(required <= used)

    def test_stage_selection(self):
        d = make_repo()
        ok, _, steps = self.plan(d, stages=("code",))
        self.assertEqual([s["name"] for s in steps], ["code"])
        ok, lines, steps = self.plan(d, stages=("models",))                                    # no infra_models anywhere -> refused, not guessed
        self.assertFalse(ok)
        self.assertTrue(any("verified models were not found" in l for l in lines))
        ok, _, steps = self.plan(self.repo_with_models(), stages=("models", "many"))
        self.assertEqual([s["name"] for s in steps], ["models", "many"])

    def test_dirty_tree_is_refused_unless_allowed(self):
        d = self.repo_with_models()
        put(d, "worker/repair.py")
        ok, lines, steps = self.plan(d)
        self.assertFalse(ok)
        self.assertIsNone(steps)
        ok, lines, steps = self.plan(d, allow_dirty=True)
        self.assertTrue(ok)
        self.assertTrue(all(s["tag"].endswith("-dirty") or "-dirty-" in s["tag"] for s in steps), [s["tag"] for s in steps])

    def test_an_existing_tag_is_never_overwritten(self):
        d = self.repo_with_models()
        old_repo, old_exists, old_call = rc.REPO, bw.image_exists, bw.subprocess.call
        rc.REPO = d
        bw.image_exists = lambda tag: True
        bw.subprocess.call = lambda *a, **k: self.fail("docker build must not run when a tag already exists")
        try:
            self.assertEqual(bw.main(["--stage", "code", "--run"]), 1)
        finally:
            rc.REPO, bw.image_exists, bw.subprocess.call = old_repo, old_exists, old_call

    def test_a_stage_whose_input_image_is_missing_is_refused(self):
        d = self.repo_with_models()
        old_repo, old_exists, old_call = rc.REPO, bw.image_exists, bw.subprocess.call
        rc.REPO = d
        bw.image_exists = lambda tag: False                                                    # the code image does not exist, and stage code is not selected
        bw.subprocess.call = lambda *a, **k: self.fail("docker build must not run")
        try:
            self.assertEqual(bw.main(["--stage", "models", "--run"]), 1)
        finally:
            rc.REPO, bw.image_exists, bw.subprocess.call = old_repo, old_exists, old_call

    def test_xseg_files_must_match_the_recorded_hashes(self):
        d = make_repo()
        layer = os.path.join(d, bw.LAYER_DIR)
        src = os.path.join(ROOT, bw.LAYER_DIR)
        for rel in ("verify_context.py", "manifests/MANIFEST.sha256", "manifests/MANIFEST.crc", "models/xseg_2.hash", "models/xseg_3.hash"):
            put(d, bw.LAYER_DIR + "/" + rel, read_text(os.path.join(src, rel)))
        ok, msg = bw.prepare_xseg(d, None, run=True)                                           # nothing to copy from
        self.assertFalse(ok)
        self.assertIn("missing", msg)
        put(d, "out/facefusion_quality_v7/models/xseg_2.onnx", "not the real model")
        put(d, "out/facefusion_quality_v7/models/xseg_3.onnx", "not the real model")
        ok, msg = bw.prepare_xseg(d, None, run=False)                                          # dry run: reports, copies nothing
        self.assertTrue(ok)
        self.assertFalse(os.path.exists(os.path.join(layer, "models", "xseg_2.onnx")))
        ok, msg = bw.prepare_xseg(d, None, run=True)                                           # copied, then the hash check refuses the fake files
        self.assertFalse(ok)

    def test_image_test_command_matches_the_stages(self):
        d = self.repo_with_models()
        _, _, steps = self.plan(d)
        cmd = bw.test_command(d, steps)
        self.assertEqual(cmd[cmd.index("--models") + 1], "15")
        self.assertEqual(cmd[cmd.index("--image") + 1], steps[-1]["tag"])
        self.assertEqual(cmd[cmd.index("--base-image") + 1], steps[0]["tag"])
        _, _, steps = self.plan(d, stages=("code", "models"))
        self.assertEqual(bw.test_command(d, steps)[bw.test_command(d, steps).index("--models") + 1], "13")


if __name__ == "__main__":
    unittest.main()
