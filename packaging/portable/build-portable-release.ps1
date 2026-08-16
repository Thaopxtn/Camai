$ErrorActionPreference = "Stop"

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$releaseRoot = Join-Path $repoRoot "release"
$stage = Join-Path $releaseRoot "CamAI_Portable_$stamp"
$imagesDir = Join-Path $stage "images"
$zip = "$stage.zip"

function Require-Command($name, $message) {
    $command = Get-Command $name -ErrorAction SilentlyContinue
    if (-not $command) {
        throw $message
    }
}

Require-Command "docker" "Docker was not found. Docker Desktop must be installed on the build machine."
Require-Command "git" "Git was not found."

docker info *> $null
if ($LASTEXITCODE -ne 0) {
    throw "Docker is not running."
}

New-Item -ItemType Directory -Path $imagesDir -Force | Out-Null
New-Item -ItemType Directory -Path (Join-Path $stage "scripts") -Force | Out-Null
New-Item -ItemType Directory -Path (Join-Path $stage "data") -Force | Out-Null

Copy-Item -LiteralPath (Join-Path $PSScriptRoot "RUN_CAMAI.bat") -Destination $stage -Force
Copy-Item -LiteralPath (Join-Path $PSScriptRoot "STOP_CAMAI.bat") -Destination $stage -Force
Copy-Item -LiteralPath (Join-Path $PSScriptRoot "README_PORTABLE.txt") -Destination $stage -Force
Copy-Item -LiteralPath (Join-Path $PSScriptRoot "docker-compose.portable.yml") -Destination (Join-Path $stage "docker-compose.yml") -Force
Copy-Item -LiteralPath (Join-Path $PSScriptRoot "scripts\run-camai.ps1") -Destination (Join-Path $stage "scripts") -Force
Copy-Item -LiteralPath (Join-Path $PSScriptRoot "scripts\stop-camai.ps1") -Destination (Join-Path $stage "scripts") -Force

Push-Location $repoRoot
try {
    Write-Host "Building backend image..."
    docker compose build backend
    if ($LASTEXITCODE -ne 0) {
        throw "Backend image build failed."
    }

    Write-Host "Saving backend image..."
    docker save -o (Join-Path $imagesDir "camai-backend-backend-latest.tar") camai-backend-backend:latest
    if ($LASTEXITCODE -ne 0) {
        throw "Could not save backend image."
    }

    Write-Host "Saving go2rtc image..."
    docker save -o (Join-Path $imagesDir "alexxit-go2rtc-latest.tar") alexxit/go2rtc:latest
    if ($LASTEXITCODE -ne 0) {
        throw "Could not save go2rtc image."
    }
} finally {
    Pop-Location
}

$metadata = [ordered]@{
    built_at = (Get-Date).ToString("o")
    commit = (git -C $repoRoot rev-parse HEAD)
    backend_image = "camai-backend-backend:latest"
    go2rtc_image = "alexxit/go2rtc:latest"
    url = "http://127.0.0.1:8124"
}
$metadata | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $stage "release.json") -Encoding utf8

Write-Host "Compressing release..."
Compress-Archive -LiteralPath $stage -DestinationPath $zip -CompressionLevel Optimal -Force
$hash = Get-FileHash -LiteralPath $zip -Algorithm SHA256

[PSCustomObject]@{
    zip = $zip
    sha256 = $hash.Hash
    size_gb = [math]::Round((Get-Item -LiteralPath $zip).Length / 1GB, 2)
} | ConvertTo-Json
