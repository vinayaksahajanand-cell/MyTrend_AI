# Privacy check: old Pod `outside_magenta_snipe` (id `4s96ts150a4e40`), 2026-11-30

PREPARED ONLY. I did not contact the Pod or RunPod (no ssh, no API, no console, no Start/Stop/Terminate). Everything below comes from our own session records and RunPod's public documentation (read by a helper agent on 2026-11-30; second-hand). Nothing was changed or deleted anywhere. Terminating or modifying the Pod needs your separate approval, and only you can do it.

## 1. What this Pod is
NVIDIA A40, started from the private image `mytrend-facefusion-runtime`, container start about 06:41 UTC on 2026-11-30, stopped by you at about 06:58 UTC. In the read-only check at the start of the session `/workspace` was part of the container's own 30 GB overlay filesystem (`df` showed `overlay 30G`, not a separate volume device), and `/workspace` held only symlinks to `/opt/facefusion` and `/opt/ffenv` plus the `lab` folder we created.

## 2. Does its disk still exist? (what is known and not known)
- **RunPod documentation:** the container disk is "temporary storage ... cleared when the Pod stops" (types table: persistence "Lost on stop/restart"; Stop: "Container disk data is cleared"). The volume disk (`/workspace` when a volume is attached) "survives Pod stops and restarts, but is deleted when the Pod is terminated". Terminate "permanently deletes all data not stored in a network volume". Stopped Pods are billed for volume disk storage ($0.20/GB/month, per second); no stopped-container-disk rate is listed. A stopped Pod may not be restartable with a GPU if the machine was rented to someone else.
- **Not documented:** whether the data is physically erased (and when), whether a stopped Pod's container disk is really gone, and any way to browse or delete a stopped Pod's disk without starting it. The docs do not describe a Pod whose `/workspace` is only container disk.
- **Our evidence:** no separate volume was visible, so the data most likely sat on the container disk, which the docs say is cleared at stop. This is an inference, not a confirmation. The authoritative answer is in the console: the Pod's details show the container disk size, the volume disk size (0 if none) and the status; a volume disk would also show as a storage line on the billing page.

## 3. What may have been on the Pod (from our upload logs and scripts)
| Data | Personal or sensitive? | Source |
|---|---|---|
| `selfies/P003_rohit.jpg`, `selfies/P002_virat.jpg` (two source photos) | yes: photos of two adults (your written confirmation 2026-11-30) | `notes/movie_logs/`, upload log |
| `out_movie/M2_P003_rohit.mp4`, `M3_P002_virat.mp4` (swapped videos) | yes: synthetic faces of those two people | batch logs |
| `templates/M1..M3` movie cuts | third-party footage | upload log |
| logs: command lines, GPU samples, metrics CSVs, hash records, preflight output | file names only, no pixels | `notes/movie_logs/` |
| 17 model files (public FaceFusion models) | no | fetch log |
| SSH `authorized_keys` (your public key), generated host keys | public key only | `boot.sh` |
| FaceFusion temp files (`/tmp/facefusion/...`) | would contain swapped frames if left over | FaceFusion cleans them after a successful run; both runs succeeded; not verified |
| Face embeddings | held in process memory only during a run; processes ended | not stored by our scripts |
Copies you already hold locally: the two videos (`out/movie/`, hashes recorded), all logs (`notes/movie_logs/`), the source photos (`selfies/`). Nothing on the Pod is irreplaceable; models re-fetch in about 30 s.

## 4. Older Pods that may hold personal images too (status unknown to me)
Pod ids named in our notes: `ps5kgq72hxzyo1`, `dd06mpgka01bt9`, `aj3983v47502sc`, `jt2hjw4183vdj8`, `1gzwogbe91gulk`, `m6az24w5hku58z`, `oqha1ij7kcbw1u`, `kcf35yr14r9r48`, `4s96ts150a4e40`. Earlier sessions put stock selfies, the owner's own selfie, P002/P003, dancer templates and outputs on some of them. I do not know which still exist.

## 5. Read-only console checklist for you (free, no Start, no Reset, no Terminate)
1. Open the Pods list: for each Pod above note Running / Exited / not listed. Anything "Exited" still exists.
2. Open `outside_magenta_snipe`: read the container disk size, the volume disk size and any storage cost line. Volume disk 0 GB and no stopped-storage charge supports "nothing persisted".
3. On the billing page look for storage charges after the stop time (a persisted volume bills while stopped).
4. Do not click Start, Restart or Reset on a Pod you are checking: restarting could allocate a paid GPU and (per the docs) a restart or reset can wipe the disk, which would destroy the evidence you are trying to read.
5. Decide: if you do not need a Pod, terminating it removes everything not on a network volume (per the docs). That is your decision and your action.

## 6. Verification options if you want proof rather than documentation
- **Console only (recommended):** step 5.2/5.3 above.
- **Starting the Pod to look inside:** documented only as a start (possibly with zero GPUs), then a read-only listing of `/workspace/lab` and `/tmp/facefusion`. It costs Pod time if a GPU is allocated and could itself change the state. I will not do this without your separate approval and a cost cap; it is not recommended, because terminating answers the privacy question more cleanly and everything needed is already saved locally.

## 7. What I will not do
Contact RunPod or the Pod, stop, start, reset, modify or terminate it, run the API, or delete anything. This note is the only change.
