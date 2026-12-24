# Deploy record: dispatcher log change (2026-12-17)

- Change: commit 7e58837 (origin/main) puts `job=<id> dispatch_no=<n>` into the "event sent" log line, `job=` + `reason=<code>` into the retry and fatal lines, and a timestamp on every line (`worker/dispatch.py`, `scripts/dispatcher.py`). Purpose: see whether the 2 RunPod requests per job are one job sent twice (the 120 s re-send, `base_delay_s`).
- Server 139.59.41.68: NOT a merge. A full merge of origin/main would also have brought 10 unrelated web/admin files (position_reference feature), so only this commit was cherry-picked: server HEAD 9f72f19 -> 228e59c (`git cherry-pick -x 7e58837`). `py_compile` OK on both files.
- Backup (mode 700): `/root/backups/pre-dispatcher-log-20261217-121530/` (both old files + `commit_before.txt`). Rollback: `cp -p` the two files back from there (or `git revert 228e59c`), then `pm2 restart mytrend-dispatcher`.
- Restarted ONLY `mytrend-dispatcher` (pm2 id 6; restarts 135 -> 136, online, 0 unstable). Other pm2 apps untouched, `mytrend-api` not restarted, no nginx/env/worker-image change.
- Check pending: the new line format appears only when the next job is sent; no send happened in the first 40 s. To read it: `grep "event sent" /root/.pm2/logs/mytrend-dispatcher-error.log | tail`. Same `job=` with `dispatch_no=2` = a re-send of one job.
- Note: the earlier 135 "fatal answer" lines had no reason; from now on they print `reason=`.
