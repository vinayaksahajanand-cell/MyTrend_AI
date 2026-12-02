# CPU-only tests for scripts\duo_download.ps1 with the FAKE ssh program (scripts\tests\fake_ssh.py): no network, no Pod, dummy bytes only.
# usage: powershell -NoProfile -ExecutionPolicy Bypass -File scripts\tests\test_duo_download_ps.ps1
$repo = (Resolve-Path "$PSScriptRoot\..\..").Path
$work = Join-Path $env:TEMP ("duo_dl_test_" + [guid]::NewGuid().ToString("N").Substring(0, 8)); New-Item -ItemType Directory $work | Out-Null
$global:Pass = 0; $global:Fail = 0
function Check([string]$w, [bool]$ok) { if ($ok) { Write-Output "  PASS: $w"; $global:Pass++ } else { Write-Output "  FAIL: $w"; $global:Fail++ } }
function Try-Run([scriptblock]$sb) { $global:TryMsg = ''
  $out = (& { try { & $sb } catch { $global:TryMsg = $_.Exception.Message } } 6>&1 | Out-String)
  return @{ Msg = $global:TryMsg; Out = $out } }
Set-Location $repo
$fake = (Resolve-Path "$repo\scripts\tests\fake_ssh.py").Path; $sshc = "py -3.12 -I '$fake'"
function Set-Fake([hashtable]$f = @{}) {
  foreach ($e in @(Get-ChildItem Env: | Where-Object { $_.Name -like 'FAKE_*' })) { Remove-Item "Env:$($e.Name)" }
  $root = Join-Path $work ('fk' + [guid]::NewGuid().ToString('N').Substring(0, 6)); $env:FAKE_ROOT = "$root\remote"; $env:FAKE_STATE = "$root\state"; New-Item -ItemType Directory $env:FAKE_ROOT | Out-Null
  $env:FAKE_POD_ID = 'podok'; foreach ($k in $f.Keys) { Set-Item "Env:FAKE_$k" ([string]$f[$k]) } }
function Fake-Path([string]$p) { Join-Path $env:FAKE_ROOT ($p.TrimStart('/') -replace '/', '\') }
function Rand-Bytes { [byte[]](1..300 | ForEach-Object { Get-Random -Maximum 256 }) }
function Fake-Remote([bool]$withPass1 = $true, [string]$name = 'D1_P004_a') {
  $o = Fake-Path '/workspace/lab/out_movie'; $p1 = Fake-Path '/workspace/lab/out_movie/pass1'; $l = Fake-Path '/workspace/lab/logs_movie'; New-Item -ItemType Directory -Force $o, $p1, $l | Out-Null
  [IO.File]::WriteAllBytes((Join-Path $o "$name.mp4"), (Rand-Bytes))
  if ($withPass1) { [IO.File]::WriteAllBytes((Join-Path $p1 "${name}_pass1.mp4"), (Rand-Bytes)) } else { [IO.File]::WriteAllBytes((Join-Path $p1 "${name}_pass1.FAIL.101010.partial"), (Rand-Bytes)) }
  [IO.File]::WriteAllText((Join-Path $l 'outputs_sha256.txt'), ("{0}  {1}.mp4`n" -f (Get-FileHash -Algorithm SHA256 (Join-Path $o "$name.mp4")).Hash.ToLower(), $name))
  [IO.File]::WriteAllText((Join-Path $l 'batch_status.txt'), "MOVIE_BATCH_SUCCESS runs_succeeded=1 of 1`n") }
function Dl([hashtable]$x = @{}) { $p = @{ PodHost = '203.0.113.9'; PodPort = 22; OutDir = (Join-Path $work 'o_final'); Pass1Dir = (Join-Path $work 'o_pass1'); LogDir = (Join-Path $work 'o_logs'); Transfer = 'pipe'; SshCommand = $sshc }
  foreach ($k in $x.Keys) { $p[$k] = $x[$k] }; & "$repo\scripts\duo_download.ps1" @p }
function Fresh { foreach ($n in 'o_final', 'o_pass1', 'o_logs') { $d = Join-Path $work $n; if (Test-Path $d) { Remove-Item $d -Recurse -Force } } }

Write-Output "################ duo_download.ps1"
Set-Fake; Fresh; Fake-Remote; $r = Try-Run { Dl }
if ($r.Msg) { Write-Output "    (stopped with: $($r.Msg))"; Write-Output $r.Out }
$fin = Join-Path $work 'o_final\D1_P004_a.mp4'; $p1 = Join-Path $work 'o_pass1\D1_P004_a_pass1.mp4'
Check 'success: DUO DOWNLOAD VERIFIED, the final video, the pass 1 video and the logs arrived' ($r.Msg -eq '' -and $r.Out -match 'DUO DOWNLOAD VERIFIED' -and (Test-Path $fin) -and (Test-Path $p1) -and (Test-Path (Join-Path $work 'o_logs\batch_status.txt')))
Check 'both videos are byte-identical to the Pod copies' (((Get-FileHash -Algorithm SHA256 $fin).Hash -eq (Get-FileHash -Algorithm SHA256 (Fake-Path '/workspace/lab/out_movie/D1_P004_a.mp4')).Hash) -and ((Get-FileHash -Algorithm SHA256 $p1).Hash -eq (Get-FileHash -Algorithm SHA256 (Fake-Path '/workspace/lab/out_movie/pass1/D1_P004_a_pass1.mp4')).Hash))
$pl = @(Get-Content (Join-Path $work 'o_logs\pass1_sha256.txt'))
Check 'pass1_sha256.txt lists the pass 1 video with its real SHA-256' ($pl.Count -eq 1 -and $pl[0] -eq ("{0}  D1_P004_a_pass1.mp4" -f (Get-FileHash -Algorithm SHA256 $p1).Hash.ToLower()))
Check 'the next-step text names duo_verify.py with both videos' ($r.Out -match 'duo_verify.py' -and $r.Out -match '--pass1' -and $r.Out -match '--final')
Check 'the pass 1 video is NOT mixed into the final folder (only one video there)' (@(Get-ChildItem (Join-Path $work 'o_final') -Filter *.mp4).Count -eq 1)
Set-Fake; Fresh; Fake-Remote $false; $r = Try-Run { Dl }
Check 'pass 1 missing on the Pod (only a *.partial): error naming the pass 1 video, never reports success' ($r.Msg -match 'pass 1 video could not be fetched' -and $r.Out -notmatch 'DUO DOWNLOAD VERIFIED')
Set-Fake; Fresh; Fake-Remote; $d = Join-Path $work 'o_pass1'; New-Item -ItemType Directory $d | Out-Null; 'mine' | Set-Content (Join-Path $d 'old_pass1.mp4'); $r = Try-Run { Dl }
Check 'a pass 1 folder that already holds a finished file: REFUSED, the file untouched, nothing downloaded' ($r.Msg -match 'already has files' -and ((Get-Content (Join-Path $d 'old_pass1.mp4') -Raw).Trim() -eq 'mine') -and -not (Test-Path (Join-Path $work 'o_final')))
Set-Fake; Fresh; Fake-Remote; $d = Join-Path $work 'o_final'; New-Item -ItemType Directory $d | Out-Null; 'mine' | Set-Content (Join-Path $d 'old.mp4'); $r = Try-Run { Dl }
Check 'a final folder that already holds a finished file: REFUSED, nothing downloaded' ($r.Msg -match 'already has files' -and -not (Test-Path (Join-Path $work 'o_pass1')))
Set-Fake; Fresh; Fake-Remote; $r = Try-Run { Dl @{ DryRun = $true } }
Check '-DryRun: nothing created, nothing contacted' ($r.Msg -eq '' -and $r.Out -match 'dry-run' -and -not (Test-Path (Join-Path $work 'o_final')) -and -not (Test-Path (Join-Path $env:FAKE_STATE 'log.txt')))
Set-Fake @{ DROP_AFTER = 100 }; Fresh; Fake-Remote; $r = Try-Run { Dl }
Check 'a connection reset during the download: it resumes and both videos are still VERIFIED' ($r.Msg -eq '' -and $r.Out -match 'DUO DOWNLOAD VERIFIED')
Set-Fake; Fresh; Fake-Remote; [IO.File]::WriteAllText((Fake-Path '/workspace/lab/logs_movie/outputs_sha256.txt'), ("{0}  D1_P004_a.mp4`n" -f ('0' * 64))); $r = Try-Run { Dl }
Check 'the final video does not match the Pod hash list: stopped, the pass 1 video is NOT fetched' ($r.Msg -match 'NOT verified' -and -not (Test-Path (Join-Path $work 'o_pass1\D1_P004_a_pass1.mp4')))
Check 'no Set-Content or Out-File in the download script code lines (they would write CRLF)' (-not (Select-String -Path "$repo\scripts\duo_download.ps1" -Pattern '^[^#]*(Set-Content|Out-File)' -Quiet))
Write-Output "################ duo_download.ps1 -Transfer bundle (ONE archive; real pod_bundle.py and pod_transfer.py through the FAKE ssh)"
function Fake-Log { $p = Join-Path $env:FAKE_STATE 'log.txt'; if (Test-Path $p) { @(Get-Content $p) } else { @() } }
function Data-Cmds { @(Fake-Log | Where-Object { $_ -match '^CMD tail -c' }) }
Set-Fake; Fresh; Fake-Remote; $r = Try-Run { Dl @{ Transfer = 'bundle' } }
if ($r.Msg) { Write-Output "    (stopped with: $($r.Msg))"; Write-Output $r.Out }
$fin = Join-Path $work 'o_final\D1_P004_a.mp4'; $p1 = Join-Path $work 'o_pass1\D1_P004_a_pass1.mp4'
Check 'bundle success: DUO DOWNLOAD VERIFIED, the final video, the pass 1 video and the logs arrived' ($r.Msg -eq '' -and $r.Out -match 'DUO DOWNLOAD VERIFIED' -and (Test-Path $fin) -and (Test-Path $p1) -and (Test-Path (Join-Path $work 'o_logs\batch_status.txt')) -and (Test-Path (Join-Path $work 'o_logs\outputs_sha256.txt')))
Check 'ONE data transfer for everything (the archive), not one per file' (@(Data-Cmds).Count -eq 1 -and @(Data-Cmds)[0] -match 'results_bundle.tar')
Check 'both videos are byte-identical to the Pod copies' (((Get-FileHash -Algorithm SHA256 $fin).Hash -eq (Get-FileHash -Algorithm SHA256 (Fake-Path '/workspace/lab/out_movie/D1_P004_a.mp4')).Hash) -and ((Get-FileHash -Algorithm SHA256 $p1).Hash -eq (Get-FileHash -Algorithm SHA256 (Fake-Path '/workspace/lab/out_movie/pass1/D1_P004_a_pass1.mp4')).Hash))
Check 'the pass 1 video is NOT in the final folder and the final folder holds exactly one video' (@(Get-ChildItem (Join-Path $work 'o_final') -Filter *.mp4).Count -eq 1 -and -not (Test-Path (Join-Path $work 'o_final\D1_P004_a_pass1.mp4')))
$pl = @(Get-Content (Join-Path $work 'o_logs\pass1_sha256.txt'))
Check 'pass1_sha256.txt lists the pass 1 video with its real SHA-256' ($pl.Count -eq 1 -and $pl[0] -eq ("{0}  D1_P004_a_pass1.mp4" -f (Get-FileHash -Algorithm SHA256 $p1).Hash.ToLower()))
Check 'no stray .part file is left in any destination folder' (@(Get-ChildItem $work -Recurse -Filter *.part -ErrorAction SilentlyContinue | Where-Object { $_.FullName -match 'o_final|o_pass1|o_logs' }).Count -eq 0)
Set-Fake; Fresh; Fake-Remote $false; $r = Try-Run { Dl @{ Transfer = 'bundle' } }
Check 'bundle: pass 1 missing on the Pod (only a *.partial): error naming the pass 1 video, never reports success' ($r.Msg -match 'exactly one pass 1 video' -and $r.Out -notmatch 'DUO DOWNLOAD VERIFIED')
Set-Fake; Fresh; Fake-Remote; $d = Join-Path $work 'o_final'; New-Item -ItemType Directory $d | Out-Null; 'mine' | Set-Content (Join-Path $d 'old.mp4'); $r = Try-Run { Dl @{ Transfer = 'bundle' } }
Check 'bundle: a final folder that already holds a finished file: REFUSED before anything is contacted, the file untouched' ($r.Msg -match 'already has files' -and (Fake-Log).Count -eq 0 -and ((Get-Content (Join-Path $d 'old.mp4') -Raw).Trim() -eq 'mine'))
Set-Fake; Fresh; Fake-Remote; $r = Try-Run { Dl @{ Transfer = 'bundle'; DryRun = $true } }
Check 'bundle -DryRun: nothing created, nothing contacted' ($r.Msg -eq '' -and (Fake-Log).Count -eq 0 -and -not (Test-Path (Join-Path $work 'o_final')))
Set-Fake @{ DROP_AFTER = 4000 }; Fresh; Fake-Remote; $r = Try-Run { Dl @{ Transfer = 'bundle' } }
Check 'bundle: a connection reset in the middle of the archive: it resumes and everything is VERIFIED' ($r.Msg -eq '' -and $r.Out -match 'DUO DOWNLOAD VERIFIED')
Set-Fake @{ CORRUPT = 1 }; Fresh; Fake-Remote; $r = Try-Run { Dl @{ Transfer = 'bundle' } }
Check 'bundle: an archive corrupted in transfer is caught by the SHA-256 check, fetched again, and the download is still VERIFIED' ($r.Msg -eq '' -and $r.Out -match 'DUO DOWNLOAD VERIFIED')
Set-Fake; Fresh; Fake-Remote; [IO.File]::WriteAllText((Fake-Path '/workspace/lab/logs_movie/outputs_sha256.txt'), ("{0}  D1_P004_a.mp4`n" -f ('0' * 64))); $r = Try-Run { Dl @{ Transfer = 'bundle' } }
Check 'bundle: the final video does not match the Pod hash list: NOT verified, an error, no success message' ($r.Msg -match 'NOT verified' -and $r.Out -match 'MISMATCH' -and $r.Out -notmatch 'DUO DOWNLOAD VERIFIED')
Set-Fake @{ DROP_AFTER = 2; FAULT_COUNT = 99 }; Fresh; Fake-Remote; $r = Try-Run { Dl @{ Transfer = 'bundle'; Retries = 2 } }
Check 'bundle: a link that always drops: stops with an error after the retry limit and no video was placed' ($r.Msg -match 'could not be downloaded' -and $r.Out -notmatch 'DUO DOWNLOAD VERIFIED' -and -not (Test-Path (Join-Path $work 'o_final\D1_P004_a.mp4')))
foreach ($e in @(Get-ChildItem Env: | Where-Object { $_.Name -like 'FAKE_*' })) { Remove-Item "Env:$($e.Name)" }
Write-Output ""; Write-Output "================ TOTAL: $($global:Pass) passed, $($global:Fail) failed"
