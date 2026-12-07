[CmdletBinding()]
param(
    [string]$RuntimeDir = "",
    [string]$PythonSource = "python"
)

$ErrorActionPreference = "Stop"
$scriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $RuntimeDir) { $RuntimeDir = Join-Path $scriptRoot "runtime-build" }
$RuntimeDir = [System.IO.Path]::GetFullPath($RuntimeDir).TrimEnd([char[]]'\/')
$installerRoot = [System.IO.Path]::GetFullPath($scriptRoot).TrimEnd('\') + '\'
if (-not $RuntimeDir.StartsWith($installerRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw "Runtime 目录必须位于 installer 目录内。"
}
$runtimePython = Join-Path $RuntimeDir "python.exe"
if (-not (Test-Path -LiteralPath $runtimePython)) { throw "请先准备 Embedded Runtime。" }
$runtimeVersion = & $runtimePython -c "import platform; print(platform.python_version())"
if ($LASTEXITCODE -ne 0) { throw "无法读取 Embedded Runtime 版本。" }
$sourceInfo = & $PythonSource -c "import sys, json, platform, tkinter, struct; print(json.dumps({'root':sys.base_prefix,'version':platform.python_version(),'bits':struct.calcsize('P')*8}))"
if ($LASTEXITCODE -ne 0) { throw "构建机需要带 Tcl/Tk 的完整 Python；可通过 -PythonSource 指定解释器。" }
$source = $sourceInfo | ConvertFrom-Json
if ($source.version -ne $runtimeVersion -or $source.bits -ne 64) {
    throw "Tcl/Tk 来源必须与 Embedded Runtime 匹配：Python $runtimeVersion x64。"
}

$tkinterSource = Join-Path $source.root "Lib\tkinter"
$tclSource = Join-Path $source.root "tcl"
foreach ($required in @($tkinterSource, $tclSource)) {
    if (-not (Test-Path -LiteralPath $required)) { throw "完整 Python 缺少 Tcl/Tk 组件：$required" }
}
$libDir = Join-Path $RuntimeDir "Lib"
New-Item -ItemType Directory -Force -Path $libDir | Out-Null
$tkinterTarget = Join-Path $libDir "tkinter"
$tclTarget = Join-Path $RuntimeDir "tcl"
foreach ($target in @($tkinterTarget, $tclTarget)) {
    if (Test-Path -LiteralPath $target) { Remove-Item -LiteralPath $target -Recurse -Force }
}
Copy-Item -LiteralPath $tkinterSource -Destination $tkinterTarget -Recurse -Force
Copy-Item -LiteralPath $tclSource -Destination $tclTarget -Recurse -Force
$dllDir = Join-Path $source.root "DLLs"
foreach ($pattern in @("_tkinter.pyd", "tcl*.dll", "tk*.dll", "zlib1.dll")) {
    $files = @(Get-ChildItem -LiteralPath $dllDir -Filter $pattern -File)
    if ($files.Count -eq 0) { throw "完整 Python 缺少 Tk 原生组件：$pattern" }
    $files | Copy-Item -Destination $RuntimeDir -Force
}
$pth = Get-ChildItem -LiteralPath $RuntimeDir -Filter "python*._pth" | Select-Object -First 1
if (-not $pth) { throw "Embedded Runtime 缺少 python._pth。" }
if ((Get-Content -LiteralPath $pth.FullName -Raw) -notmatch '(?m)^Lib\s*$') {
    Add-Content -LiteralPath $pth.FullName "`nLib"
}
& $runtimePython -c "import sys, pathlib, tkinter, PIL.ImageTk; t=tkinter.Tk(); t.withdraw(); p=pathlib.Path(t.tk.eval('info library')).resolve(); p.relative_to(pathlib.Path(sys.executable).parent.resolve()); t.destroy(); print('bundled-tk-ok')"
if ($LASTEXITCODE -ne 0) { throw "内置 Tcl/Tk 初始化失败，或仍依赖构建机路径。" }
Write-Host "Tcl/Tk 已加入 Embedded Runtime。" -ForegroundColor Green
