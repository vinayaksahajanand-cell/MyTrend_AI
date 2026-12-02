# Dot-sourced by the Pod upload scripts that can send a face image: . "$PSScriptRoot\preflight_gate.ps1"
# Invoke-SelfiePreflight runs scripts\consent_validate.py preflight (CPU only, no network, read-only) and THROWS if it does not pass,
# so the calling script stops before any ssh or scp call. Fails closed: if Python cannot be run, the upload is blocked.
#   participant mode (default): every file must belong to a validated, authorized, consenting participant (see consent_validate.py).
#   extra1 mode: only the owner-recorded extra1 exception assets, with their recorded SHA-256, while CLAUDE.md still holds the exception.
# Settings come from MYTREND_REGISTER and MYTREND_PRIVATE_ROOT (and optional MYTREND_* overrides listed in consent_validate.py).
$script:PreflightPy = Join-Path $PSScriptRoot "consent_validate.py"
function Invoke-SelfiePreflight {
  param([Parameter(Mandatory=$true)][string[]]$Files, [ValidateSet("participant", "extra1")][string]$Mode = "participant")
  if (-not (Get-Command py -ErrorAction SilentlyContinue)) { throw "PREFLIGHT BLOCKED: the Python launcher 'py' was not found. Nothing was uploaded." }
  if (-not (Test-Path $script:PreflightPy)) { throw "PREFLIGHT BLOCKED: consent_validate.py is missing. Nothing was uploaded." }
  $out = & py -3.12 $script:PreflightPy preflight --mode $Mode --files $Files 2>&1
  $rc = $LASTEXITCODE
  ($out | Out-String).TrimEnd() -split "`r?`n" | ForEach-Object { Write-Host $_ }
  if ($rc -ne 0) { throw "PREFLIGHT BLOCKED (mode $Mode): the consent and authorization check did not pass (exit $rc). Nothing was uploaded." }
}
