# Windows PowerShell 5.1. Hash only Docker build inputs, never credentials or the warehouse.
param([switch]$ForceBuild, [switch]$CheckOnly)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
$root = (Get-Location).Path

function Get-SourceHash([string[]]$Paths) {
    $rows = foreach ($file in (Get-ChildItem -LiteralPath $Paths -Recurse -Force -File | Sort-Object FullName)) {
        $name = $file.FullName.Substring($root.Length + 1).Replace('\', '/')
        if ($name -match '(^|/)(__pycache__/|\.env$|.*\.pyc$)' -or $name -match '^frontend/(.*/)?\.DS_Store$') { continue }
        $sha = [Security.Cryptography.SHA256]::Create()
        $stream = [IO.File]::OpenRead($file.FullName)
        try { $digest = [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-', '') }
        finally { $stream.Dispose(); $sha.Dispose() }
        "$name $digest"
    }
    $bytes = [Text.Encoding]::UTF8.GetBytes(($rows -join [char]10))
    $sha = [Security.Cryptography.SHA256]::Create()
    try { [BitConverter]::ToString($sha.ComputeHash($bytes)).Replace('-', '') }
    finally { $sha.Dispose() }
}

# One representative per shared image. Compose writes the hash at build time.
$web = @(Get-ChildItem -LiteralPath frontend -Force | Where-Object { $_.Name -notin 'dist','node_modules' } | ForEach-Object FullName)
$inputs = [ordered]@{
    'backend' = @('services','pipeline','flink_jobs','openspec','.dockerignore')
    'web-frontend' = $web
    'flink' = @('flink','infra/fetch.py','.dockerignore')
    'minio' = @('infra/minio','infra/fetch.py','.dockerignore')
}
$services = @{'backend'='api-gateway'; 'web-frontend'='web-frontend'; 'flink'='flink-jobmanager'; 'minio'='minio'}
$build = @()
foreach ($key in $inputs.Keys) {
    $hash = Get-SourceHash ($inputs[$key] + @('docker-compose.yml'))
    $var = 'FINTECH_HASH_' + $key.ToUpperInvariant().Replace('-', '_')
    [Environment]::SetEnvironmentVariable($var, $hash, 'Process')
    $images = docker image ls --filter "label=fintech.source=$hash" --format '{{.Repository}}:{{.Tag}}'
    if ($LASTEXITCODE -ne 0) { exit 1 }
    if ($ForceBuild -or "fintech-market-source-$($key):local" -notin $images) {
        $build += $services[$key]
    } else {
        Write-Host "[local] $key matches current source."
    }
}
if (!$build.Count) { exit 0 }
if ($CheckOnly) { Write-Host "Missing or stale images: $build"; exit 1 }
Write-Host "Building $($build -join ', ')..."
for ($attempt = 1; $attempt -le 3; $attempt++) {
    docker compose build @build
    if ($LASTEXITCODE -eq 0) { exit 0 }
    if ($attempt -lt 3) {
        Write-Host "Build failed (attempt $attempt/3). Retrying in 5 seconds..."
        Start-Sleep -Seconds 5
    }
}
Write-Host 'Build failed. For token or metadata timeouts check Docker Desktop network access to auth.docker.io and registry-1.docker.io.'
exit 1
