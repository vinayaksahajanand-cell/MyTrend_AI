# Two-person (D1) test: download the final video and logs (reusing scripts\movie_download.ps1) AND the pass 1 intermediate video into NEW local folders. NOT RUN YET.
# usage: .\scripts\duo_download.ps1 -PodHost <host> -PodPort <port> [-KeyPath <key>] [-Transfer pipe|scp] [-DryRun]
# Writes ONLY into new folders: out\duo (final), out\duo_pass1 (the intermediate; it contains a swapped face: private test material, git-ignored folder, never share it) and
# notes\duo_logs (logs + metrics + hash lists). Refuses if any of them already holds finished files. Copy only; deletes nothing on the Pod or here.
# The final video is verified against the Pod's own SHA-256 list by movie_download.ps1; the pass 1 video is verified by pod_transfer.py (SHA-256 per file before it gets its final name)
# and its local hash is written to notes\duo_logs\pass1_sha256.txt.
param(
  [Parameter(Mandatory=$true)][string]$PodHost,
  [Parameter(Mandatory=$true)][int]$PodPort,
  [string]$KeyPath = "",
  [string]$OutDir = "out\duo",
  [string]$Pass1Dir = "out\duo_pass1",
  [string]$LogDir = "notes\duo_logs",
  [ValidateSet("scp", "pipe", "bundle")][string]$Transfer = "pipe",
  [string]$SshCommand = "ssh",
  [ValidateRange(1, 10)][int]$Retries = 4,
  [ValidateRange(5, 600)][int]$StallSeconds = 30,
  [switch]$DryRun
)
$ErrorActionPreference = "Stop"
foreach ($d in $OutDir, $Pass1Dir, $LogDir) {
  if ((Test-Path $d) -and (Get-ChildItem $d -Force | Where-Object { $_.Name -notlike "*.part" } | Select-Object -First 1)) { throw "$d already has files; refusing to overwrite." }
}
if ($DryRun) { Write-Host "[dry-run] would copy out_movie/*.mp4 -> $OutDir, logs_movie/* -> $LogDir (via movie_download.ps1) and out_movie/pass1/*.mp4 -> $Pass1Dir ($Transfer), then verify SHA-256"; exit 0 }
if ($Transfer -eq "bundle") {
  # ONE archive instead of ~18 ssh sessions (the D1 test spent 3 minutes downloading). The Pod packs out_movie, logs_movie and the batch log (nothing else) into one archive, pod_transfer.py
  # fetches it (resume, stall kill, retries, SHA-256), pod_bundle.py unpacks it with strict name checks (never overwrites) and verifies the final video against the Pod's outputs_sha256.txt.
  $tdir = Join-Path $env:TEMP ("duo_dl_" + [guid]::NewGuid().ToString("N").Substring(0, 8)); $kb = @(); if ($KeyPath -ne "") { $kb = @("--key", $KeyPath) }
  & py -3.12 -I "$PSScriptRoot\pod_bundle.py" remote pack --host $PodHost --port "$PodPort" --ssh $SshCommand @kb
  if ($LASTEXITCODE -ne 0) { throw "the Pod could not pack the results (exit $LASTEXITCODE)" }
  $pa = @("-3.12", "-I", "$PSScriptRoot\pod_transfer.py", "down", "--host", $PodHost, "--port", "$PodPort", "--ssh", $SshCommand, "--retries", "$Retries", "--stall", "$StallSeconds", "--to", $tdir) + $kb
  & py @pa /workspace/lab/_incoming/results_bundle.tar
  if ($LASTEXITCODE -ne 0) { throw "the results archive could not be downloaded (exit $LASTEXITCODE)" }
  $bo = @(& py -3.12 -I "$PSScriptRoot\pod_bundle.py" unpack-results --tar (Join-Path $tdir "results_bundle.tar") --out-dir $OutDir --pass1-dir $Pass1Dir --log-dir $LogDir *>&1 | ForEach-Object { $t = [string]$_; Write-Host $t; $t })
  if (($bo -join "`n") -notmatch '(?m)^BUNDLE VERIFIED') { throw "the downloaded results were NOT verified (see above)" }
}
else {
$md = @{ PodHost = $PodHost; PodPort = $PodPort; OutDir = $OutDir; LogDir = $LogDir; Transfer = $Transfer; SshCommand = $SshCommand; Retries = $Retries; StallSeconds = $StallSeconds }
if ($KeyPath -ne "") { $md["KeyPath"] = $KeyPath }
# movie_download.ps1 sets no exit code on success (a stale $LASTEXITCODE from an optional file would mislead), so success = its own "DOWNLOAD VERIFIED" line
$mo = @(& "$PSScriptRoot\movie_download.ps1" @md *>&1 | ForEach-Object { $t = [string]$_; Write-Host $t; $t })
if (($mo -join "`n") -notmatch '(?m)^DOWNLOAD VERIFIED') { throw "the final video or the logs were NOT verified (see above); the pass 1 video was not fetched" }
New-Item -ItemType Directory -Force $Pass1Dir | Out-Null
if ($Transfer -eq "pipe") {
  $pa = @("-3.12", "-I", "$PSScriptRoot\pod_transfer.py", "down-dir", "--host", $PodHost, "--port", "$PodPort", "--ssh", $SshCommand, "--retries", "$Retries", "--stall", "$StallSeconds", "--remote-dir", "/workspace/lab/out_movie/pass1", "--glob", "*.mp4", "--to", $Pass1Dir)
  if ($KeyPath -ne "") { $pa += @("--key", $KeyPath) }
  & py @pa
  if ($LASTEXITCODE -ne 0) { throw "the pass 1 video could not be fetched (exit $LASTEXITCODE): it is missing on the Pod (a failed pass is renamed to *.partial) or the link failed" }
}
else {
  $so = @("-P", "$PodPort", "-o", "StrictHostKeyChecking=accept-new"); if ($KeyPath -ne "") { $so += @("-i", $KeyPath) }
  scp @so "root@${PodHost}:/workspace/lab/out_movie/pass1/*.mp4" "$Pass1Dir\"
  if ($LASTEXITCODE -ne 0) { throw "scp of the pass 1 video failed" }
}
}
New-Item -ItemType Directory -Force $Pass1Dir | Out-Null
$p1 = @(Get-ChildItem $Pass1Dir -Filter *.mp4)
if ($p1.Count -ne 1) { throw "expected exactly one pass 1 video in $Pass1Dir, found $($p1.Count)" }
$fin = @(Get-ChildItem $OutDir -Filter *.mp4)
if ($fin.Count -ne 1) { throw "expected exactly one final video in $OutDir, found $($fin.Count)" }
[System.IO.File]::WriteAllText((Join-Path $LogDir "pass1_sha256.txt"), (("{0}  {1}" -f (Get-FileHash -Algorithm SHA256 $p1[0].FullName).Hash.ToLower(), $p1[0].Name) + "`n"), [System.Text.Encoding]::ASCII)
Write-Host "DUO DOWNLOAD VERIFIED: final $($fin[0].Name), pass 1 $($p1[0].Name)."
Write-Host "Next (CPU): py -3.12 -I scripts\duo_verify.py --template <the duo clip> --pass1 $($p1[0].FullName) --final $($fin[0].FullName) --out-dir notes\duo_logs\verify"
