# Phase 1B supervised test runbook: Network Volume + one A40 Pod (written 2026-12-07)

**Status (updated 2026-12-07, Phase 1B.1): PREPARED AND APPROVED WITH STRICT LIMITS, NOT YET RUN.** The owner approved the first supervised test with these limits and no others: **maximum 40 minutes of GPU time, maximum $0.40 of GPU spend, A40 Secure in CA-MTL-1, one 10 GB High-performance Network Volume (estimated $1.40/month).** **No additional GPU spend beyond $0.40 without fresh approval.** Nothing in this file has been executed: no RunPod call, no volume, no Pod, no SSH, no download, no spending. The approval covers only the steps of sections 3-10 inside those limits; everything listed as "separately and always" in section 1, any second Pod beyond what section 12a allows, and any cross-datacenter work still needs a fresh written approval. Prices are **estimates from the console on 2026-12-07 and must be re-read in the console before deploying** (they can change; the A40 availability in CA-MTL-1 was "Low" and moved between one and two of three bars).

Who does what: **you** click in the RunPod console (create volume, Deploy, Stop) and run the commands marked *you*; **Claude** only reads local files and runs local checks unless you approve a specific remote step. Claude cannot press Stop with the current key scope; you press it and tell Claude the time.

## 0. Fixed facts and limits
| Item | Value (estimate unless stated) |
|---|---|
| Datacenter / cloud / GPU | CA-MTL-1, Secure, 1x NVIDIA A40 (exact match enforced by the policy) |
| GPU price | about $0.59/h + container disk $0.004/h = about **$0.594/h**; ceiling **$0.60/h** (margin about $0.006) |
| Network Volume | 10 GB, High-performance (Standard was not selectable for CA-MTL-1 per the owner's console check), $0.14/GB/month = **$1.40/month**, billed whether or not a Pod runs |
| Session / day ceilings | $0.60 per session, $1.20 per day. This test's own cap (owner-approved): **40 minutes and $0.40 of GPU time in total**, counted over every minute a Pod is running in this test (first run + restart + any replacement), measured from the Deploy / Start click. At about $0.594/h, 40 minutes is about $0.396 (estimate); at the $0.60/h ceiling it is exactly $0.40, so a console total above $0.60/h means **do not deploy**. The volume's monthly cost and any non-GPU charge are separate. |
| Hard operational stop | **T+30 min: warning. T+35: no new step. T+40: press Stop whatever is unfinished.** See section 11. Never extend it yourself; more time or money needs a fresh approval. |
| Image | `ghcr.io/vinayaksahajanand-cell/mytrend-facefusion-runtime:3.9.2-cuda13.2.1@sha256:5594bebdaede27c9a92ed530611794eef469c62d859060a72cb674d24b8ca900` (the template stores the tag only; the digest appears on the Deploy page under "Has overrides", so READ IT there every time) |
| Mount / models | volume at `/workspace` (confirm in step 3.3 or 6.4), models in `/workspace/mytrend_models` |
| Private policy | `out/lifecycle/policy.phase1b.json` (git-ignored, deliberately invalid until filled) |
| Defaults that stay | `require_provider_boot_id=true`, `provider_boot_id_verified=false`, `auto_start_enabled=false` |
| Not in this test | renders, source images, consent images, Terminate, volume deletion, cross-datacenter work, automatic Pod creation or retries. A manual same-datacenter replacement Pod is covered only as described in section 12a. |

## 1. Approvals needed (give them together, once, before step 1)
A1 create the 10 GB volume ($1.40/month recurring) . A2 deploy one A40 Pod (billing starts at Running) . A3 upload the two manifest files to the Pod . A4 download the 13 models onto the volume . A5 read-only RunPod API reads of the Pod record (you run them with your own key) . A6 SSH from this PC to the Pod (pinned key only) . A7 one manual Stop, one restart of the same Pod, one second verification, one final Stop . A8 cap: 40 minutes / $0.40 GPU in total (owner-approved 2026-12-07). **Separately and always:** Terminate, deleting the volume, creating a second volume or any cross-datacenter work, GHCR push, any change to the safety defaults, attesting the boot identity (section 8), any time or spending above the cap.

## 2. Local preparation (free, Claude or you; no network)
```powershell
cd C:\Users\DREAMWORLD\Downloads\myprojects\mytrend_AI
git check-ignore -v out/lifecycle/policy.phase1b.json          # must print a .gitignore rule (out/*)
Get-FileHash infra_models\facefusion-3.9.2\MANIFEST.sha256, infra_models\facefusion-3.9.2\MANIFEST.crc -Algorithm SHA256
# expected (2026-12-07; recompute if the files changed): MANIFEST.sha256 bfea38729b103c2760af10e2ae2a10dc8cf6f6670ea1cd01b3beb4a1982653b4
#                                                         MANIFEST.crc    369295dbe63445846b6249f7f0452216ca1db9237aa4e6098e50f87d301a3efe
(Get-Content infra_models\facefusion-3.9.2\MANIFEST.sha256).Count     # 13 lines = the 13 verified models
py -3.12 -m worker.pod_policy_check out/lifecycle/policy.phase1b.json --offline   # must REFUSE the skeleton (placeholders): that is the expected result now
```

## 3. Network Volume (you, console; approvals A1)
3.1 Storage > Network Volumes > Create. Datacenter **CA-MTL-1**, size **10 GB**, name it `mytrend-models` (not the auto name). Read the price on the form: it must still say about $0.14/GB ($1.40/month). If it shows anything else, stop and tell Claude.
3.2 Create. Copy the **volume ID** (letters and digits, 6-40 characters) from the volume page. Put it in `network_volume_id` of the private policy (local file only).
3.3 If the Pod form's **Add volume** dialog shows a mount path field, take a screenshot of it (this closes the open question). The path must be `/workspace`. If the dialog has no path field, the path is confirmed in step 6.4 instead.

## 4. Deploy ONE Pod (you, console; approval A2). Re-read every value before clicking Deploy
Template `mytrend-facefusion-runtime` . Region: Specific region, **CA-MTL-1 only** . Filter: Cloud type **Secure** . GPU **A40 x1**, On-Demand . Total/hour on the page must be at most **$0.60** (expected $0.59) . Image shown on the Deploy page must end with `3.9.2-cuda13.2.1@sha256:5594bebd...8ca900` (if the digest is missing or different, STOP) . Container disk 30 GB . TCP 22 (ssh), no HTTP ports, empty start command . `PUBLIC_KEY` = your PUBLIC key only . Storage > **+ Add volume** > `mytrend-models` at `/workspace` . then Deploy. Write down the **Deploy time** (clock starts) and start the timer:
Start the **GPU clock** at the moment you click Deploy (conservative: image pull time may be billed). Paste this once in a PowerShell window you keep open. It opens a second window that prints the minutes left every 30 seconds, turns yellow with a beep from T+30 and says STOP NOW from T+40. It only warns: it cannot stop anything, and **you** press Stop.
```powershell
$LimitMin = 40; $script:Used = 0.0; $script:Seg = $null
function Start-GpuWatch([double]$Minutes) {
  $s = '$end=(Get-Date).AddMinutes({0}); while($true){{ $left=($end-(Get-Date)).TotalMinutes; if($left -le 0){{ Write-Host "STOP NOW: the 40-minute GPU limit is reached. Press Stop in the console." -ForegroundColor Red; [Console]::Beep(1000,600) }} elseif($left -le 10){{ Write-Host ("WARNING (T+30 passed): {{0:N1}} min left. Finish and press Stop." -f $left) -ForegroundColor Yellow; [Console]::Beep(800,300) }} else {{ Write-Host ("{{0:N1}} min left" -f $left) }}; Start-Sleep 30 }}' -f $Minutes
  $enc = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($s))
  Start-Process powershell -ArgumentList '-NoExit', '-EncodedCommand', $enc
}
function Start-GpuSegment { $script:Seg = Get-Date; Start-GpuWatch ($LimitMin - $script:Used) }          # run at every Deploy or Start click
function Stop-GpuSegment  { $script:Used += ((Get-Date) - $script:Seg).TotalMinutes; $script:Seg = $null   # run right after you press Stop
  '{0:N1} of {1} GPU minutes used; est. GPU cost ${2:N3} (estimate, RunPod bills)' -f $script:Used, $LimitMin, ($script:Used * 0.594 / 60) }
Start-GpuSegment        # run now, at the Deploy click
```
4.1 Wait for Running. If the image cannot be pulled (registry credential error) or nothing is Running after **10 minutes**: press **Stop** and tell Claude; nothing else is run.
4.2 Connect tab: copy the **"SSH over exposed TCP"** line (`ssh root@<ip> -p <port>`), the **Pod ID**, and the hourly price shown. Never send the proxy (`ssh.runpod.io`) line.
4.3 Set the variables for this session (you), and put the Pod ID in the policy:
```powershell
$PodId = "<pod id: lowercase letters and digits>"; $PodHost = "<ip>"; $PodPort = <port>
$Key = "C:\Users\DREAMWORLD\.ssh\id_ed25519"        # path to your PRIVATE key (never print or share its content)
```
Edit `approved_pod_id` in `out/lifecycle/policy.phase1b.json` and `key_path` (a path, not a key).

## 5. Read-only RunPod reads (you; approval A5). No write call is ever made
```powershell
$sec = Read-Host "RunPod READ-ONLY API key (not echoed)" -AsSecureString
$env:RUNPOD_API_KEY = [Net.NetworkCredential]::new("", $sec).Password        # this terminal only; never put it in a file, chat or screenshot
py -3.12 -m worker.pod_control $PodId           # status, A40 x1, price, network volume attached (yes/no), mount path, image digest readable (yes/no)
py -3.12 -m worker.pod_control --fields $PodId  # NAMES ONLY of the Pod record; tells us whether datacenter, cloud, image and startedAt exist under the names the parser reads
```
Expected: RUNNING, A40 x1, about $0.59, network volume attached **true**, mount path `/workspace`. Any `null`, `false` or `UNREADABLE` for datacenter, cloud, image digest or volume is a **blocker** (the policy blocks on unreadable facts; do not weaken it). Send Claude the output (it contains no key, volume ID or digest).

## 6. SSH host key: verify out of band, pin, then connect (you; approval A6)
6.1 In the RunPod **web terminal** (the console, not SSH from this PC) run, and copy the line it prints:
```bash
cat /etc/ssh/ssh_host_ed25519_key.pub ; ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
```
6.2 Save ONLY the `.pub` line locally, compute the three policy fields, and compare the fingerprint with the one the web terminal printed. They must match exactly:
```powershell
Set-Content -Path out\lifecycle\host_ed25519.pub -Value "<the ssh-ed25519 line>" -Encoding ascii
py -3.12 scripts/ssh_pin.py --public-key-file out\lifecycle\host_ed25519.pub
```
Paste `ssh_host_key_type`, `ssh_host_key_public`, `ssh_host_key_fingerprint` into the private policy. Never save or paste a private key (the tool refuses one).
6.3 A pinned `ssh` helper (the same options the readiness code uses; a different host key fails the connection):
```powershell
$pub = (Get-Content out\lifecycle\host_ed25519.pub -Raw).Trim().Split(" ")[1]
$Kh  = Join-Path $env:TEMP "mytrend_kh_phase1b"
Set-Content -Path $Kh -Value "[$PodHost]:$PodPort ssh-ed25519 $pub" -Encoding ascii
$Opt = @("-o","BatchMode=yes","-o","IdentitiesOnly=yes","-o","StrictHostKeyChecking=yes","-o","UserKnownHostsFile=$Kh","-o","GlobalKnownHostsFile=NUL",
         "-o","HostKeyAlgorithms=ssh-ed25519","-o","CheckHostIP=no","-o","VerifyHostKeyDNS=no","-o","UpdateHostKeys=no","-o","ControlMaster=no","-o","ControlPath=none",
         "-o","ServerAliveInterval=5","-o","ServerAliveCountMax=3","-o","ConnectTimeout=20","-i",$Key)
function Invoke-PodSsh([string]$Cmd) { & ssh @Opt -p $PodPort "root@$PodHost" $Cmd }
function Send-PodFile([string]$Local, [string]$Remote) { & scp @Opt -P $PodPort $Local "root@${PodHost}:$Remote" }
```
6.4 Identity and mount checks (read-only on the Pod; **STOP the whole test if any line is wrong**):
```powershell
Invoke-PodSsh "tr '\0' '\n' < /proc/1/environ | grep '^RUNPOD_POD_ID='"      # must equal $PodId
Invoke-PodSsh "nvidia-smi --query-gpu=name --format=csv,noheader; nproc; free -g | head -2"   # NVIDIA A40
Invoke-PodSsh "mountpoint /workspace; df -h /workspace; findmnt -T /workspace"               # a real mount of the network volume, about 10 GB
Invoke-PodSsh "ps -o lstart= -p 1; date -u"                                   # note PID 1 start time (used for the boot-identity evidence in section 8)
Invoke-PodSsh "ls /opt/mytrend /opt/facefusion /opt/ffenv >/dev/null && echo images-ok"
```
If `mountpoint` says "not a mountpoint" or `df` shows a tiny or container-disk filesystem, the volume is **not** mounted at `/workspace`: stop; do not fetch models.

## 7. Manifests and models (you; approvals A3 and A4). Counts as GPU time
```powershell
Invoke-PodSsh "mkdir -p /workspace/mytrend_pod/manifests /workspace/mytrend_models"
Send-PodFile "infra_models\facefusion-3.9.2\MANIFEST.sha256" "/workspace/mytrend_pod/manifests/MANIFEST.sha256"
Send-PodFile "infra_models\facefusion-3.9.2\MANIFEST.crc"    "/workspace/mytrend_pod/manifests/MANIFEST.crc"
Invoke-PodSsh "sha256sum /workspace/mytrend_pod/manifests/MANIFEST.sha256 /workspace/mytrend_pod/manifests/MANIFEST.crc"   # must equal the two local hashes of section 2
# the image's own fetcher: public GitHub release URLs only, every file checked against the manifests, failures renamed *.BAD (never deleted)
Invoke-PodSsh "MODELS_DIR=/workspace/mytrend_models bash /opt/mytrend/fetch_models.sh /workspace/mytrend_pod/manifests/MANIFEST.sha256 /workspace/mytrend_pod/manifests/MANIFEST.crc"   # ends with FETCH_MODELS_OK 13 files verified
Invoke-PodSsh "cd /workspace/mytrend_models && sha256sum -c /workspace/mytrend_pod/manifests/MANIFEST.sha256 && ls -l *.onnx | wc -l && df -h /workspace"
```
Expected: 13 `OK`, about 1.81 GB written, free space well above 2 GB. A `HASH MISMATCH`, a `DOWNLOAD FAILED` or a `.BAD` file: stop and report; delete nothing.

## 8. Boot-identity evidence (read-only; does not attest anything)
**Observed 2026-12-07 (two real Pod records):** the REST v2 record has **`startedAt`** and **no `lastStartedAt`**. `startedAt` matched PID 1's start within about 2 s on both Pods and differed between them. `worker/pod_control.py` reads `lastStartedAt` first and `startedAt` as the fallback. **UNVERIFIED: that `startedAt` changes when the SAME Pod restarts** (the 2026-12-07 restart attempt failed: no free GPU on that host). Collect evidence only:
```powershell
py -3.12 -m worker.pod_control --fields $PodId                 # is startedAt (or lastStartedAt) present? (names only; startedAt was seen on 2026-12-07)
# the VALUE: read it on the Pod's page/API response yourself; do NOT paste the API key. Compare with the PID 1 start time noted in 6.4. Record both in notes (local).
```
Evidence needed: the two times agree within about 2 minutes **and** the value changes after the restart in section 10. Only then may **you, in writing, as a separate decision**, set `provider_boot_id_verified` to `true` in the **private policy copy** (never in `docs/lifecycle_policy.example.json`, the code or the defaults). Until you do, the readiness probe stops at its static check and opens no SSH: that is the intended behaviour, not a fault.

## 9. Readiness probe (only after the attestation in section 8; approval A6)
```powershell
$env:TEMPLATES_JSON = "out/pod_session/registry.json"; $env:TEMPLATES_ROOT = "out/pod_session/templates"     # the registry whose required models (9) are all in the 13
py -3.12 -m worker.pod_policy_check out/lifecycle/policy.phase1b.json                       # one read-only GET; every check PASS, no FAIL or UNREADABLE
py -3.12 scripts/readiness_probe.py --policy out/lifecycle/policy.phase1b.json --check      # offline; says whether the Pod COULD pass
py -3.12 scripts/readiness_probe.py --policy out/lifecycle/policy.phase1b.json --run --host $PodHost --port $PodPort --provider-boot "<the Pod record's startedAt value>" --max-seconds 300
```
Exit codes: 0 ready and evidence confirmed . 1 not ready (read the printed problems; it never retries) . 2 bad policy or usage . 3 **host key mismatch (fatal: stop the Pod, do not retry)** . 4 time limit reached. Without the attestation the `--run` refuses at the static check (exit 1) and sends nothing.

## 10. Manual Stop, billing and restart (you; approval A7)
10.1 Console **Stop** on the Pod (never Terminate). Note the Stop time, run `Stop-GpuSegment` in your PowerShell window and close the old watcher window. Status must read **Exited/Stopped**; check again after 2 minutes. If it still runs after 2 minutes press Stop again and watch the billing page; if it will not stop, report immediately (Terminate needs a separate approval).
10.2 Billing page after a few minutes: GPU charges for this Pod must have stopped. Record whether any container-disk charge continues while stopped (UNVERIFIED) and that the volume still shows **$1.40/month**. Send the real figures; estimates are not confirmed costs.
10.3 **Only if the budget allows it: at least 15 GPU minutes must remain of the 40** (the restart check needs about 10). If fewer remain, skip the restart and report; it needs fresh approval. Restart the same Pod (console Start, then `Start-GpuSegment`; billing resumes; if no GPU is available it will not start: see section 12a, no loop and at most one retry). Then repeat 5, 6.1-6.4 (new pin if the host key changed) and 7's last line only (no download expected):
```powershell
Invoke-PodSsh "cd /workspace/mytrend_models && sha256sum -c /workspace/mytrend_pod/manifests/MANIFEST.sha256"       # 13 OK straight away = the volume persisted
Invoke-PodSsh "ps -o lstart= -p 1"                                                                                   # PID 1 start time must be NEW
```
10.4 **Record both answers**: did the SSH host key (fingerprint) change after the restart? did `startedAt` change? (2026-12-07: the host key was identical on two different Pods, so it is probably baked into the image; the same-Pod restart is still untested.) A changed host key would be expected (the image regenerates keys on each start): the old pin then FAILS CLOSED (correct); re-pin per 6.1-6.3 from the web terminal. Then Stop again, verify EXITED, and tell Claude the time.

## 11. Time limit, warning and cost monitoring (estimates; RunPod's billing is the truth)
**The 40-minute / $0.40 limit is a hard operational stop, owner-approved 2026-12-07. It counts every minute a Pod is running in this test, from the Deploy or Start click.** The helper in section 4 shows the clock; the console's own runtime is the cross-check.
| Clock | What happens |
|---|---|
| T+0 | Deploy click: `Start-GpuSegment` (the watcher window opens) |
| T+30 | **WARNING** (yellow, beep). Start nothing new except what is needed to finish and Stop. If the readiness probe or model fetch is mid-run, let it end, do not start another one. |
| T+35 | **No new step of any kind** except verification already running, then Stop. |
| **T+40** | **Press Stop in the console, whatever is unfinished and whatever the state.** The watcher says STOP NOW. If anything still runs on the Pod, Stop kills it: that is intended. |
| after T+40 | **No more GPU work and no restart.** Anything more needs a fresh written approval with a new cap. |

```powershell
$rate = 0.594                                       # $/h from the Deploy page total (must be at most 0.60); update if the console shows otherwise
$used = $script:Used + $(if ($script:Seg) { ((Get-Date) - $script:Seg).TotalMinutes } else { 0 })
'{0:N1} of 40 GPU minutes used; est. GPU cost ${1:N3} of $0.40' -f $used, ($used * $rate / 60)
```
Hard rules: the cap is cumulative over the first run, the restart and any replacement Pod: stopping and restarting does not reset it. If the watcher window is lost, use the console's runtime and your own clock; never "estimate it is fine". Daily ceiling $1.20 counts every Pod minute of the day. After Stop, the only recurring cost is the volume ($1.40/month, estimate); whether a stopped Pod's container disk is billed is UNVERIFIED (check the billing page).

## 12. Failure and recovery
| Situation | Action |
|---|---|
| No A40 offered or Deploy refused | Section 12a (no available A40). No retry loop, no other GPU, no other datacenter. The volume (if created) keeps costing about $1.40/month; deleting it needs your separate approval. |
| Image pull error or not Running after 10 minutes | Stop. The registry credential `ghcr.io` is untested: check its token scope (`read:packages`) on your side. Nothing else runs. |
| Wrong GPU, price above $0.60, digest missing or different, cloud not Secure | Stop; no SSH, no upload. |
| Pod ID from `/proc/1/environ` differs from `$PodId` | Stop; you may have copied the wrong Pod. |
| `mountpoint /workspace` fails or the filesystem is the container disk | Stop before any model fetch; report the `df`/`findmnt` output. |
| `Permission denied (publickey)` | `PUBLIC_KEY` missing or wrong: Stop. Fix the env var for the next deploy. |
| Host key mismatch (exit 3 or `REMOTE HOST IDENTIFICATION HAS CHANGED`) | Fatal. Stop. Re-pin only after comparing the fingerprint from the web terminal. Never `StrictHostKeyChecking=no`. |
| Manifest hash differs after upload, hash mismatch, `.BAD` file, download failure | Stop and report; delete nothing. |
| Readiness exit 1 | Read the problems; one fix, one re-run at most while inside the cap. No retry loop. |
| Readiness exit 4 or a hung ssh | Stop the Pod in the console; a remote command is not guaranteed to have ended. |
| Stop does not reach Exited in 2 minutes | Press Stop again; watch billing; report. Terminate only with your approval. |
| Restart finds no GPU ("zero GPU") | Section 12a: at most one retry; then, only if the budget allows, a same-datacenter replacement Pod on the same volume. Terminating the old Pod needs your separate approval. |
| Models missing or corrupt after restart | Re-run the fetch (hash-verified, small cost) and report. |
| Cap reached (T+40 or $0.40) | Stop now, whatever is unfinished; report what was and was not verified. No extension. |

## 12a. Replacement Pod, no available A40, and cross-datacenter recovery
**Nothing here is automatic.** No script or controller creates a Pod (`PodControl` has only get/start/stop), and nothing retries by itself. Every Deploy or Start is a manual console click by you, counted against the same 40 minutes / $0.40. **At most 2 Deploy/Start attempts per type in this test** (one try and one retry for a restart, one try and one retry for a deploy); then you stop trying and report.

**A. If CA-MTL-1 has no available A40 (at Deploy, or at the restart in 10.3)**
1. Nothing is billed for a Pod that never started. Take a screenshot of the Deploy page (availability, price) and write down the time.
2. Do **not** switch to another GPU, another cloud type (Community) or another datacenter to make it work: each of those needs a fresh approval, because the policy matches A40 / Secure / CA-MTL-1 exactly.
3. Wait at least 10 minutes and try once more, if the budget allows. If it still fails, end the session: no GPU work happened, and report.
4. The Network Volume (if created) keeps costing about $1.40/month. Whether to keep waiting for A40 capacity or delete the volume is your decision and deleting needs a separate approval; nothing is lost either way, because the 13 models can be fetched again and hash-verified (about 1.8 GB).

**B. Same-datacenter replacement Pod on the existing volume (a restarted Pod fails, or the first Pod is lost)**
Allowed inside this approval **only if at least 15 GPU minutes of the 40 remain** and an A40 is offered in CA-MTL-1. Otherwise stop and ask.
1. In the console, confirm the Network Volume still exists in CA-MTL-1 and that the old Pod is **Exited/Stopped (not running)**. Never let two Pods use the volume at once. Do **not** Terminate the old Pod: that needs your separate approval; an Exited Pod is simply left alone.
2. Deploy a **new** Pod from the same template with **every** setting of section 4: Secure, CA-MTL-1 only, A40 x1, the image **digest** shown and equal to `5594bebd...8ca900`, 30 GB, TCP 22, empty start command, `PUBLIC_KEY`, and the same volume at `/workspace`. `Start-GpuSegment` at the click. The Pod ID is new.
3. A replacement is a **new identity**: repeat all checks, none skipped: `$PodId`, `$PodHost`, `$PodPort` and the private policy's `approved_pod_id` (edit **only** that field with the worker stopped, plus the host-key pin fields); section 5 (`pod_control`, `--fields`); the host key from the web terminal and its pin (6.1-6.3, a new Pod has a new host key); 6.4 identity, GPU and mount checks (the volume must show as a mount at `/workspace`); `sha256sum -c` of all 13 models on the volume (they should already be there, no download); the policy check and, if you have attested the boot identity, the readiness probe. A failed or skipped check means Stop, not a shortcut.
4. If the models on the volume do not verify, re-run the fetch (hash-verified; `.BAD` files are kept, never deleted) only if the budget allows.
5. Then Stop (10.1). The volume is reused unchanged: its ID does not change; only the Pod ID and the host key do.

**C. Cross-datacenter recovery (CA-MTL-1 stays unavailable)**
A Network Volume belongs to one datacenter and cannot be attached to a Pod elsewhere. Recovery in another datacenter therefore needs, all separately approved by you: a **new** Network Volume in that datacenter (its own monthly cost, read in the console; the old volume keeps billing until you delete it), a new full model fetch with hash verification, an A40 Secure offer in that datacenter (you reported none outside CA-MTL-1 on 2026-12-07; a different GPU needs new price and image-compatibility checks), and new policy values (`expected_datacenter`, `network_volume_id`, a new host-key pin). Nothing in this runbook authorizes it, and it is not part of this test's 40 minutes / $0.40.

## 13. Report back (Claude, after your Stop)
What was verified, what failed, real minutes and any real billing figure (estimates labelled as estimates), whether the host key and `startedAt` changed across the restart, the attested/unattested state of the boot identity, and any unresolved blocker. No source image, consent image or render is involved in this test.
