# Session 5: upload inputs and scripts to the pod. NOT RUN YET. Needs a running pod (billing) and your approval.
# usage (from the repo root, PowerShell):
#   .\scripts\session5_upload.ps1 -PodHost <ip-or-host> -PodPort <ssh-port> [-KeyPath C:\path\to\private_key]
# Copy the host/port from the RunPod console "Connect > SSH over exposed TCP". No secrets are stored in this file.
# Uploads ONLY the 4 new templates and the 6 chosen selfies (not selfie22/selfie23, not the other selfies).
param(
  [Parameter(Mandatory=$true)][string]$PodHost,
  [Parameter(Mandatory=$true)][int]$PodPort,
  [string]$KeyPath = ""
)
$ErrorActionPreference = "Stop"
$sshOpts = @("-P", "$PodPort", "-o", "StrictHostKeyChecking=accept-new")
$sshCmdOpts = @("-p", "$PodPort", "-o", "StrictHostKeyChecking=accept-new")
if ($KeyPath -ne "") { $sshOpts += @("-i", $KeyPath); $sshCmdOpts += @("-i", $KeyPath) }
$dest = "root@${PodHost}"

# CONSENT GATE (CPU only, no network): selfies may be uploaded only if the preflight passes. Runs before ANY ssh or scp call.
. "$PSScriptRoot\preflight_gate.ps1"
Invoke-SelfiePreflight -Files (6,17,8,2,4,28 | ForEach-Object { "selfies\selfie$_.jpg" })

# 1) make folders (does not delete anything)
ssh @sshCmdOpts $dest "mkdir -p /workspace/lab/templates /workspace/lab/selfies /workspace/lab/out5 /workspace/lab/logs5"

# 2) templates (4 files, about 46 MB)
$templates = "female02_1080.mp4","female02_720.mp4","male02_1080.mp4","male02_720.mp4"
foreach ($t in $templates) { scp @sshOpts "templates\$t" "${dest}:/workspace/lab/templates/" }

# 3) selfies: women 6, 17, 8 and men 2, 4, 28 only
foreach ($n in 6,17,8,2,4,28) { scp @sshOpts "selfies\selfie$n.jpg" "${dest}:/workspace/lab/selfies/" }

# 4) scripts (new files only; run5.sh and session5_batch.sh are new, verify_pod.sh is the existing read-only check)
scp @sshOpts "scripts\pod_experiments\run5.sh" "scripts\pod_experiments\session5_batch.sh" "scripts\pod_experiments\verify_pod.sh" "${dest}:/workspace/lab/"

# 5) confirm what arrived (sizes only)
ssh @sshCmdOpts $dest "ls -l /workspace/lab/templates /workspace/lab/selfies /workspace/lab/*.sh; chmod +x /workspace/lab/*.sh"
Write-Host "UPLOAD DONE. Next: run the batch (see docs/SESSION5.md step 3)."
