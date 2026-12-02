# extra1 (private technical evaluation, see CLAUDE.md): upload the 3 authorized assets and the scripts. NOT RUN YET.
# usage (PowerShell, repo root):
#   .\scripts\extra1_upload.ps1 -ApprovedPodId <id the owner approved for extra1> -PodHost <host> -PodPort <port> [-KeyPath <key>] [-DryRun]
# -ApprovedPodId is MANDATORY and has no default: the owner's approval of this session names the Pod.
# Order of checks, all before anything is sent: (1) the 3 assets exist and match the SHA-256 values recorded in
# notes/extra1/authorization.json; (2) the Pod reports exactly -ApprovedPodId (only RUNPOD_POD_ID is read); any mismatch,
# unreadable id or failed check aborts with nothing transferred. Then: mkdir -p, upload, SHA-256 verification. Deletes nothing.
param(
  [Parameter(Mandatory=$true)][string]$ApprovedPodId,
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
$scripts = "run_extra1.sh", "extra1_batch.sh", "pod_identity.sh", "model_manifest.sh", "verify_pod.sh"

# (1) authorization record vs the files on disk
$rec = Get-Content "notes\extra1\authorization.json" -Raw | ConvertFrom-Json
# CONSENT GATE (extra1 exception mode, CPU only, no network): the assets must match the owner-recorded exception. Runs before ANY ssh or scp call.
. "$PSScriptRoot\preflight_gate.ps1"
Invoke-SelfiePreflight -Mode extra1 -Files ($rec.assets | ForEach-Object { $_.file })
$assets = @{}
foreach ($a in $rec.assets) {
  if (-not (Test-Path $a.file)) { throw "authorized asset missing: $($a.file)" }
  $h = (Get-FileHash -Algorithm SHA256 $a.file).Hash.ToLower()
  if ($h -ne $a.sha256) { throw "ASSET CHANGED since it was authorized: $($a.file). Not uploading." }
  $assets[$a.file] = $h
}
if ($assets.Count -ne 3) { throw "the authorization record must list exactly 3 assets" }
$tmp = Join-Path $env:TEMP "extra1_expected_sha256.txt"
($rec.assets | ForEach-Object { "{0}  {1}" -f $_.sha256, (Split-Path $_.file -Leaf) }) | Set-Content $tmp -Encoding ascii
foreach ($s in $scripts) { if (-not (Test-Path "scripts\pod_experiments\$s")) { throw "script missing: $s" } }
Write-Host "Authorization record OK: 3 assets match their recorded SHA-256."

function Run-Remote([string]$cmd) {
  if ($DryRun) { Write-Host "[dry-run] ssh $dest `"$cmd`""; return "" }
  $out = ssh @sshCmdOpts $dest $cmd
  if ($LASTEXITCODE -ne 0) { throw "remote command failed: $cmd" }
  return $out
}
function Copy-Up([string]$src, [string]$remoteDir) {
  if ($DryRun) { Write-Host "[dry-run] scp $src -> ${dest}:$remoteDir"; return }
  scp @sshOpts $src "${dest}:${remoteDir}"
  if ($LASTEXITCODE -ne 0) { throw "scp failed for $src" }
}

# (2) Pod identity BEFORE any transfer
$cmd = "tr '\0' '\n' < /proc/1/environ 2>/dev/null | grep -m1 '^RUNPOD_POD_ID=' | cut -d= -f2-"
if ($DryRun) { Write-Host "[dry-run] would verify the Pod id equals $ApprovedPodId BEFORE any transfer" }
else {
  $out = ssh @sshCmdOpts $dest $cmd
  if ($LASTEXITCODE -ne 0) { throw "POD IDENTITY NOT CONFIRMED: the ssh identity check failed (exit $LASTEXITCODE). Nothing was uploaded." }
  $seen = (($out | Out-String).Trim())
  if ($seen -eq "") { throw "POD IDENTITY NOT CONFIRMED: the Pod id could not be read. Nothing was uploaded." }
  if ($seen -cne $ApprovedPodId) { throw "WRONG POD: the Pod reports '$seen' but the approved id is '$ApprovedPodId'. Nothing was uploaded." }
  Write-Host "Pod identity confirmed: $seen"
}

Run-Remote "mkdir -p /workspace/lab/extra1 /workspace/lab/out_extra1 /workspace/lab/logs_extra1" | Out-Null
foreach ($f in $assets.Keys) { Copy-Up $f "/workspace/lab/extra1/" }
Copy-Up $tmp "/workspace/lab/extra1/expected_sha256.txt"
foreach ($s in $scripts) { Copy-Up "scripts\pod_experiments\$s" "/workspace/lab/" }
Run-Remote "chmod +x /workspace/lab/*.sh" | Out-Null
if ($DryRun) { Write-Host "DRY RUN DONE."; exit 0 }

$names = ($assets.Keys | ForEach-Object { "extra1/" + (Split-Path $_ -Leaf) }) -join ' '
$rl = Run-Remote "cd /workspace/lab && sha256sum $names"
$remote = @{}
foreach ($line in ($rl -split "`n")) { if ($line -match '^([0-9a-f]{64})\s+\*?(.+?)\s*$') { $remote[$Matches[2]] = $Matches[1] } }
foreach ($f in $assets.Keys) {
  if ($remote["extra1/" + (Split-Path $f -Leaf)] -ne $assets[$f]) { throw "UPLOAD VERIFY FAILED for $f" }
}
Write-Host "UPLOAD VERIFIED: the 3 assets match by SHA-256 on the Pod."
