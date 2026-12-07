# CPU-only tests for scripts\duo_upload.ps1 and scripts\duo_test_download.ps1 with FAKE ssh/scp (no network, no Pod).
# Dummy photos (bytes, not faces), a dummy CLAUDE.md allowlist, a dummy template, dummy manifests and a FRESHLY BUILT worker zip in a temp folder; no real image is read or copied.
# usage: powershell -NoProfile -ExecutionPolicy Bypass -File scripts\tests\test_duo_ps.ps1
$repo = (Resolve-Path "$PSScriptRoot\..\..").Path
$work = Join-Path $env:TEMP ("duo_ps_test_" + [guid]::NewGuid().ToString("N").Substring(0, 8)); New-Item -ItemType Directory $work | Out-Null
$global:Remote = Join-Path $work 'fakeremote'; $global:Calls = New-Object System.Collections.ArrayList; $global:Pass = 0; $global:Fail = 0
function ssh {
  $c = [string]$args[-1]; $global:LASTEXITCODE = 0
  if ($c -like '*RUNPOD_POD_ID*') { [void]$global:Calls.Add('ssh IDENTITY'); if ($env:FAKE_POD_ID) { Write-Output $env:FAKE_POD_ID }; return }
  if ($c -like 'mkdir -p*') { [void]$global:Calls.Add('ssh MKDIR'); foreach ($d in ($c -replace '^mkdir -p ', '') -split ' ') { New-Item -ItemType Directory -Force (Join-Path $global:Remote ($d.TrimStart('/') -replace '/', '\')) | Out-Null }; return }
  if ($c -like 'chmod*') { [void]$global:Calls.Add('ssh CHMOD'); return }
  if ($c -like 'cd /workspace/lab/duo && mkdir -p pkg*') { [void]$global:Calls.Add('ssh EXTRACT'); Write-Output '29'; return }
  if ($c -like 'sha256sum *') { [void]$global:Calls.Add('ssh SHA256SUM'); foreach ($n in ($c -replace '^sha256sum ', '') -split ' ') { $p = Join-Path $global:Remote ($n.TrimStart('/') -replace '/', '\'); if (Test-Path $p) { '{0}  {1}' -f (Get-FileHash -Algorithm SHA256 $p).Hash.ToLower(), $n } }; return }
  [void]$global:Calls.Add('ssh OTHER: ' + $c)
}
function scp {
  $global:LASTEXITCODE = 0; $dst = [string]$args[-1]; $src = [string]$args[-2]
  if ($src -like 'root@*') {
    [void]$global:Calls.Add('scp DOWN ' + $src); $rp = $src -replace '^root@[^:]+:', ''
    $pat = Join-Path $global:Remote ($rp.TrimStart('/') -replace '/', '\'); $found = @(Get-ChildItem $pat -File -ErrorAction SilentlyContinue)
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
function Write-Img([string]$name, [string]$text) { [IO.File]::WriteAllBytes((Join-Path $al $name), [Text.Encoding]::UTF8.GetBytes($text)) }
Write-Img 'P001_left.jpg' 'left person image bytes'; Write-Img 'P002_right.jpg' 'right person image bytes'; Write-Img 'P001_dup.jpg' 'left person image bytes'     # a byte-identical copy of photo 1 under another name (passes the copy rule of P001, so only the script's own check can stop it)
function Sha-File([string]$n) { (Get-FileHash -Algorithm SHA256 (Join-Path $al $n)).Hash.ToLower() }
$srcH = "## Source-image allowlist: three-source sharpness test (2026-11-28)"
function New-Md([string]$status = 'ACTIVE', [string[]]$names = @('P001_left.jpg', 'P002_right.jpg')) {
  $lines = @('# dummy rules', '', $srcH, '', ('`SRCIMG_STATUS={0}`' -f $status))
  foreach ($n in $names) { $lines += ('`SRCIMG code={0} name=img_{1} sha256={2} adult_18plus=confirmed`' -f $n.Substring(0, 4), $n, (Sha-File $n)) }
  $lines += @('', '## Another section', ''); $md = Join-Path $work 'dummy_CLAUDE.md'; $lines | Set-Content $md -Encoding utf8; return $md }
function Set-AlEnv([string]$md) { $env:MYTREND_CLAUDE_MD = $md; $env:MYTREND_SELFIE_DIR = $al }
function Clear-Env { foreach ($n in 'MYTREND_CLAUDE_MD', 'MYTREND_SELFIE_DIR', 'FAKE_POD_ID', 'FAKE_CORRUPT') { Remove-Item "Env:$n" -ErrorAction SilentlyContinue } }
$tpl = Join-Path $work 'duo'; New-Item -ItemType Directory $tpl | Out-Null
$tplFile = "$tpl\duo_couch_talk_1.mp4"; 'dummy duo template' | Set-Content $tplFile; $tplSha = (Get-FileHash -Algorithm SHA256 $tplFile).Hash.ToLower()
function New-Draft([string]$path, [bool]$active = $false, [int]$faces = 2, [string]$sha = $tplSha, [string]$note = 'UNLICENSED third-party footage: private technical testing only') {
  $e = [ordered]@{ id = 'duo_couch_talk_1'; file = 'duo_couch_talk_1.mp4'; sha256 = $sha; frames = 145; fps = 25; width = 1080; height = 1920; mask = 'box'; label_region = @(670, 1768, 378, 120); faces = $faces; active = $active; note = $note }
  if ($faces -eq 2) { $e.face_slots = @(@{ order = 'left-right'; position = 0; reference_frame = 45; distance = 0.3 }, @{ order = 'left-right'; position = 1; reference_frame = 45; distance = 0.3 }) }
  @{ templates = @($e) } | ConvertTo-Json -Depth 6 | Set-Content $path -Encoding ascii }
$draft = Join-Path $work 'draft.json'; New-Draft $draft
$pk = Join-Path $work 'pkg'; New-Item -ItemType Directory $pk | Out-Null
$zip = Join-Path $pk 'worker.zip'; & py -3.12 -I "$repo\scripts\build_worker_zip.py" --out $zip | Out-Null
$base = '2dfan4', 'arcface_w600k_r50', 'bisenet_resnet_34', 'fairface', 'fan_68_5', 'gfpgan_1.4', 'hyperswap_1a_256', 'kim_vocal_2', 'nsfw_1', 'nsfw_2', 'nsfw_3', 'xseg_1', 'yoloface_8n'
function Sha([string]$s) { $a = [Security.Cryptography.SHA256]::Create(); ($a.ComputeHash([Text.Encoding]::UTF8.GetBytes($s)) | ForEach-Object { $_.ToString('x2') }) -join '' }
$ref = Join-Path $work 'models_after.txt'; (@('# file | bytes | mtime | crc | sha256') + @($base | ForEach-Object { "$_.onnx | 100 | t | abcd1234 | $(Sha $_)" })) | Set-Content $ref -Encoding ascii
function New-Manifests([string]$dir, [string[]]$list) { New-Item -ItemType Directory -Force $dir | Out-Null
  ($list | ForEach-Object { "{0}  {1}.onnx" -f (Sha $_), $_ }) | Set-Content (Join-Path $dir 'MANIFEST.sha256') -Encoding ascii
  ($list | ForEach-Object { "abcd1234  $_.onnx" }) | Set-Content (Join-Path $dir 'MANIFEST.crc') -Encoding ascii }
$man = Join-Path $work 'man13'; New-Manifests $man $base
function Upload([hashtable]$extra = @{}) { $p = @{ ApprovedPodId = 'podok'; PodHost = '203.0.113.9'; PodPort = 22; SelfiePath = "$al\P001_left.jpg"; SelfiePath2 = "$al\P002_right.jpg"; ManifestDir = $man; TemplatePath = $tplFile; DraftRegistry = $draft; WorkerZip = $zip; ReferenceRecord = $ref; Owner1ConfirmedAdult = $true; Owner2ConfirmedAdult = $true }
  foreach ($k in $extra.Keys) { $p[$k] = $extra[$k] }; & "$repo\scripts\duo_upload.ps1" @p }
$realAuth = (Get-FileHash -Algorithm SHA256 'notes\ct_eval\authorized_selfies.json').Hash; $realClaude = (Get-FileHash -Algorithm SHA256 'CLAUDE.md').Hash

Write-Output "################ U  duo_upload.ps1 (dummy CLAUDE.md allowlist, two ACTIVE dummy images)"
Set-AlEnv (New-Md); Fresh-Remote; $env:FAKE_POD_ID = 'podok'
$r = Try-Run { Upload }
if ($r.Msg) { Write-Output "    (stopped with: $($r.Msg))" }
$sent = @($global:Calls | Where-Object { $_ -like 'scp *' }); $sj = $sent -join ' '
Check 'both photos allowed, correct Pod, fresh package: UPLOAD VERIFIED (17 files), no error' ($r.Msg -eq '' -and $r.Out -match 'UPLOAD VERIFIED \(17 files\)')
Check 'identity was the FIRST call (before any mkdir or scp)' ($global:Calls[0] -eq 'ssh IDENTITY')
Check 'exactly 17 files sent: 2 photos, template, 2 manifests, worker.zip, activated registry, config, hash record, 3 scripts, 5 Pod scripts' ($sent.Count -eq 17 -and $sj -match 'P001_left.jpg' -and $sj -match 'P002_right.jpg' -and $sj -match 'duo_couch_talk_1.mp4' -and $sj -match 'worker.zip' -and $sj -match 'templates_private_duo.json' -and $sj -match 'duo_config.json' -and $sj -match 'expected_sha256.txt' -and $sj -match 'verify_swap.py' -and $sj -match 'duo_worker_job.py' -and $sj -match 'duo_verify.py' -and $sj -match 'duo_batch.sh' -and $sj -match 'fetch_models_sharp.sh')
Check 'no third photo, no other experiment script and no benchmark script was sent' (-not ($sj -match 'P001_dup|selfie\d|run_perf|perf_batch|perf_worker_jobs|run_movie|session6'))
$recPath = Join-Path $global:Remote 'workspace\lab\duo\expected_sha256.txt'; $recBytes = [System.IO.File]::ReadAllBytes($recPath); $rec = @(Get-Content $recPath)
Check 'the hash record: LF only, 3 lines (photo 1, photo 2, template) with real hashes' (@($recBytes | Where-Object { $_ -eq 13 }).Count -eq 0 -and $recBytes[-1] -eq 10 -and $rec.Count -eq 3 -and $rec[0] -eq ("{0}  P001_left.jpg" -f (Sha-File 'P001_left.jpg')) -and $rec[1] -eq ("{0}  P002_right.jpg" -f (Sha-File 'P002_right.jpg')) -and $rec[2] -eq ("{0}  duo_couch_talk_1.mp4" -f $tplSha))
$act = Get-Content (Join-Path $global:Remote 'workspace\lab\duo\templates_private_duo.json') -Raw | ConvertFrom-Json
Check 'the uploaded registry is an ACTIVATED private copy (active=true, same sha, same two slots) while the draft on the PC stays inactive' ($act.templates[0].active -eq $true -and $act.templates[0].sha256 -eq $tplSha -and @($act.templates[0].face_slots).Count -eq 2 -and ((Get-Content $draft -Raw | ConvertFrom-Json).templates[0].active -eq $false))
$cfgj = Get-Content (Join-Path $global:Remote 'workspace\lab\duo\duo_config.json') -Raw | ConvertFrom-Json
Check 'the config carries BOTH adult confirmations, photo 1 = P001 (left), photo 2 = P002 (right), the template id and the Pod paths' ($cfgj.owner_confirmed_adult_1 -eq $true -and $cfgj.owner_confirmed_adult_2 -eq $true -and $cfgj.photo1_path -eq '/workspace/lab/selfies/P001_left.jpg' -and $cfgj.photo2_path -eq '/workspace/lab/selfies/P002_right.jpg' -and $cfgj.template_id -eq 'duo_couch_talk_1' -and $cfgj.duo_dir -eq '/workspace/lab/duo/jobs' -and $cfgj.templates_root -eq '/workspace/lab/templates')
Check 'the zip was extracted on the Pod after the SHA-256 verification' (($global:Calls -contains 'ssh EXTRACT') -and ([array]::IndexOf($global:Calls.ToArray(), 'ssh EXTRACT') -gt [array]::IndexOf($global:Calls.ToArray(), 'ssh SHA256SUM')))
Fresh-Remote; $r = Try-Run { Upload @{ Owner2ConfirmedAdult = $false } }
$cfgj = Get-Content (Join-Path $global:Remote 'workspace\lab\duo\duo_config.json') -Raw | ConvertFrom-Json
Check 'without -Owner2ConfirmedAdult the config says owner_confirmed_adult_2=false (the harness then refuses to run)' ($cfgj.owner_confirmed_adult_1 -eq $true -and $cfgj.owner_confirmed_adult_2 -eq $false)
Fresh-Remote; $env:FAKE_POD_ID = 'other'; $r = Try-Run { Upload }
Check 'wrong Pod id: WRONG POD, nothing uploaded' ($r.Msg -match 'WRONG POD' -and @($global:Calls | Where-Object { $_ -like 'scp *' -or $_ -like 'ssh MKDIR' }).Count -eq 0)
Fresh-Remote; Remove-Item Env:FAKE_POD_ID; $r = Try-Run { Upload }
Check 'Pod id not readable: POD IDENTITY NOT CONFIRMED, nothing uploaded' ($r.Msg -match 'POD IDENTITY NOT CONFIRMED' -and @($global:Calls | Where-Object { $_ -like 'scp *' }).Count -eq 0)
Fresh-Remote; $env:FAKE_POD_ID = 'podok'; $env:FAKE_CORRUPT = 'P002_right.jpg'; $r = Try-Run { Upload }
Check 'a file corrupted in transfer: UPLOAD VERIFY FAILED' ($r.Msg -match 'UPLOAD VERIFY FAILED' -and $r.Msg -match 'P002_right.jpg'); Remove-Item Env:FAKE_CORRUPT

Write-Output ""; Write-Output "################ C  the consent gate, photo by photo"
Fresh-Remote; Set-AlEnv (New-Md 'EXPIRED'); $r = Try-Run { Upload }
Check 'allowlist EXPIRED (the real state of CLAUDE.md today): PREFLIGHT BLOCKED before ANY ssh or scp call' ($r.Msg -match 'PREFLIGHT BLOCKED' -and $r.Calls -eq 0)
Set-AlEnv (New-Md 'ACTIVE' @('P001_left.jpg')); $r = Try-Run { Upload }
Check 'only photo 1 is allowed: photo 2 is blocked by its OWN check, nothing sent' ($r.Msg -match 'PREFLIGHT BLOCKED' -and $r.Calls -eq 0)
Set-AlEnv (New-Md 'ACTIVE' @('P002_right.jpg')); $r = Try-Run { Upload }
Check 'only photo 2 is allowed: photo 1 is blocked, nothing sent' ($r.Msg -match 'PREFLIGHT BLOCKED' -and $r.Calls -eq 0)
Set-AlEnv (New-Md); $r = Try-Run { Upload @{ SelfiePath2 = "$al\P001_left.jpg" } }
Check 'the same file as both photos: refused, nothing sent' ($r.Msg -match 'same file name' -and $r.Calls -eq 0)
$r = Try-Run { Upload @{ SelfiePath2 = "$al\P001_dup.jpg" } }
Check 'two different file names with IDENTICAL content: refused, nothing sent' ($r.Msg -match 'identical content' -and $r.Calls -eq 0)
$r = Try-Run { Upload @{ SelfiePath = "$al\selfie2.jpg" } }
Check 'a stock selfie name or a missing file: refused, nothing sent' ($r.Msg -ne '' -and $r.Calls -eq 0)

Write-Output ""; Write-Output "################ T  template, draft registry, package, manifests (allowlist ACTIVE again)"
Set-AlEnv (New-Md)
$d2 = Join-Path $work 'draft_active.json'; New-Draft $d2 $true
$r = Try-Run { Upload @{ DraftRegistry = $d2 } }
Check 'a draft that is already ACTIVE is refused (the script never edits the draft), no ssh call' ($r.Msg -match 'not inactive' -and $r.Calls -eq 0)
$d3 = Join-Path $work 'draft_badsha.json'; New-Draft $d3 $false 2 ('0' * 64)
$r = Try-Run { Upload @{ DraftRegistry = $d3 } }
Check 'a draft whose SHA-256 differs from the template file: refused, no ssh call' ($r.Msg -match 'does not match the template' -and $r.Calls -eq 0)
$d4 = Join-Path $work 'draft_solo.json'; New-Draft $d4 $false 1
$r = Try-Run { Upload @{ DraftRegistry = $d4 } }
Check 'a one-person draft entry: refused, no ssh call' ($r.Msg -match 'not a two-person entry' -and $r.Calls -eq 0)
$d5 = Join-Path $work 'draft_nonote.json'; New-Draft $d5 $false 2 $tplSha 'no restriction note here'
$r = Try-Run { Upload @{ DraftRegistry = $d5 } }
Check 'a draft without the "private technical testing only" note: refused, no ssh call' ($r.Msg -match 'private technical testing only' -and $r.Calls -eq 0)
$stale = Join-Path $pk 'stale.zip'; Copy-Item $zip $stale; [IO.File]::AppendAllText($stale, 'tamper')
$r = Try-Run { Upload @{ WorkerZip = $stale } }
Check 'a package that differs from a fresh build of the current worker/*.py: WORKER ZIP STALE, no ssh call' ($r.Msg -match 'WORKER ZIP STALE' -and $r.Calls -eq 0)
$old = Join-Path $work 'gate2a_pkg'; New-Item -ItemType Directory $old | Out-Null; Copy-Item $zip "$old\worker.zip"
$r = Try-Run { Upload @{ WorkerZip = "$old\worker.zip" } }
Check 'the old gate2a_pkg location is refused by name, no ssh call' ($r.Msg -match 'outdated Gate 2A package' -and $r.Calls -eq 0)
$man12 = Join-Path $work 'man12'; New-Manifests $man12 ($base | Select-Object -First 12)
$r = Try-Run { Upload @{ ManifestDir = $man12 } }
Check 'manifests with only 12 models: refused, no ssh call' ($r.Msg -match 'differs from the Session 6 record|13 verified' -and $r.Calls -eq 0)
$r = Try-Run { Upload @{ DryRun = $true } }
Check '-DryRun sends nothing (no scp, no identity ssh)' ($r.Msg -eq '' -and @($global:Calls | Where-Object { $_ -like 'scp *' -or $_ -like 'ssh *' }).Count -eq 0 -and $r.Out -match 'DRY RUN DONE')

Write-Output ""; Write-Output "################ D  duo_test_download.ps1"
$out = Join-Path $work 'dl_out'; $logs = Join-Path $work 'dl_logs'
function Fill-Remote([switch]$Mismatch, [switch]$NoPass1List) {
  Fresh-Remote; $r = $global:Remote
  foreach ($d in 'workspace\lab\duo\jobs\storage\outputs', 'workspace\lab\duo\jobs\keep', 'workspace\lab\duo\jobs\logs', 'workspace\lab\logs_duo\verify') { New-Item -ItemType Directory -Force (Join-Path $r $d) | Out-Null }
  $f1 = Join-Path $r 'workspace\lab\duo\jobs\storage\outputs\aaaa.mp4'; 'final one' | Set-Content $f1; $f2 = Join-Path $r 'workspace\lab\duo\jobs\storage\outputs\bbbb.mp4'; 'final two' | Set-Content $f2
  $p1 = Join-Path $r 'workspace\lab\duo\jobs\keep\pass1_1.mp4'; 'pass one' | Set-Content $p1
  $h = { param($p) (Get-FileHash -Algorithm SHA256 $p).Hash.ToLower() }
  $h1 = & $h $f1; if ($Mismatch) { $h1 = '0' * 64 }
  ("{0}  aaaa.mp4`n{1}  bbbb.mp4`n" -f $h1, (& $h $f2)) | Set-Content (Join-Path $r 'workspace\lab\duo\jobs\logs\outputs_sha256.txt') -NoNewline -Encoding ascii
  if (-not $NoPass1List) { ("{0}  pass1_1.mp4`n" -f (& $h $p1)) | Set-Content (Join-Path $r 'workspace\lab\duo\jobs\keep\pass1_sha256.txt') -NoNewline -Encoding ascii }
  '{}' | Set-Content (Join-Path $r 'workspace\lab\duo\jobs\logs\duo_jobs_report.json'); 'status' | Set-Content (Join-Path $r 'workspace\lab\logs_duo\batch_status.txt'); 'report' | Set-Content (Join-Path $r 'workspace\lab\logs_duo\verify\duo_verify.txt')
  'batch log' | Set-Content (Join-Path $r 'workspace\lab\logs_duo_batch.txt')
}
function Download([hashtable]$extra = @{}) { $p = @{ PodHost = '203.0.113.9'; PodPort = 22; OutDir = $out; LogDir = $logs }; foreach ($k in $extra.Keys) { $p[$k] = $extra[$k] }; & "$repo\scripts\duo_test_download.ps1" @p }
Fill-Remote; $r = Try-Run { Download }
Check 'finals, pass-1 files, logs, verify report and job report downloaded and VERIFIED against both Pod hash lists' ($r.Msg -eq '' -and $r.Out -match 'DOWNLOAD VERIFIED' -and (Test-Path "$out\aaaa.mp4") -and (Test-Path "$out\bbbb.mp4") -and (Test-Path "$out\pass1\pass1_1.mp4") -and (Test-Path "$logs\verify\duo_verify.txt") -and (Test-Path "$logs\jobs\duo_jobs_report.json") -and (Test-Path "$logs\batch_status.txt"))
$r = Try-Run { Download }
Check 'a second download into the same folders is refused (never overwrites)' ($r.Msg -match 'refusing to overwrite')
Remove-Item $out, $logs -Recurse -Force; Fill-Remote -Mismatch; $r = Try-Run { Download }
Check 'a final whose hash differs from the Pod list: DOWNLOAD NOT VERIFIED' ($r.Out -match 'MISMATCH' -and $r.Out -match 'DOWNLOAD NOT VERIFIED')
Remove-Item $out, $logs -Recurse -Force; Fill-Remote -NoPass1List; $r = Try-Run { Download }
Check 'no pass-1 hash list on the Pod: reported MISSING, not verified' ($r.Out -match 'MISSING: .*pass1_sha256.txt' -and $r.Out -match 'DOWNLOAD NOT VERIFIED')
Remove-Item $out, $logs -Recurse -Force; $r = Try-Run { Download @{ DryRun = $true } }
Check '-DryRun downloads nothing' ($r.Msg -eq '' -and @($global:Calls | Where-Object { $_ -like 'scp *' }).Count -eq 0 -and -not (Test-Path $out))

Clear-Env
Check 'the real notes\ct_eval\authorized_selfies.json and the real CLAUDE.md were not modified by these tests' (((Get-FileHash -Algorithm SHA256 'notes\ct_eval\authorized_selfies.json').Hash -eq $realAuth) -and ((Get-FileHash -Algorithm SHA256 'CLAUDE.md').Hash -eq $realClaude))
Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue
Write-Output ""; Write-Output "=== TOTAL: $($global:Pass) passed, $($global:Fail) failed"
if ($global:Fail -gt 0) { exit 1 }
