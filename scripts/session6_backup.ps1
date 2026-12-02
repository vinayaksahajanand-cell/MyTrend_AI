# Session 6: second local copy of the outputs and logs, verified file by file with SHA-256. NOT RUN YET.
# usage (PowerShell, from the repo root):  .\scripts\session6_backup.ps1
# Copies out\session6 -> out\session6_backup\videos and notes\session6_logs -> out\session6_backup\logs
# (out\ is git-ignored). Creates a NEW folder only: refuses to run if out\session6_backup already exists.
# Writes out\session6_backup\SHA256SUMS.txt. Copies only: nothing is moved or deleted.
$ErrorActionPreference = "Stop"
$src = @{ "out\session6" = "out\session6_backup\videos"; "notes\session6_logs" = "out\session6_backup\logs" }
if (Test-Path "out\session6_backup") { throw "out\session6_backup already exists; refusing to overwrite. Rename it first." }
foreach ($s in $src.Keys) { if (-not (Test-Path $s) -or -not (Get-ChildItem $s -Force | Select-Object -First 1)) { throw "$s is missing or empty; nothing to back up" } }
$sums = @(); $bad = 0; $count = 0
foreach ($s in $src.Keys) {
  $d = $src[$s]
  New-Item -ItemType Directory -Force $d | Out-Null
  Copy-Item "$s\*" $d -Recurse
  foreach ($f in Get-ChildItem $s -Recurse -File) {
    $rel = $f.FullName.Substring((Resolve-Path $s).Path.Length).TrimStart('\')
    $copy = Join-Path $d $rel
    $h1 = (Get-FileHash -Algorithm SHA256 $f.FullName).Hash.ToLower()
    $h2 = if (Test-Path $copy) { (Get-FileHash -Algorithm SHA256 $copy).Hash.ToLower() } else { "MISSING" }
    $count++
    if ($h1 -eq $h2) { $sums += "$h1  $d\$rel" } else { $bad++; $sums += "MISMATCH $d\$rel" }
  }
}
$sums | Set-Content "out\session6_backup\SHA256SUMS.txt" -Encoding ascii
if ($bad -eq 0) { Write-Host "BACKUP VERIFIED: $count files copied and hash-checked (out\session6_backup)." }
else { Write-Host "BACKUP FAILED: $bad file(s) differ. See out\session6_backup\SHA256SUMS.txt"; exit 1 }
