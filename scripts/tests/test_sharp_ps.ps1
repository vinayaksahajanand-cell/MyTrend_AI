# CPU-only tests for scripts\sharp_upload.ps1 and scripts\sharp_download.ps1 with FAKE ssh/scp (no network, no Pod).
# Dummy participant data only (the validator's synthetic fixture), dummy templates and dummy manifests in a temp folder; no real selfie is read.
# usage: powershell -NoProfile -ExecutionPolicy Bypass -File scripts\tests\test_sharp_ps.ps1
$repo = (Resolve-Path "$PSScriptRoot\..\..").Path
$work = Join-Path $env:TEMP ("sharp_ps_test_" + [guid]::NewGuid().ToString("N").Substring(0, 8)); New-Item -ItemType Directory $work | Out-Null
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
$names = 'MYTREND_REGISTER', 'MYTREND_PRIVATE_ROOT', 'MYTREND_SELFIE_DIR', 'MYTREND_APPROVED_FORMS', 'MYTREND_AUTHORIZED'

# ---- dummy fixtures
$b = Join-Path $work 'build.py'
"import sys; sys.path.insert(0, r'$repo\scripts'); import consent_validate as c; e = c.Env(r'$work\participants'); e.auth['authorized'] += [{'file': 'selfies/consent/P001_smile.png', 'role': 'F1', 'basis': 'participant P001, form v1.0'}, {'file': 'selfies/consent/P002_front.jpg', 'role': 'M1', 'basis': 'participant P002, form v1.0'}]; e.write(); print(e.reg); print(e.pv); print(e.sd); print(e.appr); print(e.auth_path)" | Set-Content $b -Encoding utf8
$reg, $pv, $sd, $appr, $auth = & py -3.12 $b
function Set-Env { $env:MYTREND_REGISTER = $reg; $env:MYTREND_PRIVATE_ROOT = $pv; $env:MYTREND_SELFIE_DIR = $sd; $env:MYTREND_APPROVED_FORMS = $appr; $env:MYTREND_AUTHORIZED = $auth }
function Clear-Env { foreach ($n in $names) { Remove-Item "Env:$n" -ErrorAction SilentlyContinue } }
$tpl = Join-Path $work 'templates'; New-Item -ItemType Directory $tpl | Out-Null
'dummy segment' | Set-Content (Join-Path $tpl 'male02_seg150-230_1080.mp4'); 'dummy small segment' | Set-Content (Join-Path $tpl 'male02_seg150-230_1080_small.mp4')
$base = '2dfan4', 'arcface_w600k_r50', 'bisenet_resnet_34', 'fairface', 'fan_68_5', 'gfpgan_1.4', 'hyperswap_1a_256', 'kim_vocal_2', 'nsfw_1', 'nsfw_2', 'nsfw_3', 'xseg_1', 'yoloface_8n'
$enh = 'codeformer', 'gpen_bfr_512', 'gpen_bfr_1024', 'restoreformer_plus_plus'
function Sha([string]$s) { $a = [Security.Cryptography.SHA256]::Create(); ($a.ComputeHash([Text.Encoding]::UTF8.GetBytes($s)) | ForEach-Object { $_.ToString('x2') }) -join '' }
$ref = Join-Path $work 'models_after.txt'; (@('# file | bytes | mtime | crc | sha256') + @($base | ForEach-Object { "$_.onnx | 100 | t | abcd1234 | $(Sha $_)" })) | Set-Content $ref -Encoding ascii
function New-Manifests([string]$dir, [string[]]$list) { New-Item -ItemType Directory -Force $dir | Out-Null
  ($list | ForEach-Object { "{0}  {1}.onnx" -f (Sha $_), $_ }) | Set-Content (Join-Path $dir 'MANIFEST.sha256') -Encoding ascii
  ($list | ForEach-Object { "abcd1234  $_.onnx" }) | Set-Content (Join-Path $dir 'MANIFEST.crc') -Encoding ascii }
$man = Join-Path $work 'man17'; New-Manifests $man ($base + $enh)
function Upload([hashtable]$extra, [string]$mdir = $man) { $p = @{ ApprovedPodId = 'podok'; PodHost = '203.0.113.9'; PodPort = 22; SelfiePath = "$sd\P001_front.png"; Template = 'male02'; ManifestDir = $mdir; TemplatesDir = $tpl; ReferenceRecord = $ref }
  foreach ($k in $extra.Keys) { $p[$k] = $extra[$k] }; & "$repo\scripts\sharp_upload.ps1" @p }
function Fresh-Remote { if (Test-Path $global:Remote) { Remove-Item $global:Remote -Recurse -Force } }
$realAuth = (Get-FileHash -Algorithm SHA256 'notes\ct_eval\authorized_selfies.json').Hash

Write-Output "################ U  sharp_upload.ps1"
Set-Env; Fresh-Remote; $env:FAKE_POD_ID = 'podok'
$r = Try-Run { Upload @{} }
if ($r.Msg) { Write-Output "    (stopped with: $($r.Msg))" }
$sent = @($global:Calls | Where-Object { $_ -like 'scp *' })
Check 'valid participant, correct Pod: UPLOAD VERIFIED, no error' ($r.Msg -eq '' -and $r.Out -match 'UPLOAD VERIFIED \(10 files\)')
Check 'identity was the FIRST call (before any mkdir or scp)' ($global:Calls[0] -eq 'ssh IDENTITY')
Check 'exactly 11 files sent: selfie, segment, 2 manifests, hash record, 6 scripts' ($sent.Count -eq 11 -and ($sent -join ' ') -match 'P001_front.png' -and ($sent -join ' ') -match 'male02_seg150-230_1080.mp4' -and ($sent -join ' ') -match 'MANIFEST.sha256' -and ($sent -join ' ') -match 'expected_sha256.txt' -and ($sent -join ' ') -match 'run_sharp.sh' -and ($sent -join ' ') -match 'sharp_batch.sh' -and ($sent -join ' ') -match 'fetch_models_sharp.sh')
Check 'no extra1 image, no other face image, no small copy was sent' (-not (($sent -join ' ') -match 'img_|PRIVATE_TEST|selfie\d|_small'))
$exp = Get-Content (Join-Path $global:Remote 'workspace\lab\sharp\expected_sha256.txt')
Check 'the Pod hash record lists the selfie and the segment with their SHA-256' ($exp.Count -eq 2 -and ($exp -join ' ') -match (Get-FileHash -Algorithm SHA256 "$sd\P001_front.png").Hash.ToLower())
$recBytes = [System.IO.File]::ReadAllBytes((Join-Path $global:Remote 'workspace\lab\sharp\expected_sha256.txt'))
Check 'the Pod hash record has LF line endings only (no CR byte, ends with LF): a CR broke the Pod-side " name$" match in the real session' (@($recBytes | Where-Object { $_ -eq 13 }).Count -eq 0 -and $recBytes.Count -gt 0 -and $recBytes[-1] -eq 10)
Fresh-Remote; $r = Try-Run { Upload @{ IncludeSmall = $true } }; $sent = @($global:Calls | Where-Object { $_ -like 'scp *' })
Check '-IncludeSmall adds exactly the _small copy (12 files, 3 hash lines)' ($r.Msg -eq '' -and $sent.Count -eq 12 -and ($sent -join ' ') -match '_small' -and @(Get-Content (Join-Path $global:Remote 'workspace\lab\sharp\expected_sha256.txt')).Count -eq 3)
Fresh-Remote; $env:FAKE_POD_ID = 'podwrong'; $r = Try-Run { Upload @{} }
Check 'wrong Pod id: WRONG POD, exactly one call (identity), nothing sent' ($r.Msg -match 'WRONG POD' -and $r.Calls -eq 1)
$env:FAKE_POD_ID = ''; $r = Try-Run { Upload @{} }; Check 'unreadable Pod id: aborted, nothing sent' ($r.Msg -match 'could not be read' -and $r.Calls -eq 1)
$env:FAKE_POD_ID = 'podok'
$r = Try-Run { Upload @{ SelfiePath = 'selfies\selfie2.jpg' } }; Check 'stock selfie: PREFLIGHT BLOCKED, zero calls' ($r.Msg -match 'PREFLIGHT BLOCKED' -and $r.Calls -eq 0)
$r = Try-Run { Upload @{ SelfiePath = 'selfies\img_unlisted_person.jpg' } }; Check 'an image that is neither a P### participant file nor allowlisted: PREFLIGHT BLOCKED, zero calls (independent of the live CLAUDE.md)' ($r.Msg -match 'PREFLIGHT BLOCKED' -and $r.Calls -eq 0)
Clear-Env; $r = Try-Run { Upload @{} }; Check 'no consent register configured: fails closed, zero calls' ($r.Msg -match 'PREFLIGHT BLOCKED' -and $r.Calls -eq 0)
Set-Env; $orig = Get-Content $reg -Raw; ($orig -replace ',yes,in_person', ',no,in_person') | Set-Content $reg -Encoding utf8 -NoNewline
$r = Try-Run { Upload @{} }; Check 'participant not confirmed 18+ in the register: blocked, zero calls' ($r.Msg -match 'PREFLIGHT BLOCKED' -and $r.Calls -eq 0 -and $r.Out -match 'V04')
$orig | Set-Content $reg -Encoding utf8 -NoNewline
$bad = Join-Path $work 'man_badhash'; New-Manifests $bad ($base + $enh); (Get-Content (Join-Path $bad 'MANIFEST.sha256')) -replace '^[0-9a-f]{64}(\s+gfpgan_1.4)', ('0' * 64 + '$1') | Set-Content (Join-Path $bad 'MANIFEST.sha256') -Encoding ascii
$r = Try-Run { Upload @{ ManifestDir = $bad } }; Check 'a manifest hash that differs from the Session 6 record: refused before any call' ($r.Msg -match 'differs from the Session 6 record' -and $r.Calls -eq 0)
$noenh = Join-Path $work 'man_noenh'; New-Manifests $noenh ($base + $enh[0..2])
$r = Try-Run { Upload @{ ManifestDir = $noenh } }; Check 'a manifest without restoreformer_plus_plus: refused before any call' ($r.Msg -match 'does not list the enhancer restoreformer_plus_plus' -and $r.Calls -eq 0)
$r = Try-Run { Upload @{ ManifestDir = (Join-Path $work 'nope') } }; Check 'missing manifest folder: refused before any call' ($r.Msg -match 'local file missing' -and $r.Calls -eq 0)
Fresh-Remote; $r = Try-Run { Upload @{ DryRun = $true } }; Check '-DryRun makes no ssh or scp call (checks still run)' ($r.Msg -eq '' -and $r.Calls -eq 0 -and $r.Out -match 'DRY RUN DONE' -and $r.Out -match 'Manifests OK')
Fresh-Remote; $env:FAKE_CORRUPT = 'run_sharp.sh'; $r = Try-Run { Upload @{} }; Remove-Item Env:FAKE_CORRUPT
Check 'a file corrupted in transit is caught by the SHA-256 verification' ($r.Msg -match 'UPLOAD VERIFY FAILED')
$lines = Get-Content "$repo\scripts\sharp_upload.ps1"; $gate = ($lines | Select-String 'Invoke-SelfiePreflight -Files' | Select-Object -First 1).LineNumber
$firstNet = ($lines | Select-String -Pattern '^\s*(\$out = ssh|scp @|ssh @|Run-Remote ")' | Select-Object -First 1).LineNumber
Check "the preflight (line $gate) comes before the first ssh/scp use (line $firstNet) and before any file hashing" ($gate -lt $firstNet -and $gate -lt (($lines | Select-String 'Get-FileHash' | Select-Object -First 1).LineNumber))

Write-Output "################ M  sharp_upload.ps1 with several sources (one preflight per image)"
Set-Env; Fresh-Remote; $env:FAKE_POD_ID = 'podok'
$three = @("$sd\P001_front.png", "$sd\P001_smile.png", "$sd\P002_front.jpg")
$r = Try-Run { Upload @{ SelfiePath = $three } }; $sent = @($global:Calls | Where-Object { $_ -like 'scp *' })
Check 'three authorized sources: UPLOAD VERIFIED (12 hash-checked files), no error' ($r.Msg -eq '' -and $r.Out -match 'UPLOAD VERIFIED \(12 files\)')
Check 'identity first; 13 files sent: 3 selfies, segment, 2 manifests, hash record, 6 scripts' ($global:Calls[0] -eq 'ssh IDENTITY' -and $sent.Count -eq 13 -and ($sent -join ' ') -match 'P001_front.png' -and ($sent -join ' ') -match 'P001_smile.png' -and ($sent -join ' ') -match 'P002_front.jpg')
$exp = @(Get-Content (Join-Path $global:Remote 'workspace\lab\sharp\expected_sha256.txt'))
Check 'the Pod hash record has 4 lines (3 selfies + the segment), each with its real SHA-256' ($exp.Count -eq 4 -and (($three | ForEach-Object { (Get-FileHash -Algorithm SHA256 $_).Hash.ToLower() }) | Where-Object { ($exp -join ' ') -notmatch $_ }).Count -eq 0)
Fresh-Remote; $r = Try-Run { Upload @{ SelfiePath = @("$sd\P001_front.png", 'selfies\selfie2.jpg') } }
Check 'one valid source plus a stock selfie: PREFLIGHT BLOCKED and NOTHING is sent (not even the valid one)' ($r.Msg -match 'PREFLIGHT BLOCKED' -and $r.Calls -eq 0)
$r = Try-Run { Upload @{ SelfiePath = @("$sd\P001_front.png", "$sd\P001_front.png") } }
Check 'the same source listed twice: refused before any call' ($r.Msg -match 'DUPLICATE SELFIE NAME' -and $r.Calls -eq 0)
$r = Try-Run { Upload @{ SelfiePath = $three; DryRun = $true } }
Check '-DryRun with three sources: 0 calls, all three listed' ($r.Msg -eq '' -and $r.Calls -eq 0 -and $r.Out -match 'P001_front.png' -and $r.Out -match 'P001_smile.png' -and $r.Out -match 'P002_front.jpg' -and $r.Out -match 'DRY RUN DONE')

Write-Output "################ AL  three-source session through the CLAUDE.md paths (dummy CLAUDE.md and dummy copies: owner copy + two allowlisted copies)"
$al = Join-Path $work 'alsrc'; New-Item -ItemType Directory $al | Out-Null
function Write-Img([string]$name, [string]$text) { [IO.File]::WriteAllBytes((Join-Path $al $name), [Text.Encoding]::UTF8.GetBytes($text)) }
Write-Img 'P001_front.jpg' 'own photo bytes'; Write-Img 'P002_virat.jpg' 'second image bytes'; Write-Img 'P003_rohit.jpg' 'third image bytes'
function Sha-File([string]$n) { (Get-FileHash -Algorithm SHA256 (Join-Path $al $n)).Hash.ToLower() }
$ownerH = "## Temporary Exception: Owner's Own Selfie for Initial Sharpness Testing (myselfie)"; $srcH = "## Source-image allowlist: three-source sharpness test (2026-11-28)"
function New-Md([string]$p3 = 'confirmed', [string]$h2 = '') {
  if ($h2 -eq '') { $h2 = Sha-File 'P002_virat.jpg' }
  $lines = @('# dummy rules', '', $ownerH, '', ('`MYSELFIE_EXCEPTION_STATUS=ACTIVE` `MYSELFIE_OWNER_18_PLUS=confirmed` `MYSELFIE_SHA256={0}`' -f (Sha-File 'P001_front.jpg')), '', $srcH, '', '`SRCIMG_STATUS=ACTIVE`',
    ('`SRCIMG code=P002 name=img_virat.jpg sha256={0} adult_18plus=confirmed`' -f $h2), ('`SRCIMG code=P003 name=img_rohit.jpg sha256={0} adult_18plus={1}`' -f (Sha-File 'P003_rohit.jpg'), $p3), '', '## Another section', '')
  $md = Join-Path $work 'dummy_CLAUDE.md'; $lines | Set-Content $md -Encoding utf8; return $md
}
function Set-AlEnv([string]$md) { Clear-Env; $env:MYTREND_CLAUDE_MD = $md; $env:MYTREND_SELFIE_DIR = $al }
$alThree = @("$al\P001_front.jpg", "$al\P002_virat.jpg", "$al\P003_rohit.jpg")
Set-AlEnv (New-Md); Fresh-Remote; $r = Try-Run { Upload @{ SelfiePath = $alThree } }; $sent = @($global:Calls | Where-Object { $_ -like 'scp *' })
Check 'owner copy + two allowlisted copies (all confirmed): UPLOAD VERIFIED, 13 files sent, no register or authorized list involved' ($r.Msg -eq '' -and $r.Out -match 'UPLOAD VERIFIED \(12 files\)' -and $sent.Count -eq 13)
Set-AlEnv (New-Md 'pending'); Fresh-Remote; $r = Try-Run { Upload @{ SelfiePath = $alThree } }
Check 'one allowlisted image with 18+ still pending: the whole upload is BLOCKED, zero calls, reason names the 18+ confirmation' ($r.Msg -match 'PREFLIGHT BLOCKED' -and $r.Calls -eq 0 -and $r.Out -match '18\+ confirmation')
Set-AlEnv (New-Md 'confirmed' ('0' * 64)); Fresh-Remote; $r = Try-Run { Upload @{ SelfiePath = $alThree } }
Check 'the hash listed in CLAUDE.md differs from the file: blocked, zero calls' ($r.Msg -match 'PREFLIGHT BLOCKED' -and $r.Calls -eq 0)
Set-AlEnv (New-Md); Write-Img 'P004_other.jpg' 'a fourth image'; Fresh-Remote; $r = Try-Run { Upload @{ SelfiePath = @("$al\P001_front.jpg", "$al\P004_other.jpg") } }
Check 'an image that is not listed anywhere: blocked, zero calls (the arbitrary-image rule is unchanged)' ($r.Msg -match 'PREFLIGHT BLOCKED' -and $r.Calls -eq 0)
Set-AlEnv (New-Md); Fresh-Remote; Add-Content (Join-Path $al 'P002_virat.jpg') 'x'; $r = Try-Run { Upload @{ SelfiePath = $alThree } }
Check 'a listed image altered after listing: blocked, zero calls' ($r.Msg -match 'PREFLIGHT BLOCKED' -and $r.Calls -eq 0)
Clear-Env

Write-Output "################ D  sharp_download.ps1"
function Remote-Setup([string[]]$vids, [string]$listMode = 'good') {
  Fresh-Remote; $o = Join-Path $global:Remote 'workspace\lab\out_sharp'; $l = Join-Path $global:Remote 'workspace\lab\logs_sharp'; New-Item -ItemType Directory -Force $o, $l | Out-Null
  foreach ($v in $vids) { "video $v" | Set-Content (Join-Path $o $v) }
  $rows = @(); foreach ($v in $vids) { $rows += ("{0}  {1}" -f (Get-FileHash -Algorithm SHA256 (Join-Path $o $v)).Hash.ToLower(), $v) }
  if ($listMode -eq 'empty') { $rows = @() }; if ($listMode -eq 'ghost') { $rows += ('1' * 64 + '  ghost.mp4') }
  if ($listMode -eq 'short') { $rows = $rows | Select-Object -First 1 }
  if ($rows.Count -eq 0) { New-Item -ItemType File (Join-Path $l 'outputs_sha256.txt') | Out-Null } else { $rows | Set-Content (Join-Path $l 'outputs_sha256.txt') -Encoding ascii }; 'status' | Set-Content (Join-Path $l 'batch_status.txt') }
function Download([hashtable]$x = @{}) { $od = Join-Path $work 'dl_out'; $ld = Join-Path $work 'dl_logs'; foreach ($d in $od, $ld) { if (Test-Path $d) { Remove-Item $d -Recurse -Force } }
  $p = @{ PodHost = '203.0.113.9'; PodPort = 22; OutDir = $od; LogDir = $ld }; foreach ($k in $x.Keys) { $p[$k] = $x[$k] }; & "$repo\scripts\sharp_download.ps1" @p }
Remote-Setup 'R0_a.mp4', 'R1_a.mp4'; $r = Try-Run { Download }
Check 'good download: DOWNLOAD VERIFIED with both videos OK' ($r.Msg -eq '' -and $r.Out -match 'DOWNLOAD VERIFIED' -and $r.Out -match 'OK       R0_a.mp4' -and $r.Out -match 'OK       R1_a.mp4')
Remote-Setup 'R0_a.mp4' 'good'; $o = Join-Path $global:Remote 'workspace\lab\out_sharp\R0_a.mp4'; Add-Content $o 'tamper'; $r = Try-Run { Download }
Check 'a video altered after its hash was listed: DOWNLOAD NOT VERIFIED (MISMATCH)' ($r.Out -match 'DOWNLOAD NOT VERIFIED' -and $r.Out -match 'MISMATCH R0_a.mp4')
Remote-Setup 'R0_a.mp4' 'ghost'; $r = Try-Run { Download }; Check 'a listed video that was not copied: NOT VERIFIED (MISSING LOCALLY)' ($r.Out -match 'MISSING LOCALLY: ghost.mp4' -and $r.Out -match 'DOWNLOAD NOT VERIFIED')
Remote-Setup 'R0_a.mp4', 'R1_a.mp4' 'short'; $r = Try-Run { Download }; Check 'a copied video the list does not name: NOT VERIFIED' ($r.Out -match 'NOT IN THE POD LIST' -and $r.Out -match 'DOWNLOAD NOT VERIFIED')
Remote-Setup 'R0_a.mp4' 'empty'; $r = Try-Run { Download }; Check 'an empty hash list is NOT accepted as verified' ($r.Out -match 'EMPTY LIST' -and $r.Out -match 'DOWNLOAD NOT VERIFIED')
Remote-Setup 'R0_a.mp4'; $od = Join-Path $work 'dl_busy'; New-Item -ItemType Directory $od | Out-Null; 'x' | Set-Content (Join-Path $od 'keep.txt')
$global:Calls.Clear(); $r = Try-Run { & "$repo\scripts\sharp_download.ps1" -PodHost 203.0.113.9 -PodPort 22 -OutDir $od -LogDir (Join-Path $work 'dl_l2') }
Check 'a non-empty output folder is refused (never overwrites), no scp' ($r.Msg -match 'refusing to overwrite' -and $r.Calls -eq 0)
$r = Try-Run { Download @{ DryRun = $true } }; Check '-DryRun makes no call' ($r.Msg -eq '' -and $r.Calls -eq 0 -and $r.Out -match 'dry-run')

Clear-Env; Remove-Item Env:FAKE_POD_ID -ErrorAction SilentlyContinue
Check 'the real authorized_selfies.json is byte-identical after all tests' ((Get-FileHash -Algorithm SHA256 'notes\ct_eval\authorized_selfies.json').Hash -eq $realAuth)
Check 'neither new script names the historical extra1 assets' (-not (Select-String -Path "$repo\scripts\sharp_upload.ps1", "$repo\scripts\sharp_download.ps1" -Pattern 'img_rohit|img_Virat|PRIVATE_TEST_ONLY' -Quiet))
Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue
Write-Output ""; Write-Output ("================ TOTAL: {0} passed, {1} failed" -f $global:Pass, $global:Fail)
