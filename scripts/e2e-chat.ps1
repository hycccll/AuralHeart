#Requires -Version 5.1
<#
.SYNOPSIS
  T1-4 端到端联调：真实 uvicorn 服务 + 前端真实 WS 客户端，验证聊天链路与取消。

.DESCRIPTION
  步骤：
    1. 预检 uv/node（Node 22+ 全局 WebSocket）与依赖安装（uv sync）；
    2. 选一个空闲端口（默认自动，绝不占用 8787），用 `uv run uvicorn` 起真实服务；
    3. 等 /healthz 就绪后，用 `scripts/e2e_ws_frames.py`（真实 encode_server_message）
       生成信封顶层带 traceId 的 S→C 帧夹具，供前端解析链路跨端验证；
    4. 用 `apps/desktop/e2e/chat.e2e.ts`（跑真实 `ChatWsClient`）走
       `session.open → chat.send → chat.delta ×N → chat.done`，并测立即取消、未握手、
       取消不存在 turn、服务端编码器帧解析、>60s 真实心跳保活；重连用例另用一个
       空闲端口自起自停两组真实 uvicorn（杀服务模拟断线 → 客户端退避重连 →
       同端口重启 → 自动重连并重发 session.open → 重连后聊天仍可用）；
    5. 无论成功失败都在 finally 里杀进程树，并断言端口释放、本仓库无残留
       uvicorn/python 进程；
    6. 打印每条收发的 type/traceId、delta 片数与延迟（由用例输出）。

  日志保留在仓库根 `.e2e-logs/`（已 gitignore）。非零退出表示失败。

.PARAMETER Port
  服务端口；0 表示自动选空闲端口（默认）。8787 是开发 sidecar 默认端口，请勿占用。

.PARAMETER ReadyTimeoutSec
  等待 /healthz 就绪的秒数，默认 30。

.PARAMETER TestTimeoutSec
  客户端用例超时秒数，默认 300（心跳用例会实等 66s，重连用例含两次 uvicorn 起停）。

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts/e2e-chat.ps1

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts/e2e-chat.ps1 -Port 8801
#>
[CmdletBinding()]
param(
    [int]$Port = 0,
    [string]$HostName = '127.0.0.1',
    [int]$ReadyTimeoutSec = 30,
    [int]$TestTimeoutSec = 300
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
$logDir = Join-Path $root '.e2e-logs'
$serverOut = Join-Path $logDir 'uvicorn.out.log'
$serverErr = Join-Path $logDir 'uvicorn.err.log'
$testOut = Join-Path $logDir 'vitest.out.log'
$testErr = Join-Path $logDir 'vitest.err.log'
$framesFile = Join-Path $logDir 'encoder-frames.jsonl'

function Write-Step([string]$Message) {
    Write-Host "`n=== $Message ===" -ForegroundColor Cyan
}

function Assert-Command([string]$Name, [string]$Hint) {
    if (-not (Get-Command $Name -ErrorAction SilentlyContinue)) {
        throw "缺少命令 $Name。$Hint"
    }
}

function Get-FreeTcpPort([string]$ListenHost) {
    $address = [System.Net.IPAddress]::Parse($ListenHost)
    $listener = [System.Net.Sockets.TcpListener]::new($address, 0)
    $listener.Start()
    try {
        return ([System.Net.IPEndPoint]$listener.LocalEndpoint).Port
    }
    finally {
        $listener.Stop()
    }
}

function Test-PortBusy([string]$ListenHost, [int]$PortNumber) {
    try {
        $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Parse($ListenHost), $PortNumber)
        $listener.Start()
        $listener.Stop()
        return $false
    }
    catch {
        return $true
    }
}

function Get-E2EProcesses {
    $all = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue
    return @($all | Where-Object {
            $_.Name -match '^(python|pythonw|uv|uvicorn)\.exe$' -and
            $_.CommandLine -and
            $_.CommandLine.IndexOf($coreDir, [System.StringComparison]::OrdinalIgnoreCase) -ge 0
        })
}

function Format-E2EProcesses($Processes) {
    if (-not $Processes -or $Processes.Count -eq 0) { return '（无）' }
    return (@($Processes | ForEach-Object {
                $cmd = if ($_.CommandLine) { $_.CommandLine.Trim() } else { '' }
                if ($cmd.Length -gt 110) { $cmd = $cmd.Substring(0, 110) + '…' }
                "pid=$($_.ProcessId) $($_.Name) :: $cmd"
            }) -join "`n")
}

function Read-LogText([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return '' }
    # uvicorn 运行时仍持有日志句柄；用 FileShare.ReadWrite 读取，避免二次异常。
    $stream = $null
    $reader = $null
    try {
        $stream = [System.IO.File]::Open(
            $Path,
            [System.IO.FileMode]::Open,
            [System.IO.FileAccess]::Read,
            [System.IO.FileShare]::ReadWrite
        )
        $reader = New-Object System.IO.StreamReader($stream, [System.Text.Encoding]::UTF8)
        return $reader.ReadToEnd()
    }
    catch {
        return ''
    }
    finally {
        if ($reader) { $reader.Dispose() }
        if ($stream) { $stream.Dispose() }
    }
}

function Show-ServerLogs {
    $out = Read-LogText $serverOut
    $err = Read-LogText $serverErr
    if ($out.Trim()) {
        Write-Host '--- uvicorn stdout ---' -ForegroundColor DarkGray
        Write-Host $out.TrimEnd()
    }
    if ($err.Trim()) {
        Write-Host '--- uvicorn stderr ---' -ForegroundColor DarkGray
        Write-Host $err.TrimEnd()
    }
}

function Stop-E2EServer {
    param($ServerProcess, [string]$ListenHost, [int[]]$PortNumber)

    $ports = @($PortNumber | Where-Object { $_ -gt 0 })
    if ($ServerProcess -and -not $ServerProcess.HasExited) {
        Write-Host "停止 uvicorn 进程树（pid $($ServerProcess.Id)）…"
        & taskkill.exe /PID $ServerProcess.Id /T /F 2>&1 | Out-Null
    }
    try {
        if ($ServerProcess -and -not $ServerProcess.HasExited) {
            [void]$ServerProcess.WaitForExit(10000)
        }
    }
    catch {
        # 进程可能已被 taskkill 回收，忽略。
    }

    $deadline = (Get-Date).AddSeconds(15)
    do {
        $left = @(Get-E2EProcesses)
        $busy = @($ports | Where-Object { Test-PortBusy $ListenHost $_ })
        if ($left.Count -eq 0 -and $busy.Count -eq 0) { break }
        Start-Sleep -Milliseconds 300
    } while ((Get-Date) -lt $deadline)

    # 兜底：递归强杀仍关联本仓库 core 目录的残留进程。
    foreach ($process in @(Get-E2EProcesses)) {
        Write-Host "兜底强杀残留进程 pid=$($process.ProcessId) $($process.Name)" -ForegroundColor Yellow
        & taskkill.exe /PID $process.ProcessId /T /F 2>&1 | Out-Null
    }
    Start-Sleep -Milliseconds 500

    $remaining = @(Get-E2EProcesses)
    $busyPorts = @($ports | Where-Object { Test-PortBusy $ListenHost $_ })
    return [pscustomobject]@{
        Clean      = ($remaining.Count -eq 0 -and $busyPorts.Count -eq 0)
        Remaining  = $remaining
        BusyPorts  = $busyPorts
    }
}

# ---------------------------------------------------------------- 预检
Write-Step '0/6 预检'
Assert-Command uv '需要 uv 运行 Python core：https://docs.astral.sh/uv/'
Assert-Command node '需要 Node.js（Node 22+，提供全局 WebSocket）。'

Push-Location $coreDir
try {
    node --version
    $wsEnabled = (& node -e "console.log(typeof WebSocket === 'function' ? 'yes' : 'no')").Trim()
    if ($LASTEXITCODE -ne 0 -or $wsEnabled -ne 'yes') {
        throw '当前 Node 没有全局 WebSocket（需要 Node 22+）；前端客户端无法在 Node 侧运行。'
    }
    Write-Host 'Node 全局 WebSocket：可用'
}
finally { Pop-Location }

if (-not (Test-Path -LiteralPath (Join-Path $desktopDir 'node_modules'))) {
    throw '缺少 apps/desktop/node_modules；请先在 apps/desktop 运行 npm ci。'
}

Push-Location $coreDir
try {
    Write-Host 'uv sync --all-groups --quiet …'
    & uv sync --all-groups --quiet
    if ($LASTEXITCODE -ne 0) { throw "uv sync 失败（exit $LASTEXITCODE）" }
}
finally { Pop-Location }

if (Test-Path -LiteralPath $logDir) {
    Get-ChildItem -LiteralPath $logDir -File |
        Where-Object { $_.Extension -in @('.log', '.jsonl') } |
        Remove-Item -Force -ErrorAction SilentlyContinue
}
else {
    New-Item -ItemType Directory -Force -Path $logDir | Out-Null
}

if ($Port -le 0) {
    $Port = Get-FreeTcpPort $HostName
    Write-Host "自动选择空闲端口：$HostName`:$Port（未占用开发默认 8787）"
}
elseif ($Port -eq 8787) {
    throw '端口 8787 是开发 sidecar 默认端口，E2E 不使用；请换一个端口或传 -Port 0。'
}
if (Test-PortBusy $HostName $Port) {
    throw "端口 ${HostName}:$Port 已被占用；请换端口或先清理进程。"
}

# 断线重连用例会在用例内部自己起停两组 uvicorn，因此单独占一个空闲端口，
# 避免影响主链路的常驻服务与后面其他用例。
$reconnectPort = 0
for ($i = 0; $i -lt 20; $i++) {
    $candidate = Get-FreeTcpPort $HostName
    if ($candidate -ne $Port -and $candidate -ne 8787) {
        $reconnectPort = $candidate
        break
    }
}
if ($reconnectPort -le 0) {
    throw '无法选到与主端口不同的空闲端口供断线重连用例使用。'
}
Write-Host "断线重连用例独立端口：$HostName`:$reconnectPort（用例内自起自停两组 uvicorn）"

$wsUrl = "ws://${HostName}:$Port/ws"
$healthUrl = "http://${HostName}:$Port/healthz"
$script:ExitCode = 1
$server = $null

try {
    # ------------------------------------------------------------ 启动服务
    Write-Step '1/6 启动真实 uvicorn（FastAPI + WS）'
    $before = @(Get-E2EProcesses)
    Write-Host "启动前本仓库相关进程：$($before.Count) 个"
    Write-Host "监听：$HostName`:$Port  WS：$wsUrl"

    $serverArgs = @(
        'run', 'uvicorn', 'app.main:app',
        '--host', $HostName,
        '--port', "$Port",
        '--log-level', 'info'
    )
    $server = Start-Process -FilePath (Get-Command uv).Source -ArgumentList $serverArgs `
        -WorkingDirectory $coreDir -PassThru -WindowStyle Hidden `
        -RedirectStandardOutput $serverOut -RedirectStandardError $serverErr -ErrorAction Stop
    Write-Host "uvicorn 进程 pid=$($server.Id)（父进程 uv；日志 .e2e-logs/uvicorn.*.log）"

    # ------------------------------------------------------------ 等待就绪
    Write-Step '2/6 等待 /healthz 就绪'
    $deadline = (Get-Date).AddSeconds($ReadyTimeoutSec)
    $health = $null
    while ((Get-Date) -lt $deadline) {
        if ($server.HasExited) { break }
        try {
            $health = Invoke-RestMethod -Uri $healthUrl -TimeoutSec 2 -ErrorAction Stop
            if ($health.status -eq 'ok') { break }
        }
        catch {
            $health = $null
        }
        Start-Sleep -Milliseconds 250
    }
    if (-not $health -or $health.status -ne 'ok') {
        Write-Host '服务未就绪，uvicorn 日志：' -ForegroundColor Red
        Show-ServerLogs
        throw "uvicorn 未在 ${ReadyTimeoutSec}s 内通过 /healthz（进程是否已退出：$($server.HasExited)）"
    }
    $during = @(Get-E2EProcesses)
    Write-Host ("/healthz => " + ($health | ConvertTo-Json -Compress))
    Write-Host "运行中本仓库相关进程：$($during.Count) 个"
    Write-Host (Format-E2EProcesses $during)

    # ------------------------------------------------------------ 生成编码器夹具
    Write-Step '3/6 用真实服务端编码器生成 S→C 帧夹具'
    $framesScript = Join-Path $root 'scripts\e2e_ws_frames.py'
    if (-not (Test-Path -LiteralPath $framesScript)) {
        throw "找不到编码器夹具脚本：$framesScript"
    }
    Push-Location $coreDir
    try {
        & uv run python $framesScript $framesFile
        if ($LASTEXITCODE -ne 0) { throw "生成服务端编码器帧失败（exit $LASTEXITCODE）" }
    }
    finally { Pop-Location }
    if (-not (Test-Path -LiteralPath $framesFile)) {
        throw "服务端编码器帧未生成：$framesFile"
    }
    Write-Host "编码器帧：$framesFile"
    Get-Content -LiteralPath $framesFile -Encoding UTF8 | ForEach-Object {
        $label = ($_ -split "`t", 2)[0]
        Write-Host "  encoded type=$label"
    }

    # ------------------------------------------------------------ 跑客户端用例
    Write-Step '4/6 运行前端真实 WS 客户端用例（vitest e2e）'
    $env:LIAOXIN_E2E_WS_URL = $wsUrl
    $env:LIAOXIN_E2E_ENCODER_FRAMES = $framesFile
    # 断线重连用例：自行起停真实 uvicorn，复用脚本选好的独立端口与 uv/core 路径。
    $env:LIAOXIN_E2E_RECONNECT_HOST = $HostName
    $env:LIAOXIN_E2E_RECONNECT_PORT = "$reconnectPort"
    $env:LIAOXIN_E2E_UV = (Get-Command uv).Source
    $env:LIAOXIN_E2E_CORE_DIR = $coreDir
    $env:LIAOXIN_E2E_LOG_DIR = $logDir
    Write-Host "LIAOXIN_E2E_WS_URL=$env:LIAOXIN_E2E_WS_URL"
    Write-Host "LIAOXIN_E2E_ENCODER_FRAMES=$env:LIAOXIN_E2E_ENCODER_FRAMES"
    Write-Host "LIAOXIN_E2E_RECONNECT_PORT=$env:LIAOXIN_E2E_RECONNECT_PORT"
    $vitestEntry = Join-Path $desktopDir 'node_modules\vitest\vitest.mjs'
    if (-not (Test-Path -LiteralPath $vitestEntry)) {
        throw "找不到 vitest 入口：$vitestEntry（请先 npm ci）"
    }
    Write-Host "> node node_modules\vitest\vitest.mjs run --config vitest.e2e.config.ts"

    # 直接用 node 跑 vitest：npx.cmd 这层 shim 在 Start-Process 下 ExitCode 不稳定。
    # 注意：Start-Process 同时用 -RedirectStandardOutput 时 ExitCode 会取不到，
    # 因此重定向交给 cmd 自己做，外层只等退出码。
    $nodeExe = (Get-Command node).Source
    $cmdLine = '/d /c ""{0}" "{1}" run --config vitest.e2e.config.ts > "{2}" 2> "{3}""' -f `
        $nodeExe, $vitestEntry, $testOut, $testErr
    $testProcess = Start-Process -FilePath 'cmd.exe' -ArgumentList $cmdLine `
        -WorkingDirectory $desktopDir -PassThru -WindowStyle Hidden -ErrorAction Stop
    if (-not $testProcess.WaitForExit($TestTimeoutSec * 1000)) {
        & taskkill.exe /PID $testProcess.Id /T /F 2>&1 | Out-Null
        throw "客户端用例超时（>${TestTimeoutSec}s），已强杀 vitest 进程树。"
    }
    # WaitForExit 返回后刷新一次，确保 ExitCode 已落定（cmd shim 场景下可能为空）。
    $testProcess.Refresh()
    $testExit = $testProcess.ExitCode
    if ($null -eq $testExit) { $testExit = 1 }
    $testText = Read-LogText $testOut
    $testErrText = Read-LogText $testErr

    Write-Host '--- vitest stdout ---' -ForegroundColor DarkGray
    Write-Host $testText.TrimEnd()
    if ($testErrText.Trim()) {
        Write-Host '--- vitest stderr ---' -ForegroundColor DarkGray
        Write-Host $testErrText.TrimEnd()
    }
    if ($testExit -ne 0) {
        throw "客户端用例失败（vitest exit $testExit）。"
    }

    $requiredMarkers = @(
        '[E2E] PASS stream',
        '[E2E] PASS cancel',
        '[E2E] PASS no-handshake',
        '[E2E] PASS cancel-missing',
        '[E2E] PASS encoder-frames',
        '[E2E] PASS heartbeat',
        '[E2E] PASS reconnect'
    )
    foreach ($marker in $requiredMarkers) {
        if ($testText.IndexOf($marker, [System.StringComparison]::Ordinal) -lt 0) {
            throw "用例输出缺少关键证据标记：$marker"
        }
    }

    # ------------------------------------------------------------ 关键证据
    Write-Step '5/6 关键证据（type / traceId / 片数 / 延迟 / 心跳）'
    foreach ($line in @($testText -split "`r?`n" | Where-Object { $_ -match '\[E2E\] (PASS|send|reconnect|←|→)' })) {
        Write-Host $line
    }

    $script:ExitCode = 0
}
catch {
    Write-Host "`nE2E 失败：$($_.Exception.Message)" -ForegroundColor Red
    Show-ServerLogs
    $script:ExitCode = 1
}
finally {
    # ------------------------------------------------------------ 收尾
    Write-Step '6/6 收尾：杀进程树并检查残留'
    $cleanup = Stop-E2EServer -ServerProcess $server -ListenHost $HostName -PortNumber @($Port, $reconnectPort)
    $after = @(Get-E2EProcesses)
    Write-Host "收尾后本仓库相关进程：$($after.Count) 个"
    Write-Host (Format-E2EProcesses $after)
    $portReport = (@($Port, $reconnectPort) | ForEach-Object { "$_=$(Test-PortBusy $HostName $_)" }) -join ', '
    Write-Host "端口占用检查（$HostName，true=仍被占用）：$portReport"
    if (-not $cleanup.Clean) {
        Write-Host '仍有残留进程或端口未释放：' -ForegroundColor Red
        Write-Host (Format-E2EProcesses $cleanup.Remaining) -ForegroundColor Red
        Write-Host "未释放端口：$($cleanup.BusyPorts -join ', ')" -ForegroundColor Red
        $script:ExitCode = 1
    }
    else {
        Write-Host '清理证据：端口已释放，本仓库无残留 uvicorn/python/uv 进程。' -ForegroundColor Green
    }
}

if ($script:ExitCode -eq 0) {
    Write-Host "`nE2E 通过：$wsUrl" -ForegroundColor Green
    Write-Host '日志：.e2e-logs/uvicorn.out.log、uvicorn.err.log、vitest.out.log、vitest.err.log、encoder-frames.jsonl'
}
else {
    Write-Host "`nE2E 失败：$wsUrl" -ForegroundColor Red
}
exit $script:ExitCode
