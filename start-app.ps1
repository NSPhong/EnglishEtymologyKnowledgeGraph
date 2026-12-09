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

$ServerScript = Join-Path $ProjectRoot "backend\api_server.py"
$ArgsList = @($ServerScript, "--host", $HostAddress, "--port", "$Port")
if (-not $NoBrowser) {
    $ArgsList += "--open-browser"
}

& python @ArgsList
