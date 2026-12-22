#!/usr/bin/env python
"""Local startup test of the worker image (Gate 2B-local). CPU only, no GPU, no network use by the tests, no RunPod, nothing uploaded.
Needs a running local Docker daemon and an image built with:  docker build -f infra/docker/Dockerfile.worker -t mytrend-worker:localtest .
usage: py -3.12 -I scripts/test_worker_image.py [--image mytrend-worker:localtest] [--prod --runpod-version 2.2.1] [--baked --base-image mytrend-worker:prodbase-local] [--templates-storage] [--bootstrap] [--postgres]
--prod = the production-base image (real runpod SDK in /opt/workerenv, FaceFusion venv present): replaces the "runpod missing" check with real-SDK checks.
--baked = the image with the 13 models baked in (needs --prod; --models 15 for the image with the xseg_2 / xseg_3 layer, see infra/docker/model-layer-xseg-many/README.md): checks the in-image model hashes, the real health check on the baked models, tamper detection,
that templates are NOT inside, and that the FaceFusion baseline fingerprint equals the one of --base-image.
--templates-storage (needs --baked): the start-up template fetch from a LOCAL-FOLDER storage mounted into the container (TEMPLATES_SOURCE=storage): success, one corrupted
template, nothing usable, missing registry, warm cache, the real SDK local mode. Templates never enter the image.
--bootstrap: the TEST-ONLY bootstrap action (ENABLE_TEST_SUBMIT) inside the container: off by default, every guard refuses, the allowlisted photo creates the row and runs
the job lifecycle up to the real ffmpeg decode check (a synthetic, non-decodable photo, so no GPU and no FaceFusion render is needed).
--postgres (needs --prod, the image with the psycopg driver): STORE_BACKEND=postgres against a THROWAWAY postgres:16-alpine container on an INTERNAL docker network (no internet),
the migration applied as the admin, the worker connecting as the least-privilege role: health, job lifecycle, shared state across separate containers (duplicate event,
recovery of a dead worker's job by a fresh container), and secret hygiene. The database and the network are always removed.
Every container runs with --network none (except the --postgres ones, which are on the internal network): nothing can reach the internet, RunPod included.
Fixtures are SYNTHETIC (dummy bytes named like the models, a dummy template file) in a temp folder that is mounted read-only and deleted afterwards.
Checks: image content (no selfies/templates/models/keys), health with a good model set, health with a corrupted model, missing configuration is generic,
`event` plumbing, the missing-`runpod` message, and that SIGTERM from `docker stop` reaches the worker as PID 1 and triggers the clean shutdown."""
import argparse, hashlib, json, os, secrets, shutil, subprocess, sys, tempfile, time, zlib

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from worker.models import BASE_REQUIRED, OCCLUSION_REQUIRED  # noqa: E402

RESULTS = []
BASE_IMAGE_FILES = ("./boot.sh", "./fetch_models.sh", "./selfcheck.sh", "./pip-freeze.txt")   # shipped by the pinned FaceFusion runtime base image itself


def check(name, ok, detail=""):
    RESULTS.append(ok)
    print(("PASS  " if ok else "FAIL  ") + name + ("" if ok else "   <- " + str(detail)[:300]))


def docker(*args, timeout=120):
    p = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout, p.stderr


def make_fixtures(root, corrupt=None):
    models = os.path.join(root, "models"); tpl_root = os.path.join(root, "templates"); os.makedirs(models); os.makedirs(tpl_root)
    sha_lines, crc_lines = [], []
    for name in list(BASE_REQUIRED) + list(OCCLUSION_REQUIRED):
        data = ("dummy-model-" + name).encode() * 100
        sha = hashlib.sha256(data).hexdigest(); crc = "%08x" % (zlib.crc32(data) & 0xFFFFFFFF)
        sha_lines.append("%s  %s.onnx" % (sha, name)); crc_lines.append("%s  %s.onnx" % (crc, name))
        with open(os.path.join(models, name + ".onnx"), "wb") as fh:
            fh.write(data if name != corrupt else data + b"x")                    # one wrong byte appended: SHA-256 no longer matches the manifest
        with open(os.path.join(models, name + ".hash"), "w") as fh:
            fh.write(crc)
    with open(os.path.join(root, "MANIFEST.sha256"), "w") as fh:
        fh.write("\n".join(sha_lines) + "\n")
    with open(os.path.join(root, "MANIFEST.crc"), "w") as fh:
        fh.write("\n".join(crc_lines) + "\n")
    tdata = b"dummy-template-bytes" * 50
    with open(os.path.join(tpl_root, "t1.mp4"), "wb") as fh:
        fh.write(tdata)
    with open(os.path.join(root, "templates.json"), "w") as fh:
        json.dump({"templates": [{"id": "t1", "file": "t1.mp4", "sha256": hashlib.sha256(tdata).hexdigest(), "frames": 100, "fps": 25, "width": 720, "height": 1280, "mask": "occlusion"}]}, fh)
    fake = os.path.join(root, "fakepkg", "runpod"); os.makedirs(fake)
    with open(os.path.join(fake, "__init__.py"), "w") as fh:                       # a FAKE SDK: blocks until the worker's shutdown event is set (nothing from RunPod)
        fh.write("import sys\nfrom types import SimpleNamespace\n\ndef _start(cfg):\n    rt = cfg['handler'].__globals__['get_runtime']()   # the handler's own module, like the real SDK\n"
                 "    print('FAKE_SDK_READY', flush=True)\n    rt.shutdown.wait(60)\n    print('SHUTDOWN_SEEN' if rt.shutdown.is_set() else 'NO_SHUTDOWN', flush=True)\n\n"
                 "serverless = SimpleNamespace(start=_start, progress_update=lambda e, t: None)\n")


def envargs(fix="/fixture"):
    e = {"MODELS_DIR": fix + "/models", "MODEL_MANIFEST_SHA": fix + "/MANIFEST.sha256", "MODEL_MANIFEST_CRC": fix + "/MANIFEST.crc",
         "TEMPLATES_JSON": fix + "/templates.json", "TEMPLATES_ROOT": fix + "/templates"}
    out = []
    for k, v in e.items():
        out += ["-e", "%s=%s" % (k, v)]
    return out


def run(image, mount, cmd, extra=(), timeout=120):
    return docker("run", "--rm", "--network", "none", "-v", mount + ":/fixture:ro", *envargs(), *extra, image, *cmd, timeout=timeout)


def main(argv):
    ap = argparse.ArgumentParser(); ap.add_argument("--image", default="mytrend-worker:localtest"); ap.add_argument("--prod", action="store_true"); ap.add_argument("--baked", action="store_true"); ap.add_argument("--models", type=int, default=13, help="how many models the --baked image holds (13 = the verified set; 15 = with the xseg_2 / xseg_3 layer)"); ap.add_argument("--templates-storage", action="store_true"); ap.add_argument("--bootstrap", action="store_true"); ap.add_argument("--postgres", action="store_true"); ap.add_argument("--base-image", default="mytrend-worker:prodbase-local"); ap.add_argument("--runpod-version", default="2.2.1"); a = ap.parse_args(argv)
    rc, out, err = docker("image", "inspect", a.image, "--format", "{{.Id}}")
    if rc != 0:
        print("image %s not found; build it first (see the docstring)" % a.image); return 2
    good = tempfile.mkdtemp(prefix="wk_img_good_"); bad = tempfile.mkdtemp(prefix="wk_img_bad_")
    try:
        make_fixtures(good); make_fixtures(bad, corrupt="xseg_1")
        # 1. image content
        rc, out, _ = docker("run", "--rm", "--network", "none", "--entrypoint", "sh", a.image, "-c", "cd /opt/mytrend && find . -type f | sort; ls /opt/facefusion 2>&1 | head -1")
        files = [l for l in out.splitlines() if l.startswith("./")]
        allowed = lambda f: f.startswith("./worker/") and f.endswith(".py") or f in ("./verify_swap.py", "./count_faces.py", "./worker_boot.sh") or (a.prod and f in BASE_IMAGE_FILES) or (a.baked and f in ("./models/MANIFEST.sha256", "./models/MANIFEST.crc"))
        check("image holds only the worker code, verify_swap.py and the boot script", rc == 0 and files and all(allowed(f) for f in files), files)
        check("image has no tests, selfies, templates, models or env files", not any(w in out for w in ("test_", "selfie", ".mp4", ".onnx", ".env", "tests/")), out[:200])
        rc, out, _ = docker("run", "--rm", "--network", "none", "--entrypoint", "sh", a.image, "-c", "head -c 2 /opt/mytrend/worker_boot.sh | od -c | head -1; test -x /opt/mytrend/worker_boot.sh && echo EXEC; grep -c $(printf '\\r') /opt/mytrend/worker_boot.sh")
        check("boot script is executable and has no CRLF", "EXEC" in out and out.strip().endswith("0"), out)
        # 2. health, good model set
        rc, out, err = run(a.image, good, ["health"]); j = json.loads(out.strip().splitlines()[-1]) if out.strip() else {}
        check("health: exit 0, ok, 1 template, %d models checked" % (len(BASE_REQUIRED) + 1), rc == 0 and j.get("ok") is True and j.get("templates") == 1 and j.get("models_checked") == len(BASE_REQUIRED) + 1, (rc, out, err[-200:]))
        # 3. health, corrupted model
        rc, out, err = run(a.image, bad, ["health"]); j = json.loads(out.strip().splitlines()[-1]) if out.strip() else {}
        check("health with a corrupted model: exit 3, ok false, only the model name", rc == 3 and j.get("ok") is False and j.get("problems") == ["xseg_1"], (rc, out))
        # 4. missing configuration (default paths do not exist) -> generic error, no paths
        rc, out, err = docker("run", "--rm", "--network", "none", a.image, "health")
        check("health without configuration: exit 3, generic error, no path in output", rc == 3 and json.loads(out) == {"error": "internal_error"} and "/opt" not in out + err.replace("{", ""), (rc, out, err[-200:]))
        # 5. event plumbing: unknown job -> job_not_found (JobStore/SQLite and storage work inside the container)
        ev = os.path.join(good, "event.json")
        with open(ev, "w") as fh:
            json.dump({"input": {"job_id": "a" * 24}}, fh)
        rc, out, err = run(a.image, good, ["event", "/fixture/event.json"])
        check("event mode: unknown job -> job_not_found, exit 3", rc == 3 and json.loads(out) == {"error": "job_not_found"}, (rc, out, err[-200:]))
        rc, out, err = run(a.image, good, ["event", "/fixture/missing.json"])
        check("event mode: missing file -> invalid_input, exit 2", rc == 2 and json.loads(out) == {"error": "invalid_input"}, (rc, out))
        if not a.prod:
            # 6. default command (serve) without the runpod package
            rc, out, err = run(a.image, good, [])
            check("default `serve` without the runpod package: clear message, exit 4, no traceback", rc == 4 and json.loads(out.strip().splitlines()[-1]) == {"error": "runpod_package_missing"} and "Traceback" not in err, (rc, out, err[-200:]))
        else:
            # 6p. the REAL SDK (no network). Without endpoint settings it runs in its local test mode: it reads test_input.json and runs OUR handler once.
            rc, out, err = docker("run", "--rm", "--network", "none", "--entrypoint", "/opt/workerenv/bin/python", a.image, "-c", "import runpod; print(runpod.__version__, hasattr(runpod.serverless, 'start'), hasattr(runpod.serverless, 'progress_update'))")
            check("real SDK imports: version %s, serverless.start and progress_update present" % a.runpod_version, rc == 0 and out.split() == [a.runpod_version, "True", "True"], (rc, out, err[-200:]))
            rc, out, err = docker("run", "--rm", "--network", "none", "--entrypoint", "bash", a.image, "-c", "export LC_ALL=C; /opt/ffenv/bin/pip freeze 2>/dev/null | sort > /tmp/n; sort /opt/mytrend/pip-freeze.txt > /tmp/b; cmp -s /tmp/b /tmp/n && echo SAME || diff /tmp/b /tmp/n | head -5")
            check("FaceFusion venv /opt/ffenv is identical to the baseline pip-freeze", out.strip() == "SAME", out)
            for label, event, want in (("health", {"input": {"action": "health"}}, "'ok': True"), ("unknown job", {"input": {"job_id": "a" * 24}}, "failed with error: job_not_found")):
                with open(os.path.join(good, "test_input.json"), "w") as fh:
                    json.dump(event, fh)
                rc, out, err = run(a.image, good, ["serve"], extra=["-v", os.path.join(good, "test_input.json") + ":/opt/mytrend/test_input.json:ro"])
                check("real SDK local mode runs our handler: %s" % label, want in out + err and "Traceback" not in out + err, (rc, (out + err)[-300:]))
        if a.baked:
            M = "/opt/facefusion/.assets/models"
            rc, out, err = docker("run", "--rm", "--network", "none", "--entrypoint", "bash", a.image, "-c", "cd %s && sha256sum -c /opt/mytrend/models/MANIFEST.sha256 2>&1 | grep -c ': OK$'; ls | wc -l; ls | grep -c -v -e '[.]onnx$' -e '[.]hash$'; ls /opt/mytrend/models | tr '\n' ' '" % M)
            parts = out.split()
            check("baked: %d of %d models match the manifest SHA-256, %d files (%d .onnx + %d .hash), nothing else" % (a.models, a.models, 2 * a.models, a.models, a.models), rc == 0 and parts[:3] == [str(a.models), str(2 * a.models), "0"] and "MANIFEST.crc" in out and "MANIFEST.sha256" in out, (rc, out, err[-200:]))
            tpl_only = ["-e", "TEMPLATES_JSON=/fixture/templates.json", "-e", "TEMPLATES_ROOT=/fixture/templates"]
            rc, out, err = docker("run", "--rm", "--network", "none", "-v", good + ":/fixture:ro", *tpl_only, a.image, "health")
            j = json.loads(out.strip().splitlines()[-1]) if out.strip() else {}
            ort = j.get("onnxruntime") or {}
            check("baked: health shows the GPU (null on this PC: no NVIDIA GPU) and ONNX Runtime from the FaceFusion venv; CUDA is available but NOT active here",
                  j.get("gpu") is None and bool(ort.get("version")) and "CUDAExecutionProvider" in ort.get("available_providers", []) and ort.get("active_providers") == ["CPUExecutionProvider"] and ort.get("cuda_active") is False, (out, err[-200:]))
            check("baked: real health check on the baked models (default paths): ok, 10 required models verified, templates from outside", rc == 0 and j.get("ok") is True and j.get("models_checked") == 10 and j.get("templates") == 1, (rc, out, err[-200:]))
            rc, out, err = docker("run", "--rm", "--network", "none", "-v", good + ":/fixture:ro", *tpl_only, "--entrypoint", "bash", a.image, "-c", "printf x >> %s/xseg_1.onnx; /opt/mytrend/worker_boot.sh health; echo EXIT=$?" % M)
            check("baked: a tampered model is detected by the preflight (health ok=false, only the model name)", '"ok": false' in out and '"problems": ["xseg_1"]' in out and "EXIT=3" in out, out[-300:])
            rc, out, err = docker("run", "--rm", "--network", "none", "--entrypoint", "bash", a.image, "-c", "find / -xdev -not -path '/proc/*' -not -path '/usr/*' -not -path '/opt/ffenv/*' -type f | grep -E '[.]mp4$|templates.*[.]json$|selfie|/[.]env$' | head -3; ls /opt/mytrend")
            check("baked: no templates, selfies or env files inside the image (templates stay external)", rc == 0 and ".mp4" not in out and "templates" not in out.replace("worker_boot", "") and "selfie" not in out, out)
            fp = ("cd /opt/facefusion && echo HEAD $(git rev-parse HEAD) && echo STATUS[$(git status --porcelain | tr '\n' ';')] && echo FREEZE $(LC_ALL=C /opt/ffenv/bin/pip freeze | sort | sha256sum | cut -c1-16)"
                  " && echo CODE $(git ls-files | LC_ALL=C sort | xargs sha256sum | sha256sum | cut -c1-16)")
            r1 = docker("run", "--rm", "--network", "none", "--entrypoint", "bash", a.image, "-c", fp); r0 = docker("run", "--rm", "--network", "none", "--entrypoint", "bash", a.base_image, "-c", fp)
            check("baked: FaceFusion baseline (commit, git status, ffenv packages, all tracked code) identical to %s" % a.base_image, r1[0] == 0 and r1[1] == r0[1] and "STATUS[]" in r1[1] and "HEAD decc6c9d" in r1[1], (r1[1], r0[1]))
        if a.templates_storage:
            def mk_storage(root, corrupt=None, drop=None, no_registry=False):
                sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
                from worker.storage import LocalStorage
                st = LocalStorage(root)
                dA, dB = b"synthetic-template-A" * 200, b"synthetic-template-B" * 200
                ents = [{"id": n, "file": n + ".mp4", "sha256": hashlib.sha256(d).hexdigest(), "frames": 100, "fps": 25, "width": 720, "height": 1280, "mask": "occlusion" if n == "tpl_a" else "box"} for n, d in (("tpl_a", dA), ("tpl_b", dB))]
                if not no_registry:
                    st.put_bytes("templates/registry.json", json.dumps({"templates": ents}).encode())
                for n, d in (("tpl_a", dA), ("tpl_b", dB)):
                    if n == drop:
                        continue
                    st.put_bytes("templates/%s.mp4" % n, b"CORRUPTED" if n == corrupt else d)
            tenv = ["-e", "TEMPLATES_SOURCE=storage", "-e", "LOCAL_STORAGE_DIR=/storage", "-e", "TEMPLATES_CACHE_DIR=/tmp/mytrend/templates"]

            def health_in(storage_dir, cmd="/opt/mytrend/worker_boot.sh health", n=1):
                rc, out, err = docker("run", "--rm", "--network", "none", "-v", storage_dir + ":/storage", *tenv, "--entrypoint", "bash", a.image, "-c", "; ".join([cmd] * n + ["echo EXIT=$?"]))
                lines = [l for l in out.splitlines() if l.startswith("{")]
                return rc, [json.loads(l) for l in lines], out, err
            sdir = tempfile.mkdtemp(prefix="wk_stor_ok_"); mk_storage(sdir)
            try:
                rc, js, out, err = health_in(sdir)
                j = js[0] if js else {}
                check("templates from storage: health ok, 2 templates downloaded and verified, 10 models, nothing in the image", j.get("ok") is True and j.get("templates") == 2 and j.get("template_sync", {}).get("downloaded") == 2 and j.get("models_checked") == 10 and "EXIT=0" in out, (rc, out, err[-200:]))
                rc, js, out, err = health_in(sdir, n=2)
                check("templates from storage: a warm second start in the same container downloads nothing (cached, hash re-checked)", len(js) == 2 and js[1]["template_sync"]["cached"] == 2 and js[1]["template_sync"]["downloaded"] == 0, (out, err[-200:]))
                with open(os.path.join(sdir, "..", "ev-" + os.path.basename(sdir) + ".json"), "w") as fh:
                    json.dump({"input": {"action": "health"}}, fh)
                evp = os.path.join(sdir, "..", "ev-" + os.path.basename(sdir) + ".json")
                rc, out, err = docker("run", "--rm", "--network", "none", "-v", sdir + ":/storage", "-v", os.path.abspath(evp) + ":/opt/mytrend/test_input.json:ro", *tenv, a.image, "serve")
                check("templates from storage: the real SDK local mode starts the worker and answers health with the template summary", "'template_sync'" in out + err and "'ok': True" in out + err and "Traceback" not in out + err, (rc, (out + err)[-300:]))
                os.remove(evp)
            finally:
                shutil.rmtree(sdir, ignore_errors=True)
            for label, kw, want in (("one corrupted template is excluded, the other still serves", {"corrupt": "tpl_b"}, ("ok", 1, {"tpl_b": "hash_mismatch"})),
                                    ("one missing template file is excluded, the other still serves", {"drop": "tpl_a"}, ("ok", 1, {"tpl_a": "file_missing"}))):
                sdir = tempfile.mkdtemp(prefix="wk_stor_bad_"); mk_storage(sdir, **kw)
                try:
                    rc, js, out, err = health_in(sdir)
                    j = js[0] if js else {}
                    check("templates from storage: " + label, j.get("ok") is True and j.get("templates") == want[1] and j.get("template_sync", {}).get("unavailable") == want[2], (out, err[-200:]))
                finally:
                    shutil.rmtree(sdir, ignore_errors=True)
            sdir = tempfile.mkdtemp(prefix="wk_stor_none_"); mk_storage(sdir, corrupt="tpl_b", drop="tpl_a")
            try:
                rc, js, out, err = health_in(sdir)
                check("templates from storage: nothing usable -> health refuses (exit 3, generic error)", js == [{"error": "internal_error"}] and "EXIT=3" in out, out)
                rc, out, err = docker("run", "--rm", "--network", "none", "-v", sdir + ":/storage", *tenv, a.image, "serve")
                check("templates from storage: nothing usable -> serve fails at start-up with one clean line, exit 4, no traceback, no paths", rc == 4 and out.strip().splitlines()[-1] == '{"error": "start_failed"}' and "Traceback" not in out + err and "/storage" not in out, (rc, out, err[-200:]))
            finally:
                shutil.rmtree(sdir, ignore_errors=True)
            sdir = tempfile.mkdtemp(prefix="wk_stor_noreg_"); mk_storage(sdir, no_registry=True)
            try:
                rc, js, out, err = health_in(sdir)
                check("templates from storage: registry missing -> health refuses (exit 3, generic error)", js == [{"error": "internal_error"}] and "EXIT=3" in out, out)
            finally:
                shutil.rmtree(sdir, ignore_errors=True)
        if a.bootstrap:
            from worker.storage import LocalStorage
            from worker.tests.helpers import make_jpeg
            jid = "ab" * 12
            photo = make_jpeg(800, 1000, seed=3)                       # SYNTHETIC bytes: structurally a JPEG, not decodable (no real face data anywhere)
            sha = hashlib.sha256(photo).hexdigest()
            key = "uploads/%s.jpg" % jid

            def boot(flags, **over):
                inp = {"action": "test_submit", "job_id": jid, "template_id": "t1", "input_key": key, "age_confirmed": True}
                inp.update(over)
                evp = os.path.join(good, "ev_boot.json")
                with open(evp, "w") as fh:
                    json.dump({"input": inp}, fh)
                st = tempfile.mkdtemp(prefix="wk_boot_")
                LocalStorage(st).put_bytes(key, photo)
                try:
                    envs = ["-e", "LOCAL_STORAGE_DIR=/storage", "-e", "JOB_TIMEOUT_S=60"] + [x for k, v in flags.items() for x in ("-e", "%s=%s" % (k, v))]
                    rc, out, err = run(a.image, good, ["event", "/fixture/ev_boot.json"], extra=["-v", st + ":/storage"] + envs)
                    left = sorted(os.listdir(os.path.join(st, "uploads")))
                finally:
                    shutil.rmtree(st, ignore_errors=True)
                last = [l for l in out.splitlines() if l.startswith("{")]
                return rc, (json.loads(last[-1]) if last else None), left, err
            on = {"ENABLE_TEST_SUBMIT": "1", "TEST_SUBMIT_ALLOWED_SHA256": sha}
            rc, j, left, err = boot({})
            check("bootstrap: OFF by default, the action does not exist (invalid_input), the photo is untouched", rc == 3 and j == {"error": "invalid_input"} and left == [jid + ".jpg"], (rc, j, left, err[-200:]))
            rc, j, left, err = boot({"ENABLE_TEST_SUBMIT": "0"})
            check("bootstrap: ENABLE_TEST_SUBMIT=0 is off too", rc == 3 and j == {"error": "invalid_input"}, (rc, j))
            rc, j, left, err = boot({"ENABLE_TEST_SUBMIT": "1"})
            check("bootstrap: flag on WITHOUT an allowlist: the worker refuses to start (generic error, exit 3)", rc == 3 and j == {"error": "internal_error"}, (rc, j, err[-200:]))
            rc, j, left, err = boot({"ENABLE_TEST_SUBMIT": "true", "TEST_SUBMIT_ALLOWED_SHA256": sha})
            check("bootstrap: a typo like ENABLE_TEST_SUBMIT=true is a start error, not silently on or off", rc == 3 and j == {"error": "internal_error"}, (rc, j))
            rc, j, left, err = boot({"ENABLE_TEST_SUBMIT": "1", "TEST_SUBMIT_ALLOWED_SHA256": "0" * 64})
            check("bootstrap: photo not on the hash allowlist -> test_submit_refused, nothing created or rendered", rc == 3 and j == {"error": "test_submit_refused"} and left == [jid + ".jpg"], (rc, j, left))
            rc, j, left, err = boot(on, age_confirmed=False)
            check("bootstrap: age_confirmed false -> refused (the 18+ gate is kept)", rc == 3 and j == {"error": "test_submit_refused"}, (rc, j))
            rc, j, left, err = boot(on, input_key="uploads/%s.jpg" % ("cd" * 12))
            check("bootstrap: an input_key of another job -> invalid_input", rc == 3 and j == {"error": "invalid_input"}, (rc, j))
            rc, j, left, err = boot(on)
            check("bootstrap: allowlisted photo -> row created by this worker, job runs to the real decode check and fails safely (BAD_IMAGE), photo deleted",
                  j is not None and j.get("bootstrapped") is True and j.get("state") == "failed" and j.get("code") == "BAD_IMAGE" and j.get("attempts") == 1 and left == [], (rc, j, left, err[-300:]))
        if a.postgres:
            net, pgname = "mytrend-pgnet-%d" % os.getpid(), "mytrend-pg-img-%d" % os.getpid()
            apw, wpw = secrets.token_urlsafe(14), secrets.token_urlsafe(14)
            from worker.storage import LocalStorage
            from worker.tests.helpers import make_jpeg
            docker("network", "create", "--internal", net)
            try:
                rc, out, err = docker("run", "-d", "--rm", "--name", pgname, "--network", net, "--network-alias", "mytrendpg", "-e", "POSTGRES_PASSWORD=" + apw, "-e", "POSTGRES_DB=mytrend", "postgres:16-alpine")
                ready = False
                for _ in range(60):
                    r = docker("exec", pgname, "psql", "-h", "127.0.0.1", "-U", "postgres", "-d", "mytrend", "-Atc", "select 1")
                    if r[0] == 0 and r[1].strip() == "1":
                        ready = True
                        break
                    time.sleep(1)
                check("postgres: the throwaway database container starts on an internal network", ready, (rc, err[-200:]))
                sqldir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "infra", "sql")
                r1 = (0, "", "")
                for mig in ("001_jobs.sql", "003_dispatch.sql"):                       # the worker runs against the FULL schema, including the dispatch columns and the requeue trigger
                    docker("cp", os.path.join(sqldir, mig), pgname + ":/tmp/" + mig)
                    r1 = docker("exec", pgname, "psql", "-U", "postgres", "-d", "mytrend", "-v", "ON_ERROR_STOP=1", "-q", "-f", "/tmp/" + mig)
                    if r1[0] != 0:
                        break
                r2 = docker("exec", pgname, "psql", "-U", "postgres", "-d", "mytrend", "-v", "ON_ERROR_STOP=1", "-q", "-c", "ALTER ROLE mytrend_worker PASSWORD '%s'" % wpw)
                check("postgres: the migrations apply (001_jobs.sql, 003_dispatch.sql), the worker role gets its password", ready and r1[0] == 0 and r2[0] == 0, (r1[2][-200:], r2[2][-200:]))
                url = "postgresql://mytrend_worker:%s@mytrendpg:5432/mytrend" % wpw
                pgenv = ["-e", "STORE_BACKEND=postgres", "-e", "DATABASE_URL=" + url, "-e", "JOB_TIMEOUT_S=60"]

                def sql(q):
                    r = docker("exec", pgname, "psql", "-U", "postgres", "-d", "mytrend", "-At", "-F", "|", "-c", q)
                    return r[1].strip()

                def wrun(cmd, storage, extra=(), image_env=pgenv):
                    return docker("run", "--rm", "--network", net, "-v", good + ":/fixture:ro", "-v", storage + ":/storage", "-e", "LOCAL_STORAGE_DIR=/storage", *envargs(), *image_env, *extra, a.image, *cmd)

                def lastjson(out):
                    ls = [l for l in out.splitlines() if l.startswith("{")]
                    return json.loads(ls[-1]) if ls else None
                st = tempfile.mkdtemp(prefix="wk_pgst_")
                try:
                    rc, out, err = wrun(["health"], st)
                    j = lastjson(out) or {}
                    check("postgres: health through the postgres store (ok, backend postgres, job counts from the database)", rc == 0 and j.get("ok") is True and j.get("job_store") == {"backend": "postgres", "ok": True} and j.get("job_counts") == {"queued": 0, "processing": 0, "completed": 0, "failed": 0}, (rc, out, err[-200:]))
                    with open(os.path.join(good, "ev_unknown.json"), "w") as fh:
                        json.dump({"input": {"job_id": "a" * 24}}, fh)
                    rc, out, err = wrun(["event", "/fixture/ev_unknown.json"], st)
                    check("postgres: an unknown job id -> job_not_found (a real query against the database)", rc == 3 and lastjson(out) == {"error": "job_not_found"}, (rc, out, err[-200:]))
                    # a job row created by the 'backend' + its photo in shared storage; a FIRST container processes it, a SECOND container gets the same event
                    jobid = "ab" * 12
                    LocalStorage(st).put_bytes("uploads/%s.jpg" % jobid, make_jpeg(800, 1000, seed=5))        # SYNTHETIC, not decodable: ends at the decode check, no GPU needed
                    sql("INSERT INTO public.jobs (id,user_id,template_id,idem_key,state,progress,attempts,input_key,created_at,updated_at) VALUES ('%s','u1','t1','k-%s','queued',0,0,'uploads/%s.jpg',public.mytrend_now(),public.mytrend_now())" % (jobid, jobid, jobid))
                    with open(os.path.join(good, "ev_job.json"), "w") as fh:
                        json.dump({"input": {"job_id": jobid}}, fh)
                    rc, out, err = wrun(["event", "/fixture/ev_job.json"], st)
                    j = lastjson(out) or {}
                    row = sql("SELECT state,error_code,attempts,input_deleted FROM public.jobs WHERE id='%s'" % jobid)
                    check("postgres: container 1 claims the job from the shared database and runs it to the decode check; the row shows the result", j.get("state") == "failed" and j.get("code") == "BAD_IMAGE" and row == "failed|BAD_IMAGE|1|1", (rc, j, row, err[-300:]))
                    check("postgres: the photo was deleted from storage after the job", os.listdir(os.path.join(st, "uploads")) == [], os.listdir(os.path.join(st, "uploads")))
                    rc, out, err = wrun(["event", "/fixture/ev_job.json"], st)
                    j = lastjson(out) or {}
                    row = sql("SELECT state,attempts FROM public.jobs WHERE id='%s'" % jobid)
                    check("postgres: container 2 (another worker) gets the same event: duplicate, no second run, attempts stay 1", j.get("duplicate") is True and j.get("state") == "failed" and row == "failed|1", (rc, j, row))
                    # a dead worker's job: processing, lease long expired, attempts 1 -> a fresh container's janitor recovers it, then it runs (attempt 2)
                    dead = "cd" * 12
                    LocalStorage(st).put_bytes("uploads/%s.jpg" % dead, make_jpeg(800, 1000, seed=6))
                    sql("INSERT INTO public.jobs (id,user_id,template_id,idem_key,state,progress,attempts,input_key,worker_id,lease_until,created_at,updated_at,started_at) VALUES ('%s','u2','t1','k-%s','processing',30,1,'uploads/%s.jpg','w-dead-worker',1,public.mytrend_now(),public.mytrend_now(),public.mytrend_now())" % (dead, dead, dead))
                    with open(os.path.join(good, "ev_dead.json"), "w") as fh:
                        json.dump({"input": {"job_id": dead}}, fh)
                    rc, out, err = wrun(["event", "/fixture/ev_dead.json"], st)
                    j = lastjson(out) or {}
                    row = sql("SELECT state,error_code,attempts FROM public.jobs WHERE id='%s'" % dead)
                    check("postgres: a job left by a dead worker is recovered by a fresh container when the event is re-sent (attempt 2); the re-send was done by this test", j.get("attempts") == 2 and row == "failed|BAD_IMAGE|2", (rc, j, row, err[-300:]))
                    rc, out, err = wrun(["health"], st, image_env=["-e", "STORE_BACKEND=postgres"])
                    check("postgres: STORE_BACKEND=postgres without DATABASE_URL -> generic error, exit 3", rc == 3 and lastjson(out) == {"error": "internal_error"}, (rc, out))
                    bad = "postgresql://mytrend_worker:definitely-wrong-pw-1@mytrendpg:5432/mytrend"
                    rc, out, err = wrun(["health"], st, image_env=["-e", "STORE_BACKEND=postgres", "-e", "DATABASE_URL=" + bad])
                    check("postgres: a wrong password -> generic error, exit 3, no password or URL in the output", rc == 3 and lastjson(out) == {"error": "internal_error"} and "definitely-wrong-pw-1" not in out + err and "mytrendpg" not in out + err and wpw not in out + err, (rc, out, err[-200:]))
                    rc, out, err = wrun(["health"], st, image_env=[])
                    j = lastjson(out) or {}
                    check("postgres: without STORE_BACKEND the worker still uses the local SQLite store (default unchanged)", rc == 0 and j.get("job_store") == {"backend": "local", "ok": True}, (rc, out, err[-200:]))
                    q = docker("exec", pgname, "psql", "-U", "postgres", "-d", "mytrend", "-Atc", "select has_table_privilege('mytrend_worker','public.jobs','DELETE')::text || '|' || has_table_privilege('mytrend_worker','public.jobs','UPDATE')::text")
                    check("postgres: the role the worker used cannot DELETE from the jobs table (least privilege in the real database)", q[1].strip() == "false|true", q)
                finally:
                    shutil.rmtree(st, ignore_errors=True)
            finally:
                docker("rm", "-f", pgname)
                docker("network", "rm", net)
        # 7. SIGTERM reaches the worker as PID 1 (docker stop) and triggers the clean shutdown; a FAKE runpod module stands in for the SDK
        name = "wk-img-sigterm-%d" % os.getpid()
        rc, out, err = docker("run", "-d", "--network", "none", "--name", name, "-v", good + ":/fixture:ro", *envargs(), "-e", "PYTHONPATH=/fixture/fakepkg", a.image)
        try:
            ready = False
            for _ in range(40):
                time.sleep(0.5); _, logs, lerr = docker("logs", name)
                if "FAKE_SDK_READY" in logs + lerr:
                    ready = True; break
            check("serve starts and builds the runtime (fake SDK)", ready, docker("logs", name))
            _, pid1, _ = docker("exec", name, "sh", "-c", "tr '\\0' ' ' </proc/1/cmdline")
            check("the worker is PID 1 (no shell wrapper)", "worker.serverless" in pid1 and "worker_boot" not in pid1, pid1)
            t0 = time.time(); rc, _, _ = docker("stop", "-t", "20", name); took = time.time() - t0
            _, logs, lerr = docker("logs", name); _, code, _ = docker("inspect", name, "--format", "{{.State.ExitCode}}")
            check("docker stop: SIGTERM seen by the worker, exit code 0, stopped in %.1f s (< 10)" % took, "SHUTDOWN_SEEN" in logs and code.strip() == "0" and took < 10, (logs[-300:], lerr[-200:], code, took))
        finally:
            docker("rm", "-f", name)
    finally:
        shutil.rmtree(good, ignore_errors=True); shutil.rmtree(bad, ignore_errors=True)
    print("\n%d/%d checks passed" % (sum(RESULTS), len(RESULTS)))
    return 0 if all(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
