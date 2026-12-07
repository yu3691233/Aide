param(
    [ValidateSet("fast", "standard", "full")]
    [string]$Tier = "fast"
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot

function Invoke-Step([string]$Name, [scriptblock]$Command) {
    Write-Host "[TEST] $Name" -ForegroundColor Cyan
    & $Command
    if ($LASTEXITCODE -ne 0) {
        throw "$Name failed with exit code $LASTEXITCODE"
    }
}

Push-Location $ProjectRoot
try {
    Invoke-Step "Python test suite" {
        $rootTests = Get-ChildItem -Path "tests" -Filter "test_*.py" -File | ForEach-Object { $_.FullName }
        $prevAutoload = $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD
        $prevAutoloadExists = Test-Path Env:PYTEST_DISABLE_PLUGIN_AUTOLOAD
        $isolatedData = Join-Path ([System.IO.Path]::GetTempPath()) ("aidelink-tests-" + [guid]::NewGuid().ToString('N'))
        $savedTestEnvironment = @{}
        foreach ($name in @('AIDELINK_DATA_DIR', 'AIDELINK_TESTING', 'AIDELINK_ENV_PATH', 'PYTHONPATH')) {
            $savedTestEnvironment[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
        }
        try {
            $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = '1'
            $env:AIDELINK_DATA_DIR = $isolatedData
            $env:AIDELINK_TESTING = '1'
            $env:AIDELINK_ENV_PATH = Join-Path $isolatedData 'unused.env'
            $env:PYTHONPATH = (Join-Path $ProjectRoot 'server') + [IO.Path]::PathSeparator + $env:PYTHONPATH
            python -m pytest tests/server $rootTests -v
        } finally {
            foreach ($name in $savedTestEnvironment.Keys) {
                [Environment]::SetEnvironmentVariable($name, $savedTestEnvironment[$name], 'Process')
            }
            $tempRoot = [System.IO.Path]::GetFullPath([System.IO.Path]::GetTempPath()).TrimEnd([char[]]'\/') + [IO.Path]::DirectorySeparatorChar
            $resolvedTestData = [System.IO.Path]::GetFullPath($isolatedData)
            if (-not $resolvedTestData.StartsWith($tempRoot, [StringComparison]::OrdinalIgnoreCase)) {
                throw '拒绝清理系统临时目录以外的测试数据'
            }
            if (Test-Path -LiteralPath $resolvedTestData) { Remove-Item -LiteralPath $resolvedTestData -Recurse -Force }
            if ($prevAutoloadExists) {
                $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = $prevAutoload
            } else {
                Remove-Item Env:PYTEST_DISABLE_PLUGIN_AUTOLOAD -ErrorAction SilentlyContinue
            }
        }
    }

    if (Get-Command node -ErrorAction SilentlyContinue) {
        Invoke-Step "Mobile web unit tests" {
            $mobileTests = Get-ChildItem -Path "tests" -Filter "mobile_*.test.js" -File | ForEach-Object { $_.FullName }
            if ($mobileTests) {
                node --test $mobileTests
            }
        }
        Invoke-Step "IDE extension unit tests" {
            $testFiles = Get-ChildItem -Path "tools/aidelink-ide-extension/tests" -Filter "*.test.js" -File -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName }
            if ($testFiles) {
                foreach ($file in $testFiles) {
                    node $file
                    if ($LASTEXITCODE -ne 0) {
                        throw "IDE extension test failed: $file (exit code $LASTEXITCODE)"
                    }
                }
            } else {
                Write-Host "[SKIP] IDE extension unit tests: no *.test.js found" -ForegroundColor Yellow
            }
        }
    } else {
        Write-Host "[SKIP] IDE extension unit tests: node not found" -ForegroundColor Yellow
    }

    if ($Tier -in @("standard", "full")) {
        Invoke-Step "Server Python syntax" {
            $files = rg --files server -g "*.py"
            python -m py_compile $files
        }

        if (Get-Command node -ErrorAction SilentlyContinue) {
            Invoke-Step "Web and extension JavaScript syntax" {
                $webFiles = rg --files server/static/js server/static/mobile -g "*.js"
                $extRootFiles = Get-ChildItem -Path "tools/aidelink-ide-extension" -Filter "*.js" -File -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName }
                $allJs = @($webFiles) + @($extRootFiles)
                foreach ($file in $allJs) {
                    node --check $file
                    if ($LASTEXITCODE -ne 0) {
                        throw "JavaScript syntax check failed: $file (exit code $LASTEXITCODE)"
                    }
                }
            }
        } else {
            Write-Host "[SKIP] Web and extension JavaScript syntax: node not found" -ForegroundColor Yellow
        }

        Invoke-Step "Android JVM tests" {
            Push-Location AideLink-app
            try { .\gradlew.bat testDebugUnitTest --no-daemon }
            finally { Pop-Location }
        }
    }

    if ($Tier -eq "full") {
        Invoke-Step "Android debug build" {
            Push-Location AideLink-app
            try { .\gradlew.bat assembleDebug --no-daemon }
            finally { Pop-Location }
        }
    }

    Write-Host "[PASS] AideLink $Tier test tier" -ForegroundColor Green
} finally {
    Pop-Location
}
