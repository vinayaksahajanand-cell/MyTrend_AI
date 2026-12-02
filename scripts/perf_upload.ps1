# GPU performance validation (docs/GPU_BENCHMARK_PLAN.md, docs/GPU_BENCHMARK_RUNSHEET.md): upload ONE source image, the three templates, the NEW worker package, the model manifests,
# the registry/config for the worker jobs and the Pod scripts. NOT RUN YET. Needs a running Pod (you start it; billing starts then) and your SSH details. I never start,
# stop or modify the Pod.
# usage (PowerShell, repo root):
#   .\scripts\perf_upload.ps1 -ApprovedPodId <id> -PodHost <host> -PodPort <port> -SelfiePath selfies\consent\<P###_label.jpg> -OwnerConfirmedAdult [-KeyPath <key>] [-Transfer pipe] [-DryRun]
# ORDER (nothing is sent before every check passes):
#   1. consent preflight on the image (consent_validate.py preflight, participant mode): only an image that CLAUDE.md currently allows (exact SHA-256, status ACTIVE, 18+
#      confirmed) passes; any other file is blocked;
#   2. local files exist; the worker zip is the NEW one: it must NOT come from the old gate2a_pkg folder, and it must be byte-identical to a fresh deterministic build of the
#      current worker/*.py (so a stale package is refused); the manifests list exactly the 13 verified models of the Session 6 record; the registry names the baked template;
#   3. the Pod reports exactly -ApprovedPodId (only RUNPOD_POD_ID is read; mandatory, no default);
#   4. mkdir -p, upload, SHA-256 verification against the local files, then the worker zip is extracted on the Pod (python3 -m zipfile; nothing installed). Deletes nothing.
# The config that reaches the Pod has owner_confirmed_adult = true ONLY when -OwnerConfirmedAdult is given (your written statement for this photo).
# Sends 19 files: image, 3 templates, 2 manifests, worker.zip, registry, config, hash record (LF endings), verify_swap.py, perf_worker_jobs.py and 7 Pod scripts.
param(
  [Parameter(Mandatory=$true)][string]$ApprovedPodId,
  [Parameter(Mandatory=$true)][string]$PodHost,
  [Parameter(Mandatory=$true)][int]$PodPort,
  [Parameter(Mandatory=$true)][string]$SelfiePath,
  [string]$KeyPath = "",
  [string]$ManifestDir = "infra_models\facefusion-3.9.2",
  [string]$TemplatesDir = "templates",
  [string]$LabelledTemplate = "templates\perf\male02_1080_labelled.mp4",
  [string]$WorkerZip = "out\perf_pkg\worker.zip",
  [string]$Registry = "out\perf_pkg\templates_perf.json",
  [string]$ReferenceRecord = "notes\session6_logs\models_after.txt",
  [ValidateSet("scp", "pipe")][string]$Transfer = "scp",
  [string]$SshCommand = "ssh",
  [ValidateRange(1, 10)][int]$Retries = 4,
  [ValidateRange(5, 600)][int]$StallSeconds = 30,
  [switch]$OwnerConfirmedAdult,
  [switch]$DryRun
)
$ErrorActionPreference = "Stop"
. "$PSScriptRoot\preflight_gate.ps1"
# 1) consent gate FIRST: nothing else is read or sent unless the image passes
Invoke-SelfiePreflight -Files @($SelfiePath)

$sshOpts = @("-P", "$PodPort", "-o", "StrictHostKeyChecking=accept-new"); $sshCmdOpts = @("-p", "$PodPort", "-o", "StrictHostKeyChecking=accept-new")
if ($KeyPath -ne "") { $sshOpts += @("-i", $KeyPath); $sshCmdOpts += @("-i", $KeyPath) }
$dest = "root@${PodHost}"
$sshTok = @([regex]::Matches($SshCommand, '"([^"]*)"|''([^'']*)''|(\S+)') | ForEach-Object { if ($_.Groups[1].Success) { $_.Groups[1].Value } elseif ($_.Groups[2].Success) { $_.Groups[2].Value } else { $_.Groups[3].Value } })
$script:SshExe = $sshTok[0]; $script:SshPre = @($sshTok | Select-Object -Skip 1)
function Invoke-Ssh { if ($SshCommand -eq "ssh") { ssh @args } else { $pre = $script:SshPre; & $script:SshExe @pre @args } }
$selfieName = Split-Path $SelfiePath -Leaf
if ($selfieName -cnotmatch '^P[0-9]{3}_[A-Za-z0-9]+\.(jpg|jpeg|png)$') { throw "SELFIE NAME REFUSED: '$selfieName' is not a participant-style file name (P###_<label>.jpg)." }
$pod = "scripts\pod_experiments"
$podScripts = "run_perf.sh", "perf_batch.sh", "perf_verify.sh", "fetch_models_sharp.sh", "pod_identity.sh", "model_manifest.sh", "verify_pod.sh"
$tpl1080 = Join-Path $TemplatesDir "male02_1080.mp4"; $tpl720 = Join-Path $TemplatesDir "male02_720.mp4"

# 2) local files and the freshness of the worker package
if ($WorkerZip -match 'gate2a_pkg') { throw "WORKER ZIP REFUSED: '$WorkerZip' is the outdated Gate 2A package. Use out\perf_pkg\worker.zip." }
$files = @(); $files += ,@($SelfiePath, "/workspace/lab/selfies/")
foreach ($t in $tpl1080, $tpl720, $LabelledTemplate) { $files += ,@($t, "/workspace/lab/templates/") }
$files += ,@((Join-Path $ManifestDir "MANIFEST.sha256"), "/workspace/lab/perf/"); $files += ,@((Join-Path $ManifestDir "MANIFEST.crc"), "/workspace/lab/perf/")
$files += ,@($WorkerZip, "/workspace/lab/perf/"); $files += ,@($Registry, "/workspace/lab/perf/")
$files += ,@("$PSScriptRoot\..\scripts\verify_swap.py", "/workspace/lab/"); $files += ,@("$PSScriptRoot\perf_worker_jobs.py", "/workspace/lab/")
foreach ($s in $podScripts) { $files += ,@((Join-Path $pod $s), "/workspace/lab/") }
foreach ($f in $files) { if (-not (Test-Path $f[0])) { throw "local file missing: $($f[0])" } }
# the package must equal a fresh build of the CURRENT worker sources (build_worker_zip.py is deterministic)
$fresh = Join-Path $env:TEMP ("perf_zipcheck_" + [guid]::NewGuid().ToString("N") + ".zip")
& py -3.12 -I "$PSScriptRoot\build_worker_zip.py" --out $fresh | Out-Null
if ($LASTEXITCODE -ne 0) { throw "could not build a fresh worker package to compare" }
$zh = (Get-FileHash -Algorithm SHA256 $WorkerZip).Hash.ToLower(); $fh = (Get-FileHash -Algorithm SHA256 $fresh).Hash.ToLower(); Remove-Item $fresh -Force
if ($zh -ne $fh) { throw "WORKER ZIP STALE: $WorkerZip (sha256 $zh) differs from a fresh build of the current worker/*.py ($fh). Rebuild: py -3.12 -I scripts\build_worker_zip.py --out <new path>." }
Write-Host "Worker package OK: byte-identical to a fresh build of the current worker/*.py (sha256 $($zh.Substring(0,16))...)."
# the registry must name the baked template and match the file
$regJson = Get-Content $Registry -Raw | ConvertFrom-Json; $re = $regJson.templates | Select-Object -First 1
if ($re.file -ne (Split-Path $LabelledTemplate -Leaf) -or $re.sha256 -ne (Get-FileHash -Algorithm SHA256 $LabelledTemplate).Hash.ToLower()) { throw "the registry does not match the baked template file (name or SHA-256)" }
if ($re.frames -ne 300 -or $re.width -ne 1080 -or $re.height -ne 1920) { throw "the registry entry is not the 300-frame 1080x1920 template" }
# the manifests must contain the 13 verified models exactly as recorded in Session 6 (never invented hashes)
$rows = Get-Content $ReferenceRecord | Where-Object { $_ -match '\|' -and $_ -notmatch '^#' }
$want = @{}; foreach ($r in $rows) { $p = $r -split '\|' | ForEach-Object { $_.Trim() }; $want[$p[0]] = $p[4] }
$have = @{}; foreach ($l in Get-Content (Join-Path $ManifestDir "MANIFEST.sha256")) { if ($l -match '^([0-9a-f]{64})\s+(.+)$') { $have[$Matches[2]] = $Matches[1] } }
$crcN = @(Get-Content (Join-Path $ManifestDir "MANIFEST.crc") | Where-Object { $_ -match '^[0-9a-f]{8}\s+\S+' }).Count
if ($want.Count -ne 13) { throw "the Session 6 record does not list exactly 13 models" }
foreach ($k in $want.Keys) { if ($have[$k] -ne $want[$k]) { throw "MANIFEST.sha256 differs from the Session 6 record for $k" } }
if ($have.Count -ne 13 -or $crcN -ne 13) { throw "the manifests must list exactly the 13 verified models; found $($have.Count) and $crcN" }
Write-Host "Manifests OK: the 13 verified models match the Session 6 record (SHA-256 and CRC)."

# generated files: hash record (LF, ASCII) and the config for the worker jobs
$tmpDir = Join-Path $env:TEMP "perf_upload"; New-Item -ItemType Directory -Force $tmpDir | Out-Null
$rec = Join-Path $tmpDir "expected_sha256.txt"
$lines = @(); foreach ($f in @($SelfiePath, $tpl1080, $tpl720, $LabelledTemplate)) { $lines += ("{0}  {1}" -f (Get-FileHash -Algorithm SHA256 $f).Hash.ToLower(), (Split-Path $f -Leaf)) }
[System.IO.File]::WriteAllText($rec, (($lines -join "`n") + "`n"), [System.Text.Encoding]::ASCII)
$cfg = [ordered]@{
  perf_dir = "/workspace/lab/perf/jobs"; templates_json = "/workspace/lab/perf/templates_perf.json"; templates_root = "/workspace/lab/templates"; template_id = $re.id
  photo_path = "/workspace/lab/selfies/$selfieName"; hash_record = "/workspace/lab/perf/expected_sha256.txt"; owner_confirmed_adult = [bool]$OwnerConfirmedAdult
  ff_dir = "/workspace/facefusion"; ff_python = "/workspace/ffenv/bin/python"; models_dir = "/workspace/facefusion/.assets/models"
  manifest_sha = "/workspace/lab/perf/MANIFEST.sha256"; manifest_crc = "/workspace/lab/perf/MANIFEST.crc"; verify_swap_script = "/workspace/lab/verify_swap.py"
  checker_python = "python3"; label_tolerance = 6.0; rate_per_hour = $null
}
$cfgPath = Join-Path $tmpDir "perf_config.json"
[System.IO.File]::WriteAllText($cfgPath, (($cfg | ConvertTo-Json) -replace "`r`n", "`n") + "`n", [System.Text.Encoding]::ASCII)
$files += ,@($rec, "/workspace/lab/perf/"); $files += ,@($cfgPath, "/workspace/lab/perf/")

function Run-Remote([string]$c) { if ($DryRun) { Write-Host "[dry-run] ssh $dest `"$c`""; return "" }; $o = Invoke-Ssh @sshCmdOpts $dest $c; if ($LASTEXITCODE -ne 0) { throw "remote command failed: $c" }; return $o }

# 3) Pod identity BEFORE any transfer
$cmd = "tr '\0' '\n' < /proc/1/environ 2>/dev/null | grep -m1 '^RUNPOD_POD_ID=' | cut -d= -f2-"
if ($DryRun) { Write-Host "[dry-run] would verify the Pod id equals $ApprovedPodId BEFORE any transfer" }
else {
  $out = Invoke-Ssh @sshCmdOpts $dest $cmd
  if ($LASTEXITCODE -ne 0) { throw "POD IDENTITY NOT CONFIRMED: the ssh check failed (exit $LASTEXITCODE). Nothing was uploaded." }
  $seen = (($out | Out-String).Trim())
  if ($seen -eq "") { throw "POD IDENTITY NOT CONFIRMED: the Pod id could not be read. Nothing was uploaded." }
  if ($seen -cne $ApprovedPodId) { throw "WRONG POD: the Pod reports '$seen' but the approved id is '$ApprovedPodId'. Nothing was uploaded." }
  Write-Host "Pod identity confirmed: $seen"
}

# 4) folders, upload, verify, extract
Run-Remote "mkdir -p /workspace/lab/selfies /workspace/lab/templates /workspace/lab/perf /workspace/lab/out_perf /workspace/lab/logs_perf" | Out-Null
foreach ($f in $files) {
  if ($DryRun) { Write-Host "[dry-run] $Transfer $($f[0]) -> ${dest}:$($f[1])"; continue }
  if ($Transfer -eq "pipe") {
    $pa = @("-3.12", "-I", "$PSScriptRoot\pod_transfer.py", "up", "--host", $PodHost, "--port", "$PodPort", "--ssh", $SshCommand, "--to", $f[1].TrimEnd('/'), "--retries", "$Retries", "--stall", "$StallSeconds")
    if ($KeyPath -ne "") { $pa += @("--key", $KeyPath) }
    & py @pa $f[0]; if ($LASTEXITCODE -ne 0) { throw "pipe transfer failed for $($f[0]) (exit $LASTEXITCODE)" }
  }
  else { scp @sshOpts $f[0] "${dest}:$($f[1])"; if ($LASTEXITCODE -ne 0) { throw "scp failed for $($f[0])" } }
}
Run-Remote "chmod +x /workspace/lab/*.sh" | Out-Null
if ($DryRun) { Write-Host "[dry-run] would verify every file by SHA-256 and extract worker.zip into /workspace/lab/perf/pkg"; Write-Host "DRY RUN DONE."; exit 0 }
$remoteNames = ($files | ForEach-Object { $_[1].TrimEnd('/') + "/" + (Split-Path $_[0] -Leaf) }) -join ' '
$rl = (Run-Remote "sha256sum $remoteNames" | Out-String)
foreach ($f in $files) {
  $rp = $f[1].TrimEnd('/') + "/" + (Split-Path $f[0] -Leaf); $lh = (Get-FileHash -Algorithm SHA256 $f[0]).Hash.ToLower()
  if ($rl -notmatch ("(?m)^" + $lh + "\s+\*?" + [regex]::Escape($rp) + "\s*$")) { throw "UPLOAD VERIFY FAILED for $($f[0])" }
}
Write-Host "UPLOAD VERIFIED ($($files.Count) files)."
Run-Remote "cd /workspace/lab/perf && mkdir -p pkg && python3 -m zipfile -e worker.zip pkg && ls pkg/worker | wc -l" | ForEach-Object { Write-Host "worker package extracted on the Pod: $_ files in pkg/worker" }
Write-Host "Next on the Pod (you approve each; see docs/GPU_BENCHMARK_RUNSHEET.md): fetch + verify the models, then perf_batch.sh, perf_worker_jobs.py, perf_verify.sh."
