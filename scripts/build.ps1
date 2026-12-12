#Requires -Version 5.1
<#
.SYNOPSIS
  打包占位：未来通过 Tauri bundler + PyInstaller 产出 Windows 安装包。

.DESCRIPTION
  任务 I3 只定义打包骨架，不实现真实打包。
  本脚本不会执行任何构建，会直接以「未实现」失败退出，
  避免产出半成品、误导使用者的错误安装包。
  计划步骤与待决问题见 docs/可运行构建.md §2。

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts/build.ps1
#>
[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'

Write-Host '聆心打包脚本（占位，未实现）' -ForegroundColor Yellow
Write-Host ''
Write-Host 'TODO（实现时按顺序补全，详见 docs/可运行构建.md §2.1）：'
Write-Host '  1. cd apps/desktop; npm run build            # 产出前端 dist/'
Write-Host '  2. PyInstaller 冻结 services/core 为 sidecar 可执行文件'
Write-Host '  3. 按 Tauri externalBin 约定放置产物并更新 tauri.conf.json'
Write-Host '  4. npm run tauri build                       # 产出 MSI/NSIS'
Write-Host '  5. 干净环境安装冒烟：/healthz 与主链路'
Write-Host ''

throw '未实现：scripts/build.ps1 只是打包骨架，不产出任何安装包（见 docs/可运行构建.md §2）。'
