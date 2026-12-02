# Gate 2A real-worker test: download the outputs and logs into NEW local folders and verify SHA-256 against the Pod's own list.
# NOT RUN YET. usage: .\scripts\gate2a_download.ps1 -PodHost <host> -PodPort <port> [-KeyPath <key>] [-Transfer scp|pipe] [-DryRun]
# Writes ONLY into new folders out\gate2a and notes\gate2a_logs (refuses if either already holds finished files; unfinished *.part files from an interrupted
# pipe transfer are ignored by that check so a retry can resume). Copy only; never deletes.
# -Transfer pipe uses scripts\pod_transfer.py over the ssh command channel (resumes after a dropped connection, kills a stalled transfer, retries each file
# at most -Retries times, verifies each file by SHA-256 before it gets its final name); pipe is the default here.
# Verified means: the Pod's outputs_sha256.txt exists and lists at least one video, every listed video is present locally with the same SHA-256,
# and no video is present locally that the list does not name.
param(
  [Parameter(Mandatory=$true)][string]$PodHost,
  [Parameter(Mandatory=$true)][int]$PodPort,
  [string]$KeyPath = "",
  [string]$OutDir = "out\gate2a",
  [string]$LogDir = "notes\gate2a_logs",
  [ValidateSet("scp", "pipe")][string]$Transfer = "pipe",
  [string]$SshCommand = "ssh",
  [ValidateRange(1, 10)][int]$Retries = 4,
  [ValidateRange(5, 600)][int]$StallSeconds = 30,
  [switch]$DryRun
)
$ErrorActionPreference = "Stop"
foreach ($d in $OutDir, $LogDir) {
  if ((Test-Path $d) -and (Get-ChildItem $d -Force | Where-Object { $_.Name -notlike "*.part" } | Select-Object -First 1)) { throw "$d already has files; refusing to overwrite." }
}
$sshOpts = @("-P", "$PodPort", "-o", "StrictHostKeyChecking=accept-new")
if ($KeyPath -ne "") { $sshOpts += @("-i", $KeyPath) }
$dest = "root@${PodHost}"
if ($DryRun) { Write-Host "[dry-run] would copy storage/outputs/*.mp4 -> $OutDir and logs/* -> $LogDir ($Transfer), then verify SHA-256"; exit 0 }
foreach ($d in $OutDir, $LogDir) { New-Item -ItemType Directory -Force $d | Out-Null }
if ($Transfer -eq "pipe") {
  $base = @("-3.12", "-I", "$PSScriptRoot\pod_transfer.py"); $common = @("--host", $PodHost, "--port", "$PodPort", "--ssh", $SshCommand, "--retries", "$Retries", "--stall", "$StallSeconds")
  if ($KeyPath -ne "") { $common += @("--key", $KeyPath) }
  & py @base down-dir @common --remote-dir /workspace/lab/gate2a/storage/outputs --glob "*.mp4" --to $OutDir
  if ($LASTEXITCODE -ne 0) { throw "pipe transfer of the videos failed (exit $LASTEXITCODE)" }
  & py @base down-dir @common --remote-dir /workspace/lab/gate2a/logs --glob "*" --to $LogDir
  if ($LASTEXITCODE -ne 0) { throw "pipe transfer of the logs failed (exit $LASTEXITCODE)" }
  & py @base down @common --to $LogDir /workspace/lab/gate2a/logs/outputs_sha256.txt | Out-Null   # optional file: a failure here is not fatal
}
else {
  scp @sshOpts "${dest}:/workspace/lab/gate2a/storage/outputs/*.mp4" "$OutDir\"
  if ($LASTEXITCODE -ne 0) { throw "scp of videos failed" }
  scp @sshOpts "${dest}:/workspace/lab/gate2a/logs/*" "$LogDir\"
  if ($LASTEXITCODE -ne 0) { throw "scp of logs failed" }
  scp @sshOpts "${dest}:/workspace/lab/gate2a/logs/outputs_sha256.txt" "$LogDir\" 2>$null
}
$list = Join-Path $LogDir "outputs_sha256.txt"; $report = @(); $ok = $true
if (-not (Test-Path $list)) { $ok = $false; $report += "MISSING: $list" }
else {
  $pod = @{}
  foreach ($l in Get-Content $list) { if ($l -match '^([0-9a-f]{64})\s+\*?(.+?)\s*$') { $pod[$Matches[2]] = $Matches[1] } }
  if ($pod.Count -eq 0) { $ok = $false; $report += "EMPTY LIST: the Pod's outputs_sha256.txt names no video" }
  foreach ($n in $pod.Keys) {
    $p = Join-Path $OutDir $n
    if (-not (Test-Path $p)) { $ok = $false; $report += "MISSING LOCALLY: $n"; continue }
    if ((Get-FileHash -Algorithm SHA256 $p).Hash.ToLower() -eq $pod[$n]) { $report += "OK       $n" } else { $ok = $false; $report += "MISMATCH $n" }
  }
  foreach ($f in Get-ChildItem $OutDir -Filter *.mp4) { if (-not $pod.ContainsKey($f.Name)) { $ok = $false; $report += "NOT IN THE POD LIST: $($f.Name)" } }
}
$report | Tee-Object -FilePath (Join-Path $LogDir "download_verify.txt")
if ($ok) { Write-Host "DOWNLOAD VERIFIED. Next: the analysis in notes/gate2a_real_worker_preparation_2026-11-30.md (frames vs baseline, verify_swap, tags, label region, cost record)" } else { Write-Host "DOWNLOAD NOT VERIFIED"; exit 1 }
