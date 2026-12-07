[CmdletBinding()]
param(
    # Release output directory.  Must be a subdirectory of installer\output.
    [string]$OutputDir = "",
    # Product version.  Defaults to the Git-tracked server\version.json.
    [string]$Version = "",
    # Version of the CPython embeddable runtime to download.
    [string]$PythonVersion = "3.12.10",
    # Full CPython (with Tcl/Tk) used to harvest the Tk runtime.
    [string]$PythonSource = "python",
    # Path to ISCC.exe.  Discovered automatically when empty.
    [string]$CompilerPath = "",
    # Embedded runtime directory.  Defaults to installer\runtime-build.
    [string]$RuntimeDir = "",
    # Reuse the existing embedded runtime instead of downloading it again.
    [switch]$SkipRuntimePreparation,
    # Local testing only: allow a dirty worktree.  Recorded in the manifest.
    [switch]$AllowDirty
)

$ErrorActionPreference = "Stop"
$scriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$repoRoot = Split-Path -Parent $scriptRoot
$outputRoot = Join-Path $scriptRoot "output"

function Get-FullPath([string]$Path, [string]$Base) {
    if ([System.IO.Path]::IsPathRooted($Path)) { return [System.IO.Path]::GetFullPath($Path) }
    return [System.IO.Path]::GetFullPath((Join-Path $Base $Path))
}

function Test-PathUnder([string]$Candidate, [string]$Root) {
    $rootFull = [System.IO.Path]::GetFullPath($Root).TrimEnd([char[]]'\/') + [char]'\'
    $candidateFull = [System.IO.Path]::GetFullPath($Candidate)
    return $candidateFull.StartsWith($rootFull, [System.StringComparison]::OrdinalIgnoreCase)
}

function Get-RelativePath([string]$Path, [string]$Base) {
    $baseFull = [System.IO.Path]::GetFullPath($Base).TrimEnd([char[]]'\/')
    $pathFull = [System.IO.Path]::GetFullPath($Path)
    if ($pathFull.StartsWith($baseFull + [char]'\', [System.StringComparison]::OrdinalIgnoreCase)) {
        return $pathFull.Substring($baseFull.Length + 1).Replace('\', '/')
    }
    return $pathFull.Replace('\', '/')
}

function Invoke-Checked([string]$FilePath, [string[]]$Arguments, [string]$What) {
    # 原生命令写 stderr 时，PowerShell 7 会把它合并成错误记录；在
    # $ErrorActionPreference='Stop' 下这会让成功的步骤也抛异常。
    # 这里临时放宽，只用真实退出码判断成败。
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $output = & $FilePath @Arguments 2>&1
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previous
    }
    foreach ($line in $output) { Write-Host $line }
    if ($code -ne 0) { throw "$What 失败 (exit code $code)" }
    return $output
}

function Protect-PrivatePaths([string]$Text) {
    if (-not $Text) { return "" }
    # 构建日志会随安装包一起发布，去掉构建机的绝对路径。
    $result = $Text.Replace($scriptRoot, "<installer>")
    $result = $result.Replace($repoRoot, "<repo>")
    # 其余盘符路径整体替换，避免留下半截绝对路径。
    $result = [regex]::Replace($result, '(?<![A-Za-z0-9])[A-Za-z]:[\\/][^\s"'']*', '<path>')
    return $result
}

# The current host is reused for child scripts so that every step reports a
# real process exit code instead of relying on $LASTEXITCODE of a .ps1 call.
$psExe = (Get-Process -Id $PID).Path

# ---------------------------------------------------------------- output dir
if (-not $OutputDir) {
    $stamp = (Get-Date).ToUniversalTime().ToString("yyyyMMdd-HHmmss")
    $OutputDir = Join-Path $outputRoot ("release\" + $stamp)
}
$OutputDir = Get-FullPath $OutputDir $repoRoot
if (-not (Test-PathUnder $OutputDir $outputRoot)) {
    throw "输出目录必须位于 installer\output 的子目录内: $OutputDir"
}
if (Test-Path $OutputDir) {
    $existing = @(Get-ChildItem -LiteralPath $OutputDir -Force -ErrorAction SilentlyContinue)
    if ($existing.Count -gt 0) { throw "输出目录已存在且非空，拒绝覆盖: $OutputDir" }
}

# ------------------------------------------------------------------ git state
Push-Location $repoRoot
try {
    $statusLines = @(git status --porcelain 2>&1)
    if ($LASTEXITCODE -ne 0) { throw "无法读取 git 状态" }
    $dirty = $statusLines.Count -gt 0
    if ($dirty -and -not $AllowDirty) {
        throw "工作区存在未提交改动，发布构建默认拒绝。请先提交，或显式使用 -AllowDirty（仅限本地测试）。"
    }
    # 注意：原生命令直接接到 Select-Object -First 1 会提前掐断管道，
    # $LASTEXITCODE 会变成空值或 -1（PS5 5.1 实测 -1），退出码判断会误判。
    # 先把输出完整收下来，再取第一行。
    $commitLines = @(git rev-parse HEAD 2>&1)
    $commitCode = $LASTEXITCODE
    if ($commitCode -ne 0) { throw "无法读取 git commit (exit code $commitCode)" }
    $commit = [string]($commitLines | Select-Object -First 1)
    if (-not $commit) { throw "无法读取 git commit" }
    $gitVersionLines = @(git --version 2>&1)
    $gitVersion = [string]($gitVersionLines | Select-Object -First 1)
} finally {
    Pop-Location
}

# -------------------------------------------------------------------- version
# PowerShell 变量名大小写不敏感：参数 $Version 与 $version 是同一个变量。
# 先把命令行请求值另存到 $requestedVersion，最终产品版本号放在独立的
# $productVersion，避免默认版本被覆盖后又被当成"命令行覆盖"。
$requestedVersion = $Version
$versionFile = Join-Path $repoRoot "server\version.json"
if (-not (Test-Path $versionFile)) { throw "缺少版本文件: server\version.json" }
Push-Location $repoRoot
try {
    git ls-files --error-unmatch -- "server/version.json" *> $null
    if ($LASTEXITCODE -ne 0) { throw "server\version.json 不受 Git 跟踪，不能作为构建版本来源" }
} finally {
    Pop-Location
}
$versionInfo = Get-Content -LiteralPath $versionFile -Raw | ConvertFrom-Json
$fileVersion = [string]$versionInfo.version
if (-not $fileVersion) { throw "server\version.json 缺少 version 字段" }
if ($fileVersion -notmatch '^\d+\.\d+\.\d+$') { throw "server\version.json 的版本号格式无效: $fileVersion" }
$versionSource = "server/version.json"
$productVersion = $fileVersion
if ($requestedVersion) {
    if ($requestedVersion -notmatch '^\d+\.\d+\.\d+$') { throw "版本号格式无效: $requestedVersion" }
    $productVersion = $requestedVersion
    $versionSource = "cli-override"
    if ($requestedVersion -ne $fileVersion) {
        Write-Warning "命令行版本 $requestedVersion 与 server\version.json 的 $fileVersion 不一致，将以命令行值为准并记录在清单中。"
    }
}

# ----------------------------------------------------------------- toolchain
if (-not $CompilerPath) {
    $candidates = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe"),
        (Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe"),
        (Join-Path $env:ProgramFiles "Inno Setup 6\ISCC.exe")
    )
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) { $CompilerPath = $candidate; break }
    }
}
if (-not $CompilerPath) {
    $onPath = Get-Command ISCC.exe -ErrorAction SilentlyContinue
    if ($onPath) { $CompilerPath = $onPath.Source }
}
if (-not $CompilerPath -or -not (Test-Path -LiteralPath $CompilerPath -PathType Leaf)) {
    throw "未找到 Inno Setup 编译器 (ISCC.exe)。请安装 Inno Setup 6（官方下载页 https://jrsoftware.org/isdl.php），或用 -CompilerPath 指定路径。"
}

if (-not $RuntimeDir) { $RuntimeDir = Join-Path $scriptRoot "runtime-build" }
$RuntimeDir = Get-FullPath $RuntimeDir $repoRoot
if (-not (Test-PathUnder $RuntimeDir $scriptRoot)) {
    throw "Runtime 目录必须位于 installer 目录内: $RuntimeDir"
}

# 记录构建机 Python 的版本信息（不含路径，避免泄露私有目录）。
$builderPython = "unknown"
$previousBuilderPreference = $ErrorActionPreference
$ErrorActionPreference = "Continue"
try {
    $builderInfo = & $PythonSource -c "import platform,struct; print(platform.python_version() + '|' + str(struct.calcsize('P')*8))" 2>&1
    if ($LASTEXITCODE -eq 0) {
        $builderParts = ([string]$builderInfo).Split("|")
        if ($builderParts.Count -ge 2) { $builderPython = "$($builderParts[0])/$($builderParts[1])-bit" }
    }
} finally {
    $ErrorActionPreference = $previousBuilderPreference
}

if (-not $SkipRuntimePreparation) {
    Write-Host "[1/6] 准备 Embedded Runtime ($PythonVersion)" -ForegroundColor Cyan
    Invoke-Checked $psExe @(
        "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", (Join-Path $scriptRoot "prepare-embedded-runtime.ps1"),
        "-OutputDir", $RuntimeDir, "-PythonVersion", $PythonVersion, "-PythonSource", $PythonSource
    ) "Embedded Runtime 准备" | Out-Null
}
$runtimePython = Join-Path $RuntimeDir "python.exe"
if (-not (Test-Path -LiteralPath $runtimePython -PathType Leaf)) { throw "Embedded Runtime 缺少 python.exe: $runtimePython" }
$runtimeInfo = (& $runtimePython -c "import platform,struct; print(platform.python_version() + '|' + str(struct.calcsize('P')*8))")
if ($LASTEXITCODE -ne 0) { throw "无法读取 Embedded Runtime 信息" }
$runtimeVersion = $runtimeInfo.Split("|")[0]
$runtimeBits = $runtimeInfo.Split("|")[1]
if ($runtimeBits -ne "64") { throw "Embedded Runtime 必须是 64 位，当前为 $runtimeBits 位" }

$stagingDir = Join-Path $scriptRoot "staging\AideLink"
$issFile = Join-Path $scriptRoot "AideLink.iss"

Write-Host "[2/6] 生成 staging" -ForegroundColor Cyan
Invoke-Checked $psExe @(
    "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", (Join-Path $scriptRoot "build-staging.ps1"),
    "-OutputDir", $stagingDir, "-RuntimeSource", $RuntimeDir
) "staging 生成" | Out-Null

Write-Host "[3/6] 校验 staging" -ForegroundColor Cyan
Invoke-Checked $psExe @(
    "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", (Join-Path $scriptRoot "validate-staging.ps1"),
    "-StagingDir", $stagingDir
) "staging 校验" | Out-Null

Write-Host "[4/6] 编译安装包" -ForegroundColor Cyan
New-Item -ItemType Directory -Force -Path $OutputDir | Out-Null
$compileLog = Join-Path $OutputDir "compile.log"
$previousPreference = $ErrorActionPreference
$ErrorActionPreference = "Continue"
try {
    $compileOutput = & $CompilerPath "/DMyAppVersion=$productVersion" "/O$OutputDir" $issFile 2>&1
    $compileCode = $LASTEXITCODE
} finally {
    $ErrorActionPreference = $previousPreference
}
$compileOutput | ForEach-Object { Write-Host $_ }
$compileLogText = Protect-PrivatePaths (($compileOutput | Out-String))
Set-Content -LiteralPath $compileLog -Value $compileLogText -Encoding UTF8
if ($compileCode -ne 0) { throw "Inno Setup 编译失败 (exit code $compileCode)" }
$innoVersion = "unknown"
foreach ($line in $compileOutput) {
    if ([string]$line -match 'Compiler engine version:\s*Inno Setup\s*([0-9.]+)') { $innoVersion = $Matches[1]; break }
}

$setupExe = Join-Path $OutputDir "AideLink-Setup.exe"
if (-not (Test-Path -LiteralPath $setupExe -PathType Leaf)) { throw "编译完成但未找到安装包: $setupExe" }

Write-Host "[5/6] 生成校验和与清单" -ForegroundColor Cyan
$setupHash = (Get-FileHash -LiteralPath $setupExe -Algorithm SHA256).Hash.ToLower()
Set-Content -LiteralPath (Join-Path $OutputDir "AideLink-Setup.exe.sha256") -Value $setupHash -Encoding ASCII

$dependencyLock = Join-Path $repoRoot "server\requirements.lock"
$dependencies = @()
if (Test-Path $dependencyLock) {
    foreach ($line in (Get-Content -LiteralPath $dependencyLock)) {
        $trimmed = $line.Trim()
        if (-not $trimmed -or $trimmed.StartsWith("#")) { continue }
        if ($trimmed -match '^([A-Za-z0-9._-]+)==(.+)$') {
            $dependencies += [ordered]@{ name = $Matches[1]; version = $Matches[2] }
        }
    }
}

$inputs = @()
foreach ($relative in @("server/version.json", "server/requirements.lock", "installer/AideLink.iss")) {
    $absolute = Join-Path $repoRoot ($relative.Replace("/", "\"))
    if (Test-Path -LiteralPath $absolute -PathType Leaf) {
        $inputs += [ordered]@{
            path = $relative
            sha256 = (Get-FileHash -LiteralPath $absolute -Algorithm SHA256).Hash.ToLower()
        }
    }
}

$manifest = [ordered]@{
    schema_version = 1
    product = "AideLink"
    version = $productVersion
    version_source = $versionSource
    version_file_value = $fileVersion
    commit = [string]$commit
    dirty = [bool]$dirty
    dirty_override_allowed = [bool]$AllowDirty
    dirty_note = if ($dirty) { "工作区存在未提交改动，本包仅供本地测试，不可发布" } else { "" }
    built_at_utc = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
    output_dir = Get-RelativePath $OutputDir $repoRoot
    toolchain = [ordered]@{
        inno_setup = $innoVersion
        runtime_python = $runtimeVersion
        runtime_bits = [int]$runtimeBits
        runtime_python_requested = $PythonVersion
        runtime_prepared = (-not $SkipRuntimePreparation)
        builder_python = $builderPython
        git = [string]$gitVersion
    }
    dependencies = $dependencies
    inputs = $inputs
    artifacts = @(
        [ordered]@{
            name = "AideLink-Setup.exe"
            path = (Get-RelativePath $setupExe $OutputDir)
            sha256 = $setupHash
            size_bytes = (Get-Item -LiteralPath $setupExe).Length
        }
    )
}

$manifestJson = $manifest | ConvertTo-Json -Depth 6
# The manifest ships with the release; it must not leak author-machine paths.
$absolutePathPattern = '(?<![A-Za-z0-9])[A-Za-z]:[\\/]|file://|\\\\[^\\/]+[\\/]|/Users/|/home/'
if ($manifestJson -match $absolutePathPattern) {
    throw "清单包含绝对路径，拒绝写出。"
}
Set-Content -LiteralPath (Join-Path $OutputDir "build-manifest.json") -Value $manifestJson -Encoding UTF8

Write-Host "[6/6] 完成" -ForegroundColor Green
Write-Host "版本:      $productVersion (来源 $versionSource)"
Write-Host "Commit:    $commit$(if ($dirty) { '  [工作区不干净]' })"
Write-Host "Inno:      $innoVersion"
Write-Host "Runtime:   Python $runtimeVersion ($runtimeBits 位)"
Write-Host "安装包:    $setupExe"
Write-Host "SHA256:    $setupHash"
Write-Host "清单:      $(Join-Path $OutputDir 'build-manifest.json')"
if ($dirty) { Write-Warning "本包由脏工作区构建，仅供本地测试，不可发布。" }

