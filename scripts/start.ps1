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

$composeArgs = @('compose', 'up', '-d')
if ($Rebuild) {
    $composeArgs += '--build'
} else {
    $composeArgs += @('--build', '--remove-orphans')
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
