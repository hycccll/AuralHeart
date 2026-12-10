#Requires -Version 5.1
<#
.SYNOPSIS
  一条命令启动聆心开发环境：先确认 Python core 可启动，再启动 Tauri。

.DESCRIPTION
  sidecar 的生命周期由 Tauri/Rust 侧管理（拉起、/healthz 等待、关窗清理），
  脚本不额外常驻一份后端，避免重复启动和端口冲突。
  预检做三件事：uv 依赖同步、`from app.main import app` 可导入、开发端口空闲。

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts/dev.ps1

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts/dev.ps1 -CorePort 8788
#>
[CmdletBinding()]
param(
    # 覆盖 sidecar 端口（同时设置 VITE_CORE_BASE_URL），0 表示使用 sidecar.config.json。
    [int]$CorePort = 0,
    [switch]$SkipSync,
    [switch]$SkipInstall,
    # 只做后端/端口预检，不启动 Tauri（用于 CI 或手工验证脚本）。
    [switch]$PreflightOnly
)

# Windows PowerShell 5.1 会把 native stderr 当错误；这里统一自行检查 exit code。
$ErrorActionPreference = 'Continue'
$PSNativeCommandUseErrorActionPreference = $false
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)

$root = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot 'cache-env.ps1')
Enable-WorkspaceCaches -Root $root
$coreDir = Join-Path $root 'services\core'
$desktopDir = Join-Path $root 'apps\desktop'
$configPath = Join-Path $desktopDir 'src-tauri\sidecar.config.json'

function Write-Step([string]$Message) {
    Write-Host "`n=== $Message ===" -ForegroundColor Cyan
}

function Assert-Command([string]$Name, [string]$Hint) {
    if (-not (Get-Command $Name -ErrorAction SilentlyContinue)) {
        throw "缺少命令 $Name。$Hint"
    }
}

function Assert-PortFree([string]$HostName, [int]$Port) {
    try {
        $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Parse($HostName), $Port)
        $listener.Start()
        $listener.Stop()
    }
    catch {
        throw "端口 ${HostName}:$Port 已被占用，开发环境无法启动。`n" +
            "排查：netstat -ano | findstr :$Port  找到 PID，再执行 taskkill /PID <PID> /T /F；`n" +
            "或执行 powershell -ExecutionPolicy Bypass -File scripts/dev.ps1 -CorePort 8788 换端口。"
    }
}

Write-Step '0/4 环境检查'
Assert-Command uv '开发期用 uv 运行 Python sidecar：https://docs.astral.sh/uv/'
Assert-Command npm '前端需要 Node.js/npm（Node 18+）。'
Assert-Command cargo '桌面壳需要 Rust stable（rustup default stable）。'
if (-not (Test-Path $configPath)) {
    throw "找不到 sidecar 配置：$configPath"
}
$config = Get-Content $configPath -Raw -Encoding UTF8 -ErrorAction Stop | ConvertFrom-Json

$port = if ($CorePort -gt 0) { $CorePort } else { [int]$config.port }
if ($CorePort -gt 0) {
    $env:LIAOXIN_CORE_PORT = "$CorePort"
    $env:VITE_CORE_BASE_URL = "http://127.0.0.1:$CorePort"
    Write-Host "已覆盖端口：$CorePort（LIAOXIN_CORE_PORT / VITE_CORE_BASE_URL）"
}
Assert-PortFree ([string]$config.host) $port
Write-Host "sidecar 端口：$($config.host):$port"

Write-Step '1/4 同步 Python 依赖'
if ($SkipSync) {
    Write-Host '已跳过 uv sync（-SkipSync）'
}
else {
    Push-Location $coreDir
    try {
        uv sync --all-groups
        if ($LASTEXITCODE -ne 0) { throw "uv sync 失败（exit $LASTEXITCODE）" }
    }
    finally { Pop-Location }
}

Write-Step '2/4 后端可启动预检'
Push-Location $coreDir
try {
    uv run python -c "from app.main import app; print('core import ok')"
    if ($LASTEXITCODE -ne 0) { throw "后端 import 预检失败（exit $LASTEXITCODE）" }
}
finally { Pop-Location }

Write-Step '3/4 前端依赖'
$nodeModules = Join-Path $desktopDir 'node_modules'
if ($SkipInstall -or (Test-Path $nodeModules)) {
    Write-Host '前端依赖已存在或已跳过安装。'
}
else {
    Push-Location $desktopDir
    try {
        npm install --no-audit --no-fund
        if ($LASTEXITCODE -ne 0) { throw "npm install 失败（exit $LASTEXITCODE）" }
    }
    finally { Pop-Location }
}

Write-Step '4/4 启动 Tauri（Rust 侧拉起并守护 sidecar）'
if ($PreflightOnly) {
    Write-Host '预检完成：后端可启动、端口空闲。-PreflightOnly 指定时不再启动 Tauri。'
    exit 0
}
Write-Host '关闭窗口会终止 sidecar 进程树；后端日志见仓库根 .sidecar-logs/。'
Push-Location $desktopDir
try {
    npm run tauri dev
    $exitCode = $LASTEXITCODE
}
finally { Pop-Location }
if ($exitCode -ne 0) {
    throw "npm run tauri dev 退出码 $exitCode"
}
