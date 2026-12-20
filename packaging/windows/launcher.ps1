param(
    [switch]$NoBrowser,
    [string]$DataParent,
    [switch]$PasswordHashFromStdin
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$Package = $PSScriptRoot
$PointerDir = Join-Path $env:LOCALAPPDATA 'CampusRiskCenter'
$Pointer = Join-Path $PointerDir 'installation.json'
$ThreeBranchPolicies = @(
    'rbt3_profanity_anger0610_then_qwen35_2b_clean_v2_q8',
    'rbt3_profanity_anger0610_semantic098_then_qwen35_2b_clean_v2_q8',
    'rbt3_profanity_anger0610_semantic095_then_qwen35_2b_clean_v2_q8'
)
$PasswordDigest = ''
if ($PasswordHashFromStdin) {
    $PasswordDigest = [Console]::In.ReadLine()
    if ($PasswordDigest -notmatch '^pbkdf2_sha256\$600000\$[a-f0-9]{32}\$[a-f0-9]{64}$') {
        throw '网页密码初始化失败：收到的密码摘要格式无效。'
    }
}

function Save-Json($Path, $Value) {
    $json = $Value | ConvertTo-Json -Depth 20
    [IO.File]::WriteAllText($Path, $json + "`n", [Text.UTF8Encoding]::new($false))
}
function Get-Health($Url) {
    try { return Invoke-RestMethod -Uri $Url -TimeoutSec 3 } catch { return $null }
}
function Get-Python311 {
    $privatePython = Join-Path $PointerDir 'Python311\python.exe'
    if (Test-Path -LiteralPath $privatePython) {
        $valid = & $privatePython -c 'import sys; print(sys.version_info[:2] == (3, 11) and sys.maxsize > 2**32)'
        if ($LASTEXITCODE -eq 0 -and $valid.Trim() -eq 'True') { return $privatePython }
    }
    $launcher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($launcher) {
        $valid = & $launcher.Source -3.11 -c 'import sys; print(sys.version_info[:2] == (3, 11) and sys.maxsize > 2**32)' 2>$null
        if ($LASTEXITCODE -eq 0 -and $valid.Trim() -eq 'True') { return $launcher.Source }
    }
    throw 'Python 3.11 尚未就绪；请在应用中点击“重新检查”自动补齐。'
}
function New-Python311Venv($Destination) {
    $basePython = Get-Python311
    if ([IO.Path]::GetFileName($basePython) -ieq 'py.exe') {
        & $basePython -3.11 -m venv $Destination
    } else {
        & $basePython -m venv $Destination
    }
    if ($LASTEXITCODE -ne 0) { throw 'Python 虚拟环境创建失败。' }
}
function Check-RequiredFiles {
    foreach ($name in @('app\center\center.py', 'app\center\set_web_password.py',
        'app\center\radar\radar_review_center.py', 'app\center\radar\radar_review.html',
        'app\center\bimodal.py', 'app\center\radar_dashboard.html', 'app\center\ui\review.css',
        'start_radar.ps1', 'spawn_center.py',
        'app\tools\install_ced_assets.py', 'app\model_manifests\ced-mini.json',
        'app\requirements\center-ced.txt', 'ced-mini-assets.zip',
        'site\center_config.json', 'site\site_manifest.json', 'configure_firewall.ps1')) {
        if (-not (Test-Path -LiteralPath (Join-Path $Package $name))) {
            throw "交付包缺少 $name；请联系交付人员补齐。"
        }
    }
}
function Get-RadarBoards($Folder, $AllowedIps) {
    $registry = Join-Path $Folder 'boards.json'
    if (-not (Test-Path -LiteralPath $registry -PathType Leaf)) { return }
    $boards = Get-Content -LiteralPath $registry -Raw -Encoding UTF8 | ConvertFrom-Json
    if (-not $boards) { throw '雷达设备登记为空。' }
    foreach ($board in $boards) {
        if ($AllowedIps -notcontains $board.ip -or $board.token_file -notmatch '^site-[1-9][0-9]{0,3}\.token$') {
            throw '雷达登记与现场板端地址不匹配。'
        }
        $key = Join-Path $Folder $board.token_file
        if (-not (Test-Path -LiteralPath $key -PathType Leaf) -or
            [IO.File]::ReadAllText($key).Trim() -notmatch '^[a-f0-9]{64}$') {
            throw '雷达设备密钥缺失或无效。'
        }
        $board
    }
}
function Choose-DataFolder {
    if ($DataParent) {
        if (-not [IO.Path]::IsPathRooted($DataParent) -or -not (Test-Path -LiteralPath $DataParent -PathType Container)) {
            throw '请选择已存在的本地数据目录。'
        }
        return (Join-Path $DataParent 'CampusRiskCenter')
    }
    Add-Type -AssemblyName System.Windows.Forms
    $dialog = New-Object System.Windows.Forms.FolderBrowserDialog
    $dialog.Description = '选择中心数据存放位置（录音和复核记录会长期保存在此）'
    $dialog.SelectedPath = [Environment]::GetFolderPath('MyDocuments')
    if ($dialog.ShowDialog() -ne [Windows.Forms.DialogResult]::OK) {
        throw '未选择数据目录；没有安装或修改中心。'
    }
    return (Join-Path $dialog.SelectedPath 'CampusRiskCenter')
}
function Install-Center {
    Check-RequiredFiles
    $null = Get-Python311
    if (Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue) {
        throw '端口 8765 已有中心或其他程序运行。请先关闭该实例再首次安装。'
    }

    $target = Choose-DataFolder
    $marker = Join-Path $target '.setup-incomplete'
    if ((Test-Path -LiteralPath $target) -and -not (Test-Path -LiteralPath $marker)) {
        throw "目标目录已存在，已保留：$target。请选择其他位置或联系交付人员恢复原安装。"
    }
    $drive = New-Object IO.DriveInfo([IO.Path]::GetPathRoot($target))
    if ($drive.DriveType -ne [IO.DriveType]::Fixed -or $drive.AvailableFreeSpace -lt 20GB) {
        throw '请选择剩余空间至少 20 GiB 的本地固定磁盘。'
    }
    $siteConfig = Get-Content -LiteralPath (Join-Path $Package 'site\center_config.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($ThreeBranchPolicies -notcontains $siteConfig.list_decision_policy -or
        -not $siteConfig.token -or $siteConfig.token.Length -lt 32 -or
        -not $siteConfig.allowed_devices -or $siteConfig.web_password_hash) {
        throw '预配对文件不符合交付要求；没有安装中心。'
    }
    $siteInfo = Get-Content -LiteralPath (Join-Path $Package 'site\site_manifest.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    $tailscale = Get-Command tailscale.exe -ErrorAction SilentlyContinue
    if (-not $tailscale) {
        $known = 'C:\Program Files\Tailscale\tailscale.exe'
        if (Test-Path -LiteralPath $known) { $tailscale = $known }
    }
    if (-not $tailscale) { throw '请先安装 Tailscale 并登录交付人员指定的现场网络。' }
    $tsLine = & $tailscale ip -4 2>$null | Select-Object -First 1
    $tsIp = if ($tsLine) { $tsLine.Trim() } else { '' }
    if ($tsIp -notmatch '^100\.(\d{1,3}\.){2}\d{1,3}$') { throw 'Tailscale 尚未连通现场网络。' }
    if ($siteInfo.center_host -match '^100\.' -and $siteInfo.center_host -ne $tsIp) {
        throw "本机 Tailscale 地址 $tsIp 与预配对中心地址不一致，请交付人员检查。"
    }
    if ($siteInfo.center_host -notmatch '^100\.') {
        try {
            $resolved = @([Net.Dns]::GetHostAddresses($siteInfo.center_host) |
                Where-Object { $_.AddressFamily -eq [Net.Sockets.AddressFamily]::InterNetwork } |
                ForEach-Object { $_.ToString() })
        } catch { throw '无法解析预配对的中心 MagicDNS 名称；请确认 Tailscale 登录状态。' }
        if ($resolved -notcontains $tsIp) {
            throw '预配对的中心 MagicDNS 名称没有指向此电脑；请检查 Tailscale 账号和设备名称。'
        }
    }
    if (-not $siteInfo.board_ips -or $siteInfo.board_ips.Count -ne $siteConfig.allowed_devices.Count) {
        throw '交付包中板端地址与设备数不匹配。'
    }
    if ($siteConfig.bind -ne '0.0.0.0' -or [int]$siteConfig.port -ne 8765 -or $siteConfig.tls_cert) {
        throw '桌面交付包的语音中心需使用默认 8765 HTTP 配置。'
    }
    $privateRadar = Join-Path $Package 'site\radar'
    $radarBoards = @(Get-RadarBoards $privateRadar $siteInfo.board_ips)
    if ($radarBoards.Count -and (Get-NetTCPConnection -LocalPort 8766,8767 -State Listen -ErrorAction SilentlyContinue)) {
        throw '端口 8766 或 8767 已被占用。请先关闭旧雷达实例再首次安装。'
    }

    New-Item -ItemType Directory -Path $target -Force | Out-Null
    $userSid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    $userGrant = '*' + $userSid + ':(OI)(CI)F'
    & icacls.exe $target /inheritance:r /grant:r $userGrant '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw '无法限制数据目录访问权限；请更换支持 Windows ACL 的本地磁盘。' }
    New-Item -ItemType Directory -Path (Join-Path $target 'config'),
        (Join-Path $target 'data'), (Join-Path $target 'logs'),
        (Join-Path $target 'runtime') -Force | Out-Null
    [IO.File]::WriteAllText($marker, 'setup in progress')
    New-Item -ItemType Directory -Path (Join-Path $target 'app') -Force | Out-Null
    Copy-Item -Path (Join-Path $Package 'app\*') -Destination (Join-Path $target 'app') -Recurse -Force
    $configPath = Join-Path $target 'config\center_config.json'
    Copy-Item -LiteralPath (Join-Path $Package 'site\site_manifest.json') -Destination (Join-Path $target 'config\site_manifest.json') -Force
    if (-not (Test-Path -LiteralPath $configPath)) {
        Copy-Item -LiteralPath (Join-Path $Package 'site\center_config.json') -Destination $configPath
    }
    $config = Get-Content -LiteralPath $configPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($config.token -ne $siteConfig.token) { throw '上次未完成的安装使用不同现场配置。' }
    $config.data_dir = '../data'
    $config.ced_model_dir = '../app/assets/orangepi_ced/ced-mini'
    if (-not $config.multimodal) {
        $config | Add-Member -NotePropertyName multimodal -NotePropertyValue ([pscustomobject]@{}) -Force
    }
    $config.multimodal | Add-Member -NotePropertyName radar_db -NotePropertyValue '../data/radar/review.sqlite3' -Force
    Save-Json $configPath $config
    if ($radarBoards.Count) {
        $radarData = Join-Path $target 'data\radar'
        New-Item -ItemType Directory -Path $radarData -Force | Out-Null
        foreach ($file in (@('boards.json') + @($radarBoards.token_file))) {
            $source = Join-Path $privateRadar $file
            $installed = Join-Path $radarData $file
            if (Test-Path -LiteralPath $installed) {
                if ((Get-FileHash -LiteralPath $source).Hash -ne (Get-FileHash -LiteralPath $installed).Hash) {
                    throw '已有雷达配对文件与交付包不一致。'
                }
            } else {
                Copy-Item -LiteralPath $source -Destination $installed
            }
        }
        [IO.File]::WriteAllText((Join-Path $target 'config\radar_ip.txt'), $tsIp)
    }

    Write-Host '正在建立中心 Python 环境，首次运行需要联网下载依赖。'
    $venv = Join-Path $target 'runtime\.venv'
    New-Python311Venv $venv
    $python = Join-Path $venv 'Scripts\python.exe'
    $wheelhouse = Join-Path $Package 'wheelhouse'
    if (Test-Path -LiteralPath $wheelhouse) {
        Write-Host '使用交付包内的 Python 依赖。'
        & $python -m pip install --no-index --find-links $wheelhouse -r (Join-Path $target 'app\requirements\center-ced.txt')
    } else {
        & $python -m pip install -r (Join-Path $target 'app\requirements\center-ced.txt')
    }
    if ($LASTEXITCODE -ne 0) { throw '中心依赖安装失败。' }
    & $python -c 'import numpy, onnxruntime'
    if ($LASTEXITCODE -ne 0) { throw '中心推理依赖无法加载。请检查 Visual C++ x64 运行库。' }
    & $python (Join-Path $target 'app\tools\install_ced_assets.py') --archive (Join-Path $Package 'ced-mini-assets.zip')
    if ($LASTEXITCODE -ne 0) { throw 'CED 模型校验或安装失败。' }

    if (-not $config.web_password_hash -and $PasswordHashFromStdin) {
        $config.web_password_hash = $PasswordDigest
        Save-Json $configPath $config
    }
    if (-not $config.web_password_hash) {
        Write-Host '请设置此电脑中心网页的登录密码；设备上传 token 保持不变。'
        & $python (Join-Path $target 'app\center\set_web_password.py') --config $configPath
        if ($LASTEXITCODE -ne 0) { throw '网页密码未设置完成。' }
    }

    Write-Host '正在请求 Windows 管理员授权，只允许已配对香橙派访问中心端口。'
    $firewall = Join-Path $Package 'configure_firewall.ps1'
    $boardIps = $siteInfo.board_ips -join ','
    $arguments = '-NoProfile -ExecutionPolicy Bypass -File "' + $firewall + '" -InstallRoot "' +
        $target + '" -CenterIp "' + $tsIp + '" -BoardIps "' + $boardIps + '"'
    if ($radarBoards.Count) { $arguments += ' -RadarIps "' + ($radarBoards.ip -join ',') + '"' }
    $firewallProcess = Start-Process powershell.exe -Verb RunAs -ArgumentList $arguments -Wait -PassThru
    if ($firewallProcess.ExitCode -ne 0) { throw '防火墙配置未完成；请联系交付人员。' }

    New-Item -ItemType Directory -Path $PointerDir -Force | Out-Null
    foreach ($name in @('启动中心.bat', 'launcher.ps1', 'bootstrap_prerequisites.ps1', 'configure_firewall.ps1', 'start_radar.ps1', 'spawn_center.py',
            '校园风险中心.exe', 'Microsoft.Web.WebView2.Core.dll',
            'Microsoft.Web.WebView2.WinForms.dll', 'WebView2Loader.dll', 'app_icon.ico', '操作指引.html')) {
        $source = Join-Path $Package $name
        if (Test-Path -LiteralPath $source) {
            Copy-Item -LiteralPath $source -Destination (Join-Path $target $name) -Force
        }
    }
    New-Item -ItemType Directory -Path (Join-Path $target 'repair') -Force | Out-Null
    Copy-Item -LiteralPath (Join-Path $Package 'app') -Destination (Join-Path $target 'repair\app') -Recurse -Force
    Copy-Item -LiteralPath (Join-Path $Package 'ced-mini-assets.zip') -Destination (Join-Path $target 'repair\ced-mini-assets.zip') -Force
    foreach ($name in @('installers', 'wheelhouse')) {
        $source = Join-Path $Package $name
        if (Test-Path -LiteralPath $source) {
            Copy-Item -LiteralPath $source -Destination (Join-Path $target $name) -Recurse -Force
        }
    }
    Save-Json $Pointer @{ install_root = $target }
    Remove-Item -LiteralPath $marker
    try {
        $shortcutPath = Join-Path ([Environment]::GetFolderPath('Desktop')) '校园风险中心网页.lnk'
        if (-not (Test-Path -LiteralPath $shortcutPath)) {
            $shell = New-Object -ComObject WScript.Shell
            $shortcut = $shell.CreateShortcut($shortcutPath)
            $appExe = Join-Path $target '校园风险中心.exe'
            $shortcut.TargetPath = if (Test-Path -LiteralPath $appExe) { $appExe } else { Join-Path $target '启动中心.bat' }
            $shortcut.WorkingDirectory = $target
            $shortcut.Save()
        }
    } catch { Write-Warning '桌面快捷方式未创建；仍可双击安装目录中的 启动中心.bat。' }
    Write-Host "CENTER_INSTALLED data=$target"
    return $target
}

if (Test-Path -LiteralPath $Pointer) {
    $target = (Get-Content -LiteralPath $Pointer -Raw -Encoding UTF8 | ConvertFrom-Json).install_root
    if (-not $target -or -not (Test-Path -LiteralPath (Join-Path $target 'config\center_config.json'))) {
        throw '已记录的安装目录无法读取；已保留数据，请联系交付人员检查 installation.json。'
    }
} else {
    $target = Install-Center
}

$python = Join-Path $target 'runtime\.venv\Scripts\python.exe'
$code = Join-Path $target 'app\center\center.py'
$configPath = Join-Path $target 'config\center_config.json'
$radarStarter = Join-Path $target 'start_radar.ps1'
$spawn = Join-Path $target 'spawn_center.py'
if (-not (Test-Path -LiteralPath $radarStarter -PathType Leaf) -or -not (Test-Path -LiteralPath $spawn -PathType Leaf)) {
    throw '检测到旧版安装。请保留原安装目录并按交付说明迁移。'
}
foreach ($relative in @('center\center.py', 'tools\install_ced_assets.py',
        'center\radar\radar_review_center.py', 'center\radar\radar_review.html',
        'center\bimodal.py', 'center\radar_dashboard.html', 'center\dashboard.html',
        'center\ui\review.css', 'center\ui\campus_safety_logo.png',
        'requirements\center-ced.txt', 'model_manifests\ced-mini.json')) {
    $installedFile = Join-Path (Join-Path $target 'app') $relative
    if (-not (Test-Path -LiteralPath $installedFile)) {
        $repairFile = Join-Path (Join-Path $target 'repair\app') $relative
        if (-not (Test-Path -LiteralPath $repairFile)) {
            throw "安装文件缺失且无法自动补齐；已有数据已保留：$installedFile"
        }
        New-Item -ItemType Directory -Path (Split-Path $installedFile) -Force | Out-Null
        Copy-Item -LiteralPath $repairFile -Destination $installedFile
    }
}
foreach ($file in @($python, $code, $configPath)) {
    if (-not (Test-Path -LiteralPath $file)) {
        if ($file -eq $python) {
            New-Python311Venv (Join-Path $target 'runtime\.venv')
            if ($LASTEXITCODE -eq 0) {
                $wheelhouse = Join-Path $target 'wheelhouse'
                if (Test-Path -LiteralPath $wheelhouse) {
                    & $python -m pip install --no-index --find-links $wheelhouse -r (Join-Path $target 'app\requirements\center-ced.txt')
                } else {
                    & $python -m pip install -r (Join-Path $target 'app\requirements\center-ced.txt')
                }
                if ($LASTEXITCODE -ne 0) { throw '中心运行环境自动修复失败；配置和数据已保留。' }
            }
        }
        if (-not (Test-Path -LiteralPath $file)) { throw "安装文件缺失，已保留数据：$file" }
    }
}
$modelArchive = Join-Path $target 'repair\ced-mini-assets.zip'
if (-not (Test-Path -LiteralPath $modelArchive)) {
    $packageArchive = Join-Path $Package 'ced-mini-assets.zip'
    if (Test-Path -LiteralPath $packageArchive) {
        New-Item -ItemType Directory -Path (Split-Path $modelArchive) -Force | Out-Null
        Copy-Item -LiteralPath $packageArchive -Destination $modelArchive
    }
}
if (-not (Test-Path -LiteralPath $modelArchive)) { throw 'CED 模型修复包缺失；配置和数据已保留。' }
& $python (Join-Path $target 'app\tools\install_ced_assets.py') --archive $modelArchive
if ($LASTEXITCODE -ne 0) { throw 'CED 模型校验或修复失败；已有数据已保留。' }
$config = Get-Content -LiteralPath $configPath -Raw -Encoding UTF8 | ConvertFrom-Json
$port = [int]$config.port
$url = "http://127.0.0.1:$port/"
$health = Get-Health "${url}healthz"
if ($health) {
    $listener = Get-NetTCPConnection -LocalPort $port -State Listen | Select-Object -First 1
    $server = Get-CimInstance Win32_Process -Filter "ProcessId=$($listener.OwningProcess)"
    if (-not $health.ok -or $health.list_decision_policy -ne $config.list_decision_policy -or
        $health.accepted_decision_policies -notcontains $config.list_decision_policy -or
        -not $server.CommandLine -or -not $server.CommandLine.Contains($configPath)) {
        throw "端口 $port 上的中心与交付配置不匹配；已保留运行中的进程。"
    }
} else {
    if (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) {
        throw "端口 $port 已被其他程序占用。"
    }
    $stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
    $stdout = Join-Path $target "logs\center_$stamp.stdout.log"
    $stderr = Join-Path $target "logs\center_$stamp.stderr.log"
    $centerPid = & $python $spawn $stdout $stderr $code --config $configPath
    if ($LASTEXITCODE -ne 0 -or $centerPid -notmatch '^\d+$') { throw "中心启动失败；请查看 $stderr" }
    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Seconds 1
        $health = Get-Health "${url}healthz"
        if ($health) { break }
    }
    if (-not $health) { throw "中心未就绪；请将 $stderr 发给交付人员。" }
    if ($health.accepted_decision_policies -notcontains $config.list_decision_policy) { throw '中心未加载预期策略。' }
}
$radarIpPath = Join-Path $target 'config\radar_ip.txt'
if (Test-Path -LiteralPath $radarIpPath -PathType Leaf) {
    $radarData = Join-Path $target 'data\radar'
    $radarCode = Join-Path $target 'app\center\radar\radar_review_center.py'
    & $radarStarter -Python $python -Code $radarCode -Data $radarData `
        -IngestIp ([IO.File]::ReadAllText($radarIpPath).Trim()) -LogDirectory (Join-Path $target 'logs')
}
Write-Host "CENTER_WEB_READY $url"
if (-not $NoBrowser) { Start-Process $url }
