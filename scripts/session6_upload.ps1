# Session 6: upload the approved inputs and scripts to the Pod (E1 + E3 only). NOT RUN YET.
# Needs a running Pod (you start it; billing starts then) and your SSH details. I never start, stop or modify the Pod.
# usage (PowerShell, from the repo root):
#   .\scripts\session6_upload.ps1 -PodHost <ip-or-host> -PodPort <ssh-port> [-KeyPath C:\path\to\private_key] [-DryRun]
# -DryRun prints what it WOULD do and runs nothing (safe to test; no connection is made).
# Uploads ONLY: 2 segments (male02_seg150-230_1080, female02_seg030-095_1080), 4 selfies (2, 28, 6, 17), 5 scripts.
# Not uploaded on purpose: male02_seg040-120_1080 (E4 is deferred), any other selfie or template.
# Creates folders with mkdir -p, deletes nothing, and verifies every upload with SHA-256 against the local file.
# POD IDENTITY IS CHECKED FIRST, before any folder is created or any file is sent: the script asks the Pod for its own id
# (only the RUNPOD_POD_ID value from the container's main process is read; no other variable is read or printed) and
# aborts with nothing transferred if the id is not exactly the approved one, cannot be read, or the check itself fails.
# The approved id is fixed in this file; there is no parameter or switch to override it.
param(
  [Parameter(Mandatory=$true)][string]$PodHost,
  [Parameter(Mandatory=$true)][int]$PodPort,
  [string]$KeyPath = "",
  [switch]$DryRun
)
$ErrorActionPreference = "Stop"
$sshOpts = @("-P", "$PodPort", "-o", "StrictHostKeyChecking=accept-new")
$sshCmdOpts = @("-p", "$PodPort", "-o", "StrictHostKeyChecking=accept-new")
if ($KeyPath -ne "") { $sshOpts += @("-i", $KeyPath); $sshCmdOpts += @("-i", $KeyPath) }
$dest = "root@${PodHost}"

$ApprovedPodId = "ps5kgq72hxzyo1"    # the only Pod approved for Session 6 (A40); replaces kcf35yr14r9r48 by the user's approval of 2026-11-27

$segments = "male02_seg150-230_1080.mp4", "female02_seg030-095_1080.mp4"
$selfies  = 2, 28, 6, 17
$scripts  = "run6.sh", "session6_batch.sh", "pod_identity.sh", "model_manifest.sh", "verify_pod.sh"

function Run-Remote([string]$cmd) {
  if ($DryRun) { Write-Host "[dry-run] ssh $dest `"$cmd`""; return "" }
  $out = ssh @sshCmdOpts $dest $cmd
  if ($LASTEXITCODE -ne 0) { throw "remote command failed: $cmd" }
  return $out
}
function Copy-Up([string[]]$files, [string]$remoteDir) {
  foreach ($f in $files) {
    if (-not (Test-Path $f)) { throw "local file missing: $f" }
    if ($DryRun) { Write-Host "[dry-run] scp $f -> ${dest}:$remoteDir"; continue }
    scp @sshOpts $f "${dest}:${remoteDir}"
    if ($LASTEXITCODE -ne 0) { throw "scp failed for $f" }
  }
}

function Confirm-PodIdentity {
  # The command extracts ONE variable by exact name from the container's main process (PID 1) and prints only its value.
  $cmd = "tr '\0' '\n' < /proc/1/environ 2>/dev/null | grep -m1 '^RUNPOD_POD_ID=' | cut -d= -f2-"
  if ($DryRun) { Write-Host "[dry-run] would verify the Pod id equals $ApprovedPodId BEFORE any transfer: ssh $dest `"$cmd`""; return }
  $out = ssh @sshCmdOpts $dest $cmd
  if ($LASTEXITCODE -ne 0) { throw "POD IDENTITY NOT CONFIRMED: the ssh identity check failed (exit code $LASTEXITCODE). Nothing was uploaded." }
  $seen = (($out | Out-String).Trim())
  if ($seen -eq "") { throw "POD IDENTITY NOT CONFIRMED: the Pod id could not be read. Nothing was uploaded." }
  if ($seen -cne $ApprovedPodId) { throw "WRONG POD: the connected Pod reports id '$seen' but the approved id is '$ApprovedPodId'. Nothing was uploaded." }
  Write-Host "Pod identity confirmed: $seen"
}

# CONSENT GATE (CPU only, no network): selfies may be uploaded only if the preflight passes. Runs before ANY file is hashed and before ANY ssh or scp call.
. "$PSScriptRoot\preflight_gate.ps1"
Invoke-SelfiePreflight -Files ($selfies | ForEach-Object { "selfies\selfie$_.jpg" })

# 1) local files and their SHA-256
$local = @{}
foreach ($t in $segments) { $local["templates/$t"] = "templates\$t" }
foreach ($n in $selfies)  { $local["selfies/selfie$n.jpg"] = "selfies\selfie$n.jpg" }
foreach ($s in $scripts)  { $local[$s] = "scripts\pod_experiments\$s" }
$localHash = @{}
foreach ($k in $local.Keys) {
  if (-not (Test-Path $local[$k])) { throw "local file missing: $($local[$k])" }
  $localHash[$k] = (Get-FileHash -Algorithm SHA256 $local[$k]).Hash.ToLower()
}
Write-Host "Local files OK:" $local.Count

# 1b) Pod identity: BEFORE any folder is created or any file is sent
Confirm-PodIdentity

# 2) folders (does not delete anything)
Run-Remote "mkdir -p /workspace/lab/templates /workspace/lab/selfies /workspace/lab/out6 /workspace/lab/logs6" | Out-Null

# 3) upload
Copy-Up ($segments | ForEach-Object { "templates\$_" }) "/workspace/lab/templates/"
Copy-Up ($selfies | ForEach-Object { "selfies\selfie$_.jpg" }) "/workspace/lab/selfies/"
Copy-Up ($scripts | ForEach-Object { "scripts\pod_experiments\$_" }) "/workspace/lab/"
Run-Remote "chmod +x /workspace/lab/*.sh" | Out-Null

# 4) verify by SHA-256 (only the files we uploaded; older files on the Pod are ignored)
if ($DryRun) { Write-Host "[dry-run] would compare SHA-256 of $($local.Count) files"; Write-Host "DRY RUN DONE."; exit 0 }
$remoteList = Run-Remote "cd /workspace/lab && sha256sum $($local.Keys -join ' ')"
$remoteHash = @{}
foreach ($line in ($remoteList -split "`n")) {
  if ($line -match '^([0-9a-f]{64})\s+\*?(.+?)\s*$') { $remoteHash[$Matches[2]] = $Matches[1] }
}
$bad = @()
foreach ($k in $local.Keys) {
  if ($remoteHash[$k] -ne $localHash[$k]) { $bad += $k }
}
if ($bad.Count -gt 0) { throw ("UPLOAD VERIFY FAILED for: " + ($bad -join ", ")) }
Write-Host "UPLOAD VERIFIED: $($local.Count) files match by SHA-256."
Write-Host "Next: bash /workspace/lab/pod_identity.sh (confirm the Pod id), then start the batch (see docs/SESSION6_RUNBOOK.md)."
