#Requires -Version 5.1
<#
.SYNOPSIS
  把本工作区的构建缓存固定到 I: 盘内（就近设置，不修改全机环境变量）。

.DESCRIPTION
  供 scripts/dev.ps1 与 scripts/smoke-sidecar.ps1 点源使用：
    . "$PSScriptRoot\cache-env.ps1"
    Enable-WorkspaceCaches -Root $root

  设置的变量：
    CARGO_HOME        <workspace>\.cache\cargo
    CARGO_TARGET_DIR  <workspace>\target
    UV_CACHE_DIR      <workspace>\.cache\uv
    PIP_CACHE_DIR     <workspace>\.cache\pip
    npm_config_cache  <workspace>\.cache\npm
  这些目录均已 gitignore；首次重复下载是可接受的代价。
#>
function Enable-WorkspaceCaches {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]
        [string]$Root
    )

    $cacheRoot = Join-Path $Root '.cache'
    $tmpDir = Join-Path $cacheRoot 'tmp'
    $values = [ordered]@{
        CARGO_HOME       = Join-Path $cacheRoot 'cargo'
        CARGO_TARGET_DIR = Join-Path $Root 'target'
        UV_CACHE_DIR     = Join-Path $cacheRoot 'uv'
        PIP_CACHE_DIR    = Join-Path $cacheRoot 'pip'
        npm_config_cache = Join-Path $cacheRoot 'npm'
        TMP              = $tmpDir
        TEMP             = $tmpDir
        TMPDIR           = $tmpDir
    }

    foreach ($name in $values.Keys) {
        $path = $values[$name]
        Set-Item -Path "Env:$name" -Value $path
        New-Item -ItemType Directory -Force -Path $path | Out-Null
    }

    Write-Host "workspace caches: CARGO_HOME=$env:CARGO_HOME"
    Write-Host "                  CARGO_TARGET_DIR=$env:CARGO_TARGET_DIR"
    Write-Host "                  UV_CACHE_DIR=$env:UV_CACHE_DIR"
    Write-Host "                  PIP_CACHE_DIR=$env:PIP_CACHE_DIR"
    Write-Host "                  npm_config_cache=$env:npm_config_cache"
    Write-Host "                  TMP/TEMP=$env:TEMP"
}
