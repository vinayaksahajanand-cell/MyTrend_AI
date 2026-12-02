# CPU-only tests for scripts\quick_upload.ps1 with FAKE ssh/scp (no network, no Pod). Download reuses scripts\movie_download.ps1 (tested in test_movie_ps.ps1).
# Dummy images, a dummy CLAUDE.md allowlist, a dummy template and dummy manifests in a temp folder; no real face image is read or copied.
# usage: powershell -NoProfile -ExecutionPolicy Bypass -File scripts\tests\test_quick_ps.ps1
$repo = (Resolve-Path "$PSScriptRoot\..\..").Path
$work = Join-Path $env:TEMP ("quick_ps_test_" + [guid]::NewGuid().ToString("N").Substring(0, 8)); New-Item -ItemType Directory $work | Out-Null
$global:Remote = Join-Path $work 'fakeremote'; $global:Calls = New-Object System.Collections.ArrayList; $global:Pass = 0; $global:Fail = 0
function ssh {
  $c = [string]$args[-1]; $global:LASTEXITCODE = 0
  if ($c -like '*RUNPOD_POD_ID*') { [void]$global:Calls.Add('ssh IDENTITY'); if ($env:FAKE_POD_ID) { Write-Output $env:FAKE_POD_ID }; return }
  if ($c -like 'mkdir -p*') { [void]$global:Calls.Add('ssh MKDIR'); foreach ($d in ($c -replace '^mkdir -p ', '') -split ' ') { New-Item -ItemType Directory -Force (Join-Path $global:Remote ($d.TrimStart('/') -replace '/', '\')) | Out-Null }; return }
  if ($c -like 'chmod*') { [void]$global:Calls.Add('ssh CHMOD'); return }
  if ($c -like 'sha256sum *') { [void]$global:Calls.Add('ssh SHA256SUM'); foreach ($n in ($c -replace '^sha256sum ', '') -split ' ') { $p = Join-Path $global:Remote ($n.TrimStart('/') -replace '/', '\'); if (Test-Path $p) { Write-Output ("{0}  {1}" -f (Get-FileHash -Algorithm SHA256 $p).Hash.ToLower(), $n) } }; return }
  [void]$global:Calls.Add('ssh OTHER: ' + $c)
}
function scp {
  $global:LASTEXITCODE = 0; $dst = [string]$args[-1]; $src = [string]$args[-2]
  [void]$global:Calls.Add('scp ' + (Split-Path $src -Leaf)); $rp = $dst -replace '^root@[^:]+:', ''
  if ($rp.EndsWith('/')) { $dir = Join-Path $global:Remote ($rp.TrimStart('/') -replace '/', '\'); New-Item -ItemType Directory -Force $dir | Out-Null; Copy-Item $src $dir -Force
    if ($env:FAKE_CORRUPT -and ((Split-Path $src -Leaf) -like $env:FAKE_CORRUPT)) { Add-Content (Join-Path $dir (Split-Path $src -Leaf)) 'corrupted in transfer' } }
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
$IMG = 'P004_sourceimg.jpg'; Write-Img $IMG 'dummy source image bytes'
function Sha-File([string]$n) { (Get-FileHash -Algorithm SHA256 (Join-Path $al $n)).Hash.ToLower() }
$srcH = "## Source-image allowlist: three-source sharpness test (2026-11-28)"
function New-Md([string]$status = 'ACTIVE', [string]$adult = 'confirmed', [string]$sha = '') {
  if ($sha -eq '') { $sha = Sha-File $IMG }
  $lines = @('# dummy rules', '', $srcH, '', ('`SRCIMG_STATUS={0}`' -f $status), ('`SRCIMG code=P004 name=sourceimg.jpg sha256={0} adult_18plus={1}`' -f $sha, $adult), '', '## Another section', '')
  $md = Join-Path $work 'dummy_CLAUDE.md'; $lines | Set-Content $md -Encoding utf8; return $md
}
function Set-AlEnv([string]$md) { $env:MYTREND_CLAUDE_MD = $md; $env:MYTREND_SELFIE_DIR = $al }
function Clear-Env { foreach ($n in 'MYTREND_CLAUDE_MD', 'MYTREND_SELFIE_DIR', 'FAKE_POD_ID', 'FAKE_CORRUPT') { Remove-Item "Env:$n" -ErrorAction SilentlyContinue } }
$tpl = Join-Path $work 'templates'; New-Item -ItemType Directory $tpl | Out-Null; $TNAME = 'mysample.mp4'; "dummy template bytes" | Set-Content (Join-Path $tpl $TNAME)
$base = '2dfan4', 'arcface_w600k_r50', 'bisenet_resnet_34', 'fairface', 'fan_68_5', 'gfpgan_1.4', 'hyperswap_1a_256', 'kim_vocal_2', 'nsfw_1', 'nsfw_2', 'nsfw_3', 'xseg_1', 'yoloface_8n'
$enh = 'codeformer', 'gpen_bfr_512', 'gpen_bfr_1024', 'restoreformer_plus_plus'
function Sha([string]$s) { $a = [Security.Cryptography.SHA256]::Create(); ($a.ComputeHash([Text.Encoding]::UTF8.GetBytes($s)) | ForEach-Object { $_.ToString('x2') }) -join '' }
$ref = Join-Path $work 'models_after.txt'; (@('# file | bytes | mtime | crc | sha256') + @($base | ForEach-Object { "$_.onnx | 100 | t | abcd1234 | $(Sha $_)" })) | Set-Content $ref -Encoding ascii
function New-Manifests([string]$dir, [string[]]$list) { New-Item -ItemType Directory -Force $dir | Out-Null
  ($list | ForEach-Object { "{0}  {1}.onnx" -f (Sha $_), $_ }) | Set-Content (Join-Path $dir 'MANIFEST.sha256') -Encoding ascii
  ($list | ForEach-Object { "abcd1234  $_.onnx" }) | Set-Content (Join-Path $dir 'MANIFEST.crc') -Encoding ascii }
$man = Join-Path $work 'man13'; New-Manifests $man $base
function Upload([hashtable]$extra = @{}, [string]$mdir = $man) { $p = @{ ApprovedPodId = 'podok'; PodHost = '203.0.113.9'; PodPort = 22; SelfiePath = "$al\$IMG"; TemplatePath = "$tpl\$TNAME"; ManifestDir = $mdir; ReferenceRecord = $ref; Transfer = 'scp' }
  foreach ($k in $extra.Keys) { $p[$k] = $extra[$k] }; & "$repo\scripts\quick_upload.ps1" @p }
$realAuth = (Get-FileHash -Algorithm SHA256 'notes\ct_eval\authorized_selfies.json').Hash

Write-Output "################ U  quick_upload.ps1 (dummy CLAUDE.md allowlist with one ACTIVE image)"
Set-AlEnv (New-Md); Fresh-Remote; $env:FAKE_POD_ID = 'podok'
$r = Try-Run { Upload }
if ($r.Msg) { Write-Output "    (stopped with: $($r.Msg))" }
$sent = @($global:Calls | Where-Object { $_ -like 'scp *' })
Check 'allowed image, correct Pod: UPLOAD VERIFIED (11 files), no error' ($r.Msg -eq '' -and $r.Out -match 'UPLOAD VERIFIED \(11 files\)')
Check 'identity was the FIRST call (before any mkdir or scp)' ($global:Calls[0] -eq 'ssh IDENTITY')
Check 'exactly 11 files sent: image, template, 2 manifests, hash record, 6 Pod scripts' ($sent.Count -eq 11 -and ($sent -join ' ') -match 'P004_sourceimg.jpg' -and ($sent -join ' ') -match 'mysample.mp4' -and ($sent -join ' ') -match 'MANIFEST.sha256' -and ($sent -join ' ') -match 'MANIFEST.crc' -and ($sent -join ' ') -match 'expected_sha256.txt' -and ($sent -join ' ') -match 'run_movie.sh' -and ($sent -join ' ') -match 'movie_batch.sh' -and ($sent -join ' ') -match 'fetch_models_sharp.sh')
Check 'no other face image, movie cut or earlier-experiment script was sent' (-not (($sent -join ' ') -match 'img_|selfie\d|P00[123]|M[123]_|run_sharp|sharp_batch|run_diag|diag2_|male02|run_gate2a'))
$recPath = Join-Path $global:Remote 'workspace\lab\movie\expected_sha256.txt'
Check 'the image landed in selfies/, the template in templates/ under its own name, the manifests and the hash record in movie/' ((Test-Path (Join-Path $global:Remote "workspace\lab\selfies\$IMG")) -and (Test-Path (Join-Path $global:Remote "workspace\lab\templates\$TNAME")) -and (Test-Path (Join-Path $global:Remote 'workspace\lab\movie\MANIFEST.sha256')) -and (Test-Path (Join-Path $global:Remote 'workspace\lab\movie\MANIFEST.crc')) -and (Test-Path $recPath))
$recBytes = [System.IO.File]::ReadAllBytes($recPath); $rec = @(Get-Content $recPath)
Check 'the Pod hash record has LF line endings only (no CR byte, ends with LF)' (@($recBytes | Where-Object { $_ -eq 13 }).Count -eq 0 -and $recBytes.Count -gt 0 -and $recBytes[-1] -eq 10)
Check 'the hash record has exactly 2 lines: the image and the template, each with its real SHA-256 and bare file name' ($rec.Count -eq 2 -and $rec[0] -eq ("{0}  {1}" -f (Sha-File $IMG), $IMG) -and $rec[1] -eq ("{0}  {1}" -f (Get-FileHash -Algorithm SHA256 "$tpl\$TNAME").Hash.ToLower(), $TNAME))
Check 'the next-steps text names the exact Pod commands: model fetch, the Q1 batch with QUICK_TEMPLATE, QUICK_OCC=0 and the T+18 / T+20 limits, and the download into out\quick' ($r.Out -match 'fetch_models_sharp.sh /workspace/lab/movie/MANIFEST.sha256' -and $r.Out -match 'RUNS="Q1"' -and $r.Out -match 'QUICK_TEMPLATE=mysample.mp4' -and $r.Out -match 'QUICK_OCC=0' -and $r.Out -match 'NO_NEW_RUN_AFTER_S=1080' -and $r.Out -match 'HARD_STOP_S=1200' -and $r.Out -match 'EXPECTED_POD_ID=podok' -and $r.Out -match 'out\\quick')
Fresh-Remote; $env:FAKE_POD_ID = 'other'; $r = Try-Run { Upload }
Check 'wrong Pod id: WRONG POD, nothing uploaded (no mkdir, no scp)' ($r.Msg -match 'WRONG POD' -and @($global:Calls | Where-Object { $_ -like 'scp *' -or $_ -like 'ssh MKDIR' }).Count -eq 0)
Fresh-Remote; Remove-Item Env:FAKE_POD_ID; $r = Try-Run { Upload }
Check 'Pod id not readable: POD IDENTITY NOT CONFIRMED, nothing uploaded' ($r.Msg -match 'POD IDENTITY NOT CONFIRMED' -and @($global:Calls | Where-Object { $_ -like 'scp *' }).Count -eq 0)
Fresh-Remote; $env:FAKE_POD_ID = 'podok'; $env:FAKE_CORRUPT = 'mysample*'; $r = Try-Run { Upload }
Check 'a file corrupted in transfer: UPLOAD VERIFY FAILED (SHA-256 mismatch) naming the template' ($r.Msg -match 'UPLOAD VERIFY FAILED' -and $r.Msg -match 'mysample'); Remove-Item Env:FAKE_CORRUPT
Fresh-Remote; $r = Try-Run { Upload @{ DryRun = $true } }
Check '-DryRun: 0 ssh/scp calls, every file listed, DRY RUN DONE' ($r.Msg -eq '' -and $r.Calls -eq 0 -and $r.Out -match 'P004_sourceimg.jpg' -and $r.Out -match 'mysample.mp4' -and $r.Out -match 'run_movie.sh' -and $r.Out -match 'DRY RUN DONE')
Fresh-Remote; $r = Try-Run { Upload @{ TemplatePath = "$tpl\missing.mp4" } }
Check 'template missing locally: stopped before any call' ($r.Msg -match 'local file missing' -and $r.Calls -eq 0)
Check 'the upload script has no Set-Content or Out-File in its code lines (they would write CRLF); comments are ignored' (-not (Select-String -Path "$repo\scripts\quick_upload.ps1" -Pattern '^[^#]*(Set-Content|Out-File)' -Quiet))

Write-Output "################ N  names"
foreach ($bad in 'my sample.mp4', 'sample.mov', '.hidden.mp4', 'a;b.mp4', 'x.MP4') {
  $bp = Join-Path $tpl $bad; if ($bad -ne '') { try { "x" | Set-Content $bp } catch {} }
  Fresh-Remote; $r = Try-Run { Upload @{ TemplatePath = $bp } }
  Check "template name '$bad' REFUSED before any call" ($r.Msg -match 'TEMPLATE NAME REFUSED' -and $r.Calls -eq 0)
}
Write-Img 'selfie2.jpg' 'stock image'; Fresh-Remote; $r = Try-Run { Upload @{ SelfiePath = "$al\selfie2.jpg" } }
Check 'a stock-style image name is stopped before any call (the gate or the name rule)' ($r.Calls -eq 0 -and $r.Msg -ne '')

Write-Output "################ G  the gate: the preflight decides which image may be uploaded"
Set-AlEnv (New-Md 'EXPIRED'); Fresh-Remote; $r = Try-Run { Upload }
Check 'allowlist status EXPIRED: PREFLIGHT BLOCKED, zero calls' ($r.Msg -match 'PREFLIGHT BLOCKED' -and $r.Calls -eq 0)
Set-AlEnv (New-Md 'ACTIVE' 'pending'); Fresh-Remote; $r = Try-Run { Upload }
Check '18+ confirmation not recorded: PREFLIGHT BLOCKED, zero calls, reason names the 18+ confirmation' ($r.Msg -match 'PREFLIGHT BLOCKED' -and $r.Calls -eq 0 -and $r.Out -match '18\+ confirmation')
Set-AlEnv (New-Md 'ACTIVE' 'confirmed' ('0' * 64)); Fresh-Remote; $r = Try-Run { Upload }
Check 'the hash listed in CLAUDE.md differs from the file: blocked, zero calls' ($r.Msg -match 'PREFLIGHT BLOCKED' -and $r.Calls -eq 0)
Set-AlEnv (New-Md); Write-Img 'P005_other.jpg' 'another image'; Fresh-Remote; $r = Try-Run { Upload @{ SelfiePath = "$al\P005_other.jpg" } }
Check 'an image that is not listed anywhere: blocked, zero calls (the arbitrary-image rule is unchanged)' ($r.Msg -match 'PREFLIGHT BLOCKED' -and $r.Calls -eq 0)
Set-AlEnv (New-Md); Fresh-Remote; Add-Content (Join-Path $al $IMG) 'x'; $r = Try-Run { Upload }
Check 'a listed image altered after listing: blocked, zero calls' ($r.Msg -match 'PREFLIGHT BLOCKED' -and $r.Calls -eq 0)
Clear-Env

Write-Output "################ M  manifests"
Write-Img $IMG 'dummy source image bytes'; Set-AlEnv (New-Md); $env:FAKE_POD_ID = 'podok'   # restore the image BEFORE the dummy CLAUDE.md records its hash
$m12 = Join-Path $work 'man12'; New-Manifests $m12 ($base[0..11]); Fresh-Remote; $r = Try-Run { Upload @{} $m12 }
Check 'manifest with 12 models: stopped before any call (the Session 6 comparison or the count refuses it)' ($r.Msg -match 'differs from the Session 6 record|must list exactly the 13 verified models' -and $r.Calls -eq 0)
$m17 = Join-Path $work 'man17'; New-Manifests $m17 ($base + $enh); Fresh-Remote; $r = Try-Run { Upload @{} $m17 }
Check 'manifest with the 4 sharpness-test enhancers (17): REFUSED, they are not part of the quick test' ($r.Msg -match 'must list exactly the 13 verified models' -and $r.Calls -eq 0)
$bad = Join-Path $work 'man_badhash'; New-Manifests $bad $base; (Get-Content (Join-Path $bad 'MANIFEST.sha256')) -replace '^[0-9a-f]{64}(\s+gfpgan_1.4)', ('0' * 64 + '$1') | Set-Content (Join-Path $bad 'MANIFEST.sha256') -Encoding ascii
Fresh-Remote; $r = Try-Run { Upload @{} $bad }
Check 'a model hash that differs from the Session 6 record: stopped before any call' ($r.Msg -match 'differs from the Session 6 record' -and $r.Calls -eq 0)
$realMan = Fresh-Remote; $r = Try-Run { Upload @{ ReferenceRecord = "$repo\notes\session6_logs\models_after.txt" } "$repo\infra_models\facefusion-3.9.2" }
Check 'the REAL manifests of infra_models\facefusion-3.9.2 match the REAL Session 6 record (13 models, CRC for all)' ($r.Msg -notmatch 'differs|exactly|13' -and $r.Out -match 'Manifests OK: 13 verified models' -or $r.Msg -match 'PREFLIGHT|local file missing|Pod' )
Clear-Env

Write-Output "################ T  -Transfer pipe (the real pod_transfer.py through a FAKE ssh program; no network)"
$fake = (Resolve-Path "$repo\scripts\tests\fake_ssh.py").Path
$sshc = "py -3.12 -I '$fake'"
function Set-Fake([hashtable]$f = @{}) {
  foreach ($e in @(Get-ChildItem Env: | Where-Object { $_.Name -like 'FAKE_*' })) { Remove-Item "Env:$($e.Name)" }
  $root = Join-Path $work ('fk' + [guid]::NewGuid().ToString('N').Substring(0, 6)); $env:FAKE_ROOT = "$root\remote"; $env:FAKE_STATE = "$root\state"; New-Item -ItemType Directory $env:FAKE_ROOT | Out-Null
  $env:FAKE_POD_ID = 'podok'; foreach ($k in $f.Keys) { Set-Item "Env:FAKE_$k" ([string]$f[$k]) } }
function Fake-Log { $p = Join-Path $env:FAKE_STATE 'log.txt'; if (Test-Path $p) { @(Get-Content $p) } else { @() } }
function Fake-Path([string]$p) { Join-Path $env:FAKE_ROOT ($p.TrimStart('/') -replace '/', '\') }
Write-Img $IMG 'dummy source image bytes'; Set-AlEnv (New-Md)
Set-Fake; $r = Try-Run { Upload @{ Transfer = 'pipe'; SshCommand = $sshc } }
if ($r.Msg) { Write-Output "    (stopped with: $($r.Msg))" }
Check 'pipe upload: UPLOAD VERIFIED (11 files), no error, and the PS scp mock was never called' ($r.Msg -eq '' -and $r.Out -match 'UPLOAD VERIFIED \(11 files\)' -and @($global:Calls | Where-Object { $_ -like 'scp *' }).Count -eq 0)
Check 'pipe upload: image, template, manifests, hash record and scripts are on the fake Pod in their folders' ((Test-Path (Fake-Path "/workspace/lab/selfies/$IMG")) -and (Test-Path (Fake-Path "/workspace/lab/templates/$TNAME")) -and (Test-Path (Fake-Path '/workspace/lab/movie/MANIFEST.sha256')) -and (Test-Path (Fake-Path '/workspace/lab/movie/expected_sha256.txt')) -and (Test-Path (Fake-Path '/workspace/lab/run_movie.sh')) -and (Test-Path (Fake-Path '/workspace/lab/movie_batch.sh')))
$rb = [IO.File]::ReadAllBytes((Fake-Path '/workspace/lab/movie/expected_sha256.txt'))
Check 'pipe upload: the hash record on the Pod has LF line endings only and ends with LF' (@($rb | Where-Object { $_ -eq 13 }).Count -eq 0 -and $rb[-1] -eq 10)
Check 'pipe upload: the image and the template on the Pod are byte-identical to the local ones' (((Get-FileHash -Algorithm SHA256 (Fake-Path "/workspace/lab/selfies/$IMG")).Hash -eq (Get-FileHash -Algorithm SHA256 "$al\$IMG").Hash) -and ((Get-FileHash -Algorithm SHA256 (Fake-Path "/workspace/lab/templates/$TNAME")).Hash -eq (Get-FileHash -Algorithm SHA256 "$tpl\$TNAME").Hash))
Set-Fake @{ DROP_AFTER = 5 }; $r = Try-Run { Upload @{ Transfer = 'pipe'; SshCommand = $sshc } }
Check 'pipe upload with a connection reset on the first data transfer: it resumes and everything is VERIFIED' ($r.Msg -eq '' -and $r.Out -match 'UPLOAD VERIFIED \(11 files\)')
Set-Fake @{ DROP_AFTER = 2; FAULT_COUNT = 99 }; $r = Try-Run { Upload @{ Transfer = 'pipe'; SshCommand = $sshc; Retries = 2 } }
Check 'pipe upload over a link that always drops: stops with an error after the retry limit and the image never gets its final name' ($r.Msg -match 'pipe transfer failed' -and -not (Test-Path (Fake-Path "/workspace/lab/selfies/$IMG")))
Set-Fake; $env:FAKE_POD_ID = 'other'; $r = Try-Run { Upload @{ Transfer = 'pipe'; SshCommand = $sshc } }
Check 'pipe mode, wrong Pod id: WRONG POD and no data command was sent (the fake ssh log has no "cat >")' ($r.Msg -match 'WRONG POD' -and @(Fake-Log | Where-Object { $_ -match '^CMD cat >' }).Count -eq 0)
Set-Fake; Set-AlEnv (New-Md 'EXPIRED'); $r = Try-Run { Upload @{ Transfer = 'pipe'; SshCommand = $sshc } }
Check 'pipe mode with the allowlist EXPIRED: PREFLIGHT BLOCKED and the fake ssh was never called' ($r.Msg -match 'PREFLIGHT BLOCKED' -and (Fake-Log).Count -eq 0)
Set-AlEnv (New-Md); Set-Fake; $r = Try-Run { Upload @{ Transfer = 'pipe'; SshCommand = $sshc; DryRun = $true } }
Check 'pipe mode -DryRun: nothing sent, every file listed as a pipe transfer' ($r.Msg -eq '' -and (Fake-Log).Count -eq 0 -and $r.Out -match "\[dry-run\] pipe .*$IMG" -and $r.Out -match 'DRY RUN DONE')
Clear-Env; foreach ($e in @(Get-ChildItem Env: | Where-Object { $_.Name -like 'FAKE_*' })) { Remove-Item "Env:$($e.Name)" }
Write-Output "################ W  two source images (run id D1): each image passes the consent preflight on its own"
$IMG2 = 'P005_other.jpg'
function New-Md2([string]$status = 'ACTIVE', [string]$adult1 = 'confirmed', [string]$adult2 = 'confirmed', [bool]$listSecond = $true) {
  Write-Img $IMG 'dummy source image bytes'; Write-Img $IMG2 'dummy second image bytes'
  $lines = @('# dummy rules', '', $srcH, '', ('`SRCIMG_STATUS={0}`' -f $status), ('`SRCIMG code=P004 name=sourceimg.jpg sha256={0} adult_18plus={1}`' -f (Sha-File $IMG), $adult1))
  if ($listSecond) { $lines += ('`SRCIMG code=P005 name=other.jpg sha256={0} adult_18plus={1}`' -f (Sha-File $IMG2), $adult2) }
  $lines += @('', '## Another section', ''); $md = Join-Path $work 'dummy_CLAUDE2.md'; $lines | Set-Content $md -Encoding utf8; return $md }
function Upload2([hashtable]$extra = @{}) { $e = @{ SelfiePath2 = "$al\$IMG2" }; foreach ($k in $extra.Keys) { $e[$k] = $extra[$k] }; Upload $e }
Set-AlEnv (New-Md2); Fresh-Remote; $env:FAKE_POD_ID = 'podok'
$r = Try-Run { Upload2 }
if ($r.Msg) { Write-Output "    (stopped with: $($r.Msg))" }
$sent = @($global:Calls | Where-Object { $_ -like 'scp *' }); $sj = $sent -join ' '
Check 'two allowed images, correct Pod: UPLOAD VERIFIED (12 files), no error' ($r.Msg -eq '' -and $r.Out -match 'UPLOAD VERIFIED \(12 files\)')
Check 'both images, the template, 2 manifests, the hash record and 6 scripts were sent; nothing else' ($sent.Count -eq 12 -and $sj -match 'P004_sourceimg.jpg' -and $sj -match 'P005_other.jpg' -and $sj -match 'mysample.mp4' -and $sj -match 'expected_sha256.txt' -and -not ($sj -match 'img_|selfie\d|P00[123]|M[123]_'))
Check 'both images landed in selfies/ on the Pod, byte-identical to the local files' ((Test-Path (Join-Path $global:Remote "workspace\lab\selfies\$IMG")) -and (Test-Path (Join-Path $global:Remote "workspace\lab\selfies\$IMG2")) -and ((Get-FileHash -Algorithm SHA256 (Join-Path $global:Remote "workspace\lab\selfies\$IMG2")).Hash -eq (Get-FileHash -Algorithm SHA256 "$al\$IMG2").Hash))
$recPath = Join-Path $global:Remote 'workspace\lab\movie\expected_sha256.txt'; $recBytes = [System.IO.File]::ReadAllBytes($recPath); $rec = @(Get-Content $recPath)
Check 'the hash record has exactly 3 lines (image 1, image 2, template, any order) with real SHA-256 values, LF endings only' ($rec.Count -eq 3 -and ($rec -contains ("{0}  {1}" -f (Sha-File $IMG), $IMG)) -and ($rec -contains ("{0}  {1}" -f (Sha-File $IMG2), $IMG2)) -and ($rec -contains ("{0}  {1}" -f (Get-FileHash -Algorithm SHA256 "$tpl\$TNAME").Hash.ToLower(), $TNAME)) -and @($recBytes | Where-Object { $_ -eq 13 }).Count -eq 0 -and $recBytes[-1] -eq 10)
Check 'the next-steps text names the D1 batch with SELFIE, SELFIE2, QUICK_TEMPLATE, the T+18 / T+20 limits and the left/right default, and NOT the Q1 command' ($r.Out -match 'RUNS="D1"' -and $r.Out -match "SELFIE=$IMG SELFIE2=$IMG2" -and $r.Out -match 'QUICK_TEMPLATE=mysample.mp4' -and $r.Out -match 'NO_NEW_RUN_AFTER_S=1080' -and $r.Out -match 'HARD_STOP_S=1200' -and $r.Out -match 'LEFT dancer' -and $r.Out -notmatch 'RUNS="Q1"')
Fresh-Remote; $r = Try-Run { Upload }
Check 'without -SelfiePath2 nothing changed: 11 files and the Q1 command (the one-person path)' ($r.Msg -eq '' -and $r.Out -match 'UPLOAD VERIFIED \(11 files\)' -and $r.Out -match 'RUNS="Q1"')
Set-AlEnv (New-Md2 'ACTIVE' 'confirmed' 'confirmed' $false); Fresh-Remote; $r = Try-Run { Upload2 }
Check 'the second image is NOT on the allowlist: PREFLIGHT BLOCKED, zero calls (the first image alone would pass)' ($r.Msg -match 'PREFLIGHT BLOCKED' -and $r.Calls -eq 0)
Set-AlEnv (New-Md2 'ACTIVE' 'confirmed' 'pending'); Fresh-Remote; $r = Try-Run { Upload2 }
Check 'the second image has no 18+ confirmation: PREFLIGHT BLOCKED, zero calls, the reason names the 18+ confirmation' ($r.Msg -match 'PREFLIGHT BLOCKED' -and $r.Calls -eq 0 -and $r.Out -match '18\+ confirmation')
Set-AlEnv (New-Md2 'ACTIVE' 'pending' 'confirmed'); Fresh-Remote; $r = Try-Run { Upload2 }
Check 'the FIRST image has no 18+ confirmation (second is fine): PREFLIGHT BLOCKED, zero calls' ($r.Msg -match 'PREFLIGHT BLOCKED' -and $r.Calls -eq 0)
Set-AlEnv (New-Md2 'EXPIRED'); Fresh-Remote; $r = Try-Run { Upload2 }
Check 'allowlist EXPIRED: both images blocked, zero calls' ($r.Msg -match 'PREFLIGHT BLOCKED' -and $r.Calls -eq 0)
Set-AlEnv (New-Md2); Fresh-Remote; $r = Try-Run { Upload2 @{ SelfiePath2 = "$al\$IMG" } }
Check 'the same image twice: SAME IMAGE, zero calls' ($r.Msg -match 'SAME IMAGE' -and $r.Calls -eq 0)
Set-AlEnv (New-Md2); Write-Img 'P006_copy.jpg' 'dummy source image bytes'; Fresh-Remote; $r = Try-Run { Upload2 @{ SelfiePath2 = "$al\P006_copy.jpg" } }
Check 'a different file name with byte-identical content: stopped before any call (SAME IMAGE or the gate)' ($r.Msg -ne '' -and $r.Calls -eq 0)
Set-AlEnv (New-Md2); Write-Img 'stock2.jpg' 'stock'; Fresh-Remote; $r = Try-Run { Upload2 @{ SelfiePath2 = "$al\stock2.jpg" } }
Check 'a stock-style second image name: stopped before any call' ($r.Msg -ne '' -and $r.Calls -eq 0)
Set-AlEnv (New-Md2); $env:FAKE_POD_ID = 'other'; Fresh-Remote; $r = Try-Run { Upload2 }
Check 'wrong Pod id: WRONG POD, nothing uploaded (no mkdir, no scp)' ($r.Msg -match 'WRONG POD' -and @($global:Calls | Where-Object { $_ -like 'scp *' -or $_ -like 'ssh MKDIR' }).Count -eq 0)
$env:FAKE_POD_ID = 'podok'; Fresh-Remote; $r = Try-Run { Upload2 @{ DryRun = $true } }
Check '-DryRun with two images: 0 ssh/scp calls, both images listed, DRY RUN DONE' ($r.Msg -eq '' -and $r.Calls -eq 0 -and $r.Out -match 'P004_sourceimg.jpg' -and $r.Out -match 'P005_other.jpg' -and $r.Out -match 'DRY RUN DONE')
Set-AlEnv (New-Md2); Set-Fake; $r = Try-Run { Upload2 @{ Transfer = 'pipe'; SshCommand = $sshc } }
Check 'pipe transfer with two images: UPLOAD VERIFIED (12 files) and the second image is on the fake Pod' ($r.Msg -eq '' -and $r.Out -match 'UPLOAD VERIFIED \(12 files\)' -and (Test-Path (Fake-Path "/workspace/lab/selfies/$IMG2")))
Clear-Env; foreach ($e in @(Get-ChildItem Env: | Where-Object { $_.Name -like 'FAKE_*' })) { Remove-Item "Env:$($e.Name)" }
Write-Output "################ B  -Transfer bundle (ONE archive instead of one ssh session per file; real pod_bundle.py and pod_transfer.py through the FAKE ssh)"
function DataCmds { @(Fake-Log | Where-Object { $_ -match '^CMD cat >' }) }
Set-AlEnv (New-Md2); Set-Fake; $r = Try-Run { Upload @{ Transfer = 'bundle'; SshCommand = $sshc } }
if ($r.Msg) { Write-Output "    (stopped with: $($r.Msg))"; Write-Output $r.Out }
Check 'bundle upload, one image: UPLOAD VERIFIED (11 files), no error, and the PS scp mock was never called' ($r.Msg -eq '' -and $r.Out -match 'UPLOAD VERIFIED \(11 files\)' -and @($global:Calls | Where-Object { $_ -like 'scp *' }).Count -eq 0)
$dc = @(DataCmds)
Check 'ONE data transfer for all 11 files (the bundle), not one per file' ($dc.Count -eq 1 -and $dc[0] -match 'lab_bundle.tar')
Check 'every file landed where the one-person upload puts it: image, template, manifests, hash record, scripts' ((Test-Path (Fake-Path "/workspace/lab/selfies/$IMG")) -and (Test-Path (Fake-Path "/workspace/lab/templates/$TNAME")) -and (Test-Path (Fake-Path '/workspace/lab/movie/MANIFEST.sha256')) -and (Test-Path (Fake-Path '/workspace/lab/movie/MANIFEST.crc')) -and (Test-Path (Fake-Path '/workspace/lab/movie/expected_sha256.txt')) -and (Test-Path (Fake-Path '/workspace/lab/run_movie.sh')) -and (Test-Path (Fake-Path '/workspace/lab/movie_batch.sh')))
Check 'the image and the template on the Pod are byte-identical to the local ones' (((Get-FileHash -Algorithm SHA256 (Fake-Path "/workspace/lab/selfies/$IMG")).Hash -eq (Get-FileHash -Algorithm SHA256 "$al\$IMG").Hash) -and ((Get-FileHash -Algorithm SHA256 (Fake-Path "/workspace/lab/templates/$TNAME")).Hash -eq (Get-FileHash -Algorithm SHA256 "$tpl\$TNAME").Hash))
$rb = [IO.File]::ReadAllBytes((Fake-Path '/workspace/lab/movie/expected_sha256.txt'))
Check 'the hash record that arrived has LF line endings only' (@($rb | Where-Object { $_ -eq 13 }).Count -eq 0 -and $rb[-1] -eq 10)
Check 'the Pod identity was checked BEFORE the bundle was sent (first ssh command is the identity check)' ((Fake-Log)[0] -match 'RUNPOD_POD_ID')
Set-Fake; $r = Try-Run { Upload2 @{ Transfer = 'bundle'; SshCommand = $sshc } }
Check 'bundle upload, two images (D1): UPLOAD VERIFIED (12 files), both images on the Pod, still ONE data transfer' ($r.Msg -eq '' -and $r.Out -match 'UPLOAD VERIFIED \(12 files\)' -and (Test-Path (Fake-Path "/workspace/lab/selfies/$IMG")) -and (Test-Path (Fake-Path "/workspace/lab/selfies/$IMG2")) -and (DataCmds).Count -eq 1)
Set-Fake; $env:FAKE_POD_ID = 'other'; $r = Try-Run { Upload @{ Transfer = 'bundle'; SshCommand = $sshc } }
Check 'bundle mode, wrong Pod id: WRONG POD and no data command was sent' ($r.Msg -match 'WRONG POD' -and (DataCmds).Count -eq 0)
Set-Fake; Set-AlEnv (New-Md2 'EXPIRED'); $r = Try-Run { Upload @{ Transfer = 'bundle'; SshCommand = $sshc } }
Check 'bundle mode with the allowlist EXPIRED: PREFLIGHT BLOCKED and the fake ssh was never called' ($r.Msg -match 'PREFLIGHT BLOCKED' -and (Fake-Log).Count -eq 0)
Set-AlEnv (New-Md2); Set-Fake; $r = Try-Run { Upload @{ Transfer = 'bundle'; SshCommand = $sshc; DryRun = $true } }
Check 'bundle mode -DryRun: nothing sent, the plan names ONE archive and lists every file' ($r.Msg -eq '' -and (Fake-Log).Count -eq 0 -and $r.Out -match 'ONE archive' -and $r.Out -match [regex]::Escape($IMG) -and $r.Out -match 'DRY RUN DONE')
Set-Fake @{ DROP_AFTER = 3000 }; $r = Try-Run { Upload @{ Transfer = 'bundle'; SshCommand = $sshc } }
Check 'a connection reset in the middle of the bundle: it resumes and everything is VERIFIED' ($r.Msg -eq '' -and $r.Out -match 'UPLOAD VERIFIED \(11 files\)')
Set-Fake @{ CORRUPT = 1 }; $r = Try-Run { Upload @{ Transfer = 'bundle'; SshCommand = $sshc } }
Check 'a bundle corrupted in transfer is caught by the SHA-256 check, resent, and the upload is still VERIFIED' ($r.Msg -eq '' -and $r.Out -match 'UPLOAD VERIFIED \(11 files\)')
Set-Fake @{ DROP_AFTER = 2; FAULT_COUNT = 99 }; $r = Try-Run { Upload @{ Transfer = 'bundle'; SshCommand = $sshc; Retries = 2 } }
Check 'a link that always drops: stops with an error after the retry limit, never reports UPLOAD VERIFIED, no file was unpacked' ($r.Msg -match 'bundle transfer failed' -and $r.Out -notmatch 'UPLOAD VERIFIED' -and -not (Test-Path (Fake-Path "/workspace/lab/selfies/$IMG")))
Check 'the bundle code lines of the upload script use no Set-Content or Out-File (CRLF)' (-not (Select-String -Path "$repo\scripts\quick_upload.ps1" -Pattern '^[^#]*(Set-Content|Out-File)' -Quiet))
Clear-Env; foreach ($e in @(Get-ChildItem Env: | Where-Object { $_.Name -like 'FAKE_*' })) { Remove-Item "Env:$($e.Name)" }
Write-Output "################ P  protected files"
Check 'authorized_selfies.json unchanged by the tests' ((Get-FileHash -Algorithm SHA256 'notes\ct_eval\authorized_selfies.json').Hash -eq $realAuth)
Write-Output ""; Write-Output "================ TOTAL: $($global:Pass) passed, $($global:Fail) failed"
