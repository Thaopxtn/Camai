[CmdletBinding()]
param(
    [switch]$WithAI,
    [switch]$WithMonitoring
)

$ErrorActionPreference = 'Stop'
$platformRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
if (-not (Test-Path -LiteralPath (Join-Path $platformRoot '.env'))) {
    & (Join-Path $PSScriptRoot 'install.ps1')
}
$argsList = @('compose', '--env-file', (Join-Path $platformRoot '..\.env'), '--env-file', (Join-Path $platformRoot '.env'), '-f', (Join-Path $platformRoot 'compose.yaml'))
if ($WithAI) { $argsList += @('--profile', 'ai') }
if ($WithMonitoring) { $argsList += @('--profile', 'monitoring') }
$argsList += @('up', '-d', '--build')
& docker @argsList
if ($LASTEXITCODE -ne 0) { throw 'Không thể khởi động CamAI V2.' }
Write-Host 'CamAI V2: http://127.0.0.1:8090'
