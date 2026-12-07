[CmdletBinding()]
param(
    [string]$OutputDir = "",
    [string]$RuntimeSource = "",
    [switch]$Clean
)

$ErrorActionPreference = "Stop"
$scriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $OutputDir) { $OutputDir = Join-Path $scriptRoot "staging\AideLink" }
$repo = (Resolve-Path (Join-Path $scriptRoot "..")).Path
$OutputDir = [System.IO.Path]::GetFullPath($OutputDir).TrimEnd([char[]]'\/')
$installerRoot = [System.IO.Path]::GetFullPath($scriptRoot).TrimEnd('\') + '\'
if (-not $OutputDir.StartsWith($installerRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw "staging 输出目录必须位于 installer 目录内，避免清理其他文件。"
}
$server = Join-Path $repo "server"
$skills = Join-Path $repo "skills"
if (-not $RuntimeSource) { $RuntimeSource = Join-Path $scriptRoot "runtime-build" }
$RuntimeSource = [System.IO.Path]::GetFullPath($RuntimeSource).TrimEnd([char[]]'\/')
if ($OutputDir.Equals($RuntimeSource, [System.StringComparison]::OrdinalIgnoreCase) -or
    $RuntimeSource.StartsWith($OutputDir + '\', [System.StringComparison]::OrdinalIgnoreCase) -or
    $OutputDir.StartsWith($RuntimeSource + '\', [System.StringComparison]::OrdinalIgnoreCase)) {
    throw "staging 输出目录不能与 Runtime 来源重叠。"
}
if (-not (Test-Path (Join-Path $RuntimeSource "python.exe")) -and -not (Test-Path (Join-Path $RuntimeSource "Scripts\python.exe"))) {
    throw "未找到 embedded Runtime，请先运行 prepare-embedded-runtime.ps1，或显式传入 -RuntimeSource。"
}

# Always start from an empty tree.  A stale staging directory can otherwise
# reintroduce removed logs/state when the script is run locally without -Clean.
if (Test-Path $OutputDir) {
    Remove-Item -LiteralPath $OutputDir -Recurse -Force
}
New-Item -ItemType Directory -Force -Path $OutputDir | Out-Null

$serverOut = Join-Path $OutputDir "server"
$runtimeOut = Join-Path $OutputDir "runtime"
$skillsOut = Join-Path $OutputDir "skills"
Copy-Item -LiteralPath $server -Destination $serverOut -Recurse -Force
Copy-Item -LiteralPath $RuntimeSource -Destination $runtimeOut -Recurse -Force
# The server root also contains developer UI dumps and one-off diagnostics.
# Keep program entrypoints and explicit notices, rather than trying to list
# every possible private screenshot/log filename.
$rootFiles = @("version.json", "requirements.txt", "requirements.lock", "floating_icons.LICENSE.txt")
Get-ChildItem -LiteralPath $serverOut -File -Force | Where-Object {
    $_.Extension -notin @(".py", ".js", ".vbs", ".md") -and $_.Name -notin $rootFiles
} | Remove-Item -Force
$programDirectories = @("brand_assets", "defaults", "routes", "scripts", "static", "templates")
Get-ChildItem -LiteralPath $serverOut -Directory -Force | Where-Object {
    $_.Name -notin $programDirectories
} | Remove-Item -Recurse -Force
if (Test-Path $skills) {
    Copy-Item -LiteralPath $skills -Destination $skillsOut -Recurse -Force
}
foreach ($notice in @("LICENSE", "THIRD_PARTY_LICENSES.md")) {
    Copy-Item -LiteralPath (Join-Path $repo $notice) -Destination $OutputDir -Force
}
$extension = Join-Path $repo "tools\aidelink-ide-extension"
if (Test-Path -LiteralPath $extension) {
    $toolsOut = Join-Path $OutputDir "tools"
    New-Item -ItemType Directory -Path $toolsOut -Force | Out-Null
    Copy-Item -LiteralPath $extension -Destination (Join-Path $toolsOut "aidelink-ide-extension") -Recurse -Force
}

if (-not (Test-Path (Join-Path $runtimeOut "pythonw.exe")) -and -not (Test-Path (Join-Path $runtimeOut "Scripts\pythonw.exe"))) {
    throw "staging 缺少可执行的 pythonw.exe"
}

# Never ship user state, logs, caches, or development-only test artifacts.
foreach ($relative in @(
    "state", "__pycache__", ".pytest_cache", "%SystemDrive%", "worktrees", "scratch", "queues", "results",
    "flask_new.log", "phone_app.log", "manager.pid",
    "config.json", "aidelink_settings.json", "aidelink_models.json", "phone_in.txt",
    "manual_ides.json", "scanned_ides.json", "disabled_ides.json",
    "notification_watcher_config.json", "notification_watcher_state.json",
    "task_context.json", "token_usage.json",
    "static\uploads"
)) {
    $path = Join-Path $serverOut $relative
    if (Test-Path $path) { Remove-Item -LiteralPath $path -Recurse -Force }
}

# Remove generated artifacts at every depth, not only server root.
Get-ChildItem -LiteralPath $serverOut -Recurse -Force -ErrorAction SilentlyContinue |
    Where-Object {
        ($_.PSIsContainer -and $_.Name -eq "__pycache__") -or
        (-not $_.PSIsContainer -and $_.Extension -in @(".pyc", ".log", ".bak", ".tmp", ".exe")) -or
        (-not $_.PSIsContainer -and $_.Name -in @(
            "crash.txt", "inject.log",
            "frpc_run.toml", "frpc_run.ini", "frpc_run.log", "frpc_sg.toml",
            "frpc_sg2.log", "frpc_sg_err.log", "frpc_sg_out.log",
            "evolution_state.json", "evolution_tasks_recovery.json", "failure_clusters.json",
            "failure_memory.json", "workaround_knowledge.json", "device_aliases.json",
            "chat_history.json", "project_map.json", "screenshot_crops.json",
            "screen.png", "screen_out.png", "screen_now.png", "screen_now2.png",
            "screen_now3.png", "screen_now4.png", "screen_now5.png", "screen_now6.png",
            "screen_now7.png", "screen_now8.png", "screen_now9.png",
            "full_logcat.txt", "full_logcat2.txt", "all_logcat.txt", "after_clean_build.txt"
        )) -or
        # Root JSON/config files and loose images are local state/diagnostics.
        # Product defaults and images live under defaults/, brand_assets/ or static/.
        (-not $_.PSIsContainer -and $_.DirectoryName -eq $serverOut -and (
            ($_.Extension -eq ".json" -and $_.Name -ne "version.json") -or
            $_.Extension -in @(".ini", ".toml", ".png", ".jpg", ".jpeg") -or
            ($_.Name.StartsWith("_") -and $_.Name -ne "__init__.py")
        ))
    } |
    Sort-Object { $_.FullName.Length } -Descending |
    Remove-Item -Force -Recurse

Write-Host "Staging 已生成: $OutputDir"
Write-Host "下一步：使用 Inno Setup 编译 installer\AideLink.iss"
