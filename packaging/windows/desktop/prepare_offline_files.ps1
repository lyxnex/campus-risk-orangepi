param([Parameter(Mandatory=$true)][string]$PackageRoot, [switch]$UseLocalWheels)
$ErrorActionPreference = 'Stop'
$installers = Join-Path $PackageRoot 'installers'
$wheels = Join-Path $PackageRoot 'wheelhouse'
New-Item -ItemType Directory -Path $installers, $wheels -Force | Out-Null
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

function Save-OfficialInstaller($url, $name, $publisher) {
    $file = Join-Path $installers $name
    if (-not (Test-Path -LiteralPath $file)) {
        Invoke-WebRequest -Uri $url -OutFile $file -UseBasicParsing -MaximumRedirection 5
    }
    $signature = Get-AuthenticodeSignature -LiteralPath $file
    if ($signature.Status -ne 'Valid' -or -not $signature.SignerCertificate -or
            $signature.SignerCertificate.Subject -notmatch $publisher) {
        throw "Invalid Authenticode signature: $file"
    }
    Write-Output "VERIFIED $name"
}

Save-OfficialInstaller 'https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe' `
    'python-3.11.9-amd64.exe' 'Python Software Foundation'
Save-OfficialInstaller 'https://go.microsoft.com/fwlink/?linkid=2124701' `
    'MicrosoftEdgeWebView2RuntimeInstallerX64.exe' 'Microsoft Corporation'
Save-OfficialInstaller 'https://aka.ms/vc14/vc_redist.x64.exe' 'vc_redist.x64.exe' 'Microsoft Corporation'

$privatePython = Join-Path $env:LOCALAPPDATA 'CampusRiskCenter\Python311\python.exe'
if (Test-Path -LiteralPath $privatePython) {
    $python = $privatePython
    $pythonArgs = @()
} else {
    $launcher = Get-Command py.exe -ErrorAction SilentlyContinue
    if (-not $launcher) { throw 'Python 3.11 is needed on the packaging computer to fetch wheels.' }
    $python = $launcher.Source
    $pythonArgs = @('-3.11')
}
& $python @pythonArgs -c 'import sys; assert sys.version_info[:2] == (3, 11) and sys.maxsize > 2**32'
if ($LASTEXITCODE -ne 0) { throw 'The packaging computer needs 64-bit Python 3.11 for matching wheels.' }
if ($UseLocalWheels) {
    & $python @pythonArgs -m pip download --no-index --find-links $wheels --only-binary=:all: --dest $wheels `
        -r (Join-Path $PackageRoot 'app\requirements\center-ced.txt')
} else {
    & $python @pythonArgs -m pip download --only-binary=:all: --dest $wheels `
        -r (Join-Path $PackageRoot 'app\requirements\center-ced.txt')
}
if ($LASTEXITCODE -ne 0) { throw 'Wheel download failed.' }
if (-not (Get-ChildItem -LiteralPath $wheels -File -Filter '*.whl')) { throw 'No wheels downloaded.' }
Get-ChildItem -LiteralPath $installers, $wheels -File | ForEach-Object {
    "$((Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant())  $($_.Name)"
} | Set-Content -LiteralPath (Join-Path $PackageRoot 'OFFLINE_SHA256SUMS.txt') -Encoding Ascii
Write-Output 'OFFLINE_FILES_READY'
