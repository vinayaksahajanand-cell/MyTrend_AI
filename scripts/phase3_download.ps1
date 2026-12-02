# Phase 3: download the logs (and the render output if there is one) into NEW local folders and verify SHA-256. NOT RUN YET.
# usage: .\scripts\phase3_download.ps1 -PodHost <host> -PodPort <port> [-KeyPath <key>] [-DryRun]
# Writes only into new folders out\phase3 and notes\phase3_logs (refuses if either already holds files). Copy only; never deletes.
param([Parameter(Mandatory=$true)][string]$PodHost, [Parameter(Mandatory=$true)][int]$PodPort, [string]$KeyPath = "", [switch]$DryRun)
$ErrorActionPreference = "Stop"
foreach ($d in "out\phase3", "notes\phase3_logs") { if ((Test-Path $d) -and (Get-ChildItem $d -Force | Select-Object -First 1)) { throw "$d already has files; refusing to overwrite." } }
$sshOpts = @("-P", "$PodPort", "-o", "StrictHostKeyChecking=accept-new"); if ($KeyPath -ne "") { $sshOpts += @("-i", $KeyPath) }
$dest = "root@${PodHost}"
if ($DryRun) { Write-Host "[dry-run] would copy logs_phase3/* and out_phase3/PHASE3_*.mp4 into notes\phase3_logs and out\phase3, then verify SHA-256"; exit 0 }
foreach ($d in "out\phase3", "notes\phase3_logs") { New-Item -ItemType Directory -Force $d | Out-Null }
scp @sshOpts "${dest}:/workspace/lab/logs_phase3/*" "notes\phase3_logs\"; if ($LASTEXITCODE -ne 0) { throw "scp of logs failed" }
scp @sshOpts "${dest}:/workspace/lab/logs_phase3_run.txt" "notes\phase3_logs\" 2>$null
scp @sshOpts "${dest}:/workspace/lab/out_phase3/PHASE3_*.mp4" "out\phase3\" 2>$null
$ok = $true; $rep = @(); $list = "notes\phase3_logs\outputs_sha256.txt"
if (Test-Path $list) {
  foreach ($l in Get-Content $list) { if ($l -match '^([0-9a-f]{64})\s+\*?(.+?)\s*$') {
    $p = Join-Path "out\phase3" $Matches[2]
    if ((Test-Path $p) -and ((Get-FileHash -Algorithm SHA256 $p).Hash.ToLower() -eq $Matches[1])) { $rep += "OK       $($Matches[2])" } else { $ok = $false; $rep += "MISMATCH/MISSING $($Matches[2])" } } }
} else { $rep += "no output list (the render stage did not run, which is expected when it is gated)" }
$rep | Tee-Object -FilePath "notes\phase3_logs\download_verify.txt"
if ($ok) { Write-Host "DOWNLOAD DONE" } else { Write-Host "DOWNLOAD NOT VERIFIED"; exit 1 }
