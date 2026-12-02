# Phase 3 test of the replacement-Pod image: upload, run and poll. NOT RUN YET. See docs/INFRA_PHASE3_PLAN.md.
# usage (PowerShell, repo root):
#   .\scripts\phase3_run.ps1 -ApprovedPodId <id> -PodHost <host> -PodPort <port> [-KeyPath <key>] [-ApproveSelfie2Reuse] [-DryRun]
# -ApprovedPodId is MANDATORY (no default). The Pod id is verified FIRST, before anything is sent.
# By default the wrapper sends ONLY the two model manifests (a few KB) and phase3_check.sh: the render stage stays gated.
# -ApproveSelfie2Reuse is the owner's explicit approval to reuse selfie2: only then are selfie2.jpg and the male02 segment sent and the
# render stage enabled. Nothing from extra1, no celebrity image and no other selfie can be sent by this script. Deletes nothing.
param(
  [Parameter(Mandatory=$true)][string]$ApprovedPodId,
  [Parameter(Mandatory=$true)][string]$PodHost,
  [Parameter(Mandatory=$true)][int]$PodPort,
  [string]$KeyPath = "",
  [switch]$ApproveSelfie2Reuse,
  [switch]$DryRun
)
$ErrorActionPreference = "Stop"
$sshOpts = @("-P", "$PodPort", "-o", "StrictHostKeyChecking=accept-new"); $sshCmdOpts = @("-p", "$PodPort", "-o", "StrictHostKeyChecking=accept-new")
if ($KeyPath -ne "") { $sshOpts += @("-i", $KeyPath); $sshCmdOpts += @("-i", $KeyPath) }
$dest = "root@${PodHost}"
$M = "infra_models\facefusion-3.9.2"
$files = @(@("$M\MANIFEST.sha256", "/workspace/lab/phase3/"), @("$M\MANIFEST.crc", "/workspace/lab/phase3/"), @("scripts\pod_experiments\phase3_check.sh", "/workspace/lab/"))
$tmp = $null
if ($ApproveSelfie2Reuse) {
  $sel = "selfies\selfie2.jpg"; $seg = "templates\male02_seg150-230_1080.mp4"
  # CONSENT GATE (CPU only, no network): the selfie may be uploaded only if the preflight passes. Runs before ANY file is hashed and before ANY ssh or scp call.
  . "$PSScriptRoot\preflight_gate.ps1"
  Invoke-SelfiePreflight -Files @($sel)
  foreach ($f in $sel, $seg) { if (-not (Test-Path $f)) { throw "render input missing: $f" } }
  $tmp = Join-Path $env:TEMP "phase3_expected_sha256.txt"
  @(("{0}  {1}" -f (Get-FileHash -Algorithm SHA256 $sel).Hash.ToLower(), "selfie2.jpg"), ("{0}  {1}" -f (Get-FileHash -Algorithm SHA256 $seg).Hash.ToLower(), "male02_seg150-230_1080.mp4")) | Set-Content $tmp -Encoding ascii
  $files += ,@($sel, "/workspace/lab/phase3/"); $files += ,@($seg, "/workspace/lab/phase3/"); $files += ,@($tmp, "/workspace/lab/phase3/expected_sha256.txt")
}
foreach ($f in $files) { if (-not (Test-Path $f[0])) { throw "local file missing: $($f[0])" } }

# manifests must still match the Session 6 record (never invented hashes)
$rows = Get-Content "notes\session6_logs\models_after.txt" | Where-Object { $_ -match '\|' -and $_ -notmatch '^#' }
$want = @{}; foreach ($r in $rows) { $p = $r -split '\|' | ForEach-Object { $_.Trim() }; $want[$p[0]] = $p[4] }
$have = @{}; foreach ($l in Get-Content "$M\MANIFEST.sha256") { if ($l -match '^([0-9a-f]{64})\s+(.+)$') { $have[$Matches[2]] = $Matches[1] } }
if ($want.Count -ne 13 -or $have.Count -ne 13) { throw "manifest or Session 6 record does not list exactly 13 models" }
foreach ($k in $want.Keys) { if ($have[$k] -ne $want[$k]) { throw "MANIFEST.sha256 differs from the Session 6 record for $k" } }
Write-Host "Manifests match the Session 6 record (13 models)."

# Pod identity BEFORE any transfer
$cmd = "tr '\0' '\n' < /proc/1/environ 2>/dev/null | grep -m1 '^RUNPOD_POD_ID=' | cut -d= -f2-"
if ($DryRun) { Write-Host "[dry-run] would verify the Pod id equals $ApprovedPodId BEFORE any transfer" }
else {
  $out = ssh @sshCmdOpts $dest $cmd
  if ($LASTEXITCODE -ne 0) { throw "POD IDENTITY NOT CONFIRMED: the ssh check failed (exit $LASTEXITCODE). Nothing was uploaded." }
  $seen = (($out | Out-String).Trim())
  if ($seen -eq "") { throw "POD IDENTITY NOT CONFIRMED: the Pod id could not be read. Nothing was uploaded." }
  if ($seen -cne $ApprovedPodId) { throw "WRONG POD: the Pod reports '$seen' but the approved id is '$ApprovedPodId'. Nothing was uploaded." }
  Write-Host "Pod identity confirmed: $seen"
}
function Remote([string]$c) { if ($DryRun) { Write-Host "[dry-run] ssh $dest `"$c`""; return "" }; $o = ssh @sshCmdOpts $dest $c; if ($LASTEXITCODE -ne 0) { throw "remote command failed: $c" }; return $o }
Remote "mkdir -p /workspace/lab/phase3 /workspace/lab/out_phase3 /workspace/lab/logs_phase3" | Out-Null
foreach ($f in $files) {
  if ($DryRun) { Write-Host "[dry-run] scp $($f[0]) -> ${dest}:$($f[1])"; continue }
  scp @sshOpts $f[0] "${dest}:$($f[1])"; if ($LASTEXITCODE -ne 0) { throw "scp failed for $($f[0])" }
}
$render = if ($ApproveSelfie2Reuse) { "RENDER_APPROVED=selfie2_male02_seg150-230 " } else { "" }
if ($DryRun) { Write-Host "[dry-run] would run: ${render}EXPECTED_POD_ID=$ApprovedPodId nohup bash /workspace/lab/phase3_check.sh (then poll the status file, max 10 min)"; Write-Host "DRY RUN DONE."; exit 0 }

# verify the uploads by SHA-256
$names = ($files | Where-Object { $_[1] -ne "/workspace/lab/phase3/expected_sha256.txt" } | ForEach-Object { $_[1].TrimEnd('/') + "/" + (Split-Path $_[0] -Leaf) }) -join ' '
$rl = (Remote "sha256sum $names" | Out-String)   # one string: -notmatch on an array of lines would filter instead of test
foreach ($f in $files | Where-Object { $_[1] -ne "/workspace/lab/phase3/expected_sha256.txt" }) {
  $rp = $f[1].TrimEnd('/') + "/" + (Split-Path $f[0] -Leaf); $lh = (Get-FileHash -Algorithm SHA256 $f[0]).Hash.ToLower()
  if ($rl -notmatch ("(?m)^" + $lh + "\s+\*?" + [regex]::Escape($rp) + "\s*$")) { throw "UPLOAD VERIFY FAILED for $($f[0])" }
}
Write-Host "UPLOAD VERIFIED ($($files.Count) files)."
Remote "chmod +x /workspace/lab/phase3_check.sh; echo PHASE3_PENDING > /workspace/lab/logs_phase3/phase3_status.txt; cd /workspace/lab && EXPECTED_POD_ID=$ApprovedPodId ${render}nohup bash /workspace/lab/phase3_check.sh >> /workspace/lab/logs_phase3_run.txt 2>&1 < /dev/null &" | Out-Null
$t0 = Get-Date; $final = ""
while (((Get-Date) - $t0).TotalSeconds -lt 600) {
  Start-Sleep -Seconds 5
  $st = ((ssh @sshCmdOpts $dest "cat /workspace/lab/logs_phase3/phase3_status.txt 2>/dev/null") | Out-String).Trim()
  if ($st -match '^PHASE3_(SUCCESS|PARTIAL_RENDER_GATED|ABORTED)') { $final = $st; break }
}
Write-Host (ssh @sshCmdOpts $dest "tail -n 25 /workspace/lab/logs_phase3_run.txt" | Out-String)
if ($final -eq "") { Write-Host "NO FINAL STATUS within 10 minutes: tell the owner; do not assume success."; exit 1 }
Write-Host "FINAL STATUS: $final"
if ($final -match '^PHASE3_ABORTED') { exit 1 }
