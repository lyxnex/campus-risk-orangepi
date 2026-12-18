param(
    [Parameter(Mandatory=$true)][string]$Python,
    [Parameter(Mandatory=$true)][string]$Code,
    [Parameter(Mandatory=$true)][string]$Data,
    [Parameter(Mandatory=$true)][string]$IngestIp,
    [Parameter(Mandatory=$true)][string]$LogDirectory,
    [int]$IngestPort = 8766,
    [int]$ReviewPort = 8767
)

$ErrorActionPreference = 'Stop'
$registry = Join-Path $Data 'boards.json'
if (-not (Test-Path -LiteralPath $registry -PathType Leaf)) { throw "Missing radar registry: $registry" }

function Test-RadarHealth {
    try {
        $local = Invoke-RestMethod "http://127.0.0.1:${ReviewPort}/healthz" -TimeoutSec 1
        $ingest = Invoke-RestMethod "http://${IngestIp}:${IngestPort}/healthz" -TimeoutSec 1
        return ($local.ok -and $local.kind -eq 'radar-review' -and $ingest.ok -and $ingest.kind -eq 'radar-review')
    } catch { return $false }
}

$listeners = @(Get-NetTCPConnection -State Listen -LocalPort $IngestPort,$ReviewPort -ErrorAction SilentlyContinue)
if ($listeners.Count) {
    $owners = @($listeners.OwningProcess | Sort-Object -Unique)
    if ($owners.Count -eq 1) {
        $cmd = (Get-CimInstance Win32_Process -Filter "ProcessId=$($owners[0])").CommandLine
        $boundData = '--data "?'+[regex]::Escape($Data)+'"?(?:\s|$)'
        if ($cmd -and $cmd.Contains($Code) -and $cmd -match $boundData -and (Test-RadarHealth)) {
            Write-Host 'RADAR_CENTER_ALREADY_READY'
            return
        }
    }
    throw 'Radar ports are already used by another process. Stop that instance before starting this site.'
}
New-Item -ItemType Directory -Path $LogDirectory -Force | Out-Null
$stamp = Get-Date -Format yyyyMMdd_HHmmss_fff
$out = Join-Path $LogDirectory "radar_$stamp.stdout.log"
$err = Join-Path $LogDirectory "radar_$stamp.stderr.log"
$spawn = Join-Path $PSScriptRoot 'spawn_center.py'
$receiverPid = & $Python $spawn $out $err $Code --ingest-ip $IngestIp --ingest-port $IngestPort `
    --review-port $ReviewPort --boards $registry --data $Data
if ($LASTEXITCODE -ne 0 -or $receiverPid -notmatch '^\d+$') { throw "Could not start radar receiver. See $err" }
$process = Get-Process -Id $receiverPid -ErrorAction SilentlyContinue
$deadline = (Get-Date).AddSeconds(20)
while ((Get-Date) -lt $deadline -and $process -and -not $process.HasExited) {
    if (Test-RadarHealth) {
        Write-Host "RADAR_CENTER_READY PID=$($process.Id)"
        return
    }
    Start-Sleep -Milliseconds 350
}
throw "Radar receiver did not become ready. See $err"
