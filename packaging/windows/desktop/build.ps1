param([Parameter(Mandatory=$true)][string]$PackageRoot, [Parameter(Mandatory=$true)][string]$WebViewSdk)
$ErrorActionPreference = 'Stop'
$sdk = Join-Path $WebViewSdk 'lib\net462'
$loader = Join-Path $WebViewSdk 'runtimes\win-x64\native\WebView2Loader.dll'
$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$core = Join-Path $sdk 'Microsoft.Web.WebView2.Core.dll'
$winforms = Join-Path $sdk 'Microsoft.Web.WebView2.WinForms.dll'
foreach ($file in @($csc, $core, $winforms, $loader)) {
    if (-not (Test-Path -LiteralPath $file)) { throw "缺少本机构建组件：$file" }
}
$loaderBytes = [IO.File]::ReadAllBytes($loader)
$peOffset = [BitConverter]::ToInt32($loaderBytes, 0x3c)
if ([BitConverter]::ToUInt16($loaderBytes, $peOffset + 4) -ne 0x8664) {
    throw 'WebView2Loader.dll 不是 x64 版本。'
}
$output = Join-Path $PackageRoot '校园风险中心.exe'
$icon = Join-Path $PackageRoot 'app_icon.ico'
if (-not (Test-Path -LiteralPath $icon)) { throw "缺少应用图标：$icon" }
& $csc /nologo /target:winexe /platform:x64 /optimize+ /codepage:65001 `
    "/out:$output" "/win32icon:$icon" /r:System.dll /r:System.Core.dll /r:System.Drawing.dll `
    /r:System.Runtime.Serialization.dll `
    /r:System.Windows.Forms.dll "/r:$core" "/r:$winforms" `
    (Join-Path $PSScriptRoot 'CampusRiskCenter.cs')
if ($LASTEXITCODE -ne 0) { throw '桌面应用编译失败。' }
Copy-Item -LiteralPath $core -Destination (Join-Path $PackageRoot 'Microsoft.Web.WebView2.Core.dll') -Force
Copy-Item -LiteralPath $winforms -Destination (Join-Path $PackageRoot 'Microsoft.Web.WebView2.WinForms.dll') -Force
Copy-Item -LiteralPath $loader -Destination (Join-Path $PackageRoot 'WebView2Loader.dll') -Force
Copy-Item -LiteralPath (Join-Path $WebViewSdk 'LICENSE.txt') -Destination (Join-Path $PackageRoot 'WebView2-SDK-LICENSE.txt')
Copy-Item -LiteralPath (Join-Path $WebViewSdk 'NOTICE.txt') -Destination (Join-Path $PackageRoot 'WebView2-SDK-NOTICE.txt')
Write-Output "DESKTOP_APP_BUILT $output"
