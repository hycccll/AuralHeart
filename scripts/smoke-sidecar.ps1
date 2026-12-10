#Requires -Version 5.1
<#
.SYNOPSIS
  T0-4 sidecar 冒烟：无 GUI 验证「拉起 → /healthz → 杀进程 → 无残留」，并实测端口占用报错。

.DESCRIPTION
  用 Rust 侧同一个 sidecar 模块编译出的 sidecar-smoke 工具拉起真实 Python 服务。
  脚本在外部再做三件事：
    1. 自己请求 /healthz 确认 HTTP 可用；
    2. 对比拉起前 / 运行中 / 停止后的 python、uvicorn 进程数；
    3. 断言运行中出现的子孙进程在停止后全部消失。
  随后另起一个 python 进程占住端口，验证 sidecar 的端口占用报错可读。

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts/smoke-sidecar.ps1

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts/smoke-sidecar.ps1 -Port 8790 -SkipBuild
#>
[CmdletBinding()]
param(
    # 0 表示读取 apps/desktop/src-tauri/sidecar.config.json。
    [int]$Port = 0,
    # 0 表示读取配置里的 healthTimeoutMs。
    [int]$HealthTimeoutSec = 0,
    [int]$WaitSec = 120,
    [switch]$SkipBuild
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
$tauriDir = Join-Path $root 'apps\desktop\src-tauri'
$configPath = Join-Path $tauriDir 'sidecar.config.json'
$smokeExe = Join-Path $root 'target\debug\sidecar-smoke.exe'
$workDir = Join-Path $root '.sidecar-logs\smoke'
$readyFile = Join-Path $workDir 'ready.txt'
$stopFile = Join-Path $workDir 'stop.txt'
$stdoutFile = Join-Path $workDir 'smoke.out.log'
$stderrFile = Join-Path $workDir 'smoke.err.log'

function Write-Step([string]$Message) {
    Write-Host "`n=== $Message ===" -ForegroundColor Cyan
}

function Assert-Command([string]$Name, [string]$Hint) {
    if (-not (Get-Command $Name -ErrorAction SilentlyContinue)) {
        throw "缺少命令 $Name。$Hint"
    }
}

function Assert-PortFree([string]$HostName, [int]$PortNumber) {
    try {
        $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Parse($HostName), $PortNumber)
        $listener.Start()
        $listener.Stop()
    }
    catch {
        throw "端口 ${HostName}:$PortNumber 已被占用，冒烟无法开始。先执行：netstat -ano | findstr :$PortNumber"
    }
}

function Test-PortBusy([string]$HostName, [int]$PortNumber) {
    try {
        $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Parse($HostName), $PortNumber)
        $listener.Start()
        $listener.Stop()
        return $false
    }
    catch {
        return $true
    }
}

function Get-SidecarInventory {
    $all = Get-CimInstance Win32_Process
    $names = @($all | Where-Object { $_.Name -match '^(python|pythonw|uv|uvicorn)\.exe$' })
    $repo = @($names | Where-Object {
            $_.CommandLine -and $_.CommandLine.IndexOf($coreDir, [System.StringComparison]::OrdinalIgnoreCase) -ge 0
        })
    [pscustomobject]@{
        Python   = @($names | Where-Object { $_.Name -match '^pythonw?\.exe$' }).Count
        Uvicorn  = @($names | Where-Object { $_.Name -eq 'uvicorn.exe' }).Count
        Uv       = @($names | Where-Object { $_.Name -eq 'uv.exe' }).Count
        Repo     = $repo.Count
        RepoPids = @($repo | ForEach-Object { [int]$_.ProcessId })
        AllPids  = @($names | ForEach-Object { [int]$_.ProcessId })
    }
}

function Format-Inventory($Inventory) {
    "python=$($Inventory.Python)  uvicorn=$($Inventory.Uvicorn)  uv=$($Inventory.Uv)  本仓库相关=$($Inventory.Repo)"
}

function Read-TextFile([string]$Path) {
    if (-not (Test-Path $Path)) { return '' }
    $lines = @(Get-Content -Path $Path -Encoding UTF8)
    return ($lines -join "`n")
}

function Get-DescendantProcessIds([int]$RootPid, [datetime]$NotBefore) {
    $all = Get-CimInstance Win32_Process
    $result = [System.Collections.Generic.List[int]]::new()
    $frontier = @($RootPid)
    while ($frontier.Count -gt 0) {
        # 只认本次启动之后创建的进程：父 PID 可能被 Windows 复用，
        # 不能把启动前就存在的孤儿进程误判成 sidecar 子进程。
        $children = @($all | Where-Object {
                $frontier -contains [int]$_.ParentProcessId -and
                $_.CreationDate -and
                $_.CreationDate -ge $NotBefore
            })
        if ($children.Count -eq 0) { break }
        foreach ($child in $children) { $result.Add([int]$child.ProcessId) }
        $frontier = @($children | ForEach-Object { [int]$_.ProcessId })
    }
    return @($result)
}

# ---------------------------------------------------------------- 预检
Write-Step '0. 环境与端口预检'
Assert-Command uv '需要 uv 运行 Python sidecar。'
Assert-Command cargo '需要 Rust stable 编译 sidecar-smoke。'
if (-not (Test-Path $configPath)) { throw "找不到 sidecar 配置：$configPath" }
$config = Get-Content $configPath -Raw -Encoding UTF8 -ErrorAction Stop | ConvertFrom-Json
if ($Port -le 0) { $Port = [int]$config.port }
if ($HealthTimeoutSec -le 0) { $HealthTimeoutSec = [math]::Ceiling([int]$config.healthTimeoutMs / 1000) }
$hostName = [string]$config.host
Assert-PortFree $hostName $Port

Push-Location $coreDir
try {
    uv sync --all-groups --quiet
    if ($LASTEXITCODE -ne 0) { throw "uv sync 失败（exit $LASTEXITCODE）" }
    uv run python -c "from app.main import app; print('core import ok')"
    if ($LASTEXITCODE -ne 0) { throw "后端 import 预检失败（exit $LASTEXITCODE）" }
}
finally { Pop-Location }

if (Test-Path $workDir) {
    Remove-Item -Recurse -Force $workDir
}
New-Item -ItemType Directory -Force -Path $workDir | Out-Null

if (-not $SkipBuild -or -not (Test-Path $smokeExe)) {
    Write-Step '1. 编译 sidecar-smoke（复用 lib 的 sidecar 模块）'
    Push-Location $tauriDir
    try {
        cargo build --quiet --bin sidecar-smoke
        if ($LASTEXITCODE -ne 0) { throw "cargo build 失败（exit $LASTEXITCODE）" }
    }
    finally { Pop-Location }
}
if (-not (Test-Path $smokeExe)) { throw "找不到冒烟工具：$smokeExe" }

# ---------------------------------------------------------------- 拉起
Write-Step '2. 拉起 sidecar 并等待 /healthz'
$before = Get-SidecarInventory
Write-Host "拉起前进程：$(Format-Inventory $before)"

$smokeArgs = @(
    '--port', "$Port",
    '--core-dir', "`"$coreDir`"",
    '--timeout-sec', "$HealthTimeoutSec",
    '--ready-file', "`"$readyFile`"",
    '--stop-file', "`"$stopFile`"",
    '--wait-sec', "$WaitSec"
)
$smokeStartedAt = (Get-Date).AddSeconds(-2)
$smokeProcess = Start-Process -FilePath $smokeExe -ArgumentList $smokeArgs -PassThru -WindowStyle Hidden `
    -RedirectStandardOutput $stdoutFile -RedirectStandardError $stderrFile -ErrorAction Stop

$readyDeadline = (Get-Date).AddSeconds($HealthTimeoutSec + 20)
while (-not (Test-Path $readyFile)) {
    if ($smokeProcess.HasExited) { break }
    if ((Get-Date) -gt $readyDeadline) { break }
    Start-Sleep -Milliseconds 200
}
if (-not (Test-Path $readyFile)) {
    $stdout = Read-TextFile $stdoutFile
    $stderr = Read-TextFile $stderrFile
    throw "sidecar 未在 $($HealthTimeoutSec + 20)s 内就绪。`nstdout:`n$stdout`nstderr:`n$stderr"
}

$ready = Read-TextFile $readyFile
Write-Host "READY：$($ready.Trim() -replace "`n", ' | ')"
if ($ready -notmatch 'health=\{"status":"ok"') {
    throw "sidecar-smoke 记录的健康响应不符合预期：$ready"
}

# ---------------------------------------------------------------- 外部检查
Write-Step '3. 外部请求 /healthz 并统计运行中进程'
$health = Invoke-RestMethod -Uri "http://${hostName}:$Port/healthz" -TimeoutSec 5 -ErrorAction Stop
$healthJson = $health | ConvertTo-Json -Compress
Write-Host "GET http://${hostName}:$Port/healthz => $healthJson"
if ($health.status -ne 'ok') { throw "/healthz status=$($health.status)，预期 ok" }

$during = Get-SidecarInventory
$descendants = @(Get-DescendantProcessIds -RootPid $smokeProcess.Id -NotBefore $smokeStartedAt)
Write-Host "运行中进程：$(Format-Inventory $during)"
Write-Host "smoke 子进程 PID：$($descendants -join ', ')"
if ($during.Uvicorn -lt 1) { throw '运行中未发现 uvicorn.exe，sidecar 可能没有真正拉起。' }
if ($descendants.Count -lt 1) { throw 'smoke 进程没有子进程，sidecar 进程树异常。' }

# ---------------------------------------------------------------- 停止
Write-Step '4. 发送停止信号并等待进程退出'
New-Item -ItemType File -Path $stopFile -Force | Out-Null
if (-not $smokeProcess.WaitForExit(30000)) {
    Stop-Process -Id $smokeProcess.Id -Force -ErrorAction SilentlyContinue
    throw 'sidecar-smoke 在 30s 内未退出。'
}

$smokeStdout = Read-TextFile $stdoutFile
$smokeStderr = Read-TextFile $stderrFile
Write-Host '--- sidecar-smoke 输出 ---'
Write-Host $smokeStdout.TrimEnd()
if ($smokeStderr.Trim()) {
    Write-Host '--- sidecar-smoke stderr ---'
    Write-Host $smokeStderr.TrimEnd()
}

if ($smokeStdout -notmatch 'SMOKE_HEALTH_OK') { throw 'smoke 输出缺少 SMOKE_HEALTH_OK。' }
if ($smokeStdout -notmatch 'SMOKE_PID_GONE pid=\d+ gone=true') { throw 'smoke 输出显示 sidecar 主进程未退出。' }
if ($smokeStdout -notmatch 'SMOKE_RESULT ok') { throw 'smoke 输出缺少 SMOKE_RESULT ok。' }

Start-Sleep -Milliseconds 1000
$after = Get-SidecarInventory
Write-Host "停止后进程：$(Format-Inventory $after)"

$aliveDescendants = @()
foreach ($processId in $descendants) {
    if (Get-Process -Id $processId -ErrorAction SilentlyContinue) {
        $aliveDescendants += $processId
    }
}
if ($aliveDescendants.Count -gt 0) {
    throw "停止后仍有 sidecar 子进程存活：$($aliveDescendants -join ', ')"
}
$newRepoPids = @($after.RepoPids | Where-Object { $before.RepoPids -notcontains $_ })
if ($newRepoPids.Count -gt 0) {
    throw "停止后仍有本仓库 sidecar 进程：$($newRepoPids -join ', ')"
}
if ($after.Repo -gt $before.Repo) {
    throw "停止后本仓库相关进程数未归零：拉前 $($before.Repo)，停止后 $($after.Repo)"
}

# ---------------------------------------------------------------- 异常退出
Write-Step '5. 异常退出清理（强杀 smoke 进程，模拟 Tauri 崩溃/panic）'
$abnormalReady = Join-Path $workDir 'ready-abnormal.txt'
$abnormalStop = Join-Path $workDir 'stop-abnormal.txt'
$abnormalOut = Join-Path $workDir 'smoke-abnormal.out.log'
$abnormalErr = Join-Path $workDir 'smoke-abnormal.err.log'
$abnormalDesc = @()
$abnormal = $null
try {
    if (Test-Path $abnormalReady) { Remove-Item $abnormalReady -Force }
    if (Test-Path $abnormalStop) { Remove-Item $abnormalStop -Force }
    $abnormalArgs = @(
        '--port', "$Port",
        '--core-dir', "`"$coreDir`"",
        '--ready-file', "`"$abnormalReady`"",
        '--stop-file', "`"$abnormalStop`"",
        '--wait-sec', '60'
    )
    $abnormalStartedAt = (Get-Date).AddSeconds(-2)
    $abnormal = Start-Process -FilePath $smokeExe -ArgumentList $abnormalArgs -PassThru -WindowStyle Hidden `
        -RedirectStandardOutput $abnormalOut -RedirectStandardError $abnormalErr -ErrorAction Stop

    $abnormalDeadline = (Get-Date).AddSeconds($HealthTimeoutSec + 20)
    while (-not (Test-Path $abnormalReady)) {
        if ($abnormal.HasExited) { throw '异常退出测试的 sidecar-smoke 提前退出。' }
        if ((Get-Date) -gt $abnormalDeadline) { throw '异常退出测试等待 sidecar 就绪超时。' }
        Start-Sleep -Milliseconds 200
    }
    $abnormalDesc = @(Get-DescendantProcessIds -RootPid $abnormal.Id -NotBefore $abnormalStartedAt)
    Write-Host "异常退出前子进程 PID：$($abnormalDesc -join ', ')"
    if ($abnormalDesc.Count -lt 1) { throw '异常退出测试没有观察到 sidecar 进程树。' }

    Stop-Process -Id $abnormal.Id -Force -ErrorAction Stop
    Write-Host "已强杀 smoke 主进程（pid $($abnormal.Id)），等待 Job Object 连带清理 …"

    $alive = @()
    $cleanDeadline = (Get-Date).AddSeconds(10)
    do {
        $alive = @()
        foreach ($processId in $abnormalDesc) {
            if (Get-Process -Id $processId -ErrorAction SilentlyContinue) {
                $alive += $processId
            }
        }
        if ($alive.Count -eq 0) { break }
        Start-Sleep -Milliseconds 200
    } while ((Get-Date) -lt $cleanDeadline)

    if ($alive.Count -gt 0) { throw "异常退出后仍有 sidecar 子进程存活：$($alive -join ', ')" }
    if (Test-PortBusy $hostName $Port) { throw "异常退出后端口 ${hostName}:$Port 仍被占用。" }
    $afterAbnormal = Get-SidecarInventory
    if ($afterAbnormal.Repo -gt $before.Repo) {
        throw "异常退出后本仓库相关进程数未归零：$($afterAbnormal.Repo)"
    }
    Write-Host '异常退出清理 OK：Job Object 在主进程被强杀后连带终止 uv/uvicorn/python，端口已释放。'
}
finally {
    if ($abnormal -and -not $abnormal.HasExited) {
        Stop-Process -Id $abnormal.Id -Force -ErrorAction SilentlyContinue
    }
    foreach ($processId in $abnormalDesc) {
        if (Get-Process -Id $processId -ErrorAction SilentlyContinue) {
            & taskkill.exe /PID $processId /T /F 2>&1 | Out-Null
        }
    }
}

# ---------------------------------------------------------------- 端口占用
Write-Step '6. 端口占用错误路径（另起进程占端口）'
$pythonExe = $null
Push-Location $coreDir
try {
    $pythonExe = (& uv run python -c "import sys; print(sys.executable)").Trim()
    if ($LASTEXITCODE -ne 0) { throw '无法解析 Python 解释器路径。' }
}
finally { Pop-Location }

$dummyOut = Join-Path $workDir 'dummy.out.log'
$dummyErr = Join-Path $workDir 'dummy.err.log'
$dummy = Start-Process -FilePath $pythonExe -ArgumentList @('-m', 'http.server', "$Port", '--bind', $hostName) `
    -PassThru -WindowStyle Hidden -RedirectStandardOutput $dummyOut -RedirectStandardError $dummyErr -ErrorAction Stop
try {
    $busyDeadline = (Get-Date).AddSeconds(15)
    while (-not (Test-PortBusy $hostName $Port)) {
        if ((Get-Date) -gt $busyDeadline) { throw "占端口进程未能在 15s 内监听 ${hostName}:$Port" }
        Start-Sleep -Milliseconds 200
    }
    Write-Host "占端口进程：python -m http.server $Port（pid $($dummy.Id)）"

    $busyOutput = ''
    $busyOutput = [string](& $smokeExe --port "$Port" --core-dir $coreDir --timeout-sec 5 --expect-port-in-use 2>&1 | Out-String)
    $busyExit = $LASTEXITCODE
    Write-Host '--- 端口占用时 sidecar 报错 ---'
    Write-Host $busyOutput.TrimEnd()
    if ($busyOutput -notmatch 'SMOKE_EXPECTED_PORT_ERROR ok=True') {
        throw "端口占用错误路径不符合预期（exit $busyExit）：$busyOutput"
    }
    if ($busyOutput -notmatch '已被占用' -or $busyOutput -notmatch 'netstat') {
        throw "端口占用报错缺少可读提示：$busyOutput"
    }
    Write-Host "端口占用错误路径 OK（smoke exit $busyExit）"
}
finally {
    Stop-Process -Id $dummy.Id -Force -ErrorAction SilentlyContinue
    Start-Sleep -Milliseconds 500
}
if (Test-PortBusy $hostName $Port) { throw "占端口进程已停止，但端口 ${hostName}:$Port 仍被占用。" }

# ---------------------------------------------------------------- 汇总
Write-Step '冒烟结果'
Write-Host ("python 进程数（拉前 / 运行中 / 停止后）：{0} / {1} / {2}" -f $before.Python, $during.Python, $after.Python)
Write-Host ("uvicorn 进程数（拉前 / 运行中 / 停止后）：{0} / {1} / {2}" -f $before.Uvicorn, $during.Uvicorn, $after.Uvicorn)
Write-Host ("uv 进程数（拉前 / 运行中 / 停止后）：{0} / {1} / {2}" -f $before.Uv, $during.Uv, $after.Uv)
Write-Host ("本仓库相关进程数（拉前 / 运行中 / 停止后）：{0} / {1} / {2}" -f $before.Repo, $during.Repo, $after.Repo)
Write-Host "`n/healthz：$healthJson"
Write-Host '停止后：smoke 子孙进程全部消失，本仓库相关进程数归零；强杀主进程后 Job Object 也能连带清理。'
Write-Host '端口占用报错可读，PASS。'
Write-Host "artifacts（sidecar/smoke 日志）保留在 $workDir，目录已被 .gitignore 忽略。"
