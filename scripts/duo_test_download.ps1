# First TWO-PERSON GPU test: download the finals, the kept pass-1 video(s), the logs, the duo_verify report/sheet and the job report into NEW local folders and verify SHA-256 against the
# Pod's own lists. NOT RUN YET.
# usage: .\scripts\duo_test_download.ps1 -PodHost <host> -PodPort <port> [-KeyPath <key>] [-Transfer scp|pipe] [-DryRun]
# Writes ONLY into new folders: out\duo_test (the stored finals), out\duo_test\pass1 (the kept intermediates: they contain ONE swapped face, private test material, git-ignored, never
# share it) and notes\duo_test_logs (+ \verify, \jobs). Refuses if any of them already holds finished files (unfinished *.part files of an interrupted pipe transfer are ignored so a
# retry can resume). Copy only; never deletes anything on the Pod or here.
# Verified means: the finals match <jobs>\logs\outputs_sha256.txt and the pass-1 files match keep\pass1_sha256.txt (the Pod's own lists), each list names at least one video, every listed
# video is present locally with the same SHA-256 and no video is present locally that the list does not name.
param(
  [Parameter(Mandatory=$true)][string]$PodHost,
  [Parameter(Mandatory=$true)][int]$PodPort,
  [string]$KeyPath = "",
  [string]$OutDir = "out\duo_test",
  [string]$LogDir = "notes\duo_test_logs",
  [ValidateSet("scp", "pipe")][string]$Transfer = "scp",
  [string]$SshCommand = "ssh",
  [ValidateRange(1, 10)][int]$Retries = 4,
  [ValidateRange(5, 600)][int]$StallSeconds = 30,
  [switch]$DryRun
)
$ErrorActionPreference = "Stop"
$P1Dir = Join-Path $OutDir "pass1"; $VerDir = Join-Path $LogDir "verify"; $JobDir = Join-Path $LogDir "jobs"
foreach ($d in $OutDir, $LogDir) {
  if ((Test-Path $d) -and (Get-ChildItem $d -Force | Where-Object { $_.Name -notlike "*.part" } | Select-Object -First 1)) { throw "$d already has files; refusing to overwrite." }
}
$sshOpts = @("-P", "$PodPort", "-o", "StrictHostKeyChecking=accept-new")
if ($KeyPath -ne "") { $sshOpts += @("-i", $KeyPath) }
$dest = "root@${PodHost}"
$R = "/workspace/lab"
if ($DryRun) { Write-Host "[dry-run] would copy $R/duo/jobs/storage/outputs/*.mp4 -> $OutDir, $R/duo/jobs/keep/* -> $P1Dir, $R/logs_duo/* -> $LogDir, $R/logs_duo/verify/* -> $VerDir, $R/duo/jobs/logs/* -> $JobDir ($Transfer), then verify SHA-256"; exit 0 }
foreach ($d in $OutDir, $P1Dir, $LogDir, $VerDir, $JobDir) { New-Item -ItemType Directory -Force $d | Out-Null }
if ($Transfer -eq "pipe") {
  $base = @("-3.12", "-I", "$PSScriptRoot\pod_transfer.py"); $common = @("--host", $PodHost, "--port", "$PodPort", "--ssh", $SshCommand, "--retries", "$Retries", "--stall", "$StallSeconds")
  if ($KeyPath -ne "") { $common += @("--key", $KeyPath) }
  & py @base down-dir @common --remote-dir $R/duo/jobs/storage/outputs --glob "*.mp4" --to $OutDir; if ($LASTEXITCODE -ne 0) { throw "pipe transfer of the finals failed (exit $LASTEXITCODE)" }
  & py @base down-dir @common --remote-dir $R/duo/jobs/keep --glob "*" --to $P1Dir;                   if ($LASTEXITCODE -ne 0) { throw "pipe transfer of the pass-1 files failed (exit $LASTEXITCODE)" }
  & py @base down-dir @common --remote-dir $R/logs_duo --glob "*" --to $LogDir;                       if ($LASTEXITCODE -ne 0) { throw "pipe transfer of the logs failed (exit $LASTEXITCODE)" }
  & py @base down-dir @common --remote-dir $R/logs_duo/verify --glob "*" --to $VerDir;                if ($LASTEXITCODE -ne 0) { throw "pipe transfer of the verify report failed (exit $LASTEXITCODE)" }
  & py @base down-dir @common --remote-dir $R/duo/jobs/logs --glob "*" --to $JobDir;                  if ($LASTEXITCODE -ne 0) { throw "pipe transfer of the job logs failed (exit $LASTEXITCODE)" }
  & py @base down @common --to $LogDir $R/logs_duo_batch.txt | Out-Null   # optional file: a failure here is not fatal
}
else {
  scp @sshOpts "${dest}:$R/duo/jobs/storage/outputs/*.mp4" "$OutDir\";  if ($LASTEXITCODE -ne 0) { throw "scp of the finals failed" }
  scp @sshOpts "${dest}:$R/duo/jobs/keep/*" "$P1Dir\";                  if ($LASTEXITCODE -ne 0) { throw "scp of the pass-1 files failed" }
  scp @sshOpts "${dest}:$R/logs_duo/*" "$LogDir\" 2>$null
  scp @sshOpts "${dest}:$R/logs_duo/verify/*" "$VerDir\";               if ($LASTEXITCODE -ne 0) { throw "scp of the verify report failed" }
  scp @sshOpts "${dest}:$R/duo/jobs/logs/*" "$JobDir\";                 if ($LASTEXITCODE -ne 0) { throw "scp of the job logs failed" }
  scp @sshOpts "${dest}:$R/logs_duo_batch.txt" "$LogDir\" 2>$null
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
Test-List (Join-Path $JobDir "outputs_sha256.txt") $OutDir "finals"
Test-List (Join-Path $P1Dir "pass1_sha256.txt") $P1Dir "pass 1"
$report | Tee-Object -FilePath (Join-Path $LogDir "download_verify.txt")
if ($ok) { Write-Host "DOWNLOAD VERIFIED. Next: look at $VerDir\duo_review_sheet.png and the two videos, then the report in docs/DUO_GPU_TEST_RUNSHEET.md section 7." } else { Write-Host "DOWNLOAD NOT VERIFIED"; exit 1 }
