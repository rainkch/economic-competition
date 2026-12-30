# Windows PowerShell 5.1. Hash only Docker build inputs, never credentials or the warehouse.
param([switch]$ForceBuild, [switch]$CheckOnly, [switch]$StartPlatform, [switch]$Reuse)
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

function Test-CompetitionData([string]$Folder) {
    if (!(Test-Path -LiteralPath "$Folder/目标资产价格变量" -PathType Container)) { return $false }
    foreach ($item in '指标集1_数据.xlsx','商品期货日成交额.xlsx','日历数据.xlsx','新闻.zip','科技.csv','公众号.xlsx','全球资金信息摘要.zip') {
        if (!(Test-Path -LiteralPath "$Folder/$item" -PathType Leaf)) { return $false }
    }
    return $true
}

function Find-CompetitionData {
    if ($env:FINTECH_RAW_DIR) {
        if (!(Test-CompetitionData $env:FINTECH_RAW_DIR)) { throw "FINTECH_RAW_DIR 指向的数据不完整，请检查目录层级。" }
        return $env:FINTECH_RAW_DIR
    }
    $archives = @()
    foreach ($parent in '.','..','../..') {
        foreach ($folder in "$parent/data/raw","$parent/上科大数据合集","$parent/第一届上海科技大学金融科技竞赛数据集/上科大数据合集") {
            foreach ($candidate in $folder,"$folder/上科大数据合集") {
                if (Test-CompetitionData $candidate) { return $candidate }
            }
            if (Test-Path -LiteralPath "$folder.zip" -PathType Leaf) { $archives += "$folder.zip" }
        }
    }
    if ($archives.Count -and !(Test-Path -LiteralPath 'data/competition-input')) {
        Write-Host "解压原始数据 $($archives[0])"
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        $zip = (Resolve-Path -LiteralPath $archives[0]).Path
        $target = Join-Path $root 'data/competition-input'
        [IO.Compression.ZipFile]::ExtractToDirectory($zip, $target)
    }
    foreach ($dir in 'data/competition-input/上科大数据合集','data/competition-input') {
        if (Test-CompetitionData $dir) { return $dir }
    }
    if (Test-Path -LiteralPath 'data/warehouse/fintech_platform.db' -PathType Leaf) { return }
    $vol = docker compose config --format json | ConvertFrom-Json
    $existing = docker volume ls --format '{{.Name}}'
    if ($vol.volumes.warehouse_data.name -in $existing) { return }
    throw "未找到完整的官方数据。请将上科大数据合集.zip 或它的解压目录放在 start.cmd 旁边，或设置 FINTECH_RAW_DIR。"
}

if ($StartPlatform) {
    $dir = Find-CompetitionData
    if ($dir) {
        $env:FINTECH_RAW_DIR = (Resolve-Path -LiteralPath $dir).Path.Replace('\','/')
        Write-Host "[data] $env:FINTECH_RAW_DIR"
    }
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
if ($CheckOnly) {
    if ($build.Count) { Write-Host "Missing or stale images: $build"; exit 1 }
    exit 0
}
if ($Reuse) { $build = @() }
$registries = @($env:FINTECH_REGISTRY,'docker.m.daocloud.io','docker.1ms.run','docker.io') |
    Where-Object { $_ } | Select-Object -Unique
foreach ($registry in $registries) {
    $env:FINTECH_REGISTRY = $registry
    Write-Host "[registry] $registry"
    if ($StartPlatform) {
        docker compose pull --policy missing mysql clickhouse kafka redis
        if ($LASTEXITCODE -ne 0) { continue }
    }
    if ($build.Count) {
        Write-Host "Building $($build -join ', ')..."
        docker compose build @build
        if ($LASTEXITCODE -ne 0) { continue }
    }
    if ($StartPlatform) {
        Write-Host '首次导入和训练可能需要十几分钟。进度查看命令为 docker compose logs -f init-data'
        docker compose up -d --no-build --pull never --wait
        exit $LASTEXITCODE
    }
    exit 0
}
Write-Host '没有可用的镜像或构建失败，请查看上方第一个错误。可指定 FINTECH_REGISTRY 使用校内 Docker Hub 镜像。'
exit 1
