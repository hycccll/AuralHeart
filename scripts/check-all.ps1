#Requires -Version 5.1
<#
.SYNOPSIS
  一次跑齐聆心仓库的前端、后端与 Rust 门禁，并输出 PASS/FAIL 汇总。

.DESCRIPTION
  前端（apps/desktop）：npm run lint、npm run format:check、tsc --noEmit、npm test、vite build
  后端（services/core）：uv run ruff check、ruff format --check、mypy、pytest
  Rust（apps/desktop/src-tauri）：cargo fmt --check、cargo clippy、cargo test

  任一步失败都会继续跑完其余步骤，最后以非零退出码结束并列出失败项。
  运行前请先准备好依赖：前端 npm ci（或 node_modules 已存在）、后端 uv sync、
  Rust 工具链（含 rustfmt/clippy）。

  说明：本脚本不会自动安装依赖，也不会启动开发服务器。

.PARAMETER SkipFrontend
  跳过全部前端检查。

.PARAMETER SkipBackend
  跳过全部后端检查。

.PARAMETER SkipRust
  跳过全部 Rust 检查。

.PARAMETER Fix
  后端只自动修 ruff lint 与 ruff format（等价于 ruff check --fix + ruff format）。
  不会自动改类型，也不会触碰 mypy/pytest 或其他步骤。

.PARAMETER WithE2E
  额外运行真实 uvicorn + 前端 WS 客户端的端到端联调（scripts/e2e-chat.ps1）。
  默认不跑：会占用一个临时端口并拉起子进程，只适合本地或专门的 CI job。

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts/check-all.ps1

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts/check-all.ps1 -SkipRust

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts/check-all.ps1 -SkipFrontend -Fix

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts/check-all.ps1 -WithE2E
#>
[CmdletBinding()]
param(
    [switch]$SkipFrontend,
    [switch]$SkipBackend,
    [switch]$SkipRust,
    [switch]$Fix,
    [switch]$WithE2E
)

# Windows PowerShell 5.1 会把 native stderr 当错误；这里统一自行检查 exit code。
$ErrorActionPreference = 'Continue'
$PSNativeCommandUseErrorActionPreference = $false
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)

$root = Split-Path -Parent $PSScriptRoot
# 构建缓存就近到仓库内 I: 盘（与 dev.ps1 / smoke-sidecar.ps1 一致，不写系统盘）。
. (Join-Path $PSScriptRoot 'cache-env.ps1')
Enable-WorkspaceCaches -Root $root
$frontendDir = Join-Path $root 'apps\desktop'
$backendDir = Join-Path $root 'services\core'
$rustDir = Join-Path $frontendDir 'src-tauri'

$script:Results = [System.Collections.Generic.List[object]]::new()

function Add-Result {
    param(
        [Parameter(Mandatory)][string]$Name,
        [Parameter(Mandatory)][string]$Status,
        [double]$Seconds = 0,
        [string]$Detail = ''
    )
    $script:Results.Add([pscustomobject]@{
            Name    = $Name
            Status  = $Status
            Seconds = $Seconds
            Detail  = $Detail
        })
}

function Invoke-Gate {
    param(
        [Parameter(Mandatory)][string]$Name,
        [Parameter(Mandatory)][string]$WorkDir,
        [Parameter(Mandatory)][string[]]$Command
    )

    Write-Host "`n--- $Name ---" -ForegroundColor Cyan
    Write-Host ("> " + ($Command -join ' ')) -ForegroundColor DarkGray

    $stopwatch = [System.Diagnostics.Stopwatch]::StartNew()
    $exitCode = 1
    Push-Location -LiteralPath $WorkDir
    try {
        $program = $Command[0]
        $programArgs = @()
        if ($Command.Count -gt 1) {
            $programArgs = $Command[1..($Command.Count - 1)]
        }
        & $program @programArgs
        $exitCode = $LASTEXITCODE
    }
    catch {
        Write-Host "无法执行：$($_.Exception.Message)" -ForegroundColor Red
        $exitCode = 1
    }
    finally {
        Pop-Location
        $stopwatch.Stop()
    }

    if ($exitCode -eq 0) {
        Add-Result -Name $Name -Status 'PASS' -Seconds $stopwatch.Elapsed.TotalSeconds
    }
    else {
        Add-Result -Name $Name -Status 'FAIL' -Seconds $stopwatch.Elapsed.TotalSeconds -Detail "exit $exitCode"
    }
}

function Test-ToolPreflight {
    param(
        [Parameter(Mandatory)][string]$Section,
        [Parameter(Mandatory)][string[]]$Tools
    )

    foreach ($tool in $Tools) {
        if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
            Add-Result -Name "$Section preflight" -Status 'FAIL' `
                -Detail "缺少命令 $tool，请先安装对应工具链"
            return $false
        }
    }
    return $true
}

#: `prettier --check .` 从 apps/desktop 跑；跑过 tauri dev 后出现的 GUI 缓存目录
#: 必须被 .prettierignore 排除，否则未跟踪的缓存文件会让格式检查假红（T1-6）。
$script:RequiredPrettierIgnores = @('.webview2/', '.cache/')

function Test-PrettierIgnore {
    $ignorePath = Join-Path $frontendDir '.prettierignore'
    $gateName = '前端 Prettier 格式检查'
    if (-not (Test-Path -LiteralPath $ignorePath)) {
        Add-Result -Name $gateName -Status 'FAIL' `
            -Detail "缺少 $ignorePath；门禁会因 GUI 缓存目录假红"
        return $false
    }
    $lines = @(Get-Content -LiteralPath $ignorePath | ForEach-Object { $_.Trim() })
    $missing = @($script:RequiredPrettierIgnores | Where-Object { $lines -notcontains $_ })
    if ($missing.Count -gt 0) {
        Add-Result -Name $gateName -Status 'FAIL' `
            -Detail ("apps/desktop/.prettierignore 缺少 {0}；门禁会因 GUI 缓存目录假红" -f ($missing -join '、'))
        return $false
    }
    return $true
}

function Invoke-FrontendGates {
    if ($SkipFrontend) {
        Add-Result -Name '前端（-SkipFrontend）' -Status 'SKIP'
        return
    }
    if (-not (Test-ToolPreflight -Section '前端' -Tools @('npm', 'npx'))) {
        return
    }
    if (-not (Test-Path -LiteralPath (Join-Path $frontendDir 'node_modules'))) {
        Add-Result -Name '前端 preflight' -Status 'FAIL' `
            -Detail '缺少 apps/desktop/node_modules，请先在 apps/desktop 运行 npm ci'
        return
    }

    Invoke-Gate -Name '前端 ESLint' -WorkDir $frontendDir -Command @('npm', 'run', 'lint')
    if (Test-PrettierIgnore) {
        Invoke-Gate -Name '前端 Prettier 格式检查' -WorkDir $frontendDir -Command @('npm', 'run', 'format:check')
    }
    Invoke-Gate -Name '前端 TypeScript（tsc --noEmit）' -WorkDir $frontendDir `
        -Command @('npx', '--no-install', 'tsc', '--noEmit')
    Invoke-Gate -Name '前端 单元测试（vitest）' -WorkDir $frontendDir -Command @('npm', 'test')
    Invoke-Gate -Name '前端 构建（vite build）' -WorkDir $frontendDir `
        -Command @('npx', '--no-install', 'vite', 'build')
}

function Invoke-BackendGates {
    if ($SkipBackend) {
        Add-Result -Name '后端（-SkipBackend）' -Status 'SKIP'
        return
    }
    if (-not (Test-ToolPreflight -Section '后端' -Tools @('uv'))) {
        return
    }

    if ($Fix) {
        Write-Host "`n提示：-Fix 仅自动修 ruff lint/format，不会自动修改 mypy 类型问题。" -ForegroundColor Yellow
        $ruffCheck = @('uv', 'run', 'ruff', 'check', '--fix', '.')
        $ruffFormat = @('uv', 'run', 'ruff', 'format', '.')
    }
    else {
        $ruffCheck = @('uv', 'run', 'ruff', 'check', '.')
        $ruffFormat = @('uv', 'run', 'ruff', 'format', '--check', '.')
    }

    Invoke-Gate -Name '后端 Ruff lint' -WorkDir $backendDir -Command $ruffCheck
    Invoke-Gate -Name '后端 Ruff format' -WorkDir $backendDir -Command $ruffFormat
    Invoke-Gate -Name '后端 Mypy' -WorkDir $backendDir -Command @('uv', 'run', 'mypy', '.')
    Invoke-Gate -Name '后端 Pytest' -WorkDir $backendDir -Command @('uv', 'run', 'pytest', '-q')
}

function Invoke-RustGates {
    if ($SkipRust) {
        Add-Result -Name 'Rust（-SkipRust）' -Status 'SKIP'
        return
    }
    if (-not (Test-ToolPreflight -Section 'Rust' -Tools @('cargo'))) {
        return
    }

    Invoke-Gate -Name 'Rust cargo fmt' -WorkDir $rustDir -Command @('cargo', 'fmt', '--check')
    Invoke-Gate -Name 'Rust cargo clippy' -WorkDir $rustDir `
        -Command @('cargo', 'clippy', '--all-targets', '--', '-D', 'warnings')
    Invoke-Gate -Name 'Rust cargo test' -WorkDir $rustDir -Command @('cargo', 'test', '--all-targets')
}

function Invoke-E2EGates {
    if (-not $WithE2E) {
        Add-Result -Name 'E2E 端到端（默认跳过，-WithE2E 开启）' -Status 'SKIP'
        return
    }
    if (-not (Test-ToolPreflight -Section 'E2E' -Tools @('uv', 'node', 'powershell'))) {
        return
    }

    $e2eScript = Join-Path $PSScriptRoot 'e2e-chat.ps1'
    if (-not (Test-Path -LiteralPath $e2eScript)) {
        Add-Result -Name 'E2E preflight' -Status 'FAIL' -Detail "找不到 $e2eScript"
        return
    }
    # 单独进程运行：E2E 自己管 uvicorn 生命周期，失败也要确保收尾。
    Invoke-Gate -Name 'E2E 聊天链路（真实 uvicorn + 前端 WS 客户端）' -WorkDir $root `
        -Command @('powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $e2eScript)
}

$total = [System.Diagnostics.Stopwatch]::StartNew()

Write-Host '===== 聆心全量门禁 =====' -ForegroundColor Cyan
Write-Host "仓库根：$root"
Write-Host ('执行范围：前端 {0} / 后端 {1} / Rust {2} / E2E {3} / Fix {4}' -f `
        $(if ($SkipFrontend) { '跳过' } else { '运行' }),
    $(if ($SkipBackend) { '跳过' } else { '运行' }),
    $(if ($SkipRust) { '跳过' } else { '运行' }),
    $(if ($WithE2E) { '运行' } else { '跳过' }),
    $(if ($Fix) { '开启' } else { '关闭' }))

Invoke-FrontendGates
Invoke-BackendGates
Invoke-RustGates
Invoke-E2EGates

$total.Stop()

Write-Host "`n===== 门禁汇总 =====" -ForegroundColor Cyan
foreach ($result in $script:Results) {
    switch ($result.Status) {
        'PASS' {
            $color = 'Green'
            $tag = '[PASS]'
        }
        'SKIP' {
            $color = 'Yellow'
            $tag = '[SKIP]'
        }
        default {
            $color = 'Red'
            $tag = '[FAIL]'
        }
    }
    $detail = if ($result.Detail) { " - $($result.Detail)" } else { '' }
    Write-Host ('{0} {1} ({2:N1}s){3}' -f $tag, $result.Name, $result.Seconds, $detail) -ForegroundColor $color
}

$failed = @($script:Results | Where-Object { $_.Status -eq 'FAIL' })
if ($failed.Count -gt 0) {
    Write-Host "`n失败 $($failed.Count) 项：$($failed.Name -join '、')" -ForegroundColor Red
    Write-Host ('总耗时：{0:N1}s' -f $total.Elapsed.TotalSeconds)
    exit 1
}

Write-Host "`n全部检查通过。总耗时：$('{0:N1}' -f $total.Elapsed.TotalSeconds)s" -ForegroundColor Green
exit 0
