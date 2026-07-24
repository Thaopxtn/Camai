[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$platformRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
& docker compose --env-file (Join-Path $platformRoot '..\.env') --env-file (Join-Path $platformRoot '.env') -f (Join-Path $platformRoot 'compose.yaml') down
