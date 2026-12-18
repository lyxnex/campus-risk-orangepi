param([switch]$CheckOnly)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)

$state = Join-Path $env:LOCALAPPDATA 'CampusRiskCenter'
$privatePython = Join-Path $state 'Python311\python.exe'
$webViewClient = '{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}'

function Get-Python311 {
    if (Test-Path -LiteralPath $privatePython) {
        $version = & $privatePython -c 'import sys; print(sys.version_info[:2] == (3, 11) and sys.maxsize > 2**32)'
        if ($LASTEXITCODE -eq 0 -and $version.Trim() -eq 'True') { return $privatePython }
    }
    $launcher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($launcher) {
        $version = & $launcher.Source -3.11 -c 'import sys; print(sys.version_info[:2] == (3, 11) and sys.maxsize > 2**32)' 2>$null
        if ($LASTEXITCODE -eq 0 -and $version.Trim() -eq 'True') { return $launcher.Source }
    }
    return $null
}

function Test-WebView2 {
    foreach ($hive in @('HKCU:', 'HKLM:')) {
        foreach ($suffix in @('SOFTWARE\Microsoft\EdgeUpdate\Clients',
                'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients')) {
            $key = "$hive\$suffix\$webViewClient"
            $item = Get-ItemProperty -LiteralPath $key -ErrorAction SilentlyContinue
            if ($item -and $item.pv -and $item.pv -ne '0.0.0.0') { return $true }
        }
    }
    return $false
}

function Test-VcRuntime {
    $key = 'HKLM:\SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64'
    $runtime = Get-ItemProperty -LiteralPath $key -ErrorAction SilentlyContinue
    return ($runtime -and $runtime.Installed -eq 1 -and $runtime.Major -eq 14 -and $runtime.Minor -ge 29)
}

function Get-TrustedInstaller($Url, $Path, $PublisherPattern) {
    if (-not (Test-Path -LiteralPath $Path)) {
        New-Item -ItemType Directory -Path (Split-Path -Parent $Path) -Force | Out-Null
        Write-Host "交付包未包含离线安装程序，正在从官方站点获取：$Url"
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -Uri $Url -OutFile $Path -UseBasicParsing -MaximumRedirection 5
    } else {
        Write-Host "使用交付包内的安装程序：$([IO.Path]::GetFileName($Path))"
    }
    $signature = Get-AuthenticodeSignature -LiteralPath $Path
    if ($signature.Status -ne 'Valid' -or -not $signature.SignerCertificate -or
            $signature.SignerCertificate.Subject -notmatch $PublisherPattern) {
        throw '下载文件签名无法验证，已停止安装。'
    }
}

$python = Get-Python311
$webView = Test-WebView2
$vc = Test-VcRuntime
Write-Host "PYTHON311=$([bool]$python) WEBVIEW2=$webView VC_X64=$vc"
if ($CheckOnly) {
    if ($python -and $webView -and $vc) { exit 0 }
    exit 2
}
if ($python -and $webView -and $vc) { Write-Host 'PREREQUISITES_READY'; exit 0 }

$download = Join-Path $env:TEMP 'CampusRiskCenterInstallers'
$bundled = Join-Path $PSScriptRoot 'installers'
try {
    if (-not $vc) {
        $installer = Join-Path $bundled 'vc_redist.x64.exe'
        if (-not (Test-Path -LiteralPath $installer)) { $installer = Join-Path $download 'vc_redist.x64.exe' }
        Get-TrustedInstaller 'https://aka.ms/vc14/vc_redist.x64.exe' $installer 'Microsoft Corporation'
        Write-Host '正在安装 Visual C++ x64 运行库。'
        $result = Start-Process -FilePath $installer -ArgumentList @('/install','/quiet','/norestart') -Verb RunAs -Wait -PassThru
        if ($result.ExitCode -notin @(0, 3010) -or -not (Test-VcRuntime)) {
            throw "Visual C++ 运行库安装失败（退出码 $($result.ExitCode)）。"
        }
        if ($result.ExitCode -eq 3010) { Write-Host '如运行库尚未生效，请重启 Windows 后打开应用。' }
    }
    if (-not $python) {
        $installer = Join-Path $bundled 'python-3.11.9-amd64.exe'
        if (-not (Test-Path -LiteralPath $installer)) {
            $installer = Join-Path $download 'python-3.11.9-amd64.exe'
        }
        Get-TrustedInstaller 'https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe' `
            $installer 'Python Software Foundation'
        $target = Join-Path $state 'Python311'
        Write-Host '正在安装中心专用 Python 3.11（仅当前 Windows 用户）。'
        $arguments = @('/quiet', 'InstallAllUsers=0', 'Include_launcher=0', 'PrependPath=0',
            'Include_test=0', 'Include_tcltk=0', 'Include_doc=0', ('TargetDir="' + $target + '"'))
        $result = Start-Process -FilePath $installer -ArgumentList $arguments -Wait -PassThru
        if ($result.ExitCode -notin @(0, 3010) -or -not (Get-Python311)) {
            throw "Python 安装失败（退出码 $($result.ExitCode)）。"
        }
    }
    if (-not $webView) {
        $installer = Join-Path $bundled 'MicrosoftEdgeWebView2RuntimeInstallerX64.exe'
        $url = 'https://go.microsoft.com/fwlink/?linkid=2124701'
        if (-not (Test-Path -LiteralPath $installer)) {
            $installer = Join-Path $download 'MicrosoftEdgeWebview2Setup.exe'
            $url = 'https://go.microsoft.com/fwlink/p/?LinkId=2124703'
        }
        Get-TrustedInstaller $url `
            $installer 'Microsoft Corporation'
        Write-Host '正在安装 Microsoft Edge WebView2 Runtime。'
        $result = Start-Process -FilePath $installer -ArgumentList @('/silent', '/install') -Wait -PassThru
        if ($result.ExitCode -notin @(0, 3010) -or -not (Test-WebView2)) {
            throw "WebView2 安装失败（退出码 $($result.ExitCode)）。"
        }
    }
    Write-Host 'PREREQUISITES_INSTALLED_RESTART_APP'
    exit 10
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
