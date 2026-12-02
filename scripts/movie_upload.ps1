# Movie-template technical test (notes/movie_template_tests/test_manifest_v2.json): upload ONE source image, the three movie cuts (templates\movie_tests), the verified model manifests and the Pod scripts.
# NOT RUN YET. Needs a running Pod (you start it; billing starts then) and your SSH details. I never start, stop or modify the Pod.
# usage (PowerShell, repo root):
#   .\scripts\movie_upload.ps1 -ApprovedPodId <id> -PodHost <host> -PodPort <port> -SelfiePath selfies\consent\<P###_label.jpg> [-KeyPath <key>] [-DryRun]   (the image the owner names for the session; it must be allowed by CLAUDE.md at that time)
# ORDER (nothing is sent before every check passes):
#   1. consent preflight on the image (consent_validate.py preflight, participant mode): only an image that CLAUDE.md currently allows (exact SHA-256,
#      status ACTIVE, 18+ confirmed) passes; any other file is blocked;
#   2. local files exist; the manifests cover the 13 verified models (identical to the Session 6 record) plus the 4 enhancers (17 entries);
#   3. the Pod reports exactly -ApprovedPodId (only RUNPOD_POD_ID is read; mandatory, no default);
#   4. mkdir -p, upload, SHA-256 verification against the local files. Deletes nothing.
# Sends: the image, the three cuts, the two manifests (a few KB), the hash record (LF line endings), and 6 scripts. Nothing else.
# -Transfer pipe (default here) uses scripts\pod_transfer.py over the ssh command channel instead (-Transfer scp is the fallback): resumes after a dropped connection,
#   kills a stalled transfer after -StallSeconds, retries each file at most -Retries times, verifies every file by SHA-256 (built after scp stalled or reset
#   on one Pod). The image gate runs in BOTH modes (here first, and again inside pod_transfer.py for image files).
param(
  [Parameter(Mandatory=$true)][string]$ApprovedPodId,
  [Parameter(Mandatory=$true)][string]$PodHost,
  [Parameter(Mandatory=$true)][int]$PodPort,
  [Parameter(Mandatory=$true)][string]$SelfiePath,
  [string]$KeyPath = "",
  [string]$ManifestDir = "infra_models\sharp",
  [string]$TemplatesDir = "templates\movie_tests",
  [string]$ReferenceRecord = "notes\session6_logs\models_after.txt",
  [ValidateSet("scp", "pipe")][string]$Transfer = "pipe",
  [string]$SshCommand = "ssh",
  [ValidateRange(1, 10)][int]$Retries = 4,
  [ValidateRange(5, 600)][int]$StallSeconds = 30,
  [switch]$DryRun
)
$ErrorActionPreference = "Stop"
. "$PSScriptRoot\preflight_gate.ps1"
# 1) consent gate FIRST: nothing else is read or sent unless the image passes
Invoke-SelfiePreflight -Files @($SelfiePath)

$sshOpts = @("-P", "$PodPort", "-o", "StrictHostKeyChecking=accept-new"); $sshCmdOpts = @("-p", "$PodPort", "-o", "StrictHostKeyChecking=accept-new")
if ($KeyPath -ne "") { $sshOpts += @("-i", $KeyPath); $sshCmdOpts += @("-i", $KeyPath) }
$dest = "root@${PodHost}"
# the ssh program: plain "ssh" (the normal case) or a quoted command line (tests use a fake); tokens may be "double" or 'single' quoted
$sshTok = @([regex]::Matches($SshCommand, '"([^"]*)"|''([^'']*)''|(\S+)') | ForEach-Object { if ($_.Groups[1].Success) { $_.Groups[1].Value } elseif ($_.Groups[2].Success) { $_.Groups[2].Value } else { $_.Groups[3].Value } })
$script:SshExe = $sshTok[0]; $script:SshPre = @($sshTok | Select-Object -Skip 1)
function Invoke-Ssh { if ($SshCommand -eq "ssh") { ssh @args } else { $pre = $script:SshPre; & $script:SshExe @pre @args } }
$selfieName = Split-Path $SelfiePath -Leaf
if ($selfieName -cnotmatch '^P[0-9]{3}_[A-Za-z0-9]+\.(jpg|jpeg|png)$') { throw "SELFIE NAME REFUSED: '$selfieName' is not a participant-style file name (P###_<label>.jpg)." }
$segFiles = "M1_dangal_seg5.0-9.9.mp4", "M2_nana_seg0.0-5.4.mp4", "M3_ironman_seg0.6-5.2_sq496.mp4"
$pod = "scripts\pod_experiments"; $podScripts = "run_movie.sh", "movie_batch.sh", "fetch_models_sharp.sh", "pod_identity.sh", "model_manifest.sh", "verify_pod.sh"
$newModels = "codeformer", "gpen_bfr_512", "gpen_bfr_1024", "restoreformer_plus_plus"

# 2) local files
$files = @(); $files += ,@($SelfiePath, "/workspace/lab/selfies/")   # ",@(...)" keeps each pair as ONE element
foreach ($sg in $segFiles) { $files += ,@((Join-Path $TemplatesDir $sg), "/workspace/lab/templates/") }
$files += ,@((Join-Path $ManifestDir "MANIFEST.sha256"), "/workspace/lab/movie/"); $files += ,@((Join-Path $ManifestDir "MANIFEST.crc"), "/workspace/lab/movie/")
foreach ($s in $podScripts) { $files += ,@((Join-Path $pod $s), "/workspace/lab/") }
foreach ($f in $files) { if (-not (Test-Path $f[0])) { throw "local file missing: $($f[0])" } }
# the manifests must contain the 13 verified models exactly as recorded in Session 6 (never invented hashes) plus the 4 enhancers
$rows = Get-Content $ReferenceRecord | Where-Object { $_ -match '\|' -and $_ -notmatch '^#' }
$want = @{}; foreach ($r in $rows) { $p = $r -split '\|' | ForEach-Object { $_.Trim() }; $want[$p[0]] = $p[4] }
$have = @{}; foreach ($l in Get-Content (Join-Path $ManifestDir "MANIFEST.sha256")) { if ($l -match '^([0-9a-f]{64})\s+(.+)$') { $have[$Matches[2]] = $Matches[1] } }
$crcN = @(Get-Content (Join-Path $ManifestDir "MANIFEST.crc") | Where-Object { $_ -match '^[0-9a-f]{8}\s+\S+' }).Count
if ($want.Count -ne 13) { throw "the Session 6 record does not list exactly 13 models" }
foreach ($k in $want.Keys) { if ($have[$k] -ne $want[$k]) { throw "MANIFEST.sha256 differs from the Session 6 record for $k" } }
foreach ($m in $newModels) { if (-not $have.ContainsKey("$m.onnx")) { throw "MANIFEST.sha256 does not list the enhancer $m" } }
if ($have.Count -ne 17 -or $crcN -ne 17) { throw "the manifests must list exactly 17 models (13 verified + 4 enhancers); found $($have.Count) and $crcN" }
Write-Host "Manifests OK: 13 verified models match the Session 6 record, plus the 4 enhancers (17 entries, CRC for all)."

# hash record for the Pod (the Pod scripts refuse any input that does not match). LF line endings, NOT Set-Content: Windows PowerShell writes CRLF,
# and the Pod scripts match " name$" and refuse a CR (found in the real sharpness session: the batch aborted with "not in the recorded input hashes")
$tmpDir = Join-Path $env:TEMP "movie_upload"; New-Item -ItemType Directory -Force $tmpDir | Out-Null   # the record keeps its final file name (pod_transfer.py keeps names)
$tmp = Join-Path $tmpDir "expected_sha256.txt"
$lines = @(("{0}  {1}" -f (Get-FileHash -Algorithm SHA256 $SelfiePath).Hash.ToLower(), $selfieName)); foreach ($sg in $segFiles) { $lines += ("{0}  {1}" -f (Get-FileHash -Algorithm SHA256 (Join-Path $TemplatesDir $sg)).Hash.ToLower(), $sg) }
[System.IO.File]::WriteAllText($tmp, (($lines -join "`n") + "`n"), [System.Text.Encoding]::ASCII)
$files += ,@($tmp, "/workspace/lab/movie/")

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

# 4) folders, upload, verify
Run-Remote "mkdir -p /workspace/lab/selfies /workspace/lab/templates /workspace/lab/movie /workspace/lab/out_movie /workspace/lab/logs_movie" | Out-Null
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
if ($DryRun) { Write-Host "DRY RUN DONE."; exit 0 }
$chk = $files   # every file, including the hash record, is verified by SHA-256 on the Pod
$remoteNames = ($chk | ForEach-Object { $_[1].TrimEnd('/') + "/" + (Split-Path $_[0] -Leaf) }) -join ' '
$rl = (Run-Remote "sha256sum $remoteNames" | Out-String)
foreach ($f in $chk) {
  $rp = $f[1].TrimEnd('/') + "/" + (Split-Path $f[0] -Leaf); $lh = (Get-FileHash -Algorithm SHA256 $f[0]).Hash.ToLower()
  if ($rl -notmatch ("(?m)^" + $lh + "\s+\*?" + [regex]::Escape($rp) + "\s*$")) { throw "UPLOAD VERIFY FAILED for $($f[0])" }
}
Write-Host "UPLOAD VERIFIED ($($chk.Count) files)."
Write-Host "Next on the Pod (the owner approves each): bash /workspace/lab/fetch_models_sharp.sh /workspace/lab/movie/MANIFEST.sha256 /workspace/lab/movie/MANIFEST.crc, then the batch (RUNS="M1 M2 M3"; see the header of movie_batch.sh)."
