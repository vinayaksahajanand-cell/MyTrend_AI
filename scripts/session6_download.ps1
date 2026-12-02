# Session 6: download the outputs, logs and metrics from the Pod into NEW local folders, then verify them. NOT RUN YET.
# usage (PowerShell, from the repo root):
#   .\scripts\session6_download.ps1 -PodHost <ip-or-host> -PodPort <ssh-port> [-KeyPath C:\path\to\private_key] [-DryRun]
# Writes ONLY into NEW folders out\session6 and notes\session6_logs; refuses to run if either already holds files.
# After copying, every video is hashed locally (SHA-256) and compared with the list the Pod wrote itself
# (logs6\outputs_sha256.txt). The result is saved to notes\session6_logs\download_verify.txt.
# It does not touch the Pod's files (copy only) and does not stop the Pod. You stop the Pod in the RunPod Console.
param(
  [Parameter(Mandatory=$true)][string]$PodHost,
  [Parameter(Mandatory=$true)][int]$PodPort,
  [string]$KeyPath = "",
  [switch]$DryRun
)
$ErrorActionPreference = "Stop"
foreach ($d in "out\session6", "notes\session6_logs") {
  if ((Test-Path $d) -and (Get-ChildItem $d -Force | Select-Object -First 1)) { throw "$d already has files; refusing to overwrite. Rename it first." }
}
$sshOpts = @("-P", "$PodPort", "-o", "StrictHostKeyChecking=accept-new")
if ($KeyPath -ne "") { $sshOpts += @("-i", $KeyPath) }
$dest = "root@${PodHost}"

if ($DryRun) {
  Write-Host "[dry-run] would create out\session6 and notes\session6_logs"
  Write-Host "[dry-run] scp ${dest}:/workspace/lab/out6/*.mp4 -> out\session6\"
  Write-Host "[dry-run] scp ${dest}:/workspace/lab/logs6/* and logs6_batch.txt -> notes\session6_logs\"
  Write-Host "[dry-run] would compare local SHA-256 with logs6\outputs_sha256.txt. DRY RUN DONE."; exit 0
}
foreach ($d in "out\session6", "notes\session6_logs") { New-Item -ItemType Directory -Force $d | Out-Null }

scp @sshOpts "${dest}:/workspace/lab/out6/*.mp4" "out\session6\"
if ($LASTEXITCODE -ne 0) { throw "scp of videos failed" }
scp @sshOpts "${dest}:/workspace/lab/logs6/*" "notes\session6_logs\"
if ($LASTEXITCODE -ne 0) { throw "scp of logs failed" }
scp @sshOpts "${dest}:/workspace/lab/logs6_batch.txt" "notes\session6_logs\"
if ($LASTEXITCODE -ne 0) { Write-Host "WARNING: logs6_batch.txt could not be copied" }

# verify against the Pod's own SHA-256 list
$listFile = "notes\session6_logs\outputs_sha256.txt"
$report = @()
$allOk = $true
if (-not (Test-Path $listFile)) { $allOk = $false; $report += "MISSING: $listFile (cannot verify hashes)" }
else {
  $podHash = @{}
  foreach ($line in Get-Content $listFile) { if ($line -match '^([0-9a-f]{64})\s+\*?(.+?)\s*$') { $podHash[$Matches[2]] = $Matches[1] } }
  foreach ($name in $podHash.Keys) {
    $p = Join-Path "out\session6" $name
    if (-not (Test-Path $p)) { $allOk = $false; $report += "MISSING LOCALLY: $name"; continue }
    $h = (Get-FileHash -Algorithm SHA256 $p).Hash.ToLower()
    if ($h -eq $podHash[$name]) { $report += "OK       $name" } else { $allOk = $false; $report += "MISMATCH $name" }
  }
  $report += "videos on the Pod list: $($podHash.Count); videos downloaded: $((Get-ChildItem out\session6 -Filter *.mp4).Count)"
}
$report | Tee-Object -FilePath "notes\session6_logs\download_verify.txt"
if ($allOk) { Write-Host "DOWNLOAD VERIFIED. Next: py -3.12 -I scripts\session6_verify.py ; then .\scripts\session6_backup.ps1" }
else { Write-Host "DOWNLOAD NOT VERIFIED: do not treat the files as safely saved; the Pod must stay running until fixed (tell me)."; exit 1 }
