# GPU Session 1 - first AI video

Goal: install FaceFusion on a RunPod pod, make ONE good 720p swap, log time, STOP the pod. Time-box: 2-3 hours.
Rule: do not start the pod until section A is fully ticked. Ask the user before spending (CLAUDE.md).

## A. Pre-flight (no GPU, no cost)
- [ ] RunPod account created, small credit added (about $10-20), SSH key added
- [ ] Confirm live pod prices in the RunPod console. Read from runpod.io/pricing on 2026-11-26 (Community / Secure, per hour): RTX A5000 $0.16 / $0.27, RTX 3090 $0.22 / $0.50, RTX 4090 $0.34 / $0.89, L4 $0.44 / $0.69, L40S $0.79 / $1.09. Use Secure Cloud for real people's selfies; Community is fine for the stock test files.
- [ ] Assets ready locally: `templates/clip01_720.mp4`, `templates/clip01_1080.mp4`, selfies from `docs/TEST_ASSETS.md` (usable list)
- [ ] Decide GPU for this session: any 24 GB card (3090 / 4090 / A5000) is fine for tuning; L4 only for the final timing benchmark
- [ ] Read the CURRENT FaceFusion README / install docs on GitHub first (steps and flags change between versions; our search could not confirm exact flags)
- [ ] Have a way to copy files: `scp` or `runpodctl send`

## B. Pod setup
1. Deploy a Pod: PyTorch/CUDA template, 24 GB GPU, 50 GB network volume (so the install survives stopping), same datacenter as the volume.
2. Open a terminal (SSH or web terminal). Work inside `/workspace` (the volume).
3. Install FaceFusion by following its README for the current version. It typically needs: Python 3.12, ffmpeg, a virtual env (or conda), then `python install.py --onnxruntime cuda`. Record the exact commands that worked in `notes/session1_log.md`.
4. Verify the GPU is used: run `nvidia-smi` in a second terminal while a job runs; confirm the CUDA execution provider is available.
5. Run `python facefusion.py headless-run --help` and SAVE the flag list to `notes/facefusion_flags.txt`. Use only flags that appear there.

## C. Upload assets
Upload `templates/clip01_720.mp4` and the chosen selfies to `/workspace/lab/`. Never upload anything else (no .env, no other projects).

## D. First swap (config A = swapper only)
Draft shape of the command (UNVERIFIED - adjust to the real flags from step B5):

```
python facefusion.py headless-run \
  -s /workspace/lab/selfies/selfie2.jpg \
  -t /workspace/lab/templates/clip01_720.mp4 \
  -o /workspace/lab/out/s2_A_720.mp4 \
  --processors face_swapper \
  --execution-providers cuda
```

Time it (`time ...`). Models download on first run; the first run is slower. Run it twice and log the second (warm) time.

## E. Quick checks on the result
- Duration 10.0 s, 300 frames, 720x1280, 30 fps (`ffprobe`)
- Contact sheet of 12 frames; look for: wrong face swapped, flicker, face edge visible, beard/beanie mismatch, dark-frame failures (clip goes dark around 4.6 s)
- Note failure frames (timestamps) in `notes/session1_log.md`

## F. If time remains (config ladder, one change at a time)
B + face enhancer -> C + expression restorer -> D + pixel boost 512. Use selfie2 and selfie6 first. Log seconds and a 1-5 rating per run in `results.csv`.

## G. Stop checklist (do not skip)
- [ ] Download `out/` and the log files to the PC
- [ ] Copy working commands into `notes/`
- [ ] STOP the pod (stopped pods with a volume keep the install; idle pods keep billing)
- [ ] Note total hours used and cost in `docs/STATUS.md`

## Done when
One watchable 10 s 720p swapped MP4, a recorded warm render time, the real FaceFusion flags saved, the install steps written down, and the pod stopped.
