# Sharpness test (docs/SHARPNESS_TEST_PLAN.md): download the outputs and logs into NEW local folders and verify SHA-256 against the Pod's own list.
# NOT RUN YET. usage: .\scripts\sharp_download.ps1 -PodHost <host> -PodPort <port> [-KeyPath <key>] [-DryRun]
# Writes ONLY into new folders out\sharp and notes\sharp_logs (refuses if either already holds files). Copy only; never deletes.
# Verified means: the Pod's outputs_sha256.txt exists and lists at least one video, every listed video is present locally with the same SHA-256,
# and no video is present locally that the list does not name.
param(
  [Parameter(Mandatory=$true)][string]$PodHost,
  [Parameter(Mandatory=$true)][int]$PodPort,
  [string]$KeyPath = "",
  [string]$OutDir = "out\sharp",
  [string]$LogDir = "notes\sharp_logs",
  [switch]$DryRun
)
$ErrorActionPreference = "Stop"
foreach ($d in $OutDir, $LogDir) {
  if ((Test-Path $d) -and (Get-ChildItem $d -Force | Select-Object -First 1)) { throw "$d already has files; refusing to overwrite." }
}
$sshOpts = @("-P", "$PodPort", "-o", "StrictHostKeyChecking=accept-new")
if ($KeyPath -ne "") { $sshOpts += @("-i", $KeyPath) }
$dest = "root@${PodHost}"
if ($DryRun) { Write-Host "[dry-run] would copy out_sharp/*.mp4 -> $OutDir and logs_sharp/* -> $LogDir, then verify SHA-256"; exit 0 }
foreach ($d in $OutDir, $LogDir) { New-Item -ItemType Directory -Force $d | Out-Null }
scp @sshOpts "${dest}:/workspace/lab/out_sharp/*.mp4" "$OutDir\"
if ($LASTEXITCODE -ne 0) { throw "scp of videos failed" }
scp @sshOpts "${dest}:/workspace/lab/logs_sharp/*" "$LogDir\"
if ($LASTEXITCODE -ne 0) { throw "scp of logs failed" }
scp @sshOpts "${dest}:/workspace/lab/logs_sharp_batch.txt" "$LogDir\" 2>$null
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
if ($ok) { Write-Host "DOWNLOAD VERIFIED. Next: py -3.12 -I scripts\sharp_measure.py measure ... (see docs/SHARPNESS_TEST_PLAN.md section 7)" } else { Write-Host "DOWNLOAD NOT VERIFIED"; exit 1 }
