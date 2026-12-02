# GPU performance validation: download outputs and logs into NEW local folders and verify SHA-256 against the Pod's own lists. NOT RUN YET.
# usage: .\scripts\perf_download.ps1 -PodHost <host> -PodPort <port> [-KeyPath <key>] [-Transfer scp|pipe] [-DryRun]
# Writes ONLY into new folders out\perf and notes\perf_logs (refuses if either already holds finished files; unfinished *.part files from an interrupted pipe transfer are
# ignored by that check so a retry can resume). Copy only; never deletes. Sources on the Pod: out_perf\*.mp4 + logs_perf\* (batch, verify), perf\jobs\logs\* (worker jobs),
# perf\jobs\storage\outputs\*.mp4 (the worker jobs' final videos), logs_perf_batch.txt.
# Verified means: for the batch videos the Pod's outputs_sha256.txt exists, lists at least one video, every listed video is present locally with the same SHA-256 and no
# video is present locally that the list does not name. The worker-job videos (out\perf\jobs\) are verified against perf\jobs\logs\outputs_sha256.txt the same way.
param(
  [Parameter(Mandatory=$true)][string]$PodHost,
  [Parameter(Mandatory=$true)][int]$PodPort,
  [string]$KeyPath = "",
  [string]$OutDir = "out\perf",
  [string]$LogDir = "notes\perf_logs",
  [ValidateSet("scp", "pipe")][string]$Transfer = "scp",
  [string]$SshCommand = "ssh",
  [ValidateRange(1, 10)][int]$Retries = 4,
  [ValidateRange(5, 600)][int]$StallSeconds = 30,
  [switch]$DryRun
)
$ErrorActionPreference = "Stop"
$JobsOut = Join-Path $OutDir "jobs"; $JobsLog = Join-Path $LogDir "jobs"
foreach ($d in $OutDir, $LogDir) {
  if ((Test-Path $d) -and (Get-ChildItem $d -Force | Where-Object { $_.Name -notlike "*.part" } | Select-Object -First 1)) { throw "$d already has files; refusing to overwrite." }
}
$sshOpts = @("-P", "$PodPort", "-o", "StrictHostKeyChecking=accept-new")
if ($KeyPath -ne "") { $sshOpts += @("-i", $KeyPath) }
$dest = "root@${PodHost}"
if ($DryRun) { Write-Host "[dry-run] would copy out_perf/*.mp4 -> $OutDir, logs_perf/* -> $LogDir, perf/jobs/logs/* -> $JobsLog, perf/jobs/storage/outputs/*.mp4 -> $JobsOut ($Transfer), then verify SHA-256"; exit 0 }
foreach ($d in $OutDir, $LogDir, $JobsOut, $JobsLog) { New-Item -ItemType Directory -Force $d | Out-Null }
if ($Transfer -eq "pipe") {
  $base = @("-3.12", "-I", "$PSScriptRoot\pod_transfer.py"); $common = @("--host", $PodHost, "--port", "$PodPort", "--ssh", $SshCommand, "--retries", "$Retries", "--stall", "$StallSeconds")
  if ($KeyPath -ne "") { $common += @("--key", $KeyPath) }
  & py @base down-dir @common --remote-dir /workspace/lab/out_perf --glob "*.mp4" --to $OutDir;                      if ($LASTEXITCODE -ne 0) { throw "pipe transfer of the videos failed (exit $LASTEXITCODE)" }
  & py @base down-dir @common --remote-dir /workspace/lab/logs_perf --glob "*" --to $LogDir;                         if ($LASTEXITCODE -ne 0) { throw "pipe transfer of the logs failed (exit $LASTEXITCODE)" }
  & py @base down-dir @common --remote-dir /workspace/lab/perf/jobs/logs --glob "*" --to $JobsLog;                   if ($LASTEXITCODE -ne 0) { throw "pipe transfer of the job logs failed (exit $LASTEXITCODE)" }
  & py @base down-dir @common --remote-dir /workspace/lab/perf/jobs/storage/outputs --glob "*.mp4" --to $JobsOut;    if ($LASTEXITCODE -ne 0) { throw "pipe transfer of the job videos failed (exit $LASTEXITCODE)" }
  & py @base down @common --to $LogDir /workspace/lab/logs_perf_batch.txt | Out-Null   # optional file: a failure here is not fatal
}
else {
  scp @sshOpts "${dest}:/workspace/lab/out_perf/*.mp4" "$OutDir\";                         if ($LASTEXITCODE -ne 0) { throw "scp of videos failed" }
  scp @sshOpts "${dest}:/workspace/lab/logs_perf/*" "$LogDir\";                            if ($LASTEXITCODE -ne 0) { throw "scp of logs failed" }
  scp @sshOpts "${dest}:/workspace/lab/perf/jobs/logs/*" "$JobsLog\";                      if ($LASTEXITCODE -ne 0) { throw "scp of job logs failed" }
  scp @sshOpts "${dest}:/workspace/lab/perf/jobs/storage/outputs/*.mp4" "$JobsOut\";       if ($LASTEXITCODE -ne 0) { throw "scp of job videos failed" }
  scp @sshOpts "${dest}:/workspace/lab/logs_perf_batch.txt" "$LogDir\" 2>$null
}
$report = @(); $ok = $true
function Test-List([string]$list, [string]$dir, [string]$what) {
  if (-not (Test-Path $list)) { $script:ok = $false; $script:report += "MISSING: $list"; return }
  $podh = @{}
  foreach ($l in Get-Content $list) { if ($l -match '^([0-9a-f]{64})\s+\*?(.+?)\s*$') { $podh[$Matches[2]] = $Matches[1] } }
  if ($podh.Count -eq 0) { $script:ok = $false; $script:report += "EMPTY LIST ($what): the Pod's list names no video"; return }
  foreach ($n in $podh.Keys) {
    $p = Join-Path $dir $n
    if (-not (Test-Path $p)) { $script:ok = $false; $script:report += "MISSING LOCALLY ($what): $n"; continue }
    if ((Get-FileHash -Algorithm SHA256 $p).Hash.ToLower() -eq $podh[$n]) { $script:report += "OK       ($what) $n" } else { $script:ok = $false; $script:report += "MISMATCH ($what) $n" }
  }
  foreach ($f in Get-ChildItem $dir -Filter *.mp4) { if (-not $podh.ContainsKey($f.Name)) { $script:ok = $false; $script:report += "NOT IN THE POD LIST ($what): $($f.Name)" } }
}
Test-List (Join-Path $LogDir "outputs_sha256.txt") $OutDir "batch"
if (Test-Path (Join-Path $JobsLog "outputs_sha256.txt")) { Test-List (Join-Path $JobsLog "outputs_sha256.txt") $JobsOut "worker jobs" } else { $report += "NOTE: no worker-job list (the jobs step was not run); nothing to verify there" }
$report | Tee-Object -FilePath (Join-Path $LogDir "download_verify.txt")
if ($ok) { Write-Host "DOWNLOAD VERIFIED. Next: py -3.12 -I scripts\perf_report.py --logs $LogDir" } else { Write-Host "DOWNLOAD NOT VERIFIED"; exit 1 }
