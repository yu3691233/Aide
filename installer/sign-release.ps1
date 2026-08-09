[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [string]$InstallerPath,

    [string]$CertificateThumbprint = "",
    [string]$PfxPath = "",
    [string]$TimestampUrl = "http://timestamp.digicert.com",
    [string]$SignToolPath = ""
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path -LiteralPath $InstallerPath -PathType Leaf)) {
    throw "找不到安装包: $InstallerPath"
}
if ([bool]$CertificateThumbprint -eq [bool]$PfxPath) {
    throw "请且只提供 CertificateThumbprint 或 PfxPath 之一。"
}

if (-not $SignToolPath) {
    $command = Get-Command signtool.exe -ErrorAction SilentlyContinue
    if ($command) {
        $SignToolPath = $command.Source
    } else {
        $kitsRoot = Join-Path ${env:ProgramFiles(x86)} "Windows Kits\10\bin"
        $candidate = Get-ChildItem -LiteralPath $kitsRoot -Filter signtool.exe -Recurse -ErrorAction SilentlyContinue |
            Sort-Object FullName -Descending |
            Select-Object -First 1
        if ($candidate) { $SignToolPath = $candidate.FullName }
    }
}
if (-not $SignToolPath -or -not (Test-Path -LiteralPath $SignToolPath -PathType Leaf)) {
    throw "未找到 signtool.exe。请安装 Windows SDK 的 Signing Tools，或通过 SignToolPath 指定路径。"
}

$arguments = @("sign", "/fd", "SHA256", "/td", "SHA256", "/tr", $TimestampUrl)
if ($CertificateThumbprint) {
    $arguments += @("/sha1", $CertificateThumbprint)
} else {
    if (-not (Test-Path -LiteralPath $PfxPath -PathType Leaf)) {
        throw "找不到 PFX 证书: $PfxPath"
    }
    $password = $env:AIDELINK_SIGNING_PFX_PASSWORD
    if (-not $password) {
        throw "请在当前会话设置 AIDELINK_SIGNING_PFX_PASSWORD；不要把证书密码写入仓库或脚本。"
    }
    $arguments += @("/f", $PfxPath, "/p", $password)
}

& $SignToolPath @arguments $InstallerPath
if ($LASTEXITCODE -ne 0) { throw "签名失败。" }

$signature = Get-AuthenticodeSignature -LiteralPath $InstallerPath
if ($signature.Status -ne "Valid") {
    throw "签名校验失败: $($signature.Status) $($signature.StatusMessage)"
}
Write-Host "签名并校验完成: $InstallerPath"
