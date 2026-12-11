param(
    [int]$Port = 8765,
    [string]$HostAddress = "0.0.0.0",
    [switch]$NoBrowser
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Definition
Set-Location -LiteralPath $ProjectRoot

[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONUTF8 = "1"
$env:NO_PROXY = "127.0.0.1,localhost"

# Lay danh sach IPv4 mang LAN (loai bo loopback 127.x va APIPA 169.254.x)
$LanIps = @()
try {
    $LanIps = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction Stop |
        Where-Object {
            $_.IPAddress -notlike "127.*" -and
            $_.IPAddress -notlike "169.254.*" -and
            $_.PrefixOrigin -ne "WellKnown"
        } |
        Select-Object -ExpandProperty IPAddress -Unique
} catch {
    $LanIps = @()
}

if (-not $LanIps -or $LanIps.Count -eq 0) {
    try {
        $LanIps = [System.Net.Dns]::GetHostAddresses([System.Net.Dns]::GetHostName()) |
            Where-Object {
                $_.AddressFamily -eq [System.Net.Sockets.AddressFamily]::InterNetwork -and
                $_.IPAddressToString -notlike "127.*" -and
                $_.IPAddressToString -notlike "169.254.*"
            } |
            ForEach-Object { $_.IPAddressToString } |
            Select-Object -Unique
    } catch {
        $LanIps = @()
    }
}

$LocalUrl = "http://127.0.0.1:${Port}"
Write-Host "=====================================================" -ForegroundColor Cyan
Write-Host "  Etymology Knowledge Graph Server (LAN Public)" -ForegroundColor Cyan
Write-Host "  Bind  : ${HostAddress}:${Port}" -ForegroundColor Gray
Write-Host "  Local : $LocalUrl" -ForegroundColor Green
if ($LanIps -and $LanIps.Count -gt 0) {
    foreach ($ip in $LanIps) {
        Write-Host "  LAN   : http://${ip}:${Port}" -ForegroundColor Green
    }
} else {
    Write-Host "  LAN   : (Khong tu dong phat hien duoc IPv4 LAN, hay kiem tra bang 'ipconfig')" -ForegroundColor Yellow
}
Write-Host "  Vault : $(Join-Path $ProjectRoot 'vault')" -ForegroundColor Gray
Write-Host "=====================================================" -ForegroundColor Cyan
Write-Host "[INFO] Cac thiet bi khac cung mang Wi-Fi/LAN co the truy cap bang dia chi LAN o tren." -ForegroundColor DarkCyan
Write-Host "       Neu bi chan ket noi tu may khac, hay mo cong TCP $Port trong Windows Firewall." -ForegroundColor DarkGray

$PrevEap = $ErrorActionPreference
$ErrorActionPreference = "Continue"
& python -c "import edge_tts" *> $null
$EdgeTtsExit = $LASTEXITCODE
$ErrorActionPreference = $PrevEap
if ($EdgeTtsExit -ne 0) {
    Write-Host "[WARN] Chua tim thay thu vien 'edge-tts' cho giong doc Neural (en-US-AriaNeural)." -ForegroundColor Yellow
    Write-Host "       Chay lenh: pip install -r requirements.txt  (hoac pip install edge-tts)" -ForegroundColor Yellow
}

if (-not $NoBrowser) {
    Start-Job -ScriptBlock {
        param($TargetUrl)
        Start-Sleep -Milliseconds 800
        Start-Process $TargetUrl
    } -ArgumentList $LocalUrl | Out-Null
}

$ServerScript = Join-Path $ProjectRoot "backend\api_server.py"
$ArgsList = @($ServerScript, "--host", $HostAddress, "--port", "$Port")

& python @ArgsList
