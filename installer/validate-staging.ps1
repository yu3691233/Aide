[CmdletBinding()]
param(
    [string]$StagingDir = ""
)

$ErrorActionPreference = "Stop"
$scriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $StagingDir) { $StagingDir = Join-Path $scriptRoot "staging\AideLink" }
$StagingDir = [System.IO.Path]::GetFullPath($StagingDir).TrimEnd([char[]]'\/')
$installerRoot = [System.IO.Path]::GetFullPath($scriptRoot).TrimEnd('\') + '\'
if (-not $StagingDir.StartsWith($installerRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw "staging 必须位于 installer 目录内。"
}
$python = Join-Path $StagingDir "runtime\python.exe"
if (-not (Test-Path $python)) { $python = Join-Path $StagingDir "runtime\Scripts\python.exe" }
$server = Join-Path $StagingDir "server"
$managerWorkerSkill = Join-Path $StagingDir "skills\aidelink-manager-worker\SKILL.md"

if (-not (Test-Path $python)) { throw "缺少内置 Python: $python" }
if (-not (Test-Path (Join-Path $server "start_services.py"))) { throw "缺少服务启动入口" }
if (-not (Test-Path (Join-Path $server "start_services.vbs"))) { throw "缺少 Windows 启动入口" }
if (-not (Test-Path $managerWorkerSkill)) { throw "缺少 AideLink 经理/员工协作技能" }

# 本地二维码库必须随包发布：管理页面在无外网时仍要能生成手机配对二维码。
$qrVendorDir = Join-Path $server "static\vendor\qrcodejs"
foreach ($name in @("qrcode.min.js", "LICENSE", "SOURCE.md")) {
    $qrFile = Join-Path $qrVendorDir $name
    if (-not (Test-Path $qrFile)) { throw "staging 缺少本地二维码库资源: $name" }
    if ((Get-Item $qrFile).Length -le 0) { throw "本地二维码库资源为空: $name" }
}

# 页面不得再从 CDN 拉取二维码库。
$externalQrPattern = '(?i)(https?:)?//[^"''\s>]*(qrcode|qr-code|qrcodejs)[^"''\s>]*'
Get-ChildItem -LiteralPath (Join-Path $server "templates") -File -Filter "*.html" -ErrorAction SilentlyContinue | ForEach-Object {
    $html = Get-Content -LiteralPath $_.FullName -Raw
    if ($html -match $externalQrPattern) {
        throw "页面仍引用外部二维码资源: $($_.Name)"
    }
}
$dashboardTemplate = Join-Path $server "templates\dashboard.html"
if (-not (Test-Path $dashboardTemplate)) { throw "缺少管理页面模板" }
if ((Get-Content -LiteralPath $dashboardTemplate -Raw) -notmatch '/static/vendor/qrcodejs/qrcode\.min\.js') {
    throw "管理页面未引用本地二维码库"
}

& $python -m pip check
if ($LASTEXITCODE -ne 0) { throw "内置 Runtime 依赖存在冲突" }

$validationData = Join-Path ([System.IO.Path]::GetTempPath()) ("aidelink-stage-check-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $validationData | Out-Null
$previousDataDir = $env:AIDELINK_DATA_DIR
$previousBridgeDir = $env:BRIDGE_DIR
try {
    $env:AIDELINK_DATA_DIR = $validationData
    $env:BRIDGE_DIR = $server
    $probeCode = "import flask, PIL.ImageTk, tkinter, pystray, psutil, requests, numpy; import sys, pathlib; sys.path.insert(0, sys.argv[1]); import routes.ide_routes, routes.screenshot_routes, floating_window_app; t=tkinter.Tk(); t.withdraw(); pathlib.Path(t.tk.eval('info library')).resolve().relative_to(pathlib.Path(sys.executable).parent.resolve()); t.destroy(); print('runtime-ok')"
    $probe = & $python -c $probeCode $server
    $probeExitCode = $LASTEXITCODE
} finally {
    if ($null -eq $previousDataDir) { Remove-Item Env:AIDELINK_DATA_DIR -ErrorAction SilentlyContinue }
    else { $env:AIDELINK_DATA_DIR = $previousDataDir }
    if ($null -eq $previousBridgeDir) { Remove-Item Env:BRIDGE_DIR -ErrorAction SilentlyContinue }
    else { $env:BRIDGE_DIR = $previousBridgeDir }
    $tempRoot = [System.IO.Path]::GetFullPath([System.IO.Path]::GetTempPath()).TrimEnd('\') + '\'
    $resolvedValidationData = [System.IO.Path]::GetFullPath($validationData)
    if (-not $resolvedValidationData.StartsWith($tempRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "拒绝清理不在临时目录内的验证数据。"
    }
    Remove-Item -LiteralPath $resolvedValidationData -Recurse -Force
}
if ($probeExitCode -ne 0 -or $probe -notcontains "runtime-ok") {
    throw "内置 Runtime 缺少服务端关键依赖或路由无法导入"
}

& $python -m compileall -q $server
if ($LASTEXITCODE -ne 0) { throw "服务端 Python 语法编译检查失败" }

$forbidden = @("config.json", "aidelink_settings.json", "manager.pid", "flask_new.log", "phone_app.log")
foreach ($name in $forbidden) {
    if (Test-Path (Join-Path $server $name)) { throw "staging 不应包含用户运行产物: $name" }
}
$rootFiles = @("version.json", "requirements.txt", "requirements.lock", "floating_icons.LICENSE.txt")
$unexpectedRootFiles = @(Get-ChildItem -LiteralPath $server -File -Force | Where-Object {
    $_.Extension -notin @(".py", ".js", ".vbs", ".md") -and $_.Name -notin $rootFiles
})
if ($unexpectedRootFiles) { throw "staging 包含未获准的服务根目录文件: $($unexpectedRootFiles[0].Name)" }

$forbiddenDirectories = @("worktrees", "scratch", "queues", "results")
foreach ($name in $forbiddenDirectories) {
    if (Test-Path (Join-Path $server $name)) { throw "staging 不应包含开发或运行目录: $name" }
}

$forbiddenArtifacts = @(
    "screen.png", "screen_out.png", "screen_now.png", "screen_now2.png", "screen_now3.png",
    "screen_now4.png", "screen_now5.png", "screen_now6.png", "screen_now7.png", "screen_now8.png",
    "screen_now9.png", "full_logcat.txt", "full_logcat2.txt", "all_logcat.txt", "chat_history.json",
    "project_map.json", "screenshot_crops.json"
)
foreach ($artifact in $forbiddenArtifacts) {
    $matches = Get-ChildItem -LiteralPath $server -Recurse -Force -File -Filter $artifact -ErrorAction SilentlyContinue
    if ($matches) { throw "staging 不应包含开发产物: $($matches[0].FullName)" }
}

# compileall/import checks may create bytecode caches; never ship them.
Get-ChildItem -LiteralPath $StagingDir -Recurse -Force -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue |
    Sort-Object { $_.FullName.Length } -Descending |
    Remove-Item -Recurse -Force
Get-ChildItem -LiteralPath $StagingDir -Recurse -Force -File -Filter "*.pyc" -ErrorAction SilentlyContinue |
    Remove-Item -Force
Get-ChildItem -LiteralPath $StagingDir -Recurse -Force -File -Filter "*.whl" -ErrorAction SilentlyContinue |
    Remove-Item -Force

Write-Host "Staging 验证通过: $StagingDir" -ForegroundColor Green
