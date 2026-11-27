$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$Python = Join-Path $Root 'private\.venv\Scripts\python.exe'
$ConfigPath = Join-Path $Root 'private\center_config.json'
$Ced = Join-Path $Root 'assets\orangepi_ced\ced-mini\model.onnx'
$Code = Join-Path $Root 'center\center.py'
$TaskName = 'CampusRiskCenter-GitHub'

foreach ($Required in @($Python, $ConfigPath, $Ced, $Code)) {
    if (-not (Test-Path -LiteralPath $Required)) {
        throw "首次安装未完成，缺少：$Required。请先按 docs\CENTER_WINDOWS.md 安装和配置中心。"
    }
}
$Config = Get-Content -LiteralPath $ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json
$Port = [int]$Config.port
if ($Port -lt 1 -or $Port -gt 65535) { throw '中心配置中的端口无效。' }
$Url = "http://127.0.0.1:$Port/"
$HealthUrl = "${Url}healthz"

function Get-CenterHealth {
    try { return Invoke-RestMethod -Uri $HealthUrl -TimeoutSec 2 } catch { return $null }
}

function Assert-ExpectedCenter($Health) {
    if (-not $Health.ok -or $Health.code_version -ne 'clean_v2_q8_deploy_20261117' -or
        $Health.list_decision_policy -ne $Config.list_decision_policy) {
        throw "端口 $Port 上正在运行其他服务或不同策略的中心；已保留它，请检查后再启动。"
    }
}

$Health = Get-CenterHealth
if ($Health) {
    Assert-ExpectedCenter $Health
} else {
    if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) {
        throw "端口 $Port 已被占用，但中心健康检查失败；未启动第二个服务。"
    }
    $Task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($Task) {
        if ($Task.State -ne 'Running') { Start-ScheduledTask -TaskName $TaskName }
    } else {
        $LogDir = Join-Path $Root 'private\launcher_logs'
        New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
        $Stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
        $Stdout = Join-Path $LogDir "center_$Stamp.stdout.log"
        $Stderr = Join-Path $LogDir "center_$Stamp.stderr.log"
        $Arguments = '-u "' + $Code + '" --config "' + $ConfigPath + '"'
        Start-Process -FilePath $Python -ArgumentList $Arguments `
            -WorkingDirectory (Split-Path -Parent $Code) -WindowStyle Hidden `
            -RedirectStandardOutput $Stdout -RedirectStandardError $Stderr | Out-Null
    }
    for ($Attempt = 0; $Attempt -lt 30; $Attempt++) {
        Start-Sleep -Seconds 1
        $Health = Get-CenterHealth
        if ($Health) { break }
    }
    if (-not $Health) {
        throw "中心未在 30 秒内就绪。请检查 private\center_data\center.log 或 private\launcher_logs 中的日志。"
    }
    Assert-ExpectedCenter $Health
}

Write-Host "CENTER_WEB_READY $Url"
Start-Process $Url
