[CmdletBinding()]
param(
    [string]$OutputDir = "",
    [string]$PythonVersion = "3.12.10",
    [string]$PythonSource = "python"
)

$ErrorActionPreference = "Stop"
$scriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $OutputDir) { $OutputDir = Join-Path $scriptRoot "runtime-build" }
$OutputDir = [System.IO.Path]::GetFullPath($OutputDir).TrimEnd([char[]]'\/')
$installerRoot = [System.IO.Path]::GetFullPath($scriptRoot).TrimEnd('\') + '\'
if (-not $OutputDir.StartsWith($installerRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw "Runtime 输出目录必须位于 installer 目录内，避免清理其他文件。"
}
$zip = Join-Path $env:TEMP "aidelink-python-embed.zip"
$url = "https://www.python.org/ftp/python/$PythonVersion/python-$PythonVersion-embed-amd64.zip"

if (Test-Path $OutputDir) { Remove-Item -LiteralPath $OutputDir -Recurse -Force }
New-Item -ItemType Directory -Force -Path $OutputDir | Out-Null
Invoke-WebRequest -Uri $url -OutFile $zip
Expand-Archive -LiteralPath $zip -DestinationPath $OutputDir -Force

$pth = Get-ChildItem $OutputDir -Filter "python*._pth" | Select-Object -First 1
if (-not $pth) { throw "Embeddable Runtime 缺少 python._pth" }
$pthText = Get-Content $pth.FullName -Raw
if ($pthText -notmatch "(?m)^Lib\\site-packages$") { Add-Content $pth.FullName "`nLib\site-packages" }
if ($pthText -notmatch "(?m)^\.\.\\server$") { Add-Content $pth.FullName "`n..\server" }
if ($pthText -notmatch "(?m)^import site$") { Add-Content $pth.FullName "`nimport site" }

$python = Join-Path $OutputDir "python.exe"
$sitePackages = Join-Path $OutputDir "Lib\site-packages"
# The full build-machine Python already provides pip. Avoid executing a moving
# get-pip.py download and pin the tools installed into the bundled interpreter.
& $PythonSource -m pip --python $python install --no-cache-dir --target $sitePackages pip==26.2.1 setuptools==84.0.0 wheel==0.48.0 packaging==26.3
if ($LASTEXITCODE -ne 0) { throw "Embedded Runtime 构建工具安装失败" }
& $python -m pip install --no-cache-dir --target $sitePackages -r (Join-Path $scriptRoot "..\server\requirements.lock")
if ($LASTEXITCODE -ne 0) { throw "Embedded Runtime 依赖安装失败" }
& (Join-Path $scriptRoot "prepare-tk-runtime.ps1") -RuntimeDir $OutputDir -PythonSource $PythonSource
Write-Host "Embedded Runtime 已准备: $OutputDir"
