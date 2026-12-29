<#
.SYNOPSIS
    One-click Windows 11 developer installer for Do-more Designer 2.11.2 & BRX PLC MCP Server (V5.1).
.DESCRIPTION
    1. Verifies Python 3.11+ on Windows 11 (rejecting Microsoft Store alias stubs)
    2. Creates an isolated .venv and installs domore-designer-brx-mcp
    3. Extracts/verifies all 7 Do-more 2.11.2 Knowledge Bases
    4. Runs domore-mcp-verify & domore-mcp-doctor
    5. Optionally merges Antigravity ~/.gemini/config/mcp_config.json (UTF-8 no BOM) under 'domore-designer-brx'
#>
param(
    [string]$PlcIp = "",
    [switch]$ConfigureAntigravity,
    [switch]$UseHttpBridge
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $RepoRoot

Write-Host "=== Do-more Designer 2.11.2 & BRX PLC MCP Server (V5.1) - Windows 11 Installer ===" -ForegroundColor Cyan

$PythonExe = $null
foreach ($cand in @("py.exe", "python.exe", "python3.exe")) {
    $cmd = Get-Command $cand -ErrorAction SilentlyContinue
    if (-not $cmd) { continue }
    try {
        if ($cand -eq "py.exe") {
            $resolved = & $cmd.Source -3 -c "import sys; print(sys.executable)" 2>$null
        } else {
            $resolved = $cmd.Source
        }
        if ($resolved -and ($resolved.ToLower() -notlike "*\microsoft\windowsapps\*")) {
            $ver = & $resolved -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')" 2>$null
            if ($ver -match "^3\.(\d+)" -and [int]$Matches[1] -ge 11) {
                $PythonExe = $resolved.Trim()
                Write-Host "[OK] Found Python $ver ($PythonExe)" -ForegroundColor Green
                break
            }
        }
    } catch {}
}
if (-not $PythonExe) {
    throw "Python 3.11+ not found. Double-click DoMore-Designer-2.11.x-MCP-InstallerV5.1.cmd to auto-install Python 3.12."
}

$VenvDir = Join-Path $RepoRoot ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    Write-Host "[*] Creating virtual environment at $VenvDir ..." -ForegroundColor Yellow
    & $PythonExe -m venv $VenvDir
}

Write-Host "[*] Upgrading pip and installing domore-designer-brx-mcp..." -ForegroundColor Yellow
& $VenvPython -m pip install --upgrade pip
& $VenvPython -m pip install -e "."

Write-Host "[*] Extracting/verifying all 7 Do-more 2.11.2 Knowledge Bases..." -ForegroundColor Yellow
& $VenvPython scripts\extract_domore_kb.py

Write-Host "`n[*] Running domore-mcp-verify & domore-mcp-doctor..." -ForegroundColor Cyan
& $VenvPython -m domore_designer_mcp.installer_verify
& $VenvPython -m domore_designer_mcp.doctor

if ($ConfigureAntigravity) {
    $AgyCfgPath = Join-Path $env:USERPROFILE ".gemini\config\mcp_config.json"
    $MergeArgs = @(
        "-m", "domore_designer_mcp.installer_verify",
        "--merge-client-config", $AgyCfgPath,
        "--server-name", "domore-designer-brx",
        "--python-exe", $VenvPython
    )
    if ($UseHttpBridge) {
        $MergeArgs += @("--http-url", "http://127.0.0.1:8765/mcp")
    } else {
        if ($PlcIp -ne "") { $MergeArgs += @("--plc-ip", $PlcIp) }
    }
    & $VenvPython @MergeArgs | Out-Null
    Write-Host "`n[OK] Updated Antigravity MCP config at: $AgyCfgPath (server='domore-designer-brx')" -ForegroundColor Green
}

Write-Host "`n=== Installation Complete ===" -ForegroundColor Green
