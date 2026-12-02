# Session 5: download outputs, logs and diagnostics from the pod. NOT RUN YET.
# usage (from the repo root, PowerShell):
#   .\scripts\session5_download.ps1 -PodHost <ip-or-host> -PodPort <ssh-port> [-KeyPath C:\path\to\private_key]
# Writes ONLY into NEW folders out\session5 and notes\session5_logs. Refuses to run if they already hold files,
# so nothing existing is overwritten. After it finishes, check the files, THEN tell me; the pod stays untouched.
param(
  [Parameter(Mandatory=$true)][string]$PodHost,
  [Parameter(Mandatory=$true)][int]$PodPort,
  [string]$KeyPath = ""
)
$ErrorActionPreference = "Stop"
foreach ($d in "out\session5", "notes\session5_logs") {
  if ((Test-Path $d) -and (Get-ChildItem $d -Force | Select-Object -First 1)) { throw "$d already has files; refusing to overwrite. Rename it first." }
  New-Item -ItemType Directory -Force $d | Out-Null
}
$sshOpts = @("-P", "$PodPort", "-o", "StrictHostKeyChecking=accept-new")
if ($KeyPath -ne "") { $sshOpts += @("-i", $KeyPath) }
$dest = "root@${PodHost}"

# videos (12 swap outputs + 2 detection diagnostics; 1080p files are about 37 MB each, so allow a few minutes)
scp @sshOpts "${dest}:/workspace/lab/out5/*.mp4" "out\session5\"
# logs, metrics, GPU samples, pre-flight, batch log
scp @sshOpts "${dest}:/workspace/lab/logs5/*" "notes\session5_logs\"
scp @sshOpts "${dest}:/workspace/lab/logs5_batch.txt" "notes\session5_logs\"

Write-Host "Downloaded. Files:"; Get-ChildItem out\session5 | Select-Object Name, Length
Write-Host "Next (local, CPU): py -3.12 -I scripts\session5_verify_all.py"
Write-Host "Then you can stop the pod in the RunPod console (I will give the cost-reminder block)."
