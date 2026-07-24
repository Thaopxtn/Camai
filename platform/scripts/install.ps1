[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$platformRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$envPath = Join-Path $platformRoot '.env'
$examplePath = Join-Path $platformRoot '.env.example'
$rootEnvPath = Join-Path $platformRoot '..\.env'
$rootExamplePath = Join-Path $platformRoot '..\.env.example'

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    throw 'Docker Desktop is not installed or is not available in PATH.'
}
docker compose version | Out-Null

function New-RandomBase64Url([int]$Length) {
    $bytes = [byte[]]::new($Length)
    $generator = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $generator.GetBytes($bytes) } finally { $generator.Dispose() }
    return [Convert]::ToBase64String($bytes).Replace('+', '-').Replace('/', '_')
}

if (-not (Test-Path -LiteralPath $envPath)) {
    $content = Get-Content -LiteralPath $examplePath -Raw -Encoding UTF8
    $secretLengths = @{
        'POSTGRES_PASSWORD' = 24
        'RABBITMQ_DEFAULT_PASS' = 24
        'JWT_SECRET' = 32
        'CREDENTIAL_ENCRYPTION_KEY' = 32
        'INTERNAL_AI_TOKEN' = 32
        'BOOTSTRAP_ADMIN_PASSWORD' = 24
        'GRAFANA_ADMIN_PASSWORD' = 24
    }
    foreach ($entry in $secretLengths.GetEnumerator()) {
        $value = New-RandomBase64Url $entry.Value
        $content = [regex]::Replace($content, "(?m)^$($entry.Key)=.*$", "$($entry.Key)=$value")
    }
    [System.IO.File]::WriteAllText($envPath, $content, [System.Text.UTF8Encoding]::new($false))
    Write-Host "Created $envPath with random secrets."
}

if (-not (Test-Path -LiteralPath $rootEnvPath)) {
    Copy-Item -LiteralPath $rootExamplePath -Destination $rootEnvPath
    Write-Host "Created $rootEnvPath. Configure the NVR values before starting."
}

docker compose --env-file $rootEnvPath --env-file $envPath -f (Join-Path $platformRoot 'compose.yaml') config --quiet
Write-Host 'CamAI V2 is ready to build. Run .\scripts\start.ps1'
