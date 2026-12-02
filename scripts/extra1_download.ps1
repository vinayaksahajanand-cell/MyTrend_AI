# extra1: download outputs and logs into NEW local folders and verify SHA-256 against the Pod's own list. NOT RUN YET.
# usage: .\scripts\extra1_download.ps1 -PodHost <host> -PodPort <port> [-KeyPath <key>] [-DryRun]
# Writes ONLY into new folders out\extra1 and notes\extra1_logs (refuses if either already holds files). Copy only.
param(
  [Parameter(Mandatory=$true)][string]$PodHost,
  [Parameter(Mandatory=$true)][int]$PodPort,
  [string]$KeyPath = "",
  [switch]$DryRun
)
$ErrorActionPreference = "Stop"
foreach ($d in "out\extra1", "notes\extra1_logs") {
  if ((Test-Path $d) -and (Get-ChildItem $d -Force | Select-Object -First 1)) { throw "$d already has files; refusing to overwrite." }
}
$sshOpts = @("-P", "$PodPort", "-o", "StrictHostKeyChecking=accept-new")
if ($KeyPath -ne "") { $sshOpts += @("-i", $KeyPath) }
$dest = "root@${PodHost}"
if ($DryRun) { Write-Host "[dry-run] would copy PRIVATE_TEST_ONLY_*.mp4 -> out\extra1 and logs_extra1/* -> notes\extra1_logs, then verify SHA-256"; exit 0 }
foreach ($d in "out\extra1", "notes\extra1_logs") { New-Item -ItemType Directory -Force $d | Out-Null }
scp @sshOpts "${dest}:/workspace/lab/out_extra1/PRIVATE_TEST_ONLY_*.mp4" "out\extra1\"
if ($LASTEXITCODE -ne 0) { throw "scp of videos failed" }
scp @sshOpts "${dest}:/workspace/lab/logs_extra1/*" "notes\extra1_logs\"
if ($LASTEXITCODE -ne 0) { throw "scp of logs failed" }
scp @sshOpts "${dest}:/workspace/lab/logs_extra1_batch.txt" "notes\extra1_logs\" 2>$null
$list = "notes\extra1_logs\outputs_sha256.txt"; $report = @(); $ok = $true
if (-not (Test-Path $list)) { $ok = $false; $report += "MISSING: $list" }
else {
  $pod = @{}
  foreach ($l in Get-Content $list) { if ($l -match '^([0-9a-f]{64})\s+\*?(.+?)\s*$') { $pod[$Matches[2]] = $Matches[1] } }
  foreach ($n in $pod.Keys) {
    $p = Join-Path "out\extra1" $n
    if (-not (Test-Path $p)) { $ok = $false; $report += "MISSING LOCALLY: $n"; continue }
    if ((Get-FileHash -Algorithm SHA256 $p).Hash.ToLower() -eq $pod[$n]) { $report += "OK       $n" } else { $ok = $false; $report += "MISMATCH $n" }
  }
}
$report | Tee-Object -FilePath "notes\extra1_logs\download_verify.txt"
if ($ok) { Write-Host "DOWNLOAD VERIFIED. Next: py -3.12 -I scripts\extra1_verify.py" } else { Write-Host "DOWNLOAD NOT VERIFIED"; exit 1 }
