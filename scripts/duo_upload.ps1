# First TWO-PERSON GPU test (docs/DUO_GPU_TEST_RUNSHEET.md): upload the TWO source photos, the duo template, the activated private registry copy, the NEW worker package, the model
# manifests, the config/hash record and the Pod scripts. NOT RUN YET. Needs a running Pod (you start it; billing starts then) and your SSH details. I never start, stop or modify the Pod.
# usage (PowerShell, repo root):
#   .\scripts\duo_upload.ps1 -ApprovedPodId <id> -PodHost <host> -PodPort <port> -SelfiePath selfies\consent\<P###_left.jpg> -SelfiePath2 selfies\consent\<P###_right.jpg> `
#        -Owner1ConfirmedAdult -Owner2ConfirmedAdult [-KeyPath <key>] [-Transfer pipe] [-DryRun]
#   -SelfiePath = photo 1 = the LEFT person of the template; -SelfiePath2 = photo 2 = the RIGHT person.
# ORDER (nothing is sent before every check passes):
#   1. consent preflight on EACH photo ALONE (consent_validate.py preflight, participant mode, one file per call): only an image that CLAUDE.md currently allows (exact SHA-256,
#      status ACTIVE, 18+ confirmed) passes; BOTH must pass or nothing is sent;
#   2. the two photos are P###_<label>.jpg|jpeg|png, are different files with different content, and both adult confirmations are given (-Owner1ConfirmedAdult, -Owner2ConfirmedAdult);
#   3. the template file matches the DRAFT registry entry (name, SHA-256), the entry is a two-person entry with two different face slots, and the draft is INACTIVE (it is never edited:
#      an activated private COPY is generated in a temp folder and only that copy is uploaded);
#   4. the worker zip is the NEW one: not from gate2a_pkg, and byte-identical to a fresh build of the current worker/*.py; the manifests list exactly the 13 verified models;
#   5. the Pod reports exactly -ApprovedPodId (only RUNPOD_POD_ID is read; mandatory, no default);
#   6. mkdir -p, upload, SHA-256 verification against the local files, then the worker zip is extracted on the Pod (python3 -m zipfile; nothing installed). Deletes nothing.
# The config that reaches the Pod has owner_confirmed_adult_1/_2 = true ONLY when the matching switch is given (your written statement for that person).
# Sends 17 files: 2 photos, the template, 2 manifests, worker.zip, the activated registry copy, the config, the hash record (LF endings, 3 entries), verify_swap.py, duo_worker_job.py,
# duo_verify.py and 5 Pod scripts (duo_batch.sh, fetch_models_sharp.sh, pod_identity.sh, model_manifest.sh, verify_pod.sh).
param(
  [Parameter(Mandatory=$true)][string]$ApprovedPodId,
  [Parameter(Mandatory=$true)][string]$PodHost,
  [Parameter(Mandatory=$true)][int]$PodPort,
  [Parameter(Mandatory=$true)][string]$SelfiePath,
  [Parameter(Mandatory=$true)][string]$SelfiePath2,
  [string]$KeyPath = "",
  [string]$ManifestDir = "infra_models\facefusion-3.9.2",
  [string]$TemplatePath = "templates\private_test\duo\duo_couch_talk_1.mp4",
  [string]$DraftRegistry = "templates\private_test\duo\templates_private_duo.json",
  [string]$WorkerZip = "out\perf_pkg\worker.zip",
  [string]$ReferenceRecord = "notes\session6_logs\models_after.txt",
  [ValidateSet("scp", "pipe")][string]$Transfer = "scp",
  [string]$SshCommand = "ssh",
  [ValidateRange(1, 10)][int]$Retries = 4,
  [ValidateRange(5, 600)][int]$StallSeconds = 30,
  [switch]$Owner1ConfirmedAdult,
  [switch]$Owner2ConfirmedAdult,
  [switch]$DryRun
)
$ErrorActionPreference = "Stop"
. "$PSScriptRoot\preflight_gate.ps1"
# 1) consent gate FIRST, one photo per call: nothing else is read or sent unless BOTH pass
Invoke-SelfiePreflight -Files @($SelfiePath)
Invoke-SelfiePreflight -Files @($SelfiePath2)

$sshOpts = @("-P", "$PodPort", "-o", "StrictHostKeyChecking=accept-new"); $sshCmdOpts = @("-p", "$PodPort", "-o", "StrictHostKeyChecking=accept-new")
if ($KeyPath -ne "") { $sshOpts += @("-i", $KeyPath); $sshCmdOpts += @("-i", $KeyPath) }
$dest = "root@${PodHost}"
$sshTok = @([regex]::Matches($SshCommand, '"([^"]*)"|''([^'']*)''|(\S+)') | ForEach-Object { if ($_.Groups[1].Success) { $_.Groups[1].Value } elseif ($_.Groups[2].Success) { $_.Groups[2].Value } else { $_.Groups[3].Value } })
$script:SshExe = $sshTok[0]; $script:SshPre = @($sshTok | Select-Object -Skip 1)
function Invoke-Ssh { if ($SshCommand -eq "ssh") { ssh @args } else { $pre = $script:SshPre; & $script:SshExe @pre @args } }

# 2) names, difference, confirmations
$n1 = Split-Path $SelfiePath -Leaf; $n2 = Split-Path $SelfiePath2 -Leaf
foreach ($n in $n1, $n2) { if ($n -cnotmatch '^P[0-9]{3}_[A-Za-z0-9]+\.(jpg|jpeg|png)$') { throw "SELFIE NAME REFUSED: '$n' is not a participant-style file name (P###_<label>.jpg)." } }
if ($n1 -ceq $n2) { throw "the two photos are the same file name: a two-person job needs two different photos" }
if ((Get-FileHash -Algorithm SHA256 $SelfiePath).Hash -eq (Get-FileHash -Algorithm SHA256 $SelfiePath2).Hash) { throw "the two photos have identical content: a two-person job needs two different photos" }

# 3) template and DRAFT registry
if (-not (Test-Path $TemplatePath)) { throw "template missing: $TemplatePath" }
if (-not (Test-Path $DraftRegistry)) { throw "draft registry missing: $DraftRegistry" }
$tplName = Split-Path $TemplatePath -Leaf; $tplSha = (Get-FileHash -Algorithm SHA256 $TemplatePath).Hash.ToLower()
$draft = Get-Content $DraftRegistry -Raw | ConvertFrom-Json; $re = $draft.templates | Select-Object -First 1
if ($re.file -ne $tplName -or $re.sha256 -ne $tplSha) { throw "the draft registry does not match the template file (name or SHA-256)" }
if ($re.faces -ne 2 -or @($re.face_slots).Count -ne 2) { throw "the draft entry is not a two-person entry with two face slots" }
$s0 = $re.face_slots[0]; $s1 = $re.face_slots[1]
if ($s0.order -eq $s1.order -and $s0.position -eq $s1.position -and $s0.reference_frame -eq $s1.reference_frame) { throw "the two face slots are identical" }
if ($re.active -ne $false) { throw "the draft registry is not inactive: this script never edits it; restore active=false (an activated private copy is generated for the upload)" }
if ($re.note -notmatch 'private technical testing only') { throw "the draft entry lacks the 'private technical testing only' note" }
Write-Host "Template and draft entry OK: $($re.id), $($re.frames) frames, 2 face slots, draft inactive."

# 4) the package must equal a fresh build of the CURRENT worker sources; manifests
if ($WorkerZip -match 'gate2a_pkg') { throw "WORKER ZIP REFUSED: '$WorkerZip' is the outdated Gate 2A package. Use out\perf_pkg\worker.zip." }
$pod = "scripts\pod_experiments"
$podScripts = "duo_batch.sh", "fetch_models_sharp.sh", "pod_identity.sh", "model_manifest.sh", "verify_pod.sh"
$files = @(); $files += ,@($SelfiePath, "/workspace/lab/selfies/"); $files += ,@($SelfiePath2, "/workspace/lab/selfies/"); $files += ,@($TemplatePath, "/workspace/lab/templates/")
$files += ,@((Join-Path $ManifestDir "MANIFEST.sha256"), "/workspace/lab/duo/"); $files += ,@((Join-Path $ManifestDir "MANIFEST.crc"), "/workspace/lab/duo/"); $files += ,@($WorkerZip, "/workspace/lab/duo/")
foreach ($f in "$PSScriptRoot\..\scripts\verify_swap.py", "$PSScriptRoot\duo_worker_job.py", "$PSScriptRoot\duo_verify.py") { $files += ,@($f, "/workspace/lab/") }
foreach ($s in $podScripts) { $files += ,@((Join-Path $pod $s), "/workspace/lab/") }
foreach ($f in $files) { if (-not (Test-Path $f[0])) { throw "local file missing: $($f[0])" } }
$fresh = Join-Path $env:TEMP ("duo_zipcheck_" + [guid]::NewGuid().ToString("N") + ".zip")
& py -3.12 -I "$PSScriptRoot\build_worker_zip.py" --out $fresh | Out-Null
if ($LASTEXITCODE -ne 0) { throw "could not build a fresh worker package to compare" }
$zh = (Get-FileHash -Algorithm SHA256 $WorkerZip).Hash.ToLower(); $fh = (Get-FileHash -Algorithm SHA256 $fresh).Hash.ToLower(); Remove-Item $fresh -Force
if ($zh -ne $fh) { throw "WORKER ZIP STALE: $WorkerZip (sha256 $zh) differs from a fresh build of the current worker/*.py ($fh). Rebuild: py -3.12 -I scripts\build_worker_zip.py --out <new path>." }
Write-Host "Worker package OK: byte-identical to a fresh build of the current worker/*.py (sha256 $($zh.Substring(0,16))...)."
$rows = Get-Content $ReferenceRecord | Where-Object { $_ -match '\|' -and $_ -notmatch '^#' }
$want = @{}; foreach ($r in $rows) { $p = $r -split '\|' | ForEach-Object { $_.Trim() }; $want[$p[0]] = $p[4] }
$have = @{}; foreach ($l in Get-Content (Join-Path $ManifestDir "MANIFEST.sha256")) { if ($l -match '^([0-9a-f]{64})\s+(.+)$') { $have[$Matches[2]] = $Matches[1] } }
$crcN = @(Get-Content (Join-Path $ManifestDir "MANIFEST.crc") | Where-Object { $_ -match '^[0-9a-f]{8}\s+\S+' }).Count
if ($want.Count -ne 13) { throw "the Session 6 record does not list exactly 13 models" }
foreach ($k in $want.Keys) { if ($have[$k] -ne $want[$k]) { throw "MANIFEST.sha256 differs from the Session 6 record for $k" } }
if ($have.Count -ne 13 -or $crcN -ne 13) { throw "the manifests must list exactly the 13 verified models; found $($have.Count) and $crcN" }
Write-Host "Manifests OK: the 13 verified models match the Session 6 record (SHA-256 and CRC)."

# generated files: activated PRIVATE COPY of the registry, hash record (LF, ASCII), config
$tmpDir = Join-Path $env:TEMP "duo_upload"; New-Item -ItemType Directory -Force $tmpDir | Out-Null
$act = Join-Path $tmpDir "templates_private_duo.json"
$actDoc = Get-Content $DraftRegistry -Raw | ConvertFrom-Json; $actDoc.templates[0].active = $true
[System.IO.File]::WriteAllText($act, (($actDoc | ConvertTo-Json -Depth 8) -replace "`r`n", "`n") + "`n", [System.Text.Encoding]::ASCII)
$rec = Join-Path $tmpDir "expected_sha256.txt"
$lines = @(("{0}  {1}" -f (Get-FileHash -Algorithm SHA256 $SelfiePath).Hash.ToLower(), $n1), ("{0}  {1}" -f (Get-FileHash -Algorithm SHA256 $SelfiePath2).Hash.ToLower(), $n2), ("{0}  {1}" -f $tplSha, $tplName))
[System.IO.File]::WriteAllText($rec, (($lines -join "`n") + "`n"), [System.Text.Encoding]::ASCII)
$cfg = [ordered]@{
  duo_dir = "/workspace/lab/duo/jobs"; templates_json = "/workspace/lab/duo/templates_private_duo.json"; templates_root = "/workspace/lab/templates"; template_id = $re.id
  photo1_path = "/workspace/lab/selfies/$n1"; photo2_path = "/workspace/lab/selfies/$n2"; hash_record = "/workspace/lab/duo/expected_sha256.txt"
  owner_confirmed_adult_1 = [bool]$Owner1ConfirmedAdult; owner_confirmed_adult_2 = [bool]$Owner2ConfirmedAdult
  ff_dir = "/workspace/facefusion"; ff_python = "/workspace/ffenv/bin/python"; models_dir = "/workspace/facefusion/.assets/models"
  manifest_sha = "/workspace/lab/duo/MANIFEST.sha256"; manifest_crc = "/workspace/lab/duo/MANIFEST.crc"; verify_swap_script = "/workspace/lab/verify_swap.py"
  checker_python = "python3"; label_tolerance = 6.0; rate_per_hour = $null
}
$cfgPath = Join-Path $tmpDir "duo_config.json"
[System.IO.File]::WriteAllText($cfgPath, (($cfg | ConvertTo-Json) -replace "`r`n", "`n") + "`n", [System.Text.Encoding]::ASCII)
$files += ,@($act, "/workspace/lab/duo/"); $files += ,@($rec, "/workspace/lab/duo/"); $files += ,@($cfgPath, "/workspace/lab/duo/")

function Run-Remote([string]$c) { if ($DryRun) { Write-Host "[dry-run] ssh $dest `"$c`""; return "" }; $o = Invoke-Ssh @sshCmdOpts $dest $c; if ($LASTEXITCODE -ne 0) { throw "remote command failed: $c" }; return $o }

# 5) Pod identity BEFORE any transfer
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

# 6) folders, upload, verify, extract
Run-Remote "mkdir -p /workspace/lab/selfies /workspace/lab/templates /workspace/lab/duo /workspace/lab/logs_duo" | Out-Null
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
if ($DryRun) { Write-Host "[dry-run] would verify every file by SHA-256 and extract worker.zip into /workspace/lab/duo/pkg"; Write-Host "DRY RUN DONE."; exit 0 }
$remoteNames = ($files | ForEach-Object { $_[1].TrimEnd('/') + "/" + (Split-Path $_[0] -Leaf) }) -join ' '
$rl = (Run-Remote "sha256sum $remoteNames" | Out-String)
foreach ($f in $files) {
  $rp = $f[1].TrimEnd('/') + "/" + (Split-Path $f[0] -Leaf); $lh = (Get-FileHash -Algorithm SHA256 $f[0]).Hash.ToLower()
  if ($rl -notmatch ("(?m)^" + $lh + "\s+\*?" + [regex]::Escape($rp) + "\s*$")) { throw "UPLOAD VERIFY FAILED for $($f[0])" }
}
Write-Host "UPLOAD VERIFIED ($($files.Count) files)."
Run-Remote "cd /workspace/lab/duo && mkdir -p pkg && python3 -m zipfile -e worker.zip pkg && ls pkg/worker | wc -l" | ForEach-Object { Write-Host "worker package extracted on the Pod: $_ files in pkg/worker" }
Write-Host "Next on the Pod (you approve each; see docs/DUO_GPU_TEST_RUNSHEET.md): fetch + verify the models, then duo_batch.sh."
