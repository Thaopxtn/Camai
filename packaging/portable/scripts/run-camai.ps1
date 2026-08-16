$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$composeFile = Join-Path $root "docker-compose.yml"
$imagesDir = Join-Path $root "images"
$backendTar = Join-Path $imagesDir "camai-backend-backend-latest.tar"
$go2rtcTar = Join-Path $imagesDir "alexxit-go2rtc-latest.tar"
$dataDir = Join-Path $root "data"

function Require-Command($name, $message) {
    $command = Get-Command $name -ErrorAction SilentlyContinue
    if (-not $command) {
        throw $message
    }
}

function Test-DockerImage($image) {
    docker image inspect $image *> $null
    return $LASTEXITCODE -eq 0
}

function Load-ImageIfNeeded($image, $tarPath) {
    if (Test-DockerImage $image) {
        Write-Host "Image already loaded: $image"
        return
    }
    if (-not (Test-Path -LiteralPath $tarPath)) {
        throw "Missing packaged image: $tarPath"
    }
    Write-Host "Loading Docker image: $image"
    docker load -i $tarPath
    if ($LASTEXITCODE -ne 0) {
        throw "Could not load Docker image: $image"
    }
}

Require-Command "docker" "Docker was not found. Install and start Docker Desktop, then run this file again."

docker info *> $null
if ($LASTEXITCODE -ne 0) {
    throw "Docker is not running. Start Docker Desktop, wait until it is ready, then run this file again."
}

New-Item -ItemType Directory -Path $dataDir -Force | Out-Null

Load-ImageIfNeeded "alexxit/go2rtc:latest" $go2rtcTar
Load-ImageIfNeeded "camai-backend-backend:latest" $backendTar

Write-Host "Starting CamAI..."
docker compose -f $composeFile up -d
if ($LASTEXITCODE -ne 0) {
    throw "Could not start CamAI."
}

$url = "http://127.0.0.1:8124"
$deadline = (Get-Date).AddSeconds(180)
while ((Get-Date) -lt $deadline) {
    try {
        $health = Invoke-RestMethod -Uri "$url/api/health" -TimeoutSec 5
        if ($health.status -eq "ok") {
            Write-Host "CamAI is ready: $url"
            Start-Process $url
            exit 0
        }
    } catch {
        Start-Sleep -Seconds 3
    }
}

Write-Host "CamAI was started, but health is not ready yet."
Write-Host "Open $url after a minute, or inspect logs with:"
Write-Host "docker compose -f `"$composeFile`" logs -f backend"
