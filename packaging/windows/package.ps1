param(
    [Parameter(Mandatory=$true)][string]$OutputDirectory,
    [Parameter(Mandatory=$true)][string]$CedArchive,
    [string]$OfflineAssets,
    [string]$WebViewPackage
)

$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$output = [IO.Path]::GetFullPath($OutputDirectory)
$zip = $output + '.zip'
if ((Test-Path -LiteralPath $output) -or (Test-Path -LiteralPath $zip)) {
    throw 'Choose a new package output path.'
}
$sdkVersion = '1.0.2903.40'
$sdkHash = 'EF128016DD1E51C59178C827ED5B8AA3322C57AFA8675D930F8109505542AD74'
$scratch = Join-Path ([IO.Path]::GetTempPath()) ('campus-sdk-' + [guid]::NewGuid().ToString('n'))
New-Item -ItemType Directory -Path $scratch,$output | Out-Null
if (-not $WebViewPackage) {
    $WebViewPackage = Join-Path $scratch 'sdk.zip'
    $uri = "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/$sdkVersion/microsoft.web.webview2.$sdkVersion.nupkg"
    & curl.exe --fail --location --silent --show-error $uri --output $WebViewPackage
    if ($LASTEXITCODE -ne 0) { throw 'Unable to download the pinned Microsoft WebView2 SDK.' }
}
if ((Get-FileHash -LiteralPath $WebViewPackage).Hash -ne $sdkHash) { throw 'WebView2 SDK SHA256 mismatch.' }
Add-Type -AssemblyName System.IO.Compression.FileSystem
$sdk = Join-Path $scratch 'sdk'
[IO.Compression.ZipFile]::ExtractToDirectory((Resolve-Path -LiteralPath $WebViewPackage).Path, $sdk)

foreach ($file in @('launcher.ps1','bootstrap_prerequisites.ps1','configure_firewall.ps1','start_radar.ps1','spawn_center.py',
    'technician_prepare_site.py','操作指引.html','启动中心.bat','app_icon.ico')) {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot $file) -Destination (Join-Path $output $file)
}
$repoPaths = @('center','config/center.example.json','config/edge.example.json',
    'config/radar-boards.example.json','tools/install_ced_assets.py',
    'requirements/center-ced.txt','model_manifests/ced-mini.json')
$tracked = & git -C $repo ls-files -- $repoPaths
if ($LASTEXITCODE -ne 0 -or -not $tracked) { throw 'Could not enumerate the repository source files.' }
foreach ($relative in $tracked) {
    $target = Join-Path (Join-Path $output 'app') $relative
    New-Item -ItemType Directory -Path (Split-Path -Parent $target) -Force | Out-Null
    Copy-Item -LiteralPath (Join-Path $repo $relative) -Destination $target
}
$modelManifest = Get-Content (Join-Path $repo 'model_manifests/ced-mini.json') -Raw -Encoding UTF8 | ConvertFrom-Json
if ((Get-FileHash -LiteralPath $CedArchive).Hash -ne $modelManifest.release_asset.sha256) {
    throw 'CED-mini archive SHA256 mismatch.'
}
Copy-Item -LiteralPath $CedArchive -Destination (Join-Path $output 'ced-mini-assets.zip')
if ($OfflineAssets) {
    $assetsManifest = Join-Path $OfflineAssets 'OFFLINE_SHA256SUMS.txt'
    foreach ($line in (Get-Content -LiteralPath $assetsManifest)) {
        if ($line -notmatch '^(?<hash>[0-9a-fA-F]{64})  (?<name>[a-zA-Z0-9_.-]+\.(?:exe|whl))$') {
            throw 'Invalid offline asset manifest line.'
        }
        $name = $Matches.name
        $hash = $Matches.hash
        $folder = if ($name.EndsWith('.exe')) { 'installers' } else { 'wheelhouse' }
        $source = Join-Path (Join-Path $OfflineAssets $folder) $name
        if ((Get-FileHash -LiteralPath $source).Hash -ne $hash) { throw "Offline asset SHA256 mismatch: $name" }
        $target = Join-Path $output $folder
        New-Item -ItemType Directory -Path $target -Force | Out-Null
        Copy-Item -LiteralPath $source -Destination (Join-Path $target $name)
    }
}
& (Join-Path $PSScriptRoot 'desktop\prepare_offline_files.ps1') -PackageRoot $output -UseLocalWheels:([bool]$OfflineAssets)
& (Join-Path $PSScriptRoot 'desktop\build.ps1') -PackageRoot $output -WebViewSdk $sdk

[IO.Compression.ZipFile]::CreateFromDirectory($output, $zip, [IO.Compression.CompressionLevel]::Optimal, $true)
$hash = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash.ToLowerInvariant()
[IO.File]::WriteAllText($zip + '.sha256', "$hash  $([IO.Path]::GetFileName($zip))`n", [Text.Encoding]::ASCII)
Write-Host "WINDOWS_PACKAGE_READY $zip"
