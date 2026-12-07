[CmdletBinding()]
param(
    [string]$InstallDir = "$env:LOCALAPPDATA\AideLink",
    [int]$Port = 5000
)

$ErrorActionPreference = "Stop"
$InstallDir = [System.IO.Path]::GetFullPath($InstallDir)
$installRoot = $InstallDir.TrimEnd([char[]]'\/') + [System.IO.Path]::DirectorySeparatorChar
$runtime = Join-Path $InstallDir "runtime\python.exe"
if (-not (Test-Path -LiteralPath $runtime)) { $runtime = Join-Path $InstallDir "runtime\Scripts\python.exe" }
$server = Join-Path $InstallDir "server"

foreach ($path in @($runtime, (Join-Path $server "start_services.py"), (Join-Path $server "manager_tray.py"))) {
    if (-not (Test-Path -LiteralPath $path)) { throw "安装文件缺失: $path" }
}

function Test-PathInInstallDirectory([string]$Candidate) {
    # Require an absolute path, then compare with the trailing directory separator.
    # An installation named AideLink-old must not match an AideLink directory.
    if ($Candidate -notmatch '^(?:[A-Za-z]:[\\/]|[\\/]{2})') { return $false }
    try {
        $candidatePath = [System.IO.Path]::GetFullPath($Candidate)
        return $candidatePath.StartsWith($installRoot, [System.StringComparison]::OrdinalIgnoreCase)
    } catch {
        return $false
    }
}

function Test-InstalledPythonProcess($Process, [string[]]$EntryPoints = @()) {
    if ($Process.Name -notmatch '^python(w)?\.exe$') { return $false }
    $arguments = @([regex]::Matches([string]$Process.CommandLine, '"[^"]*"|[^\s"]+') |
        ForEach-Object { $_.Value.Trim('"') })
    $belongsToInstall = Test-PathInInstallDirectory ([string]$Process.ExecutablePath)
    foreach ($argument in $arguments) {
        if (Test-PathInInstallDirectory $argument) { $belongsToInstall = $true }
    }
    if (-not $belongsToInstall) { return $false }
    if ($EntryPoints.Count -eq 0) { return $true }
    foreach ($argument in $arguments) {
        if ([System.IO.Path]::GetFileName($argument) -in $EntryPoints) { return $true }
    }
    return $false
}

$processes = @(Get-CimInstance Win32_Process)
$listenerPids = @(Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue |
    Where-Object { $_.LocalAddress -in @('127.0.0.1', '0.0.0.0', '::', '::ffff:127.0.0.1') } |
    Select-Object -ExpandProperty OwningProcess -Unique)
if ($listenerPids.Count -eq 0) { throw "未检测到端口 $Port 的本机监听进程，请先启动安装版 AideLink" }
foreach ($listenerPid in $listenerPids) {
    $listener = $processes | Where-Object { $_.ProcessId -eq $listenerPid } | Select-Object -First 1
    if (-not $listener -or -not (Test-InstalledPythonProcess $listener)) {
        throw "端口 $Port 的监听进程 (PID: $listenerPid) 不属于安装目录 $InstallDir，不能作为安装验证结果"
    }
}

$trays = @($processes | Where-Object {
    Test-InstalledPythonProcess $_ @('manager_tray.py', 'tray_app.py')
})
if ($trays.Count -ne 1) {
    throw "安装目录 $InstallDir 应有一个托盘进程，实际检测到 $($trays.Count) 个"
}
$watchdogs = @($processes | Where-Object {
    Test-InstalledPythonProcess $_ @('bridge_watchdog.py')
})
if ($watchdogs.Count -ne 1) {
    throw "安装目录 $InstallDir 应有一个 Watchdog 进程，实际检测到 $($watchdogs.Count) 个"
}

$ping = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/ping" -TimeoutSec 5
if ($ping.status -ne "ok") { throw "服务健康检查失败: $($ping | ConvertTo-Json -Compress)" }

Write-Host "AideLink 安装验证通过" -ForegroundColor Green
Write-Host "安装目录: $InstallDir"
Write-Host "服务地址: http://127.0.0.1:$Port"
Write-Host "托盘进程: $($trays.Count)"
Write-Host "Watchdog 进程: $($watchdogs.Count)"
