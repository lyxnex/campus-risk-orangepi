param(
    [Parameter(Mandatory=$true)][string]$InstallRoot,
    [Parameter(Mandatory=$true)][string]$CenterIp,
    [Parameter(Mandatory=$true)][string]$BoardIps,
    [string]$RadarIps = ''
)
$ErrorActionPreference = 'Stop'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw '配置防火墙需要管理员权限。'
}
$python = Join-Path $InstallRoot 'runtime\.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) { throw '中心 Python 程序不存在。' }
if (-not (Get-NetIPAddress -AddressFamily IPv4 -IPAddress $CenterIp -ErrorAction SilentlyContinue)) {
    throw '本机没有预配对的 Tailscale 地址。'
}
$ips = @($BoardIps.Split(',') | Where-Object { $_ })
if ($ips.Count -eq 0) { throw '交付包缺少板端地址。' }
foreach ($ip in $ips) {
    $parsed = $null
    if (-not [Net.IPAddress]::TryParse($ip, [ref]$parsed) -or
        $parsed.AddressFamily -ne [Net.Sockets.AddressFamily]::InterNetwork) {
        throw "板端地址无效：$ip"
    }
    $parts = $ip.Split('.')
    if ($parts[0] -ne '100' -or [int]$parts[1] -lt 64 -or [int]$parts[1] -gt 127) {
        throw "板端地址不在 Tailscale 地址段：$ip"
    }
}
function Ensure-PairedRule($portNumber, $remoteIps) {
$name = "CampusRiskCenter-$portNumber-boards"
$existing = Get-NetFirewallRule -Name $name -ErrorAction SilentlyContinue
if ($existing) {
    $port = $existing | Get-NetFirewallPortFilter
    $address = $existing | Get-NetFirewallAddressFilter
    $program = $existing | Get-NetFirewallApplicationFilter
    $actualIps = @($address.RemoteAddress) | Sort-Object
    $wantedIps = @($remoteIps) | Sort-Object
    if ($existing.Enabled -eq 'True' -and $existing.Direction -eq 'Inbound' -and
        $existing.Action -eq 'Allow' -and $port.Protocol -eq 'TCP' -and
        $port.LocalPort -eq [string]$portNumber -and $address.LocalAddress -eq $CenterIp -and
        $program.Program -eq $python -and
        ($actualIps -join ',') -eq ($wantedIps -join ',')) {
        return
    }
    throw "防火墙规则 $name 已存在但与预配对信息不同；未覆盖。"
}
New-NetFirewallRule -Name $name -DisplayName "Campus risk center $portNumber - paired Orange Pi boards" `
    -Direction Inbound -Action Allow -Protocol TCP -LocalPort $portNumber `
    -LocalAddress $CenterIp -RemoteAddress $remoteIps -Program $python -Profile Any | Out-Null
}

$radar = @($RadarIps.Split(',') | Where-Object { $_ })
foreach ($ip in $radar) {
    if ($ips -notcontains $ip) { throw '雷达地址必须是已配对板端地址。' }
}
Ensure-PairedRule 8765 $ips
if ($radar.Count) { Ensure-PairedRule 8766 $radar }
Write-Host 'CENTER_FIREWALL_READY'
