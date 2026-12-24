"""Host side of the template-only slot check: runs slot_check.py in the worker image (CPU, no network) on one or more template videos. Usage: python slot_run.py <out_dir> <video> [<video> ...] [--orders left-right,right-left] [--score 0.5]"""
import json, os, subprocess, sys
HERE = os.path.dirname(os.path.abspath(__file__))
args = sys.argv[1:]
orders, score = ["left-right", "right-left"], 0.5
if "--orders" in args:
    i = args.index("--orders"); orders = args[i + 1].split(","); del args[i:i + 2]
if "--score" in args:
    i = args.index("--score"); score = float(args[i + 1]); del args[i:i + 2]
out = os.path.abspath(args[0]); videos = [os.path.abspath(v) for v in args[1:]]
os.makedirs(os.path.join(out, "jobs"), exist_ok=True); os.makedirs(os.path.join(out, "results"), exist_ok=True)
for v in videos:
    name = os.path.splitext(os.path.basename(v))[0]
    job = {"video": "/m/" + os.path.basename(v), "out": "/work/results/%s.json" % name, "orders": orders, "score": score, "floor": 0.15, "stride": 1}
    jp = os.path.join(out, "jobs", name + ".json"); json.dump(job, open(jp, "w"))
    cmd = ["docker", "run", "--rm", "--network", "none", "--entrypoint", "sh", "-v", out + ":/work", "-v", os.path.dirname(HERE) + ":/repo:ro", "-v", os.path.dirname(v) + ":/m:ro", "mytrend-worker:sls-repair-2",
           "-c", "cd /opt/facefusion && /opt/ffenv/bin/python /repo/quality/slot_check.py /work/jobs/%s.json" % name]
    print("slot check:", name, flush=True)
    r = subprocess.run(cmd, capture_output=True, text=True, env=dict(os.environ, MSYS_NO_PATHCONV="1"))
    print((r.stdout or r.stderr)[-700:], flush=True)
