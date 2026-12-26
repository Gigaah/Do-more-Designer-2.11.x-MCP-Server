<#
.SYNOPSIS
    One-click Windows 11 installer for Do-more Designer 2.11.x & BRX PLC MCP Server.
.DESCRIPTION
    1. Verifies Python 3.10+ on Windows 11
    2. Creates an isolated .venv and installs domore-designer-mcp (with pywinauto, pywin32, mcp, pillow)
    3. Optionally installs OPC UA support (asyncua) for Do-more 2.11.x BX-P-OPCUA POM
    4. Runs domore-mcp-doctor to auto-detect Do-more Designer 2.11.x and check UIPI elevation
    5. Optionally writes Antigravity's ~/.gemini/config/mcp_config.json
.EXAMPLE
    .\install_windows.ps1 -PlcIp "192.168.1.100" -WithOpcUa -ConfigureAntigravity
#>
param(
    [string]$PlcIp = "",
    [switch]$WithOpcUa,
    [switch]$ConfigureAntigravity,
    [switch]$UseHttpBridge
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $RepoRoot

Write-Host "=== Do-more Designer 2.11.x & BRX PLC MCP Server - Windows 11 Installer ===" -ForegroundColor Cyan

# 1. Locate Python 3.10+ (rejecting Windows 11 Microsoft Store alias stubs)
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
            if ($ver -match "^3\.(\d+)" -and [int]$Matches[1] -ge 10) {
                $PythonExe = $resolved.Trim()
                Write-Host "[OK] Found Python $ver ($PythonExe)" -ForegroundColor Green
                break
            }
        }
    } catch {}
}
if (-not $PythonExe) {
    throw "Python 3.10+ not found. Double-click INSTALL.bat (or DoMore-Designer-2.11.x-MCP-Installer.cmd) to auto-install Python 3.12 automatically."
}

# 2. Create virtual environment
$VenvDir = Join-Path $RepoRoot ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    Write-Host "[*] Creating virtual environment at $VenvDir ..." -ForegroundColor Yellow
    & $PythonExe -m venv $VenvDir
}

# 3. Install package & Windows 11 dependencies
Write-Host "[*] Upgrading pip and installing domore-designer-mcp..." -ForegroundColor Yellow
& $VenvPython -m pip install --upgrade pip
if ($WithOpcUa) {
    & $VenvPython -m pip install -e ".[opcua]"
} else {
    & $VenvPython -m pip install -e "."
}

# 4. Run Windows 11 verification & diagnostics
Write-Host "`n[*] Running domore-mcp-verify & domore-mcp-doctor..." -ForegroundColor Cyan
$VerifyArgs = @("-m", "domore_designer_mcp.installer_verify")
if ($PlcIp -ne "") { $VerifyArgs += @("--plc-ip", $PlcIp) }
if ($WithOpcUa) { $VerifyArgs += "--expect-opcua" }
& $VenvPython @VerifyArgs

$DoctorArgs = @("-m", "domore_designer_mcp.doctor", "--print-configs")
if ($PlcIp -ne "") { $DoctorArgs += @("--plc-ip", $PlcIp) }
if ($UseHttpBridge) { $DoctorArgs += @("--http-url", "http://127.0.0.1:8765/mcp") }
& $VenvPython @DoctorArgs

# 5. Optional: auto-configure Antigravity ~/.gemini/config/mcp_config.json (PS 5.1 safe, UTF-8 no BOM)
if ($ConfigureAntigravity) {
    $AgyCfgPath = Join-Path $env:USERPROFILE ".gemini\config\mcp_config.json"
    $MergeArgs = @(
        "-m", "domore_designer_mcp.installer_verify",
        "--merge-client-config", $AgyCfgPath,
        "--python-exe", $VenvPython
    )
    if ($UseHttpBridge) {
        $MergeArgs += @("--http-url", "http://127.0.0.1:8765/mcp")
    } elseif ($PlcIp -ne "") {
        $MergeArgs += @("--plc-ip", $PlcIp)
    }
    & $VenvPython @MergeArgs | Out-Null
    Write-Host "`n[OK] Updated Antigravity MCP config at: $AgyCfgPath" -ForegroundColor Green
}

Write-Host "`n=== Installation Complete ===" -ForegroundColor Green
Write-Host "Next steps:"
Write-Host "  1. Standard mode (DmDesigner unelevated): Restart Antigravity / Claude Desktop."
Write-Host "  2. Elevated mode (if DmDesigner runs As Administrator): Run .\start_http_bridge.ps1 as Administrator"
Write-Host "     and configure Antigravity with url: http://127.0.0.1:8765/mcp"
Write-Host "  3. Optional UI calibration: open Do-more Designer 2.11.x and run:"
Write-Host "     `"$VenvPython`" -m domore_designer_mcp.doctor --calibrate"
