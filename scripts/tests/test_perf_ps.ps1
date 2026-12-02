# CPU-only tests for scripts\perf_upload.ps1 and scripts\perf_download.ps1 with FAKE ssh/scp (no network, no Pod).
# Dummy image, dummy CLAUDE.md allowlist, dummy templates, dummy manifests and a FRESHLY BUILT worker zip in a temp folder; no real face image is read or copied.
# usage: powershell -NoProfile -ExecutionPolicy Bypass -File scripts\tests\test_perf_ps.ps1
$repo = (Resolve-Path "$PSScriptRoot\..\..").Path
$work = Join-Path $env:TEMP ("perf_ps_test_" + [guid]::NewGuid().ToString("N").Substring(0, 8)); New-Item -ItemType Directory $work | Out-Null
$global:Remote = Join-Path $work 'fakeremote'; $global:Calls = New-Object System.Collections.ArrayList; $global:Pass = 0; $global:Fail = 0
function ssh {
  $c = [string]$args[-1]; $global:LASTEXITCODE = 0
  if ($c -like '*RUNPOD_POD_ID*') { [void]$global:Calls.Add('ssh IDENTITY'); if ($env:FAKE_POD_ID) { Write-Output $env:FAKE_POD_ID }; return }
  if ($c -like 'mkdir -p*') { [void]$global:Calls.Add('ssh MKDIR'); foreach ($d in ($c -replace '^mkdir -p ', '') -split ' ') { New-Item -ItemType Directory -Force (Join-Path $global:Remote ($d.TrimStart('/') -replace '/', '\')) | Out-Null }; return }
  if ($c -like 'chmod*') { [void]$global:Calls.Add('ssh CHMOD'); return }
  if ($c -like 'cd /workspace/lab/perf && mkdir -p pkg*') { [void]$global:Calls.Add('ssh EXTRACT'); Write-Output '29'; return }
  if ($c -like 'sha256sum *') { [void]$global:Calls.Add('ssh SHA256SUM'); foreach ($n in ($c -replace '^sha256sum ', '') -split ' ') { $p = Join-Path $global:Remote ($n.TrimStart('/') -replace '/', '\'); if (Test-Path $p) { '{0}  {1}' -f (Get-FileHash -Algorithm SHA256 $p).Hash.ToLower(), $n } }; return }
  [void]$global:Calls.Add('ssh OTHER: ' + $c)
}
function scp {
  $global:LASTEXITCODE = 0; $dst = [string]$args[-1]; $src = [string]$args[-2]
  if ($src -like 'root@*') {
    [void]$global:Calls.Add('scp DOWN ' + $src); $rp = $src -replace '^root@[^:]+:', ''
    $pat = Join-Path $global:Remote ($rp.TrimStart('/') -replace '/', '\'); $found = @(Get-ChildItem $pat -ErrorAction SilentlyContinue)
    if ($found.Count -eq 0) { $global:LASTEXITCODE = 1; return }
    foreach ($f in $found) { Copy-Item $f.FullName $dst -Force }; return
  }
  [void]$global:Calls.Add('scp ' + (Split-Path $src -Leaf)); $rp = $dst -replace '^root@[^:]+:', ''
  $dir = Join-Path $global:Remote ($rp.TrimStart('/') -replace '/', '\'); New-Item -ItemType Directory -Force $dir | Out-Null; Copy-Item $src $dir -Force
  if ($env:FAKE_CORRUPT -and (Split-Path $src -Leaf) -like $env:FAKE_CORRUPT) { Add-Content (Join-Path $dir (Split-Path $src -Leaf)) 'x' }
}
function Check([string]$w, [bool]$ok) { if ($ok) { Write-Output "  PASS: $w"; $global:Pass++ } else { Write-Output "  FAIL: $w"; $global:Fail++ } }
function Try-Run([scriptblock]$sb) { $global:Calls.Clear(); $global:TryMsg = ''
  $out = (& { try { & $sb } catch { $global:TryMsg = $_.Exception.Message } } 6>&1 | Out-String)
  return @{ Msg = $global:TryMsg; Out = $out; Calls = $global:Calls.Count } }
Set-Location $repo
function Fresh-Remote { if (Test-Path $global:Remote) { Remove-Item $global:Remote -Recurse -Force } }

# ---- fixtures
$al = Join-Path $work 'consent'; New-Item -ItemType Directory $al | Out-Null
[IO.File]::WriteAllBytes((Join-Path $al 'P003_rohit.jpg'), [Text.Encoding]::UTF8.GetBytes('third image bytes'))
function Sha-File([string]$n) { (Get-FileHash -Algorithm SHA256 (Join-Path $al $n)).Hash.ToLower() }
$srcH = "## Source-image allowlist: three-source sharpness test (2026-11-28)"
function New-Md([string]$status = 'ACTIVE') {
  $lines = @('# dummy rules', '', $srcH, '', ('`SRCIMG_STATUS={0}`' -f $status), ('`SRCIMG code=P003 name=img_rohit.jpg sha256={0} adult_18plus=confirmed`' -f (Sha-File 'P003_rohit.jpg')), '', '## Another section', '')
  $md = Join-Path $work 'dummy_CLAUDE.md'; $lines | Set-Content $md -Encoding utf8; return $md }
function Set-AlEnv([string]$md) { $env:MYTREND_CLAUDE_MD = $md; $env:MYTREND_SELFIE_DIR = $al }
function Clear-Env { foreach ($n in 'MYTREND_CLAUDE_MD', 'MYTREND_SELFIE_DIR', 'FAKE_POD_ID', 'FAKE_CORRUPT') { Remove-Item "Env:$n" -ErrorAction SilentlyContinue } }
$tpl = Join-Path $work 'templates'; New-Item -ItemType Directory -Force "$tpl\perf" | Out-Null
foreach ($n in 'male02_1080.mp4', 'male02_720.mp4') { "dummy $n" | Set-Content (Join-Path $tpl $n) }
'dummy labelled template' | Set-Content "$tpl\perf\male02_1080_labelled.mp4"
$lab = "$tpl\perf\male02_1080_labelled.mp4"
$pk = Join-Path $work 'pkg'; New-Item -ItemType Directory $pk | Out-Null
$zip = Join-Path $pk 'worker.zip'; & py -3.12 -I "$repo\scripts\build_worker_zip.py" --out $zip | Out-Null      # the NEW package: a fresh build of the current worker/*.py
$labSha = (Get-FileHash -Algorithm SHA256 $lab).Hash.ToLower()
$reg = Join-Path $pk 'templates_perf.json'
@{ templates = @(@{ id = 'male02_1080_labelled'; file = 'male02_1080_labelled.mp4'; sha256 = $labSha; frames = 300; fps = 30; width = 1080; height = 1920; mask = 'box'; label_region = @(1, 2, 96, 40) }) } | ConvertTo-Json -Depth 5 | Set-Content $reg -Encoding ascii
$base = '2dfan4', 'arcface_w600k_r50', 'bisenet_resnet_34', 'fairface', 'fan_68_5', 'gfpgan_1.4', 'hyperswap_1a_256', 'kim_vocal_2', 'nsfw_1', 'nsfw_2', 'nsfw_3', 'xseg_1', 'yoloface_8n'
function Sha([string]$s) { $a = [Security.Cryptography.SHA256]::Create(); ($a.ComputeHash([Text.Encoding]::UTF8.GetBytes($s)) | ForEach-Object { $_.ToString('x2') }) -join '' }
$ref = Join-Path $work 'models_after.txt'; (@('# file | bytes | mtime | crc | sha256') + @($base | ForEach-Object { "$_.onnx | 100 | t | abcd1234 | $(Sha $_)" })) | Set-Content $ref -Encoding ascii
function New-Manifests([string]$dir, [string[]]$list) { New-Item -ItemType Directory -Force $dir | Out-Null
  ($list | ForEach-Object { "{0}  {1}.onnx" -f (Sha $_), $_ }) | Set-Content (Join-Path $dir 'MANIFEST.sha256') -Encoding ascii
  ($list | ForEach-Object { "abcd1234  $_.onnx" }) | Set-Content (Join-Path $dir 'MANIFEST.crc') -Encoding ascii }
$man = Join-Path $work 'man13'; New-Manifests $man $base
function Upload([hashtable]$extra = @{}) { $p = @{ ApprovedPodId = 'podok'; PodHost = '203.0.113.9'; PodPort = 22; SelfiePath = "$al\P003_rohit.jpg"; ManifestDir = $man; TemplatesDir = $tpl; LabelledTemplate = $lab; WorkerZip = $zip; Registry = $reg; ReferenceRecord = $ref; OwnerConfirmedAdult = $true }
  foreach ($k in $extra.Keys) { $p[$k] = $extra[$k] }; & "$repo\scripts\perf_upload.ps1" @p }
$realAuth = (Get-FileHash -Algorithm SHA256 'notes\ct_eval\authorized_selfies.json').Hash

Write-Output "################ U  perf_upload.ps1 (dummy CLAUDE.md allowlist with one ACTIVE image)"
Set-AlEnv (New-Md); Fresh-Remote; $env:FAKE_POD_ID = 'podok'
$r = Try-Run { Upload }
if ($r.Msg) { Write-Output "    (stopped with: $($r.Msg))" }
$sent = @($global:Calls | Where-Object { $_ -like 'scp *' }); $sj = $sent -join ' '
Check 'allowed image, correct Pod, fresh package: UPLOAD VERIFIED (19 files), no error' ($r.Msg -eq '' -and $r.Out -match 'UPLOAD VERIFIED \(19 files\)')
Check 'the package check ran: byte-identical to a fresh build of the current worker/*.py' ($r.Out -match 'Worker package OK')
Check 'identity was the FIRST call (before any mkdir or scp)' ($global:Calls[0] -eq 'ssh IDENTITY')
Check 'exactly 19 files sent: image, 3 templates, 2 manifests, worker.zip, registry, config, hash record, verify_swap.py, perf_worker_jobs.py, 7 Pod scripts' ($sent.Count -eq 19 -and $sj -match 'P003_rohit.jpg' -and $sj -match 'male02_1080.mp4' -and $sj -match 'male02_720.mp4' -and $sj -match 'male02_1080_labelled.mp4' -and $sj -match 'worker.zip' -and $sj -match 'templates_perf.json' -and $sj -match 'perf_config.json' -and $sj -match 'expected_sha256.txt' -and $sj -match 'verify_swap.py' -and $sj -match 'perf_worker_jobs.py' -and $sj -match 'run_perf.sh' -and $sj -match 'perf_batch.sh' -and $sj -match 'perf_verify.sh' -and $sj -match 'fetch_models_sharp.sh')
Check 'no other face image and no older experiment script was sent' (-not ($sj -match 'img_|selfie\d|P001|P002|run_diag2|diag2_batch|run_movie|gate2a|session6'))
$recPath = Join-Path $global:Remote 'workspace\lab\perf\expected_sha256.txt'; $recBytes = [System.IO.File]::ReadAllBytes($recPath); $rec = @(Get-Content $recPath)
Check 'the hash record has LF line endings only and 4 lines (image, 1080p, 720p, labelled template) with real hashes' (@($recBytes | Where-Object { $_ -eq 13 }).Count -eq 0 -and $recBytes[-1] -eq 10 -and $rec.Count -eq 4 -and $rec[0] -eq ("{0}  P003_rohit.jpg" -f (Sha-File 'P003_rohit.jpg')) -and $rec[3] -eq ("{0}  male02_1080_labelled.mp4" -f $labSha))
$cfgj = Get-Content (Join-Path $global:Remote 'workspace\lab\perf\perf_config.json') -Raw | ConvertFrom-Json
Check 'the config on the Pod carries owner_confirmed_adult=true (switch given), the right photo, template id and paths' ($cfgj.owner_confirmed_adult -eq $true -and $cfgj.photo_path -eq '/workspace/lab/selfies/P003_rohit.jpg' -and $cfgj.template_id -eq 'male02_1080_labelled' -and $cfgj.templates_root -eq '/workspace/lab/templates' -and $cfgj.verify_swap_script -eq '/workspace/lab/verify_swap.py')
Check 'the zip was extracted on the Pod after verification' (($global:Calls -contains 'ssh EXTRACT') -and ([array]::IndexOf($global:Calls.ToArray(), 'ssh EXTRACT') -gt [array]::IndexOf($global:Calls.ToArray(), 'ssh SHA256SUM')))
Fresh-Remote; $r = Try-Run { Upload @{ OwnerConfirmedAdult = $false } }
$cfgj = Get-Content (Join-Path $global:Remote 'workspace\lab\perf\perf_config.json') -Raw | ConvertFrom-Json
Check 'without -OwnerConfirmedAdult the config says owner_confirmed_adult=false (the worker jobs then refuse to run)' ($cfgj.owner_confirmed_adult -eq $false)
Fresh-Remote; $env:FAKE_POD_ID = 'other'; $r = Try-Run { Upload }
Check 'wrong Pod id: WRONG POD, nothing uploaded' ($r.Msg -match 'WRONG POD' -and @($global:Calls | Where-Object { $_ -like 'scp *' -or $_ -like 'ssh MKDIR' }).Count -eq 0)
Fresh-Remote; Remove-Item Env:FAKE_POD_ID; $r = Try-Run { Upload }
Check 'Pod id not readable: POD IDENTITY NOT CONFIRMED, nothing uploaded' ($r.Msg -match 'POD IDENTITY NOT CONFIRMED' -and @($global:Calls | Where-Object { $_ -like 'scp *' }).Count -eq 0)
Fresh-Remote; $env:FAKE_POD_ID = 'podok'; $env:FAKE_CORRUPT = 'male02_720.mp4'; $r = Try-Run { Upload }
Check 'a file corrupted in transfer: UPLOAD VERIFY FAILED' ($r.Msg -match 'UPLOAD VERIFY FAILED' -and $r.Msg -match 'male02_720.mp4'); Remove-Item Env:FAKE_CORRUPT
Fresh-Remote; Set-AlEnv (New-Md 'EXPIRED'); $r = Try-Run { Upload }
Check 'allowlist EXPIRED (the real state of CLAUDE.md today): PREFLIGHT BLOCKED before ANY ssh or scp call' ($r.Msg -match 'PREFLIGHT BLOCKED' -and $r.Calls -eq 0)
Set-AlEnv (New-Md); Fresh-Remote
$stale = Join-Path $pk 'stale.zip'; Copy-Item $zip $stale; [IO.File]::AppendAllText($stale, 'tamper')
$r = Try-Run { Upload @{ WorkerZip = $stale } }
Check 'a package that differs from a fresh build of the current worker/*.py: WORKER ZIP STALE, no ssh call' ($r.Msg -match 'WORKER ZIP STALE' -and $r.Calls -eq 0)
$old = Join-Path $work 'gate2a_pkg'; New-Item -ItemType Directory $old | Out-Null; Copy-Item $zip "$old\worker.zip"
$r = Try-Run { Upload @{ WorkerZip = "$old\worker.zip" } }
Check 'the old gate2a_pkg location is refused by name, no ssh call' ($r.Msg -match 'outdated Gate 2A package' -and $r.Calls -eq 0)
$reg2 = Join-Path $pk 'reg2.json'; (Get-Content $reg -Raw) -replace $labSha, ('0' * 64) | Set-Content $reg2 -Encoding ascii
$r = Try-Run { Upload @{ Registry = $reg2 } }
Check 'registry whose hash does not match the baked template: refused, no ssh call' ($r.Msg -match 'registry does not match' -and $r.Calls -eq 0)
$reg3 = Join-Path $pk 'reg3.json'; (Get-Content $reg -Raw) -replace '"frames":\s*300', '"frames":  299' | Set-Content $reg3 -Encoding ascii
$r = Try-Run { Upload @{ Registry = $reg3 } }
Check 'registry with a wrong frame count: refused, no ssh call' ($r.Msg -match '300-frame' -and $r.Calls -eq 0)
$man12 = Join-Path $work 'man12'; New-Manifests $man12 ($base | Select-Object -First 12)
$r = Try-Run { Upload @{ ManifestDir = $man12 } }
Check 'manifests with only 12 models: refused, no ssh call' ($r.Msg -match 'differs from the Session 6 record|exactly the 13|13 verified' -and $r.Calls -eq 0)
$man13x = Join-Path $work 'man13x'; New-Manifests $man13x ($base | Select-Object -First 12); Add-Content (Join-Path $man13x 'MANIFEST.sha256') ("{0}  zzz.onnx" -f (Sha 'zzz')); Add-Content (Join-Path $man13x 'MANIFEST.crc') 'abcd1234  zzz.onnx'
$r = Try-Run { Upload @{ ManifestDir = $man13x } }
Check 'a 13th entry that is not in the Session 6 record: refused (never invented hashes), no ssh call' ($r.Msg -match 'differs from the Session 6 record|13 verified' -and $r.Calls -eq 0)
$r = Try-Run { Upload @{ SelfiePath = "$al\selfie2.jpg" } }
Check 'stock selfie name refused' ($r.Msg -match 'PREFLIGHT BLOCKED|SELFIE NAME REFUSED|not found|cannot find' -and $r.Calls -eq 0)
$r = Try-Run { Upload @{ DryRun = $true } }
Check '-DryRun sends nothing (no scp, no identity ssh)' ($r.Msg -eq '' -and @($global:Calls | Where-Object { $_ -like 'scp *' -or $_ -like 'ssh *' }).Count -eq 0 -and $r.Out -match 'DRY RUN DONE')

Write-Output ""; Write-Output "################ D  perf_download.ps1"
$out = Join-Path $work 'dl_out'; $logs = Join-Path $work 'dl_logs'
function Fill-Remote([switch]$Mismatch) {
  Fresh-Remote; $r = $global:Remote
  foreach ($d in 'workspace\lab\out_perf', 'workspace\lab\logs_perf', 'workspace\lab\perf\jobs\logs', 'workspace\lab\perf\jobs\storage\outputs') { New-Item -ItemType Directory -Force (Join-Path $r $d) | Out-Null }
  $v1 = Join-Path $r 'workspace\lab\out_perf\B1_P003_rohit_male02_1080.mp4'; 'video one' | Set-Content $v1
  $j1 = Join-Path $r 'workspace\lab\perf\jobs\storage\outputs\abc.mp4'; 'job video' | Set-Content $j1
  $h1 = (Get-FileHash -Algorithm SHA256 $v1).Hash.ToLower(); if ($Mismatch) { $h1 = '0' * 64 }
  ("{0}  B1_P003_rohit_male02_1080.mp4`n" -f $h1) | Set-Content (Join-Path $r 'workspace\lab\logs_perf\outputs_sha256.txt') -NoNewline -Encoding ascii
  'run,tier' | Set-Content (Join-Path $r 'workspace\lab\logs_perf\metrics_ALL.csv')
  ("{0}  abc.mp4`n" -f (Get-FileHash -Algorithm SHA256 $j1).Hash.ToLower()) | Set-Content (Join-Path $r 'workspace\lab\perf\jobs\logs\outputs_sha256.txt') -NoNewline -Encoding ascii
  '{}' | Set-Content (Join-Path $r 'workspace\lab\perf\jobs\logs\perf_jobs_report.json')
}
function Download([hashtable]$extra = @{}) { $p = @{ PodHost = '203.0.113.9'; PodPort = 22; OutDir = $out; LogDir = $logs }; foreach ($k in $extra.Keys) { $p[$k] = $extra[$k] }; & "$repo\scripts\perf_download.ps1" @p }
Fill-Remote; $r = Try-Run { Download }
Check 'download of batch videos, logs, job logs and job videos is VERIFIED against both Pod hash lists' ($r.Msg -eq '' -and $r.Out -match 'DOWNLOAD VERIFIED' -and (Test-Path "$out\B1_P003_rohit_male02_1080.mp4") -and (Test-Path "$out\jobs\abc.mp4") -and (Test-Path "$logs\jobs\perf_jobs_report.json"))
$r = Try-Run { Download }
Check 'a second download into the same folders is refused (never overwrites)' ($r.Msg -match 'refusing to overwrite')
Remove-Item $out, $logs -Recurse -Force; Fill-Remote -Mismatch; $r = Try-Run { Download }
Check 'a video whose hash differs from the Pod list: DOWNLOAD NOT VERIFIED' ($r.Out -match 'MISMATCH' -and $r.Out -match 'DOWNLOAD NOT VERIFIED')
Remove-Item $out, $logs -Recurse -Force; $r = Try-Run { Download @{ DryRun = $true } }
Check '-DryRun downloads nothing' ($r.Msg -eq '' -and @($global:Calls | Where-Object { $_ -like 'scp *' }).Count -eq 0 -and -not (Test-Path $out))

Clear-Env
Check 'the real notes\ct_eval\authorized_selfies.json was not modified by these tests' ((Get-FileHash -Algorithm SHA256 'notes\ct_eval\authorized_selfies.json').Hash -eq $realAuth)
Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue
Write-Output ""; Write-Output "=== TOTAL: $($global:Pass) passed, $($global:Fail) failed"
if ($global:Fail -gt 0) { exit 1 }
