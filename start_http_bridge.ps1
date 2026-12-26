<#
.SYNOPSIS
    Launch the Do-more Designer 2.11.1 MCP Server as a local Streamable HTTP bridge on Windows 11.
.DESCRIPTION
    Use this script (Run as Administrator) if Do-more Designer 2.11.1 runs elevated on your PC.
    Windows 11 UIPI blocks an unelevated MCP stdio server from controlling an elevated DmDesigner.exe.
    Running this bridge elevated on http://127.0.0.1:8765/mcp allows an unelevated AI client
    (Antigravity, etc.) to safely drive Do-more Designer 2.11.1 over localhost Streamable HTTP.
#>
param(
    [string]$HostAddr = "127.0.0.1",
    [int]$Port = 8765,
    [string]$PlcIp = "",
    [switch]$ReadOnly
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"

if (-not (Test-Path $VenvPython)) {
    throw "Virtual environment not found at $VenvPython. Run .\install_windows.ps1 first."
}

$IsAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator
)
if ($IsAdmin) {
    Write-Host "[OK] Running ELEVATED (Administrator) - full UIPI access to elevated DmDesigner.exe." -ForegroundColor Green
} else {
    Write-Warning "Not running as Administrator. If DmDesigner.exe runs elevated, relaunch this script As Administrator."
}

$ArgsList = @(
    "-m", "domore_designer_mcp.server",
    "--transport", "streamable-http",
    "--host", $HostAddr,
    "--port", "$Port"
)
if ($PlcIp -ne "") { $ArgsList += @("--plc-ip", $PlcIp) }
if ($ReadOnly) { $ArgsList += "--read-only" }

Write-Host "[*] Starting Streamable HTTP MCP endpoint at http://${HostAddr}:${Port}/mcp" -ForegroundColor Cyan
& $VenvPython @ArgsList
