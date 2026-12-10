"""Make a Mytrend_AI video from another backend with the SIMPLE API: one key, one photo, one category.

Setup (once):   pip install requests
Environment:    MYTREND_API_URL      e.g. http://139.59.41.68   (use https:// once the owner has a domain)
                MYTREND_PARTNER_KEY  the key the owner gave you (mtk_...). Keep it in an environment variable or secret manager, never in code or git.
Run:            python partner_by_category.py                   -> lists the categories
                python partner_by_category.py dance face.jpg    -> makes a video from the first one-person "dance" template and saves video.mp4

Three calls, all with the header  X-API-Key: <your key>   (no other header is needed):
    GET  /v1/categories              the categories you can use
    POST /v1/generate                image + category + the two confirmations  ->  { task_id }
    GET  /v1/generate/{task_id}      poll until status is "completed" (then it carries video_url) or "failed"
By sending age_confirmed and rights_confirmed you attest that YOUR user confirmed, in your own screen, that the person in the photo is 18 or older and agrees to the video.
The video is made on the owner's GPU, so it takes a few minutes. Details: ../SIMPLE_API.md
"""
import os
import sys
import time

import requests

BASE = os.environ.get("MYTREND_API_URL", "http://139.59.41.68").rstrip("/")
HEAD = {"X-API-Key": os.environ["MYTREND_PARTNER_KEY"]}          # fails clearly if the key is not set


def make_video(category, photo_path, out_path="video.mp4", poll_s=4, max_wait_s=900):
    with open(photo_path, "rb") as f:                              # 1) start (this begins paid GPU work)
        r = requests.post(BASE + "/v1/generate", headers=HEAD, timeout=120,
                          data={"category": category, "age_confirmed": "true", "rights_confirmed": "true"},
                          files={"image": (os.path.basename(photo_path), f)})
    if r.status_code not in (200, 202):
        raise SystemExit(f"could not start: {r.status_code} {r.text}")
    task = r.json()
    print("task:", task["task_id"], "template:", task["template_id"])

    deadline = time.time() + max_wait_s                           # 2) wait
    while time.time() < deadline:
        s = requests.get(f"{BASE}/v1/generate/{task['task_id']}", headers=HEAD, timeout=30).json()
        print(f"  {s['status']} {s.get('progress', 0)}%  {s.get('message', '')}")
        if s["status"] == "completed":
            break
        if s["status"] == "failed":
            raise SystemExit(f"failed: {s.get('message')} (retry makes sense: {s.get('can_retry')}, kind: {s.get('error_category')})")
        time.sleep(poll_s)
    else:
        raise SystemExit("gave up waiting; check the task later with its id")

    with requests.get(s["video_url"], stream=True, timeout=120) as v, open(out_path, "wb") as out:   # 3) save (the link needs no key; do not store it)
        v.raise_for_status()
        for chunk in v.iter_content(1 << 20):
            out.write(chunk)
    print("saved", out_path)


if __name__ == "__main__":
    if len(sys.argv) < 3:
        cats = requests.get(BASE + "/v1/categories", headers=HEAD, timeout=30).json()["categories"]
        print("categories:", ", ".join(f"{c['id']} ({c['count']})" for c in cats) or "(none yet)")
        sys.exit(0)
    make_video(sys.argv[1], sys.argv[2])
