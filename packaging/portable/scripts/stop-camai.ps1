$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$composeFile = Join-Path $root "docker-compose.yml"

if (-not (Get-Command "docker" -ErrorAction SilentlyContinue)) {
    throw "Docker was not found."
}

Write-Host "Stopping CamAI..."
docker compose -f $composeFile down
if ($LASTEXITCODE -ne 0) {
    throw "Could not stop CamAI."
}
Write-Host "CamAI stopped."
