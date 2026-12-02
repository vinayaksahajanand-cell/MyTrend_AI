# Quick one-render session (owner's own source image and template, 2026-12-01): upload ONE source image, ONE template, the verified model manifests and the Pod scripts.
# NOT RUN YET. Needs a running Pod (you start it; billing starts then) and your SSH details. I never start, stop or modify the Pod.
# usage (PowerShell, repo root):
#   .\scripts\quick_upload.ps1 -ApprovedPodId <id> -PodHost <host> -PodPort <port> -SelfiePath selfies\consent\P004_sourceimg.jpg -TemplatePath templates\source\mysample.mp4 [-KeyPath <key>] [-DryRun]
#   TWO-PERSON test (run id D1, built 2026-12-01, NOT RUN): add -SelfiePath2 <the other person's image>. Each of the two images goes through the consent preflight ALONE (one file per call, exactly as before):
#   BOTH must be currently allowed by CLAUDE.md (exact SHA-256, 18+ confirmed) or nothing is sent. The two must be different files with different content. 12 files are sent instead of 11.
# ORDER (nothing is sent before every check passes), identical in spirit to movie_upload.ps1:
#   1. consent preflight on the image (consent_validate.py preflight, participant mode): only an image that CLAUDE.md currently allows (exact SHA-256, status ACTIVE, 18+ confirmed)
#      passes; any other file is blocked;
#   2. names: the image must be P###_<label>.jpg|jpeg|png, the template a plain .mp4 file name (letters, digits, . _ - only); local files exist; the manifests list exactly the 13
#      verified models and match the Session 6 record (never invented hashes);
#   3. the Pod reports exactly -ApprovedPodId (only RUNPOD_POD_ID is read; mandatory, no default);
#   4. mkdir -p, upload, SHA-256 verification of every file against the local copy. Deletes nothing.
# Sends: the image, the template, the two manifests (a few KB), the hash record (LF line endings), and 6 Pod scripts. Nothing else.
# -Transfer pipe (default) uses scripts\pod_transfer.py over the ssh command channel (resume, stall kill, retries, SHA-256 per file); -Transfer scp is the fallback.
param(
  [Parameter(Mandatory=$true)][string]$ApprovedPodId,
  [Parameter(Mandatory=$true)][string]$PodHost,
  [Parameter(Mandatory=$true)][int]$PodPort,
  [Parameter(Mandatory=$true)][string]$SelfiePath,
  [Parameter(Mandatory=$true)][string]$TemplatePath,
  [string]$SelfiePath2 = "",
  [string]$KeyPath = "",
  [string]$ManifestDir = "infra_models\facefusion-3.9.2",
  [string]$ReferenceRecord = "notes\session6_logs\models_after.txt",
  [ValidateSet("scp", "pipe", "bundle")][string]$Transfer = "pipe",
  [string]$SshCommand = "ssh",
  [ValidateRange(1, 10)][int]$Retries = 4,
  [ValidateRange(5, 600)][int]$StallSeconds = 30,
  [switch]$DryRun
)
$ErrorActionPreference = "Stop"
. "$PSScriptRoot\preflight_gate.ps1"
# 1) consent gate FIRST: nothing else is read or sent unless the image passes
Invoke-SelfiePreflight -Files @($SelfiePath)
if ($SelfiePath2 -ne "") { Invoke-SelfiePreflight -Files @($SelfiePath2) }   # the second person's image is checked on its own, never in a combined call

$sshOpts = @("-P", "$PodPort", "-o", "StrictHostKeyChecking=accept-new"); $sshCmdOpts = @("-p", "$PodPort", "-o", "StrictHostKeyChecking=accept-new")
if ($KeyPath -ne "") { $sshOpts += @("-i", $KeyPath); $sshCmdOpts += @("-i", $KeyPath) }
$dest = "root@${PodHost}"
# the ssh program: plain "ssh" (the normal case) or a quoted command line (tests use a fake); tokens may be "double" or 'single' quoted
$sshTok = @([regex]::Matches($SshCommand, '"([^"]*)"|''([^'']*)''|(\S+)') | ForEach-Object { if ($_.Groups[1].Success) { $_.Groups[1].Value } elseif ($_.Groups[2].Success) { $_.Groups[2].Value } else { $_.Groups[3].Value } })
$script:SshExe = $sshTok[0]; $script:SshPre = @($sshTok | Select-Object -Skip 1)
function Invoke-Ssh { if ($SshCommand -eq "ssh") { ssh @args } else { $pre = $script:SshPre; & $script:SshExe @pre @args } }
$selfieName = Split-Path $SelfiePath -Leaf
if ($selfieName -cnotmatch '^P[0-9]{3}_[A-Za-z0-9]+\.(jpg|jpeg|png)$') { throw "SELFIE NAME REFUSED: '$selfieName' is not a participant-style file name (P###_<label>.jpg)." }
$selfieName2 = ""
if ($SelfiePath2 -ne "") {
  $selfieName2 = Split-Path $SelfiePath2 -Leaf
  if ($selfieName2 -cnotmatch '^P[0-9]{3}_[A-Za-z0-9]+\.(jpg|jpeg|png)$') { throw "SELFIE NAME REFUSED: '$selfieName2' is not a participant-style file name (P###_<label>.jpg)." }
  if ($selfieName2 -ceq $selfieName) { throw "SAME IMAGE: the two source images have the same file name; a two-person render needs two different people." }
  if ((Get-FileHash -Algorithm SHA256 $SelfiePath2).Hash -eq (Get-FileHash -Algorithm SHA256 $SelfiePath).Hash) { throw "SAME IMAGE: the two source images are byte-identical; a two-person render needs two different people." }
}
$tplName = Split-Path $TemplatePath -Leaf
if ($tplName -cnotmatch '^[A-Za-z0-9_][A-Za-z0-9_.-]*\.mp4$') { throw "TEMPLATE NAME REFUSED: '$tplName' is not a plain .mp4 file name (letters, digits, . _ - only)." }
$pod = "scripts\pod_experiments"; $podScripts = "run_movie.sh", "movie_batch.sh", "fetch_models_sharp.sh", "pod_identity.sh", "model_manifest.sh", "verify_pod.sh"

# 2) local files
$files = @(); $files += ,@($SelfiePath, "/workspace/lab/selfies/")   # ",@(...)" keeps each pair as ONE element
if ($SelfiePath2 -ne "") { $files += ,@($SelfiePath2, "/workspace/lab/selfies/") }
$files += ,@($TemplatePath, "/workspace/lab/templates/")
$files += ,@((Join-Path $ManifestDir "MANIFEST.sha256"), "/workspace/lab/movie/"); $files += ,@((Join-Path $ManifestDir "MANIFEST.crc"), "/workspace/lab/movie/")
foreach ($s in $podScripts) { $files += ,@((Join-Path $pod $s), "/workspace/lab/") }
foreach ($f in $files) { if (-not (Test-Path $f[0])) { throw "local file missing: $($f[0])" } }
# the manifests must contain exactly the 13 verified models as recorded in Session 6 (never invented hashes)
$rows = Get-Content $ReferenceRecord | Where-Object { $_ -match '\|' -and $_ -notmatch '^#' }
$want = @{}; foreach ($r in $rows) { $p = $r -split '\|' | ForEach-Object { $_.Trim() }; $want[$p[0]] = $p[4] }
$have = @{}; foreach ($l in Get-Content (Join-Path $ManifestDir "MANIFEST.sha256")) { if ($l -match '^([0-9a-f]{64})\s+(.+)$') { $have[$Matches[2]] = $Matches[1] } }
$crcN = @(Get-Content (Join-Path $ManifestDir "MANIFEST.crc") | Where-Object { $_ -match '^[0-9a-f]{8}\s+\S+' }).Count
if ($want.Count -ne 13) { throw "the Session 6 record does not list exactly 13 models" }
foreach ($k in $want.Keys) { if ($have[$k] -ne $want[$k]) { throw "MANIFEST.sha256 differs from the Session 6 record for $k" } }
if ($have.Count -ne 13 -or $crcN -ne 13) { throw "the manifests must list exactly the 13 verified models; found $($have.Count) and $crcN" }
Write-Host "Manifests OK: 13 verified models match the Session 6 record (CRC for all)."

# hash record for the Pod (the Pod scripts refuse any input that does not match). LF line endings, NOT Set-Content (Windows PowerShell writes CRLF and the Pod scripts refuse a CR)
$tmpDir = Join-Path $env:TEMP "quick_upload"; New-Item -ItemType Directory -Force $tmpDir | Out-Null   # the record keeps its final file name (pod_transfer.py keeps names)
$tmp = Join-Path $tmpDir "expected_sha256.txt"
$lines = @(("{0}  {1}" -f (Get-FileHash -Algorithm SHA256 $SelfiePath).Hash.ToLower(), $selfieName), ("{0}  {1}" -f (Get-FileHash -Algorithm SHA256 $TemplatePath).Hash.ToLower(), $tplName))
if ($SelfiePath2 -ne "") { $lines += ("{0}  {1}" -f (Get-FileHash -Algorithm SHA256 $SelfiePath2).Hash.ToLower(), $selfieName2) }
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
if ($Transfer -eq "bundle") {
  # ONE archive instead of one ssh session per file (the D1 test spent 4.9 min uploading 12 files). scripts\pod_bundle.py packs the files (and runs the image gate again, one file per
  # call, before writing anything), pod_transfer.py sends the archive (resume, stall kill, retries, SHA-256), the Pod unpacks it only if EVERY member is an allowed regular file.
  # The SHA-256 verification of every file below still runs unchanged.
  $bdir = Join-Path $tmpDir ("b_" + [guid]::NewGuid().ToString("N").Substring(0, 8)); $bundle = Join-Path $bdir "lab_bundle.tar"
  $ents = @(); foreach ($f in $files) { $rel = $f[1].Substring("/workspace/lab/".Length).TrimEnd('/'); $dst = if ($rel -eq "") { Split-Path $f[0] -Leaf } else { "$rel/" + (Split-Path $f[0] -Leaf) }; $ents += @("--entry", ($f[0] + "=" + $dst)) }
  if ($DryRun) { Write-Host "[dry-run] bundle $($files.Count) files into ONE archive, send it (pipe), unpack it on the Pod"; foreach ($f in $files) { Write-Host "[dry-run]   $($f[0]) -> ${dest}:$($f[1])" } }
  else {
    New-Item -ItemType Directory -Force $bdir | Out-Null
    & py -3.12 -I "$PSScriptRoot\pod_bundle.py" pack --out $bundle @ents; if ($LASTEXITCODE -ne 0) { throw "bundle packing failed or the image gate refused (exit $LASTEXITCODE). Nothing was uploaded." }
    $pa = @("-3.12", "-I", "$PSScriptRoot\pod_transfer.py", "up", "--host", $PodHost, "--port", "$PodPort", "--ssh", $SshCommand, "--to", "/workspace/lab/_incoming", "--retries", "$Retries", "--stall", "$StallSeconds")
    if ($KeyPath -ne "") { $pa += @("--key", $KeyPath) }
    & py @pa $bundle; if ($LASTEXITCODE -ne 0) { throw "bundle transfer failed (exit $LASTEXITCODE)" }
    $ra = @("-3.12", "-I", "$PSScriptRoot\pod_bundle.py", "remote", "unpack", "--host", $PodHost, "--port", "$PodPort", "--ssh", $SshCommand); if ($KeyPath -ne "") { $ra += @("--key", $KeyPath) }
    & py @ra; if ($LASTEXITCODE -ne 0) { throw "the Pod refused or failed to unpack the bundle (exit $LASTEXITCODE)" }
  }
}
else {
foreach ($f in $files) {
  if ($DryRun) { Write-Host "[dry-run] $Transfer $($f[0]) -> ${dest}:$($f[1])"; continue }
  if ($Transfer -eq "pipe") {
    $pa = @("-3.12", "-I", "$PSScriptRoot\pod_transfer.py", "up", "--host", $PodHost, "--port", "$PodPort", "--ssh", $SshCommand, "--to", $f[1].TrimEnd('/'), "--retries", "$Retries", "--stall", "$StallSeconds")
    if ($KeyPath -ne "") { $pa += @("--key", $KeyPath) }
    & py @pa $f[0]; if ($LASTEXITCODE -ne 0) { throw "pipe transfer failed for $($f[0]) (exit $LASTEXITCODE)" }
  }
  else { scp @sshOpts $f[0] "${dest}:$($f[1])"; if ($LASTEXITCODE -ne 0) { throw "scp failed for $($f[0])" } }
}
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
Write-Host "Next ON THE POD, in this order (stop the Pod yourself when it is over):"
Write-Host "  1) bash /workspace/lab/fetch_models_sharp.sh /workspace/lab/movie/MANIFEST.sha256 /workspace/lab/movie/MANIFEST.crc"
if ($SelfiePath2 -ne "") {
  Write-Host "  2) EXPECTED_POD_ID=$ApprovedPodId SELFIE=$selfieName SELFIE2=$selfieName2 RUNS=`"D1`" QUICK_TEMPLATE=$tplName QUICK_OCC=0 NO_NEW_RUN_AFTER_S=1080 HARD_STOP_S=1200 DEPLOY_EPOCH=<unix seconds when the Pod was deployed> nohup bash /workspace/lab/movie_batch.sh >> /workspace/lab/logs_movie_batch.txt 2>&1 < /dev/null &"
  Write-Host "     (photo 1 goes on the LEFT dancer, photo 2 on the RIGHT dancer by default; add DUO_ORDER1/2, DUO_POS1/2, DUO_FRAME, DUO_DIST to change that; see run_movie.sh)"
} else {
Write-Host "  2) EXPECTED_POD_ID=$ApprovedPodId SELFIE=$selfieName RUNS=`"Q1`" QUICK_TEMPLATE=$tplName QUICK_OCC=0 NO_NEW_RUN_AFTER_S=1080 HARD_STOP_S=1200 DEPLOY_EPOCH=<unix seconds when the Pod was deployed> nohup bash /workspace/lab/movie_batch.sh >> /workspace/lab/logs_movie_batch.txt 2>&1 < /dev/null &"
}
Write-Host "Then, on this PC: .\scripts\movie_download.ps1 -PodHost $PodHost -PodPort $PodPort -OutDir out\quick -LogDir notes\quick_logs"
