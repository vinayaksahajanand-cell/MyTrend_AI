# CPU-only tests for scripts\gate2a_upload.ps1 and scripts\gate2a_download.ps1 with FAKE ssh/scp (no network, no Pod).
# Dummy images, a dummy CLAUDE.md allowlist, dummy templates and dummy manifests in a temp folder; no real face image is read or copied.
# usage: powershell -NoProfile -ExecutionPolicy Bypass -File scripts\tests\test_gate2a_ps.ps1
$repo = (Resolve-Path "$PSScriptRoot\..\..").Path
$work = Join-Path $env:TEMP ("gate2a_ps_test_" + [guid]::NewGuid().ToString("N").Substring(0, 8)); New-Item -ItemType Directory $work | Out-Null
$global:Remote = Join-Path $work 'fakeremote'; $global:Calls = New-Object System.Collections.ArrayList; $global:Pass = 0; $global:Fail = 0
function ssh {
  $c = [string]$args[-1]; $global:LASTEXITCODE = 0
  if ($c -like '*RUNPOD_POD_ID*') { [void]$global:Calls.Add('ssh IDENTITY'); if ($env:FAKE_POD_ID) { Write-Output $env:FAKE_POD_ID }; return }
  if ($c -like 'mkdir -p*') { [void]$global:Calls.Add('ssh MKDIR'); foreach ($d in ($c -replace '^mkdir -p ', '') -split ' ') { New-Item -ItemType Directory -Force (Join-Path $global:Remote ($d.TrimStart('/') -replace '/', '\')) | Out-Null }; return }
  if ($c -like 'chmod*') { [void]$global:Calls.Add('ssh CHMOD'); return }
  if ($c -like 'sha256sum *') { [void]$global:Calls.Add('ssh SHA256SUM'); foreach ($n in ($c -replace '^sha256sum ', '') -split ' ') { $p = Join-Path $global:Remote ($n.TrimStart('/') -replace '/', '\'); if (Test-Path $p) { '{0}  {1}' -f (Get-FileHash -Algorithm SHA256 $p).Hash.ToLower(), $n } }; return }
  [void]$global:Calls.Add('ssh OTHER: ' + $c)
}
function scp {
  $global:LASTEXITCODE = 0; $dst = [string]$args[-1]; $src = [string]$args[-2]
  if ($src -like 'root@*') {   # download: remote wildcard -> local folder
    [void]$global:Calls.Add('scp DOWN ' + $src); $rp = $src -replace '^root@[^:]+:', ''
    $pat = Join-Path $global:Remote ($rp.TrimStart('/') -replace '/', '\'); $found = @(Get-ChildItem $pat -ErrorAction SilentlyContinue)
    if ($found.Count -eq 0) { $global:LASTEXITCODE = 1; return }
    foreach ($f in $found) { Copy-Item $f.FullName $dst -Force }; return
  }
  [void]$global:Calls.Add('scp ' + (Split-Path $src -Leaf)); $rp = $dst -replace '^root@[^:]+:', ''
  if ($rp.EndsWith('/')) { $dir = Join-Path $global:Remote ($rp.TrimStart('/') -replace '/', '\'); New-Item -ItemType Directory -Force $dir | Out-Null; Copy-Item $src $dir -Force; if ($env:FAKE_CORRUPT -and (Split-Path $src -Leaf) -like $env:FAKE_CORRUPT) { Add-Content (Join-Path $dir (Split-Path $src -Leaf)) 'x' } }
  else { $f = Join-Path $global:Remote ($rp.TrimStart('/') -replace '/', '\'); New-Item -ItemType Directory -Force (Split-Path $f) | Out-Null; Copy-Item $src $f -Force }
}
function Check([string]$w, [bool]$ok) { if ($ok) { Write-Output "  PASS: $w"; $global:Pass++ } else { Write-Output "  FAIL: $w"; $global:Fail++ } }
function Try-Run([scriptblock]$sb) { $global:Calls.Clear(); $global:TryMsg = ''
  $out = (& { try { & $sb } catch { $global:TryMsg = $_.Exception.Message } } 6>&1 | Out-String)
  return @{ Msg = $global:TryMsg; Out = $out; Calls = $global:Calls.Count } }
Set-Location $repo
function Fresh-Remote { if (Test-Path $global:Remote) { Remove-Item $global:Remote -Recurse -Force } }

# ---- dummy fixtures
$al = Join-Path $work 'consent'; New-Item -ItemType Directory $al | Out-Null
function Write-Img([string]$name, [string]$text) { [IO.File]::WriteAllBytes((Join-Path $al $name), [Text.Encoding]::UTF8.GetBytes($text)) }
Write-Img 'P003_rohit.jpg' 'third image bytes'
function Sha-File([string]$n) { (Get-FileHash -Algorithm SHA256 (Join-Path $al $n)).Hash.ToLower() }
$srcH = "## Source-image allowlist: three-source sharpness test (2026-11-28)"
function New-Md([string]$status = 'ACTIVE', [string]$adult = 'confirmed', [string]$sha = '') {
  if ($sha -eq '') { $sha = Sha-File 'P003_rohit.jpg' }
  $lines = @('# dummy rules', '', $srcH, '', ('`SRCIMG_STATUS={0}`' -f $status), ('`SRCIMG code=P003 name=img_rohit.jpg sha256={0} adult_18plus={1}`' -f $sha, $adult), '', '## Another section', '')
  $md = Join-Path $work 'dummy_CLAUDE.md'; $lines | Set-Content $md -Encoding utf8; return $md
}
function Set-AlEnv([string]$md) { $env:MYTREND_CLAUDE_MD = $md; $env:MYTREND_SELFIE_DIR = $al }
function Clear-Env { foreach ($n in 'MYTREND_CLAUDE_MD', 'MYTREND_SELFIE_DIR', 'FAKE_POD_ID', 'FAKE_CORRUPT') { Remove-Item "Env:$n" -ErrorAction SilentlyContinue } }
$tpl = Join-Path $work 'templates'; New-Item -ItemType Directory $tpl | Out-Null
$cuts = 'M3_ironman_seg0.6-5.2_sq496_labelled.mp4'; foreach ($cn in $cuts) { "dummy cut $cn" | Set-Content (Join-Path $tpl $cn) }
$pk = Join-Path $work 'pkg'; New-Item -ItemType Directory $pk | Out-Null; & py -3.12 -I -c "import zipfile,sys; z=zipfile.ZipFile(sys.argv[1],'w'); z.writestr('worker/__init__.py','x'); z.close()" (Join-Path $pk 'worker.zip'); 'verify' | Set-Content (Join-Path $pk 'verify_swap.py'); '{"templates": []}' | Set-Content (Join-Path $pk 'templates_gate2a.json')
'{"gate2a_dir": "/workspace/lab/gate2a", "photo_path": "/x", "owner_confirmed_adult": false}' | Set-Content (Join-Path $pk 'gate2a_config.example.json')
$base = '2dfan4', 'arcface_w600k_r50', 'bisenet_resnet_34', 'fairface', 'fan_68_5', 'gfpgan_1.4', 'hyperswap_1a_256', 'kim_vocal_2', 'nsfw_1', 'nsfw_2', 'nsfw_3', 'xseg_1', 'yoloface_8n'
$enh = 'codeformer', 'gpen_bfr_512', 'gpen_bfr_1024', 'restoreformer_plus_plus'
function Sha([string]$s) { $a = [Security.Cryptography.SHA256]::Create(); ($a.ComputeHash([Text.Encoding]::UTF8.GetBytes($s)) | ForEach-Object { $_.ToString('x2') }) -join '' }
$ref = Join-Path $work 'models_after.txt'; (@('# file | bytes | mtime | crc | sha256') + @($base | ForEach-Object { "$_.onnx | 100 | t | abcd1234 | $(Sha $_)" })) | Set-Content $ref -Encoding ascii
function New-Manifests([string]$dir, [string[]]$list) { New-Item -ItemType Directory -Force $dir | Out-Null
  ($list | ForEach-Object { "{0}  {1}.onnx" -f (Sha $_), $_ }) | Set-Content (Join-Path $dir 'MANIFEST.sha256') -Encoding ascii
  ($list | ForEach-Object { "abcd1234  $_.onnx" }) | Set-Content (Join-Path $dir 'MANIFEST.crc') -Encoding ascii }
$man = Join-Path $work 'man17'; New-Manifests $man ($base + $enh)
function Upload([hashtable]$extra = @{}, [string]$mdir = $man) { $p = @{ ApprovedPodId = 'podok'; PodHost = '203.0.113.9'; PodPort = 22; SelfiePath = "$al\P003_rohit.jpg"; ManifestDir = $mdir; TemplatesDir = $tpl; WorkerZip = "$pk\worker.zip"; VerifySwapScript = "$pk\verify_swap.py"; ConfigPath = "$pk\gate2a_config.example.json"; RegistryPath = "$pk\templates_gate2a.json"; OwnerConfirmedAdult = $true; ReferenceRecord = $ref; Transfer = 'scp' }
  foreach ($k in $extra.Keys) { $p[$k] = $extra[$k] }; & "$repo\scripts\gate2a_upload.ps1" @p }
$realAuth = (Get-FileHash -Algorithm SHA256 'notes\ct_eval\authorized_selfies.json').Hash

Write-Output "################ U  gate2a_upload.ps1 (dummy CLAUDE.md allowlist with one ACTIVE image)"
Set-AlEnv (New-Md); Fresh-Remote; $env:FAKE_POD_ID = 'podok'
$r = Try-Run { Upload }
if ($r.Msg) { Write-Output "    (stopped with: $($r.Msg))" }
$sent = @($global:Calls | Where-Object { $_ -like 'scp *' })
Check 'allowed image, correct Pod: UPLOAD VERIFIED (13 files), no error' ($r.Msg -eq '' -and $r.Out -match 'UPLOAD VERIFIED \(13 files\)')
Check 'identity was the FIRST call (before any mkdir or scp)' ($global:Calls[0] -eq 'ssh IDENTITY')
Check 'exactly 13 files sent: image, labelled template, 2 manifests, hash record, worker.zip, verify_swap.py, config, registry, 4 scripts' ($sent.Count -eq 13 -and ($sent -join ' ') -match 'P003_rohit.jpg' -and ($sent -join ' ') -match 'M3_ironman_seg0.6-5.2_sq496_labelled' -and ($sent -join ' ') -match 'worker.zip' -and ($sent -join ' ') -match 'verify_swap.py' -and ($sent -join ' ') -match 'gate2a_config.json' -and ($sent -join ' ') -match 'templates_gate2a.json' -and ($sent -join ' ') -match 'MANIFEST.sha256' -and ($sent -join ' ') -match 'MANIFEST.crc' -and ($sent -join ' ') -match 'expected_sha256.txt'  -and ($sent -join ' ') -match 'fetch_models_sharp.sh' -and ($sent -join ' ') -match 'pod_identity.sh' -and ($sent -join ' ') -match 'model_manifest.sh' -and ($sent -join ' ') -match 'verify_pod.sh')
Check 'no other face image and no sharpness-test script was sent' (-not (($sent -join ' ') -match 'img_|PRIVATE_TEST|selfie\d|P001|P002|run_sharp|sharp_batch|run_diag|diag2_|male02|run_movie|movie_batch|M1_dangal|M2_nana|ai_label|\.svg'))
$recPath = Join-Path $global:Remote 'workspace\lab\gate2a\expected_sha256.txt'
Check 'the hash record landed at /workspace/lab/gate2a/ and the image, template and manifests landed in their folders' ((Test-Path $recPath) -and (Test-Path (Join-Path $global:Remote 'workspace\lab\selfies\P003_rohit.jpg')) -and (Test-Path (Join-Path $global:Remote 'workspace\lab\templates\M3_ironman_seg0.6-5.2_sq496_labelled.mp4')) -and (Test-Path (Join-Path $global:Remote 'workspace\lab\gate2a\MANIFEST.sha256')) -and (Test-Path (Join-Path $global:Remote 'workspace\lab\gate2a\MANIFEST.crc')))
$recBytes = [System.IO.File]::ReadAllBytes($recPath); $rec = @(Get-Content $recPath)
Check 'the Pod hash record has LF line endings only (no CR byte, ends with LF): a CR broke the Pod-side match in the real sharpness session' (@($recBytes | Where-Object { $_ -eq 13 }).Count -eq 0 -and $recBytes.Count -gt 0 -and $recBytes[-1] -eq 10)
Check 'the hash record has 2 lines: the image and the labelled template, each with its real SHA-256 and bare file name' ($rec.Count -eq 2 -and $rec[0] -eq ("{0}  P003_rohit.jpg" -f (Sha-File 'P003_rohit.jpg')) -and $rec[1] -eq ("{0}  {1}" -f (Get-FileHash -Algorithm SHA256 (Join-Path $tpl $cuts[0])).Hash.ToLower(), $cuts[0]))
Fresh-Remote; $env:FAKE_POD_ID = 'other'; $r = Try-Run { Upload }
Check 'wrong Pod id: WRONG POD, nothing uploaded (no mkdir, no scp)' ($r.Msg -match 'WRONG POD' -and @($global:Calls | Where-Object { $_ -like 'scp *' -or $_ -like 'ssh MKDIR' }).Count -eq 0)
Fresh-Remote; Remove-Item Env:FAKE_POD_ID; $r = Try-Run { Upload }
Check 'Pod id not readable: POD IDENTITY NOT CONFIRMED, nothing uploaded' ($r.Msg -match 'POD IDENTITY NOT CONFIRMED' -and @($global:Calls | Where-Object { $_ -like 'scp *' }).Count -eq 0)
Fresh-Remote; $env:FAKE_POD_ID = 'podok'; $env:FAKE_CORRUPT = 'M3_ironman*'; $r = Try-Run { Upload }
Check 'a file corrupted in transfer: UPLOAD VERIFY FAILED (SHA-256 mismatch)' ($r.Msg -match 'UPLOAD VERIFY FAILED' -and $r.Msg -match 'M3_ironman'); Remove-Item Env:FAKE_CORRUPT
Fresh-Remote; $r = Try-Run { Upload @{ DryRun = $true } }
Check '-DryRun: 0 ssh/scp calls, every file listed, DRY RUN DONE' ($r.Msg -eq '' -and $r.Calls -eq 0 -and $r.Out -match 'P003_rohit.jpg' -and $r.Out -match 'worker.zip' -and $r.Out -match 'DRY RUN DONE')
$tpl2 = Join-Path $work 'templates_empty'; New-Item -ItemType Directory $tpl2 | Out-Null; Fresh-Remote
$r = Try-Run { Upload @{ TemplatesDir = $tpl2 } }
Check 'labelled template missing locally: stopped before any call' ($r.Msg -match 'local file missing' -and $r.Calls -eq 0)
Check 'the upload script has no Set-Content or Out-File in its code lines (they would write CRLF); comments are ignored' (-not (Select-String -Path "$repo\scripts\gate2a_upload.ps1" -Pattern '^[^#]*(Set-Content|Out-File)' -Quiet))

Write-Output "################ G  the gate: the preflight decides which image may be uploaded"
Set-AlEnv (New-Md 'EXPIRED'); Fresh-Remote; $r = Try-Run { Upload }
Check 'allowlist status EXPIRED: PREFLIGHT BLOCKED, zero calls' ($r.Msg -match 'PREFLIGHT BLOCKED' -and $r.Calls -eq 0)
Set-AlEnv (New-Md 'ACTIVE' 'pending'); Fresh-Remote; $r = Try-Run { Upload }
Check '18+ confirmation not recorded: PREFLIGHT BLOCKED, zero calls, reason names the 18+ confirmation' ($r.Msg -match 'PREFLIGHT BLOCKED' -and $r.Calls -eq 0 -and $r.Out -match '18\+ confirmation')
Set-AlEnv (New-Md 'ACTIVE' 'confirmed' ('0' * 64)); Fresh-Remote; $r = Try-Run { Upload }
Check 'the hash listed in CLAUDE.md differs from the file: blocked, zero calls' ($r.Msg -match 'PREFLIGHT BLOCKED' -and $r.Calls -eq 0)
Set-AlEnv (New-Md); Write-Img 'P004_other.jpg' 'a fourth image'; Fresh-Remote; $r = Try-Run { Upload @{ SelfiePath = "$al\P004_other.jpg" } }
Check 'an image that is not listed anywhere: blocked, zero calls (the arbitrary-image rule is unchanged)' ($r.Msg -match 'PREFLIGHT BLOCKED' -and $r.Calls -eq 0)
Set-AlEnv (New-Md); Fresh-Remote; Add-Content (Join-Path $al 'P003_rohit.jpg') 'x'; $r = Try-Run { Upload }
Check 'a listed image altered after listing: blocked, zero calls' ($r.Msg -match 'PREFLIGHT BLOCKED' -and $r.Calls -eq 0)
Clear-Env

Write-Output "################ M  manifests"
Write-Img 'P003_rohit.jpg' 'third image bytes'; Set-AlEnv (New-Md); $env:FAKE_POD_ID = 'podok'   # restore the image BEFORE the dummy CLAUDE.md records its hash
$m16 = Join-Path $work 'man16'; New-Manifests $m16 ($base + $enh[0..2]); Fresh-Remote; $r = Try-Run { Upload @{} $m16 }
Check 'manifest without one enhancer: stopped before any call' ($r.Msg -match 'does not list the enhancer' -and $r.Calls -eq 0)
$bad = Join-Path $work 'man_badhash'; New-Manifests $bad ($base + $enh); (Get-Content (Join-Path $bad 'MANIFEST.sha256')) -replace '^[0-9a-f]{64}(\s+gfpgan_1.4)', ('0' * 64 + '$1') | Set-Content (Join-Path $bad 'MANIFEST.sha256') -Encoding ascii
Fresh-Remote; $r = Try-Run { Upload @{} $bad }
Check 'a model hash that differs from the Session 6 record: stopped before any call' ($r.Msg -match 'differs from the Session 6 record' -and $r.Calls -eq 0)
Clear-Env

Write-Output "################ D  gate2a_download.ps1"
function Remote-Setup([string[]]$vids, [string]$listMode = 'good') {
  Fresh-Remote; $o = Join-Path $global:Remote 'workspace\lab\gate2a\storage\outputs'; $l = Join-Path $global:Remote 'workspace\lab\gate2a\logs'; New-Item -ItemType Directory -Force $o, $l | Out-Null
  foreach ($v in $vids) { "video $v" | Set-Content (Join-Path $o $v) }
  $rows = @(); foreach ($v in $vids) { $rows += ("{0}  {1}" -f (Get-FileHash -Algorithm SHA256 (Join-Path $o $v)).Hash.ToLower(), $v) }
  if ($listMode -eq 'empty') { $rows = @() }; if ($listMode -eq 'ghost') { $rows += ('1' * 64 + '  ghost.mp4') }
  if ($listMode -eq 'short') { $rows = $rows | Select-Object -First 1 }
  if ($rows.Count -eq 0) { New-Item -ItemType File (Join-Path $l 'outputs_sha256.txt') | Out-Null } else { $rows | Set-Content (Join-Path $l 'outputs_sha256.txt') -Encoding ascii }; 'status' | Set-Content (Join-Path $l 'batch_status.txt') }
function Download([hashtable]$x = @{}) { $od = Join-Path $work 'dl_out'; $ld = Join-Path $work 'dl_logs'; foreach ($d in $od, $ld) { if (Test-Path $d) { Remove-Item $d -Recurse -Force } }
  $p = @{ PodHost = '203.0.113.9'; PodPort = 22; OutDir = $od; LogDir = $ld; Transfer = 'scp' }; foreach ($k in $x.Keys) { $p[$k] = $x[$k] }; & "$repo\scripts\gate2a_download.ps1" @p }
Remote-Setup 'X0_a.mp4', 'X1_a.mp4', 'X2_a.mp4'; $r = Try-Run { Download }
Check 'good download: DOWNLOAD VERIFIED with all three videos OK' ($r.Msg -eq '' -and $r.Out -match 'DOWNLOAD VERIFIED' -and $r.Out -match 'OK       X0_a.mp4' -and $r.Out -match 'OK       X1_a.mp4' -and $r.Out -match 'OK       X2_a.mp4')
Remote-Setup 'X0_a.mp4' 'good'; $o = Join-Path $global:Remote 'workspace\lab\gate2a\storage\outputs\X0_a.mp4'; Add-Content $o 'tamper'; $r = Try-Run { Download }
Check 'a video altered after its hash was listed: DOWNLOAD NOT VERIFIED (MISMATCH)' ($r.Out -match 'DOWNLOAD NOT VERIFIED' -and $r.Out -match 'MISMATCH X0_a.mp4')
Remote-Setup 'X0_a.mp4' 'ghost'; $r = Try-Run { Download }; Check 'a listed video that was not copied: NOT VERIFIED (MISSING LOCALLY)' ($r.Out -match 'MISSING LOCALLY: ghost.mp4' -and $r.Out -match 'DOWNLOAD NOT VERIFIED')
Remote-Setup 'X0_a.mp4', 'X1_a.mp4' 'short'; $r = Try-Run { Download }; Check 'a copied video the list does not name: NOT VERIFIED' ($r.Out -match 'NOT IN THE POD LIST' -and $r.Out -match 'DOWNLOAD NOT VERIFIED')
Remote-Setup 'X0_a.mp4' 'empty'; $r = Try-Run { Download }; Check 'an empty hash list is NOT accepted as verified' ($r.Out -match 'EMPTY LIST' -and $r.Out -match 'DOWNLOAD NOT VERIFIED')
Remote-Setup 'X0_a.mp4'; $od = Join-Path $work 'dl_busy'; New-Item -ItemType Directory $od | Out-Null; 'x' | Set-Content (Join-Path $od 'keep.txt')
$r = Try-Run { & "$repo\scripts\gate2a_download.ps1" -PodHost 203.0.113.9 -PodPort 22 -OutDir $od -LogDir (Join-Path $work 'dl_logs2') }
Check 'a destination folder that already holds files is refused (nothing overwritten)' ($r.Msg -match 'already has files' -and $r.Calls -eq 0 -and (Test-Path (Join-Path $od 'keep.txt')))
$r = Try-Run { Download @{ DryRun = $true } }; Check 'download -DryRun: 0 calls' ($r.Calls -eq 0)

Write-Output "################ T  -Transfer pipe (the real pod_transfer.py through a FAKE ssh program; no network)"
$fake = (Resolve-Path "$repo\scripts\tests\fake_ssh.py").Path
$sshc = "py -3.12 -I '$fake'"
function Set-Fake([hashtable]$f = @{}) {
  foreach ($e in @(Get-ChildItem Env: | Where-Object { $_.Name -like 'FAKE_*' })) { Remove-Item "Env:$($e.Name)" }
  $root = Join-Path $work ('fk' + [guid]::NewGuid().ToString('N').Substring(0, 6)); $env:FAKE_ROOT = "$root\remote"; $env:FAKE_STATE = "$root\state"; New-Item -ItemType Directory $env:FAKE_ROOT | Out-Null
  $env:FAKE_POD_ID = 'podok'; foreach ($k in $f.Keys) { Set-Item "Env:FAKE_$k" ([string]$f[$k]) } }
function Fake-Log { $p = Join-Path $env:FAKE_STATE 'log.txt'; if (Test-Path $p) { @(Get-Content $p) } else { @() } }
function Fake-Path([string]$p) { Join-Path $env:FAKE_ROOT ($p.TrimStart('/') -replace '/', '\') }
Write-Img 'P003_rohit.jpg' 'third image bytes'; Set-AlEnv (New-Md)
Set-Fake; $r = Try-Run { Upload @{ Transfer = 'pipe'; SshCommand = $sshc } }
if ($r.Msg) { Write-Output "    (stopped with: $($r.Msg))" }
Check 'pipe upload: UPLOAD VERIFIED (13 files), no error, and the PS scp mock was never called' ($r.Msg -eq '' -and $r.Out -match 'UPLOAD VERIFIED \(13 files\)' -and @($global:Calls | Where-Object { $_ -like 'scp *' }).Count -eq 0)
Check 'pipe upload: image, template, both manifests, the hash record and the scripts are on the fake Pod in their folders' ((Test-Path (Fake-Path '/workspace/lab/selfies/P003_rohit.jpg')) -and (Test-Path (Fake-Path '/workspace/lab/templates/M3_ironman_seg0.6-5.2_sq496_labelled.mp4')) -and (Test-Path (Fake-Path '/workspace/lab/gate2a/MANIFEST.sha256')) -and (Test-Path (Fake-Path '/workspace/lab/gate2a/MANIFEST.crc')) -and (Test-Path (Fake-Path '/workspace/lab/gate2a/expected_sha256.txt')) -and (Test-Path (Fake-Path '/workspace/lab/gate2a/worker.zip')) -and (Test-Path (Fake-Path '/workspace/lab/gate2a/gate2a_config.json')) -and (Test-Path (Fake-Path '/workspace/lab/gate2a/templates_gate2a.json')) -and (Test-Path (Fake-Path '/workspace/lab/gate2a/verify_swap.py')))
$rb = [IO.File]::ReadAllBytes((Fake-Path '/workspace/lab/gate2a/expected_sha256.txt'))
Check 'pipe upload: the hash record on the Pod has LF line endings only and ends with LF' (@($rb | Where-Object { $_ -eq 13 }).Count -eq 0 -and $rb[-1] -eq 10)
Check 'pipe upload: the image on the Pod is byte-identical to the local one' ((Get-FileHash -Algorithm SHA256 (Fake-Path '/workspace/lab/selfies/P003_rohit.jpg')).Hash -eq (Get-FileHash -Algorithm SHA256 "$al\P003_rohit.jpg").Hash)
Check 'pipe upload: the worker zip was extracted on the Pod (worker/__init__.py exists there)' (Test-Path (Fake-Path '/workspace/lab/gate2a/worker/__init__.py'))
$cfgRemote = Get-Content (Fake-Path '/workspace/lab/gate2a/gate2a_config.json') -Raw | ConvertFrom-Json
Check 'the uploaded harness config names the uploaded photo and carries the owner confirmation only because -OwnerConfirmedAdult was given' ($cfgRemote.photo_path -eq '/workspace/lab/selfies/P003_rohit.jpg' -and $cfgRemote.owner_confirmed_adult -eq $true)
Set-Fake; $r = Try-Run { Upload @{ Transfer = 'pipe'; SshCommand = $sshc; OwnerConfirmedAdult = $false } }
$cfgNo = Get-Content (Fake-Path '/workspace/lab/gate2a/gate2a_config.json') -Raw | ConvertFrom-Json
Check 'without -OwnerConfirmedAdult the uploaded config says owner_confirmed_adult false' ($cfgNo.owner_confirmed_adult -eq $false)
Set-Fake @{ DROP_AFTER = 5 }; $r = Try-Run { Upload @{ Transfer = 'pipe'; SshCommand = $sshc } }
Check 'pipe upload with a connection reset on the first data transfer: it resumes and everything is VERIFIED' ($r.Msg -eq '' -and $r.Out -match 'UPLOAD VERIFIED \(13 files\)' -and (Get-FileHash -Algorithm SHA256 (Fake-Path '/workspace/lab/selfies/P003_rohit.jpg')).Hash -eq (Get-FileHash -Algorithm SHA256 "$al\P003_rohit.jpg").Hash)
Set-Fake @{ DROP_AFTER = 2; FAULT_COUNT = 99 }; $r = Try-Run { Upload @{ Transfer = 'pipe'; SshCommand = $sshc; Retries = 2 } }
Check 'pipe upload over a link that always drops: stops with an error after the retry limit and the image never gets its final name' ($r.Msg -match 'pipe transfer failed' -and -not (Test-Path (Fake-Path '/workspace/lab/selfies/P003_rohit.jpg')))
Set-Fake; $env:FAKE_POD_ID = 'other'; $r = Try-Run { Upload @{ Transfer = 'pipe'; SshCommand = $sshc } }
Check 'pipe mode, wrong Pod id: WRONG POD and no data command was sent (the fake ssh log has no "cat >")' ($r.Msg -match 'WRONG POD' -and @(Fake-Log | Where-Object { $_ -match '^CMD cat >' }).Count -eq 0)
Set-Fake; Set-AlEnv (New-Md 'EXPIRED'); $r = Try-Run { Upload @{ Transfer = 'pipe'; SshCommand = $sshc } }
Check 'pipe mode with the allowlist EXPIRED: PREFLIGHT BLOCKED and the fake ssh was never called' ($r.Msg -match 'PREFLIGHT BLOCKED' -and (Fake-Log).Count -eq 0)
Set-AlEnv (New-Md); Set-Fake; $r = Try-Run { Upload @{ Transfer = 'pipe'; SshCommand = $sshc; DryRun = $true } }
Check 'pipe mode -DryRun: nothing sent, every file listed as a pipe transfer' ($r.Msg -eq '' -and (Fake-Log).Count -eq 0 -and $r.Out -match '\[dry-run\] pipe .*P003_rohit.jpg' -and $r.Out -match 'DRY RUN DONE')
function Fake-Remote-Setup([string[]]$vids) {
  $o = Fake-Path '/workspace/lab/gate2a\storage\outputs'; $l = Fake-Path '/workspace/lab/gate2a\logs'; New-Item -ItemType Directory -Force $o, $l | Out-Null
  foreach ($v in $vids) { [IO.File]::WriteAllBytes((Join-Path $o $v), [byte[]](1..250 | ForEach-Object { Get-Random -Maximum 256 })) }
  $rows = $vids | ForEach-Object { "{0}  {1}" -f (Get-FileHash -Algorithm SHA256 (Join-Path $o $_)).Hash.ToLower(), $_ }
  [IO.File]::WriteAllText((Join-Path $l 'outputs_sha256.txt'), (($rows -join "`n") + "`n")); [IO.File]::WriteAllText((Join-Path $l 'batch_status.txt'), "MOVIE_BATCH_SUCCESS runs_succeeded=$($vids.Count) of $($vids.Count)`n") }
Set-Fake; Fake-Remote-Setup 'Y0_a.mp4', 'Y1_a.mp4'; $r = Try-Run { Download @{ Transfer = 'pipe'; SshCommand = $sshc } }
Check 'pipe download: DOWNLOAD VERIFIED with both videos OK, and the logs arrived' ($r.Msg -eq '' -and $r.Out -match 'DOWNLOAD VERIFIED' -and $r.Out -match 'OK       Y0_a.mp4' -and $r.Out -match 'OK       Y1_a.mp4' -and (Test-Path (Join-Path $work 'dl_logs\batch_status.txt')))
Set-Fake @{ DROP_AFTER = 100 }; Fake-Remote-Setup 'Y0_a.mp4'; $r = Try-Run { Download @{ Transfer = 'pipe'; SshCommand = $sshc } }
Check 'pipe download with a connection reset: it resumes and the video is still VERIFIED' ($r.Msg -eq '' -and $r.Out -match 'DOWNLOAD VERIFIED' -and $r.Out -match 'OK       Y0_a.mp4')
Set-Fake @{ DROP_AFTER = 2; FAULT_COUNT = 99 }; Fake-Remote-Setup 'Y0_a.mp4'; $r = Try-Run { Download @{ Transfer = 'pipe'; SshCommand = $sshc; Retries = 2 } }
Check 'pipe download over a link that always drops: stops with an error after the retry limit (never reports DOWNLOAD VERIFIED) and no finished video exists' ($r.Msg -match 'pipe transfer of the videos failed' -and $r.Out -notmatch 'DOWNLOAD VERIFIED' -and -not (Test-Path (Join-Path $work 'dl_out\Y0_a.mp4')))
Set-Fake; Fake-Remote-Setup 'Y0_a.mp4'; $od = Join-Path $work 'dl_part'; $ld = Join-Path $work 'dl_part_logs'; New-Item -ItemType Directory $od | Out-Null; 'half' | Set-Content (Join-Path $od 'Y0_a.mp4.part')
$r = Try-Run { & "$repo\scripts\gate2a_download.ps1" -PodHost 203.0.113.9 -PodPort 22 -OutDir $od -LogDir $ld -Transfer pipe -SshCommand $sshc }
Check 'a folder holding only an unfinished *.part file is accepted, so an interrupted pipe download can be retried' ($r.Msg -eq '' -and $r.Out -match 'DOWNLOAD VERIFIED')
Check 'the download defaults point at the Gate 2A folders (out\gate2a and notes\gate2a_logs)' ((Select-String -Path "$repo\scripts\gate2a_download.ps1" -Pattern '\$OutDir = "out\\gate2a"' -Quiet) -and (Select-String -Path "$repo\scripts\gate2a_download.ps1" -Pattern '\$LogDir = "notes\\gate2a_logs"' -Quiet))
Check 'a folder that already holds a finished file is still refused in pipe mode and the file is kept untouched' ($(
  Set-Fake; Fake-Remote-Setup 'Y2_a.mp4'; $od = Join-Path $work 'dl_keep'; $ld = Join-Path $work 'dl_keep_logs'; New-Item -ItemType Directory $od | Out-Null; $keep = Join-Path $od 'Y2_a.mp4'; 'my own file' | Set-Content $keep
  $r = Try-Run { & "$repo\scripts\gate2a_download.ps1" -PodHost 203.0.113.9 -PodPort 22 -OutDir $od -LogDir $ld -Transfer pipe -SshCommand $sshc }
  ($r.Msg -match 'already has files') -and ((Get-Content $keep -Raw).Trim() -eq 'my own file') ))
Clear-Env; foreach ($e in @(Get-ChildItem Env: | Where-Object { $_.Name -like 'FAKE_*' })) { Remove-Item "Env:$($e.Name)" }
Write-Output "################ P  protected files"
Check 'authorized_selfies.json unchanged by the tests' ((Get-FileHash -Algorithm SHA256 'notes\ct_eval\authorized_selfies.json').Hash -eq $realAuth)
Write-Output ""; Write-Output "================ TOTAL: $($global:Pass) passed, $($global:Fail) failed"
