[CmdletBinding()]
param(
    [switch]$NoBrowser,
    [switch]$Rebuild
)

$ErrorActionPreference = 'Stop'
$projectDir = Split-Path -Parent $PSScriptRoot
$envFile = Join-Path $projectDir '.env'
$exampleEnv = Join-Path $projectDir '.env.example'

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    throw 'Docker Desktop was not found. Install and start Docker Desktop first.'
}

if (-not (Test-Path -LiteralPath $envFile)) {
    Copy-Item -LiteralPath $exampleEnv -Destination $envFile
    throw 'Created .env. Enter the NVR credentials in this file and run again.'
}

docker info *> $null
if ($LASTEXITCODE -ne 0) {
    throw 'Docker Desktop is not running. Start it and try again.'
}

$vehicleModelDirectory = Join-Path $projectDir 'model-cache\camai'
$vehicleModelPath = Join-Path $vehicleModelDirectory 'yolox_s.onnx'
$vehicleModelSha256 = 'C5C2D13E59AE883E6AF3B45DAEA64AF4833A4951C92D116EC270D9DDBE998063'
if (-not (Test-Path -LiteralPath $vehicleModelPath)) {
    New-Item -ItemType Directory -Path $vehicleModelDirectory -Force | Out-Null
    $temporaryModelPath = "$vehicleModelPath.download"
    Write-Host 'Downloading the Apache-2.0 YOLOX-S vehicle model...' -ForegroundColor Cyan
    Invoke-WebRequest `
        -Uri 'https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_s.onnx' `
        -OutFile $temporaryModelPath `
        -TimeoutSec 240
    $downloadedHash = (
        Get-FileHash -Algorithm SHA256 -LiteralPath $temporaryModelPath
    ).Hash
    if ($downloadedHash -ne $vehicleModelSha256) {
        Remove-Item -LiteralPath $temporaryModelPath -ErrorAction SilentlyContinue
        throw 'Downloaded YOLOX-S model failed SHA-256 verification.'
    }
    Move-Item `
        -LiteralPath $temporaryModelPath `
        -Destination $vehicleModelPath
}

$baseCompose = Join-Path $projectDir 'docker-compose.yml'
$gpuCompose = Join-Path $projectDir 'docker-compose.gpu.yml'
$composeArgs = @('compose', '-f', $baseCompose)
$gpuAvailable = $false
if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) {
    & nvidia-smi -L *> $null
    if ($LASTEXITCODE -eq 0) {
        $dockerRuntimes = & docker info --format '{{json .Runtimes}}' 2>$null
        $gpuAvailable = (
            $LASTEXITCODE -eq 0 -and
            $dockerRuntimes -match '"nvidia"'
        )
    }
}

if ($gpuAvailable) {
    $composeArgs += @('-f', $gpuCompose)
    Write-Host 'NVIDIA GPU detected; enabling ONNX Runtime CUDA.' -ForegroundColor Green
} else {
    Write-Host 'NVIDIA container runtime unavailable; using CPU fallback.' -ForegroundColor Yellow
}

$composeArgs += @('up', '-d', '--remove-orphans')
if ($Rebuild) {
    $composeArgs += '--build'
}

Push-Location $projectDir
try {
    & docker @composeArgs
    if ($LASTEXITCODE -ne 0) {
        throw 'CamAI could not start. Run docker compose logs for details.'
    }

    $portLine = Get-Content -LiteralPath $envFile | Where-Object { $_ -match '^CAMAI_APP_PORT=' } | Select-Object -First 1
    $appPort = if ($portLine) { ($portLine -split '=', 2)[1].Trim() } else { '8080' }
    $appUrl = "http://127.0.0.1:$appPort"

    Write-Host 'Waiting for the AI service to start...' -ForegroundColor Cyan
    $ready = $false
    for ($attempt = 0; $attempt -lt 60; $attempt++) {
        try {
            $response = Invoke-WebRequest -Uri "$appUrl/api/health" -UseBasicParsing -TimeoutSec 2
            if ($response.StatusCode -eq 200) {
                $ready = $true
                break
            }
        } catch {
            Start-Sleep -Seconds 2
        }
    }

    if (-not $ready) {
        throw 'Service was not ready after 120 seconds. Run docker compose logs backend go2rtc.'
    }

    Write-Host "CamAI is running at $appUrl" -ForegroundColor Green
    if (-not $NoBrowser) {
        Start-Process $appUrl
    }
} finally {
    Pop-Location
}
