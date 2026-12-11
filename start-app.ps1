param(
    [int]$Port = 8765,
    [string]$HostAddress = "127.0.0.1",
    [switch]$NoBrowser
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Definition
Set-Location -LiteralPath $ProjectRoot

[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONUTF8 = "1"
$env:NO_PROXY = "127.0.0.1,localhost"

$Url = "http://${HostAddress}:${Port}"
Write-Host "=====================================================" -ForegroundColor Cyan
Write-Host "  Etymology Knowledge Graph Server" -ForegroundColor Cyan
Write-Host "  URL   : $Url" -ForegroundColor Green
Write-Host "  Vault : $(Join-Path $ProjectRoot 'vault')" -ForegroundColor Gray
Write-Host "=====================================================" -ForegroundColor Cyan

$PrevEap = $ErrorActionPreference
$ErrorActionPreference = "Continue"
& python -c "import edge_tts" *> $null
$EdgeTtsExit = $LASTEXITCODE
$ErrorActionPreference = $PrevEap
if ($EdgeTtsExit -ne 0) {
    Write-Host "[WARN] Chua tim thay thu vien 'edge-tts' cho giong doc Neural (en-US-AriaNeural)." -ForegroundColor Yellow
    Write-Host "       Chay lenh: pip install -r requirements.txt  (hoac pip install edge-tts)" -ForegroundColor Yellow
}

$ServerScript = Join-Path $ProjectRoot "backend\api_server.py"
$ArgsList = @($ServerScript, "--host", $HostAddress, "--port", "$Port")
if (-not $NoBrowser) {
    $ArgsList += "--open-browser"
}

& python @ArgsList
