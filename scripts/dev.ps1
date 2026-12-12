#Requires -Version 5.1
<#
.SYNOPSIS
  一条命令起聆心开发环境：依赖（缺则装）→ 后端可启动预检 → 端口检查 → Tauri dev。

.DESCRIPTION
  默认（GUI 模式）：
    0) 检查 uv/npm/cargo 与 sidecar 配置；
    1) 同步 Python 依赖（uv sync --all-groups，已就绪时秒过）、
       缺失时安装前端依赖（有 package-lock.json 用 npm ci，否则 npm install）；
    2) 后端 `from app.main import app` 预检、sidecar 端口空闲检查；
    3) `npm run tauri dev`：Vite + Rust 壳；sidecar 由 Rust 侧按
       apps/desktop/src-tauri/sidecar.config.json 拉起、等 /healthz、关窗清理进程树。
       脚本不会自己再起一份后端，避免重复启动与端口冲突。

  -NoGui：
    只起 sidecar（按 sidecar.config.json 的 program/args），等 /healthz 后常驻；
    Ctrl+C 结束并清理进程树。不启动 Vite/Tauri，用于只调后端或手工联调。

  -Reset：
    先删 services/core/.venv、apps/desktop/node_modules、仓库根 target，再按上面流程重装重跑。
    运行前请先关掉正在跑的开发窗口，否则 Windows 会因文件占用删不掉。

  -PreflightOnly：
    只做环境检查/依赖安装/import/端口检查，不启动任何常驻进程。

.PARAMETER CorePort
  覆盖 sidecar 端口（同时设置 LIAOXIN_CORE_PORT / VITE_CORE_BASE_URL）。0 表示用 sidecar.config.json。

.PARAMETER SkipSync
  跳过 uv sync（确认 Python 依赖已就绪时用）。

.PARAMETER SkipInstall
  跳过 npm 安装（确认 node_modules 已就绪时用）。

.PARAMETER Reset
  删除 .venv / node_modules / target 后重装；清理范围仅限本仓库内。

.PARAMETER NoGui
  只起 sidecar，不启动 Tauri。

.PARAMETER HealthTimeoutSec
  -NoGui 等待 /healthz 的秒数；0 表示读 sidecar.config.json 的 healthTimeoutMs。

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts/dev.ps1

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts/dev.ps1 -Reset

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts/dev.ps1 -NoGui

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts/dev.ps1 -CorePort 8788 -PreflightOnly
#>
[CmdletBinding()]
param(
    # 覆盖 sidecar 端口（同时设置 VITE_CORE_BASE_URL），0 表示使用 sidecar.config.json。
    [int]$CorePort = 0,
    [switch]$SkipSync,
    [switch]$SkipInstall,
    # 清 .venv/node_modules/target 后重来。
    [switch]$Reset,
    # 只起 sidecar，不启动 Tauri。
    [switch]$NoGui,
    # 只做预检，不启动常驻进程。
    [switch]$PreflightOnly,
    # -NoGui 等待 /healthz 的秒数；0 表示读配置。
    [int]$HealthTimeoutSec = 0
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

# -Reset 只允许删仓库内的固定目录；先把相对路径解析成绝对路径再校验，
# 避免脚本从别的目录被调用时把仓库外的东西删掉。
function Remove-WorkspaceTree([string]$Path) {
    $resolved = [System.IO.Path]::GetFullPath($Path)
    $rootPrefix = [System.IO.Path]::GetFullPath($root) + [System.IO.Path]::DirectorySeparatorChar
    if (-not $resolved.StartsWith($rootPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "拒绝删除仓库外路径：$resolved"
    }
    if (-not (Test-Path -LiteralPath $resolved)) {
        Write-Host "（不存在，跳过）$resolved"
        return
    }
    Write-Host "删除 $resolved"
    try {
        Remove-Item -LiteralPath $resolved -Recurse -Force -ErrorAction Stop
    }
    catch {
        # node_modules/target 里偶尔有超长路径，Remove-Item 失败时退回 rmdir；
        # cmd 原生错误信息会显示在控制台，便于定位被占用的文件。
        & cmd.exe /d /c "rmdir /s /q `"$resolved`"" | Out-Null
    }
    if (Test-Path -LiteralPath $resolved) {
        throw "无法删除 $resolved。请先关闭正在运行的 dev/Tauri 窗口后重试。"
    }
}

function Wait-SidecarHealthy {
    param(
        [Parameter(Mandatory)][string]$Url,
        [Parameter(Mandatory)]$Process,
        [Parameter(Mandatory)][int]$TimeoutSec
    )

    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    $lastError = ''
    while ((Get-Date) -lt $deadline) {
        if ($Process.HasExited) {
            throw "sidecar 进程提前退出（exit $($Process.ExitCode)），未能通过 $Url。" +
                "请查看上方 uvicorn 输出；端口占用时可加 -CorePort 8788。"
        }
        try {
            $health = Invoke-RestMethod -Uri $Url -TimeoutSec 2 -ErrorAction Stop
            if ($health.status -eq 'ok') {
                return $health
            }
            $lastError = "status=$($health.status)"
        }
        catch {
            $lastError = $_.Exception.Message
        }
        Start-Sleep -Milliseconds 250
    }
    throw "等待 $Url 超时（${TimeoutSec}s），最后一次错误：$lastError"
}

# ---------------------------------------------------------------- 0. 环境检查
Write-Step '0/5 环境检查'
Assert-Command uv '开发期用 uv 运行 Python sidecar：https://docs.astral.sh/uv/'
if (-not (Test-Path $configPath)) {
    throw "找不到 sidecar 配置：$configPath"
}
$config = Get-Content $configPath -Raw -Encoding UTF8 -ErrorAction Stop | ConvertFrom-Json

if ($NoGui) {
    Write-Host '-NoGui：只起 sidecar，不检查 npm/cargo。'
}
else {
    Assert-Command npm '前端需要 Node.js/npm（Node 18+）。'
    Assert-Command cargo '桌面壳需要 Rust stable（rustup default stable）。'
}

$hostName = if ($env:LIAOXIN_CORE_HOST) { [string]$env:LIAOXIN_CORE_HOST } else { [string]$config.host }
$port = if ($CorePort -gt 0) { $CorePort } elseif ($env:LIAOXIN_CORE_PORT) { [int]$env:LIAOXIN_CORE_PORT } else { [int]$config.port }
if ($CorePort -gt 0) {
    $env:LIAOXIN_CORE_PORT = "$CorePort"
    $env:VITE_CORE_BASE_URL = "http://127.0.0.1:$CorePort"
    Write-Host "已覆盖端口：$CorePort（LIAOXIN_CORE_PORT / VITE_CORE_BASE_URL）"
}

# ---------------------------------------------------------------- 1. -Reset
if ($Reset) {
    Write-Step '1/5 -Reset：清理 .venv / node_modules / target'
    Write-Host '提示：若还有 dev 窗口在跑，请先关闭，否则文件被占用会导致删除失败。'
    Remove-WorkspaceTree (Join-Path $coreDir '.venv')
    Remove-WorkspaceTree (Join-Path $desktopDir 'node_modules')
    Remove-WorkspaceTree (Join-Path $root 'target')
    Write-Host '-Reset 清理完成。'
}
else {
    Write-Step '1/5 跳过 -Reset（需要重装请加 -Reset）'
}

# ---------------------------------------------------------------- 2. 依赖
Write-Step '2/5 依赖（缺则装）'
if ($SkipSync) {
    Write-Host '已跳过 uv sync（-SkipSync）'
}
else {
    Push-Location $coreDir
    try {
        Write-Host 'uv sync --all-groups（缺则装；已就绪时秒过）'
        uv sync --all-groups --quiet
        if ($LASTEXITCODE -ne 0) { throw "uv sync 失败（exit $LASTEXITCODE）" }
    }
    finally { Pop-Location }
}

if ($NoGui) {
    Write-Host '前端依赖：-NoGui 不启动前端，跳过。'
}
else {
    $nodeModules = Join-Path $desktopDir 'node_modules'
    if ($SkipInstall) {
        Write-Host '已跳过 npm 安装（-SkipInstall）'
    }
    elseif (Test-Path $nodeModules) {
        Write-Host '前端依赖已存在（node_modules），跳过安装；要强制重装用 -Reset。'
    }
    else {
        Push-Location $desktopDir
        try {
            if (Test-Path (Join-Path $desktopDir 'package-lock.json')) {
                Write-Host 'npm ci（按 package-lock.json 安装）'
                npm ci --no-audit --no-fund
                if ($LASTEXITCODE -ne 0) { throw "npm ci 失败（exit $LASTEXITCODE）" }
            }
            else {
                Write-Host 'npm install（没有 package-lock.json）'
                npm install --no-audit --no-fund
                if ($LASTEXITCODE -ne 0) { throw "npm install 失败（exit $LASTEXITCODE）" }
            }
        }
        finally { Pop-Location }
    }
    if (-not (Test-Path $nodeModules)) {
        throw "前端依赖目录仍不存在：$nodeModules（npm 安装可能失败）"
    }
}

# ---------------------------------------------------------------- 3. 预检
Write-Step '3/5 后端可启动预检'
Push-Location $coreDir
try {
    uv run python -c "from app.main import app; print('core import ok')"
    if ($LASTEXITCODE -ne 0) { throw "后端 import 预检失败（exit $LASTEXITCODE）" }
}
finally { Pop-Location }

Write-Step '4/5 端口检查'
Assert-PortFree $hostName $port
Write-Host "sidecar 端口：${hostName}:$port"

if ($PreflightOnly) {
    Write-Host "`n预检完成：依赖已就绪、后端可 import、端口空闲。-PreflightOnly 不启动任何常驻进程。" -ForegroundColor Green
    Write-Host '下一步：powershell -ExecutionPolicy Bypass -File scripts/dev.ps1'
    exit 0
}

# ---------------------------------------------------------------- 5. 启动
if ($NoGui) {
    Write-Step '5/5 启动 sidecar（-NoGui，Ctrl+C 结束）'
    $program = if ($env:LIAOXIN_SIDECAR_PROGRAM) { [string]$env:LIAOXIN_SIDECAR_PROGRAM } else { [string]$config.program }
    $rawArgs = if ($env:LIAOXIN_SIDECAR_ARGS) {
        @(ConvertFrom-Json -InputObject $env:LIAOXIN_SIDECAR_ARGS)
    }
    else {
        @($config.args)
    }
    $sidecarArgs = @($rawArgs | ForEach-Object {
            ([string]$_).Replace('{host}', $hostName).Replace('{port}', "$port")
        })
    $programExe = (Get-Command $program -ErrorAction SilentlyContinue).Source
    if (-not $programExe) { throw "找不到 sidecar 程序 $program" }

    $healthPath = [string]$config.healthPath
    $healthUrl = "http://${hostName}:$port$healthPath"
    $waitSec = if ($HealthTimeoutSec -gt 0) { $HealthTimeoutSec } else { [math]::Ceiling([int]$config.healthTimeoutMs / 1000) }

    Push-Location $coreDir
    try {
        Write-Host "启动：$programExe $($sidecarArgs -join ' ')"
        $sidecarProcess = Start-Process -FilePath $programExe -ArgumentList $sidecarArgs `
            -WorkingDirectory $coreDir -NoNewWindow -PassThru -ErrorAction Stop
        try {
            $health = Wait-SidecarHealthy -Url $healthUrl -Process $sidecarProcess -TimeoutSec $waitSec
            Write-Host "`nsidecar 已就绪：pid=$($sidecarProcess.Id)" -ForegroundColor Green
            Write-Host "  health: $healthUrl => $($health | ConvertTo-Json -Compress)"
            Write-Host "  ws:     ws://${hostName}:$port/ws"
            Write-Host '  Ctrl+C 结束 sidecar（脚本会连带清理子进程）。'
            $sidecarProcess.WaitForExit()
            Write-Host "sidecar 已退出（exit $($sidecarProcess.ExitCode)）。"
        }
        finally {
            if ($sidecarProcess -and -not $sidecarProcess.HasExited) {
                & taskkill.exe /PID $sidecarProcess.Id /T /F 2>&1 | Out-Null
            }
        }
    }
    finally { Pop-Location }
    exit 0
}

Write-Step '5/5 启动 Tauri（Vite + Rust 壳；sidecar 由 Rust 侧拉起）'
Write-Host '关闭应用窗口会终止 sidecar 进程树；后端日志见仓库根 .sidecar-logs/。'
Write-Host "sidecar 地址：http://${hostName}:$port$($config.healthPath)"
Push-Location $desktopDir
try {
    npm run tauri dev
    $exitCode = $LASTEXITCODE
}
finally { Pop-Location }
if ($exitCode -ne 0) {
    throw "npm run tauri dev 退出码 $exitCode"
}
