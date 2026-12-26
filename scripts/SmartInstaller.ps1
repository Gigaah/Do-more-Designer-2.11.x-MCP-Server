<#
.SYNOPSIS
    Windows 11 Installer for Do-more Designer 2.11.x & BRX PLC MCP Server.
.DESCRIPTION
    6-stage interactive installer compatible with stock Windows 11 PowerShell 5.1 and PowerShell 7+.
    Shows dependency checks and stages upfront, verifies Windows 11 and Do-more Designer 2.11.x
    (PE version + companion tools + UIPI RUNASADMIN flags), automatically acquires missing
    prerequisites (VC++ Runtime and Python 3.12 via winget or direct official HTTPS fallback) with
    explicit user permission, installs the isolated environment, safely merges AI client MCP configs,
    creates Start Menu shortcuts, and runs a live end-to-end MCP self-test scorecard.
#>
[CmdletBinding()]
param(
    [string]$SourceRoot = "",
    [string]$InstallDir = "",
    [string]$PlcIp = "",
    [switch]$SkipOpcUa,
    [switch]$Unattended
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

# Ensure TLS 1.2 for PowerShell 5.1 web downloads on Windows 11
try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
} catch {}

if (-not $SourceRoot -or -not (Test-Path $SourceRoot)) {
    $SourceRoot = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
}

$AutomationDirectUrl = "https://www.automationdirect.com/do-more/brx/software"
$PythonFallbackUrl   = "https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe"
$VcRedistFallbackUrl = "https://aka.ms/vs/17/release/vc_redist.x64.exe"

# Start transcript in temp folder first, then copy to final InstallDir at completion
$TempLogPath = Join-Path $env:TEMP ("DoMoreMCP_Install_" + (Get-Date -Format "yyyyMMdd_HHmmss") + ".log")
try { Start-Transcript -Path $TempLogPath -Force | Out-Null } catch {}

# ---------------------------------------------------------------------------
# Console UI Helpers
# ---------------------------------------------------------------------------

function Write-Banner {
    param([string]$Title)
    Write-Host ""
    Write-Host "========================================================================" -ForegroundColor Cyan
    Write-Host "  $Title" -ForegroundColor Cyan
    Write-Host "========================================================================" -ForegroundColor Cyan
}

function Write-Stage {
    param([int]$Number, [int]$Total, [string]$Name)
    Write-Host ""
    Write-Host "------------------------------------------------------------------------" -ForegroundColor DarkCyan
    Write-Host ("  STAGE {0}/{1}: {2}" -f $Number, $Total, $Name) -ForegroundColor White
    Write-Host "------------------------------------------------------------------------" -ForegroundColor DarkCyan
}

function Write-Ok   { param([string]$Msg) Write-Host "  [OK]   $Msg" -ForegroundColor Green }
function Write-Warn { param([string]$Msg) Write-Host "  [WARN] $Msg" -ForegroundColor Yellow }
function Write-Fail { param([string]$Msg) Write-Host "  [FAIL] $Msg" -ForegroundColor Red }
function Write-Info { param([string]$Msg) Write-Host "  [*]    $Msg" -ForegroundColor Gray }

function Ask-YesNo {
    param(
        [string]$Prompt,
        [bool]$DefaultYes = $true
    )
    if ($Unattended) { return $DefaultYes }
    while ($true) {
        Write-Host "  $Prompt [" -NoNewline
        if ($DefaultYes) {
            Write-Host "Y" -ForegroundColor Green -NoNewline
            Write-Host "/n]: " -NoNewline
        } else {
            Write-Host "y/" -NoNewline
            Write-Host "N" -ForegroundColor Green -NoNewline
            Write-Host "]: " -NoNewline
        }
        $ans = Read-Host
        if ([string]::IsNullOrWhiteSpace($ans)) { return $DefaultYes }
        $norm = $ans.Trim().ToLower()
        if ($norm -in @("y", "yes")) { return $true }
        if ($norm -in @("n", "no"))  { return $false }
        Write-Host "  Please enter Y or N." -ForegroundColor Yellow
    }
}

function Ask-Value {
    param(
        [string]$Prompt,
        [string]$Default = "",
        [string]$Suffix = ""
    )
    if ($Unattended) { return $Default }
    if ($Default -ne "") {
        Write-Host "  $Prompt [" -NoNewline
        Write-Host $Default -ForegroundColor Green -NoNewline
        if ($Suffix -ne "") {
            Write-Host "] $Suffix`: " -NoNewline
        } else {
            Write-Host "]: " -NoNewline
        }
    } else {
        if ($Suffix -ne "") {
            Write-Host "  $Prompt $Suffix`: " -NoNewline
        } else {
            Write-Host "  $Prompt`: " -NoNewline
        }
    }
    $ans = Read-Host
    if ([string]::IsNullOrWhiteSpace($ans)) { return $Default }
    return $ans.Trim()
}

function Refresh-SessionPath {
    $machinePath = [Environment]::GetEnvironmentVariable("Path", "Machine")
    $userPath    = [Environment]::GetEnvironmentVariable("Path", "User")
    $combined = @()
    if ($machinePath) { $combined += $machinePath }
    if ($userPath)    { $combined += $userPath }
    $env:Path = ($combined -join ";")
}

function Test-IsAdmin {
    try {
        $id = [Security.Principal.WindowsIdentity]::GetCurrent()
        $pr = New-Object Security.Principal.WindowsPrincipal($id)
        return $pr.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    } catch {
        return $false
    }
}

# ---------------------------------------------------------------------------
# System, Do-more Designer 2.11.1, and Prerequisite Discovery Helpers
# ---------------------------------------------------------------------------

function Get-Windows11Info {
    $regPath = "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion"
    $props = Get-ItemProperty -Path $regPath -ErrorAction SilentlyContinue
    $buildNum = [Environment]::OSVersion.Version.Build
    if ($props -and $props.CurrentBuildNumber) {
        try { $buildNum = [int]$props.CurrentBuildNumber } catch {}
    }
    $displayVer = if ($props -and $props.DisplayVersion) { $props.DisplayVersion } else { "" }
    $ubr = if ($props -and $null -ne $props.UBR) { $props.UBR } else { 0 }
    $isWin11 = ($buildNum -ge 22000)
    $label = if ($isWin11) {
        "Windows 11 $displayVer (Build $buildNum.$ubr)"
    } elseif ($buildNum -ge 10240) {
        "Windows 10 $displayVer (Build $buildNum.$ubr)"
    } else {
        "Windows (Build $buildNum)"
    }
    return @{
        IsWindows11 = $isWin11
        Build       = $buildNum
        Label       = $label.Trim()
        Is64Bit     = [Environment]::Is64BitOperatingSystem
        Arch        = $env:PROCESSOR_ARCHITECTURE
        PSVersion   = $PSVersionTable.PSVersion.ToString()
    }
}

function Get-ExeVersionString {
    param([string]$ExePath)
    if (-not (Test-Path $ExePath)) { return $null }
    try {
        $vi = [System.Diagnostics.FileVersionInfo]::GetVersionInfo($ExePath)
        if ($vi.FileVersion -and $vi.FileVersion.Trim() -ne "") {
            return $vi.FileVersion.Trim()
        }
        if ($vi.ProductVersion -and $vi.ProductVersion.Trim() -ne "") {
            return $vi.ProductVersion.Trim()
        }
        return ("{0}.{1}.{2}.{3}" -f $vi.FileMajorPart, $vi.FileMinorPart, $vi.FileBuildPart, $vi.FilePrivatePart)
    } catch {
        return $null
    }
}

function Test-RunAsAdminLayer {
    param([string]$ExePath)
    if (-not $ExePath) { return $false }
    $norm = $ExePath.ToLower()
    $keys = @(
        "HKCU:\Software\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Layers",
        "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Layers"
    )
    foreach ($k in $keys) {
        if (Test-Path $k) {
            try {
                $item = Get-ItemProperty -Path $k -ErrorAction SilentlyContinue
                foreach ($p in $item.PSObject.Properties) {
                    if ($p.Name.ToLower() -eq $norm -and ($p.Value -as [string]) -match "RUNASADMIN") {
                        return $true
                    }
                }
            } catch {}
        }
    }
    return $false
}

function Find-DoMoreDesigner {
    param([string]$CustomExePath = "")
    $candidates = New-Object System.Collections.Generic.List[string]
    if ($CustomExePath -and (Test-Path $CustomExePath)) {
        $candidates.Add($CustomExePath)
    }

    # 1. Standard 2.11 locations first
    $stdPaths = @(
        "C:\Do-more\Designer2_11\Bin\DmDesigner.exe",
        "C:\Program Files (x86)\Do-more\Designer2_11\Bin\DmDesigner.exe",
        "C:\Program Files\Do-more\Designer2_11\Bin\DmDesigner.exe",
        "C:\Program Files (x86)\AutomationDirect\Do-more\Designer2_11\Bin\DmDesigner.exe",
        "C:\Program Files\AutomationDirect\Do-more\Designer2_11\Bin\DmDesigner.exe"
    )
    foreach ($p in $stdPaths) {
        if (Test-Path $p) { $candidates.Add($p) }
    }

    # 2. Registry shell association & Uninstall keys
    $regShellKeys = @(
        "Registry::HKEY_CLASSES_ROOT\dmd_auto_file\shell\open\command",
        "Registry::HKEY_CLASSES_ROOT\Applications\DmDesigner.exe\shell\open\command",
        "HKCU:\Software\Classes\dmd_auto_file\shell\open\command"
    )
    foreach ($rk in $regShellKeys) {
        if (Test-Path $rk) {
            try {
                $cmd = (Get-ItemProperty -Path $rk -ErrorAction SilentlyContinue).'(default)'
                if ($cmd -match '([A-Za-z]:\\[^"]+?DmDesigner\.exe)') {
                    if (Test-Path $Matches[1]) { $candidates.Add($Matches[1]) }
                }
            } catch {}
        }
    }
    $uninstallRoots = @(
        "HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
        "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
        "HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
    )
    foreach ($ur in $uninstallRoots) {
        if (Test-Path $ur) {
            Get-ChildItem -Path $ur -ErrorAction SilentlyContinue | ForEach-Object {
                try {
                    $props = Get-ItemProperty -Path $_.PSPath -ErrorAction SilentlyContinue
                    if ($props.DisplayName -and $props.DisplayName -match "Do-more") {
                        if ($props.InstallLocation) {
                            foreach ($sub in @("Bin\DmDesigner.exe", "DmDesigner.exe")) {
                                $full = Join-Path $props.InstallLocation $sub
                                if (Test-Path $full) { $candidates.Add($full) }
                            }
                        }
                    }
                } catch {}
            }
        }
    }

    # 3. Glob any Designer2_* installs
    foreach ($base in @("C:\Do-more", "C:\Program Files (x86)\Do-more", "C:\Program Files\Do-more")) {
        if (Test-Path $base) {
            Get-ChildItem -Path $base -Directory -Filter "Designer*" -ErrorAction SilentlyContinue | ForEach-Object {
                $exe = Join-Path $_.FullName "Bin\DmDesigner.exe"
                if (Test-Path $exe) { $candidates.Add($exe) }
            }
        }
    }

    # Deduplicate and pick best match (exact 2.11.1 > 2.11.x > newest)
    $unique = @()
    $seen = @{}
    foreach ($c in $candidates) {
        $k = $c.ToLower()
        if (-not $seen.ContainsKey($k)) {
            $seen[$k] = $true
            $unique += $c
        }
    }

    $bestExe = $null
    $bestVer = $null
    $bestTier = -1

    foreach ($exe in $unique) {
        $ver = Get-ExeVersionString -ExePath $exe
        $tier = 0
        if ($CustomExePath -and $exe.ToLower() -eq $CustomExePath.ToLower()) {
            $tier = 4
        } elseif ($ver -and $ver -match "^2\.11\.1(\.|$)") {
            $tier = 3
        } elseif ($ver -and $ver -match "^2\.11(\.|$)") {
            $tier = 2
        } elseif ($exe -match "Designer2_11") {
            $tier = 1
        }
        if ($tier -gt $bestTier) {
            $bestTier = $tier
            $bestExe = $exe
            $bestVer = $ver
        }
    }

    $binDir = if ($bestExe) { Split-Path -Parent $bestExe } else { $null }
    $publicDir = "C:\Users\Public\Documents\Do-more\Designer2_11"
    if (-not (Test-Path $publicDir) -and $bestExe) {
        $altPub = Split-Path -Parent $binDir
        if (Test-Path $altPub) { $publicDir = $altPub }
    }
    $iniPath = $null
    $iniCands = @(
        (Join-Path $publicDir "Bin\DmDesigner2_11.ini"),
        (Join-Path $publicDir "DmDesigner2_11.ini"),
        (Join-Path $publicDir "Bin\DmDesigner.ini")
    )
    if ($binDir) {
        $iniCands += (Join-Path $binDir "DmDesigner2_11.ini")
        $iniCands += (Join-Path $binDir "DmDesigner.ini")
    }
    if ($env:ProgramData) {
        $iniCands += (Join-Path $env:ProgramData "Do-more\Designer2_11\Bin\DmDesigner2_11.ini")
        $iniCands += (Join-Path $env:ProgramData "Do-more\Designer2_11\DmDesigner2_11.ini")
    }
    if ($env:APPDATA) {
        $iniCands += (Join-Path $env:APPDATA "Do-more\Designer2_11\Bin\DmDesigner2_11.ini")
        $iniCands += (Join-Path $env:APPDATA "Do-more\Designer2_11\DmDesigner2_11.ini")
    }
    if ($env:LOCALAPPDATA) {
        $iniCands += (Join-Path $env:LOCALAPPDATA "Do-more\Designer2_11\Bin\DmDesigner2_11.ini")
        $iniCands += (Join-Path $env:LOCALAPPDATA "Do-more\Designer2_11\DmDesigner2_11.ini")
        $iniCands += (Join-Path $env:LOCALAPPDATA "VirtualStore\Program Files (x86)\Do-more\Designer2_11\Bin\DmDesigner2_11.ini")
        $iniCands += (Join-Path $env:LOCALAPPDATA "VirtualStore\Windows\DmDesigner2_11.ini")
    }
    if ($env:WINDIR) {
        $iniCands += (Join-Path $env:WINDIR "DmDesigner2_11.ini")
    }
    foreach ($candIni in $iniCands) {
        if ($candIni -and (Test-Path $candIni)) { $iniPath = $candIni; break }
    }

    $companions = @{}
    if ($binDir) {
        foreach ($tool in @("DmSim.exe", "NetEdit3.exe", "DMLoader.exe", "DmLogger.exe")) {
            $tp = Join-Path $binDir $tool
            $foundTool = (Test-Path $tp)
            if (-not $foundTool -and $tool -eq "NetEdit3.exe") {
                foreach ($hapDir in @(
                    "C:\Program Files (x86)\HAPTools",
                    "C:\Program Files\HAPTools",
                    "C:\HAPTools"
                )) {
                    if ((Test-Path (Join-Path $hapDir "NetEdit3.exe")) -or (Test-Path (Join-Path $hapDir "NetEdit.exe"))) {
                        $foundTool = $true
                        break
                    }
                }
            }
            $companions[$tool] = $foundTool
        }
    }

    return @{
        Found            = ($null -ne $bestExe)
        ExePath          = $bestExe
        Version          = $bestVer
        IsExact2111      = ($null -ne $bestVer -and $bestVer -match "^2\.11\.1(\.|$)")
        Is211Family      = ($null -ne $bestVer -and $bestVer -match "^2\.11(\.|$)")
        BinDir           = $binDir
        PublicDir        = $(if (Test-Path $publicDir) { $publicDir } else { $null })
        IniPath          = $iniPath
        Companions       = $companions
        RunAsAdminLayer  = (Test-RunAsAdminLayer -ExePath $bestExe)
        AllDetected      = $unique
    }
}

function Find-RealPython {
    # Discovers a genuine Python 3.10+ interpreter, rejecting Windows 11 Microsoft Store aliases!
    $candidates = New-Object System.Collections.Generic.List[string]

    # 1. Try py launcher (use Continue EAP locally so missing minor versions don't pollute transcript)
    $pyLauncher = Get-Command "py.exe" -ErrorAction SilentlyContinue
    if ($pyLauncher) {
        $prevEap = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        try {
            foreach ($verTag in @("-3.12", "-3.11", "-3.13", "-3.10", "-3")) {
                $out = & $pyLauncher.Source $verTag -c "import sys; print(sys.executable)" 2>$null
                if ($LASTEXITCODE -eq 0 -and $out -and (Test-Path $out.Trim())) {
                    $candidates.Add($out.Trim())
                }
            }
        } catch {} finally {
            $ErrorActionPreference = $prevEap
        }
    }

    # 2. Commands on PATH
    foreach ($cmdName in @("python.exe", "python3.exe")) {
        Get-Command $cmdName -All -ErrorAction SilentlyContinue | ForEach-Object {
            if ($_.Source) { $candidates.Add($_.Source) }
        }
    }

    # 3. Standard Windows user & system install folders
    $globs = @(
        "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe",
        "C:\Python3*\python.exe",
        "C:\Program Files\Python3*\python.exe"
    )
    foreach ($g in $globs) {
        Get-Item -Path $g -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | ForEach-Object {
            $candidates.Add($_.FullName)
        }
    }

    $seen = @{}
    foreach ($exe in $candidates) {
        $norm = $exe.ToLower()
        if ($seen.ContainsKey($norm)) { continue }
        $seen[$norm] = $true

        # Reject Windows 11 Microsoft Store AppExecutionAlias stubs!
        if ($norm -like "*\microsoft\windowsapps\*") { continue }
        if (-not (Test-Path $exe)) { continue }

        try {
            $probe = & $exe -c "import sys, venv; print(f'{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}')" 2>$null
            if ($LASTEXITCODE -eq 0 -and $probe -match "^(\d+)\.(\d+)\.(\d+)") {
                $maj = [int]$Matches[1]
                $min = [int]$Matches[2]
                if ($maj -eq 3 -and $min -ge 10) {
                    return @{
                        Found   = $true
                        ExePath = $exe
                        Version = $probe.Trim()
                    }
                }
            }
        } catch {}
    }

    return @{ Found = $false; ExePath = $null; Version = $null }
}

function Install-VcRedistAuto {
    Write-Info "Acquiring Microsoft Visual C++ 2015-2022 Redistributable (x64)..."
    $winget = Get-Command "winget.exe" -ErrorAction SilentlyContinue
    if ($winget) {
        Write-Info "Trying Windows 11 winget..."
        & $winget.Source install --id Microsoft.VCRedist.2015+.x64 -e --source winget --silent --accept-package-agreements --accept-source-agreements
        if ((Test-Path "$env:SystemRoot\System32\vcruntime140.dll")) {
            Write-Ok "Visual C++ Redistributable installed via winget."
            return $true
        }
    }
    Write-Info "Downloading official VC++ Redistributable from Microsoft (aka.ms)..."
    $tmpExe = Join-Path $env:TEMP "vc_redist.x64.exe"
    Invoke-WebRequest -Uri $VcRedistFallbackUrl -OutFile $tmpExe -UseBasicParsing
    Write-Info "Running Visual C++ installer (approve Windows UAC prompt if shown)..."
    $proc = Start-Process -FilePath $tmpExe -ArgumentList "/install", "/passive", "/norestart" -Wait -PassThru
    Remove-Item $tmpExe -Force -ErrorAction SilentlyContinue
    if (Test-Path "$env:SystemRoot\System32\vcruntime140.dll") {
        Write-Ok "Visual C++ Redistributable installed successfully (exit $($proc.ExitCode))."
        return $true
    }
    Write-Warn "Visual C++ installer finished with exit code $($proc.ExitCode); continuing."
    return $false
}

function Install-PythonAuto {
    Write-Info "Acquiring official Python 3.12 (64-bit)..."
    $winget = Get-Command "winget.exe" -ErrorAction SilentlyContinue
    if ($winget) {
        Write-Info "Installing Python 3.12 via Windows 11 winget (user scope - no reboot required)..."
        & $winget.Source install --id Python.Python.3.12 -e --source winget --scope user --accept-package-agreements --accept-source-agreements
        Refresh-SessionPath
        $check = Find-RealPython
        if ($check.Found) {
            Write-Ok "Python $($check.Version) installed via winget ($($check.ExePath))."
            return $check
        }
        Write-Warn "winget did not yield a ready Python 3.10+; falling back to direct official python.org installer."
    }

    $tmpPy = Join-Path $env:TEMP "python-3.12.8-amd64.exe"
    Write-Info "Downloading official Python 3.12.8 installer from python.org..."
    Invoke-WebRequest -Uri $PythonFallbackUrl -OutFile $tmpPy -UseBasicParsing
    Write-Info "Running Python 3.12.8 installer (adding to PATH and installing pip)..."
    $proc = Start-Process -FilePath $tmpPy -ArgumentList "/passive", "InstallAllUsers=0", "PrependPath=1", "Include_pip=1", "Include_launcher=1", "Include_test=0" -Wait -PassThru
    Remove-Item $tmpPy -Force -ErrorAction SilentlyContinue
    if ($proc.ExitCode -ne 0) {
        throw "Python 3.12 installer exited with code $($proc.ExitCode)."
    }
    Refresh-SessionPath
    $check = Find-RealPython
    if (-not $check.Found) {
        throw "Python 3.12 installed, but could not locate python.exe automatically. Close and re-run INSTALL.bat."
    }
    Write-Ok "Python $($check.Version) installed and verified at $($check.ExePath)."
    return $check
}

function New-WindowsShortcut {
    param(
        [string]$ShortcutPath,
        [string]$TargetPath,
        [string]$Arguments = "",
        [string]$WorkingDirectory = "",
        [string]$Description = "",
        [switch]$RunAsAdmin
    )
    $parent = Split-Path -Parent $ShortcutPath
    if (-not (Test-Path $parent)) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
    $ws = New-Object -ComObject WScript.Shell
    $sc = $ws.CreateShortcut($ShortcutPath)
    $sc.TargetPath = $TargetPath
    if ($Arguments)        { $sc.Arguments = $Arguments }
    if ($WorkingDirectory) { $sc.WorkingDirectory = $WorkingDirectory }
    if ($Description)      { $sc.Description = $Description }
    $sc.Save()

    if ($RunAsAdmin -and (Test-Path $ShortcutPath)) {
        # Set SLDF_RUNAS_USER flag (bit 5 of byte 21 in .lnk header) so double-clicking elevates cleanly
        $bytes = [System.IO.File]::ReadAllBytes($ShortcutPath)
        $bytes[21] = $bytes[21] -bor 0x20
        [System.IO.File]::WriteAllBytes($ShortcutPath, $bytes)
    }
}

# ===========================================================================
# STAGE 0: UPFRONT REQUIREMENTS & STAGES BRIEFING
# ===========================================================================

Clear-Host
Write-Banner "Do-more Designer 2.11.x & BRX PLC MCP Server - Installer V4.3"

Write-Host ""
Write-Host "  Welcome! This installer sets up everything needed for your AI" -ForegroundColor White
Write-Host "  assistant to directly configure, program, simulate, and troubleshoot" -ForegroundColor White
Write-Host "  AutomationDirect BRX PLCs using Do-more Designer 2.11.x on Windows 11." -ForegroundColor White
Write-Host ""
Write-Host "  Dependency Checks:" -ForegroundColor Yellow
Write-Host "    * Windows 11 (64-bit, Build 22000+)" -ForegroundColor Gray
Write-Host "    * Do-more Designer 2.11.x" -ForegroundColor Gray
Write-Host "    * Python 3.10+" -ForegroundColor Gray
Write-Host "    * Visual C++ Runtime" -ForegroundColor Gray
Write-Host "    * Internet access for Python packages (or local 'wheels\' folder)" -ForegroundColor Gray
Write-Host ""
Write-Host "  INSTALLATION STAGES:" -ForegroundColor Yellow
Write-Host "    [1/6] Verify Windows 11 OS build, 64-bit environment & connectivity" -ForegroundColor Gray
Write-Host "    [2/6] Detect & verify Do-more Designer 2.11.x, tools, INI & UIPI mode" -ForegroundColor Gray
Write-Host "    [3/6] Check & auto-acquire missing prerequisites (VC++ / Python 3.12)" -ForegroundColor Gray
Write-Host "    [4/6] Setup preferences (install path, PLC IP, OPC UA, AI clients)" -ForegroundColor Gray
Write-Host "    [5/6] Create isolated .venv, install packages & configure AI clients" -ForegroundColor Gray
Write-Host "    [6/6] Run live MCP handshake self-test & final readiness scorecard" -ForegroundColor Gray
Write-Host ""

if (-not (Ask-YesNo -Prompt "Ready to begin installation?" -DefaultYes $true)) {
    Write-Host "`n  Installation cancelled by user. No changes were made." -ForegroundColor Yellow
    try { Stop-Transcript | Out-Null } catch {}
    exit 0
}

# ===========================================================================
# STAGE 1: WINDOWS 11 & ENVIRONMENT VERIFICATION
# ===========================================================================

Write-Stage -Number 1 -Total 6 -Name "Windows 11 & System Verification"

$winInfo = Get-Windows11Info
if ($winInfo.IsWindows11) {
    Write-Ok "Operating System : $($winInfo.Label)"
} elseif ($winInfo.Build -ge 10240) {
    Write-Warn "Operating System : $($winInfo.Label) (Windows 11 Build 22000+ is recommended)"
    if (-not (Ask-YesNo -Prompt "Continue on Windows 10?" -DefaultYes $true)) {
        exit 1
    }
} else {
    Write-Fail "Unsupported OS   : $($winInfo.Label). Windows 11 is required."
    exit 1
}

if ($winInfo.Is64Bit) {
    Write-Ok "Architecture     : 64-bit ($($winInfo.Arch)) | PowerShell $($winInfo.PSVersion)"
} else {
    Write-Warn "32-bit OS detected ($($winInfo.Arch)); 64-bit Windows 11 is recommended."
}

$LocalWheelsDir = Join-Path $SourceRoot "wheels"
$UseOfflineWheels = (Test-Path $LocalWheelsDir) -and ((Get-ChildItem -Path $LocalWheelsDir -Filter "*.whl" -ErrorAction SilentlyContinue).Count -gt 0)
if ($UseOfflineWheels) {
    Write-Ok "Offline wheel cache detected at $LocalWheelsDir (air-gapped install ready)."
} else {
    $netOk = $false
    try {
        $resp = Invoke-WebRequest -Uri "https://pypi.org/simple/" -Method Head -TimeoutSec 8 -UseBasicParsing -ErrorAction Stop
        $netOk = ($resp.StatusCode -ge 200 -and $resp.StatusCode -lt 400)
    } catch {
        try {
            $netOk = (Test-NetConnection -ComputerName "pypi.org" -Port 443 -InformationLevel Quiet -WarningAction SilentlyContinue)
        } catch { $netOk = $false }
    }
    if ($netOk) {
        Write-Ok "Internet / PyPI  : Reachable (HTTPS 443)."
    } else {
        Write-Warn "Could not reach pypi.org right now. Package downloads require internet access or a 'wheels\' folder."
        if (-not (Ask-YesNo -Prompt "Continue anyway?" -DefaultYes $false)) {
            exit 1
        }
    }
}

# ===========================================================================
# STAGE 2: DO-MORE DESIGNER 2.11.x DETECTION & VERSION CHECK
# ===========================================================================

Write-Stage -Number 2 -Total 6 -Name "Do-more Designer 2.11.x Detection & Version Check"

function Show-DesignerDownloadInstructions {
    Write-Host ""
    Write-Host "  Opened: $AutomationDirectUrl" -ForegroundColor Cyan
    Write-Host "  Download instructions:" -ForegroundColor Yellow
    Write-Host "    1. Scroll ALL the way down to the bottom of that page." -ForegroundColor White
    Write-Host "    2. Click 'Download Do-More'." -ForegroundColor White
    Write-Host "    3. Scroll down to find and click 'Do-More Designer 2.11.x' to" -ForegroundColor White
    Write-Host "       download the specific or latest version, then install it." -ForegroundColor White
    Write-Host "    4. When finished, choose [3] below to re-scan, or [5] to abort." -ForegroundColor White
}

$designer = Find-DoMoreDesigner
$showStatus = $true
while ($true) {
    if ($showStatus) {
        if ($designer.Found) {
            if ($designer.Is211Family) {
                Write-Ok "Do-more Designer : v$($designer.Version) verified (2.11.x)"
                Write-Ok "Executable Path  : $($designer.ExePath)"
            } else {
                Write-Warn "Do-more Designer : v$($designer.Version) found at $($designer.ExePath) (expected: 2.11.x)"
                Write-Info "Do-more 2.11.x adds BX-P-OPCUA, ENCRYPT/DECRYPT, Sparkplug B, and .lnk shortcuts."
            }

            if ($designer.PublicDir) { Write-Ok "Public Documents : $($designer.PublicDir)" }
            if ($designer.IniPath)   { Write-Ok "INI Config File  : $($designer.IniPath)" }
            $compSummary = ($designer.Companions.GetEnumerator() | ForEach-Object {
                if ($_.Value) { "$($_.Key)=OK" } else { "$($_.Key)=Missing" }
            }) -join ", "
            Write-Info "Companion Tools  : $compSummary"

            if ($designer.RunAsAdminLayer) {
                Write-Warn "UIPI Notice      : DmDesigner.exe is configured with 'Run as administrator'!"
                Write-Info "We will recommend the Elevated HTTP Bridge mode in Stage 4 so AI UI clicks work seamlessly."
            } else {
                Write-Ok "UIPI Alignment   : Standard unelevated mode (no RUNASADMIN block detected)."
            }

            if ($designer.Is211Family -or $Unattended) { break }
        } else {
            Write-Warn "Do-more Designer 2.11.x (DmDesigner.exe) was NOT found in standard locations or Registry."
            if ($Unattended) { break }
        }
    }
    $showStatus = $false

    $defaultOpt = if ($designer.Found) { "1" } else { "2" }
    Write-Host ""
    if ($designer.Found) {
        Write-Host "  Options for Do-more Designer version:" -ForegroundColor Yellow
        $opt1Color = if ($defaultOpt -eq "1") { "Green" } else { "Gray" }
        Write-Host "    [1] Continue using detected version ($($designer.Version))" -ForegroundColor $opt1Color
    } else {
        Write-Host "  Options:" -ForegroundColor Yellow
        $opt1Color = if ($defaultOpt -eq "1") { "Green" } else { "Gray" }
        Write-Host "    [1] Continue installing MCP Server now (install Designer 2.11.x later)" -ForegroundColor $opt1Color
    }
    $opt2Color = if ($defaultOpt -eq "2") { "Green" } else { "Gray" }
    Write-Host "    [2] Open official AutomationDirect Do-more Designer 2.11.x download page" -ForegroundColor $opt2Color
    Write-Host "    [3] Re-scan for Do-more Designer 2.11.x" -ForegroundColor Gray
    Write-Host "    [4] Specify a different DmDesigner.exe path manually" -ForegroundColor Gray
    Write-Host "    [5] Abort Installation" -ForegroundColor Gray

    $choice = Ask-Value -Prompt "Choose [1/2/3/4/5]" -Default $defaultOpt -Suffix "(Enter for default)"
    if ($choice -eq "1") {
        break
    } elseif ($choice -eq "2") {
        Start-Process $AutomationDirectUrl
        Show-DesignerDownloadInstructions
        continue
    } elseif ($choice -eq "3") {
        Write-Info "Re-scanning for Do-more Designer 2.11.x..."
        $designer = Find-DoMoreDesigner
        $showStatus = $true
        continue
    } elseif ($choice -eq "4") {
        $custom = Ask-Value -Prompt "Full path to DmDesigner.exe"
        $designer = Find-DoMoreDesigner -CustomExePath $custom
        $showStatus = $true
        continue
    } elseif ($choice -eq "5") {
        Write-Host "`n  Installation aborted by user. No changes were made." -ForegroundColor Yellow
        try { Stop-Transcript | Out-Null } catch {}
        exit 0
    } else {
        Write-Warn "Please enter 1, 2, 3, 4, or 5."
    }
}

# ===========================================================================
# STAGE 3: AUTOMATIC PREREQUISITE CHECK & ACQUISITION (VC++ & PYTHON 3.12)
# ===========================================================================

Write-Stage -Number 3 -Total 6 -Name "Automatic Prerequisite Check & Acquisition"

# 3A. Visual C++ Runtime
$vcPresent = (Test-Path "$env:SystemRoot\System32\vcruntime140.dll") -and (Test-Path "$env:SystemRoot\System32\vcruntime140_1.dll")
if ($vcPresent) {
    Write-Ok "Visual C++ Runtime : Present (vcruntime140.dll verified)."
} else {
    Write-Warn "Visual C++ 2015-2022 Redistributable (x64) is missing (needed by Python C extensions)."
    if (Ask-YesNo -Prompt "Automatically download and install Microsoft Visual C++ Runtime now?" -DefaultYes $true) {
        Install-VcRedistAuto | Out-Null
    } else {
        Write-Warn "Skipping VC++ Runtime install; some Python packages may require it."
    }
}

# 3B. Python 3.10+ (rejecting Windows 11 Store shim)
$pyInfo = Find-RealPython
if ($pyInfo.Found) {
    Write-Ok "Python Runtime     : Python $($pyInfo.Version) verified ($($pyInfo.ExePath))"
} else {
    Write-Warn "No genuine Python 3.10+ installation was found (Windows Store alias stubs are ignored)."
    if (Ask-YesNo -Prompt "Automatically download and install official Python 3.12 (64-bit) now?" -DefaultYes $true) {
        $pyInfo = Install-PythonAuto
    } else {
        Write-Fail "Python 3.10+ is required to run the Do-more Designer MCP Server."
        exit 1
    }
}

# ===========================================================================
# STAGE 4: CONFIGURATION PREFERENCES
# ===========================================================================

Write-Stage -Number 4 -Total 6 -Name "Configuration Preferences"
Write-Host "  (Options shown in " -ForegroundColor Gray -NoNewline
Write-Host "green" -ForegroundColor Green -NoNewline
Write-Host " are defaults - press Enter to accept them.)" -ForegroundColor Gray
Write-Host ""

$DefaultInstallDir = if ($InstallDir -ne "") { $InstallDir } else { Join-Path $env:LOCALAPPDATA "DoMore-Designer-MCP" }
$TargetDir = Ask-Value -Prompt "Install directory" -Default $DefaultInstallDir -Suffix "(press Enter for default, or type a custom path)"

$TargetPlcIp = $PlcIp
while ($true) {
    $TargetPlcIp = Ask-Value -Prompt "Default BRX PLC IP address (optional, press Enter to skip)" -Default $TargetPlcIp
    if ($TargetPlcIp -eq "") { break }
    if ($TargetPlcIp -match "^(\d{1,3}\.){3}\d{1,3}$") { break }
    Write-Warn "'$TargetPlcIp' does not look like an IPv4 address (example: 192.168.1.100)."
    $TargetPlcIp = ""
}

$InstallOpcUa = if ($SkipOpcUa) { $false } else {
    Ask-YesNo -Prompt "Install Do-more 2.11.x OPC UA support (BX-P-OPCUA / asyncua)?" -DefaultYes $true
}

$RecommendHttp = $designer.RunAsAdminLayer
if ($RecommendHttp) {
    Write-Info "Recommendation: Elevated Streamable HTTP Bridge (because DmDesigner.exe has RUNASADMIN)."
    $UseHttpBridge = Ask-YesNo -Prompt "Configure Elevated Streamable HTTP Bridge (http://127.0.0.1:8765/mcp)?" -DefaultYes $true
} else {
    Write-Info "Recommendation: Standard direct stdio mode (simplest zero-background-process mode)."
    $UseHttpBridge = Ask-YesNo -Prompt "Use Elevated HTTP Bridge instead of standard stdio?" -DefaultYes $false
}

# Detect AI Clients
$AgyConfigPath    = Join-Path $env:USERPROFILE ".gemini\config\mcp_config.json"
$ClaudeConfigPath = Join-Path $env:APPDATA "Claude\claude_desktop_config.json"
$CursorConfigPath = Join-Path $env:USERPROFILE ".cursor\mcp.json"

$ConfigureAgy    = Ask-YesNo -Prompt "Auto-configure Antigravity MCP ($AgyConfigPath)?" -DefaultYes $true
$ConfigureClaude = Ask-YesNo -Prompt "Auto-configure Claude Desktop MCP ($ClaudeConfigPath)?" -DefaultYes (Test-Path (Split-Path -Parent $ClaudeConfigPath))
$ConfigureCursor = Ask-YesNo -Prompt "Auto-configure Cursor MCP ($CursorConfigPath)?" -DefaultYes (Test-Path (Split-Path -Parent $CursorConfigPath))

$OpenFirewall = Ask-YesNo -Prompt "Add Windows Firewall rule for BRX DMLogger UDP port 29298 (prompts UAC)?" -DefaultYes $false
$CreateShortcuts = Ask-YesNo -Prompt "Create Start Menu shortcuts (Doctor, HTTP Bridge, Install Folder)?" -DefaultYes $true

# ===========================================================================
# STAGE 5: INSTALL FILES, ISOLATED VENV, DEPENDENCIES & CLIENT CONFIGS
# ===========================================================================

Write-Stage -Number 5 -Total 6 -Name "Installing MCP Server & Dependencies"

$SrcNorm = (Resolve-Path $SourceRoot).Path.TrimEnd("\")
New-Item -ItemType Directory -Force -Path $TargetDir | Out-Null
$DstNorm = (Resolve-Path $TargetDir).Path.TrimEnd("\")

$VenvDir    = Join-Path $TargetDir ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
if (Test-Path $VenvPython) {
    Write-Ok "Existing installation detected at $TargetDir - performing in-place upgrade/repair."
}

# Check for actively running Do-more MCP server processes that could lock .venv files during upgrade
try {
    $targetVenvPrefix = $VenvDir.ToLower()
    $activeMcp = @(Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" -ErrorAction SilentlyContinue | Where-Object {
        $cmdLine = if ($_.CommandLine) { $_.CommandLine.ToLower() } else { "" }
        $exePath = if ($_.ExecutablePath) { $_.ExecutablePath.ToLower() } else { "" }
        ($cmdLine -like "*domore_designer_mcp*") -or ($exePath -like "$targetVenvPrefix*")
    })
    if ($activeMcp.Count -gt 0) {
        $pids = ($activeMcp | ForEach-Object { $_.ProcessId }) -join ", "
        Write-Warn "Found $($activeMcp.Count) running Do-more MCP server process(es) (PID: $pids)."
        Write-Info "Stopping them prevents Windows file-lock errors while updating packages."
        if (Ask-YesNo -Prompt "Stop running Do-more MCP server process(es) now so upgrade can proceed cleanly?" -DefaultYes $true) {
            foreach ($proc in $activeMcp) {
                try { Stop-Process -Id $proc.ProcessId -Force -ErrorAction SilentlyContinue } catch {}
            }
            Start-Sleep -Milliseconds 600
            Write-Ok "Stopped running Do-more MCP server process(es)."
        } else {
            Write-Warn "Continuing with running process(es); if pip reports a file-in-use error, close Antigravity and re-run."
        }
    }
} catch {}

if ($SrcNorm.ToLower() -ne $DstNorm.ToLower()) {
    Write-Info "Copying MCP Server files to $TargetDir ..."
    $itemsToCopy = @(
        "pyproject.toml", "README.md", "START_HERE.txt",
        "INSTALL.bat", "install_windows.ps1", "start_server.bat", "start_http_bridge.ps1",
        "src", "configs", "scripts", "tests"
    )
    foreach ($item in $itemsToCopy) {
        $srcPath = Join-Path $SourceRoot $item
        if (Test-Path $srcPath) {
            $dstPath = Join-Path $TargetDir $item
            if (Test-Path $dstPath) { Remove-Item -Path $dstPath -Recurse -Force -ErrorAction SilentlyContinue }
            Copy-Item -Path $srcPath -Destination $dstPath -Recurse -Force
        }
    }
    if ($UseOfflineWheels) {
        Copy-Item -Path $LocalWheelsDir -Destination (Join-Path $TargetDir "wheels") -Recurse -Force
    }
}

# Remove Windows Mark-of-the-Web so scripts never prompt Security Warning
try {
    Get-ChildItem -Path $TargetDir -Recurse -File -ErrorAction SilentlyContinue | Unblock-File -ErrorAction SilentlyContinue
} catch {}
Write-Ok "Package files installed at $TargetDir"

# Create isolated .venv (reuses existing .venv cleanly on re-run)
if (-not (Test-Path $VenvPython)) {
    Write-Info "Creating isolated Python virtual environment (.venv)..."
    & $pyInfo.ExePath -m venv $VenvDir
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $VenvPython)) {
        throw "Failed to create Python virtual environment at $VenvDir."
    }
}
Write-Ok "Virtual environment ready ($VenvPython)."

# Ensure pip is available and upgrade cleanly
Write-Info "Preparing pip inside .venv..."
& $VenvPython -m ensurepip --upgrade 2>$null | Out-Null
if (-not $UseOfflineWheels) {
    & $VenvPython -m pip install --upgrade pip wheel setuptools --retries 5 --timeout 60
}

# Install domore-designer-mcp + Windows 11 dependencies
$PkgSpec = if ($InstallOpcUa) { ".[opcua]" } else { "." }
Push-Location $TargetDir
try {
    if ($UseOfflineWheels) {
        Write-Info "Installing $PkgSpec from local offline wheel cache..."
        & $VenvPython -m pip install --no-index --find-links (Join-Path $TargetDir "wheels") -e $PkgSpec
    } else {
        Write-Info "Installing $PkgSpec (mcp, pydantic, httpx, pillow, pywinauto, pywin32, comtypes)..."
        & $VenvPython -m pip install --retries 5 --timeout 60 -e $PkgSpec
    }
    if ($LASTEXITCODE -ne 0) {
        throw "pip install failed with exit code $LASTEXITCODE."
    }
} finally {
    Pop-Location
}
Write-Ok "Installed domore-designer-mcp and Windows 11 automation packages."

# Run pywin32_postinstall best-effort so pywintypes/win32gui DLLs always resolve cleanly
$pywin32Post = Join-Path $VenvDir "Scripts\pywin32_postinstall.py"
if (Test-Path $pywin32Post) {
    Write-Info "Registering pywin32 runtime bindings..."
    try { & $VenvPython $pywin32Post -install -silent 2>$null | Out-Null } catch {}
}

# Safe UTF-8 (no BOM) AI Client JSON Config Merging via Python installer_verify
$clientTargets = @()
if ($ConfigureAgy)    { $clientTargets += @{ Name = "Antigravity";    Path = $AgyConfigPath } }
if ($ConfigureClaude) { $clientTargets += @{ Name = "Claude Desktop"; Path = $ClaudeConfigPath } }
if ($ConfigureCursor) { $clientTargets += @{ Name = "Cursor";         Path = $CursorConfigPath } }

foreach ($ct in $clientTargets) {
    $mergeArgs = @(
        "-m", "domore_designer_mcp.installer_verify",
        "--merge-client-config", $ct.Path,
        "--python-exe", $VenvPython
    )
    if ($UseHttpBridge) {
        $mergeArgs += @("--http-url", "http://127.0.0.1:8765/mcp")
    } else {
        if ($TargetPlcIp -ne "") { $mergeArgs += @("--plc-ip", $TargetPlcIp) }
        if ($designer.Found -and $designer.ExePath) { $mergeArgs += @("--designer-exe", $designer.ExePath) }
    }
    & $VenvPython @mergeArgs | Out-Null
    if ($LASTEXITCODE -eq 0) {
        Write-Ok "Configured $($ct.Name): $($ct.Path)"
    } else {
        Write-Warn "Could not update $($ct.Name) config automatically."
    }
}

# Optional Windows Firewall rule for BRX DMLogger UDP 29298 (idempotent - skips if already present)
if ($OpenFirewall) {
    $fwRuleName = "Do-more MCP DMLogger (UDP 29298)"
    $existingFw = Get-NetFirewallRule -DisplayName $fwRuleName -ErrorAction SilentlyContinue
    if ($existingFw) {
        Write-Ok "Windows Firewall rule '$fwRuleName' already exists (no duplicate created)."
    } else {
        Write-Info "Creating Windows Firewall inbound rule for BRX DMLogger (UDP 29298)..."
        $fwCmd = 'if (-not (Get-NetFirewallRule -DisplayName "Do-more MCP DMLogger (UDP 29298)" -ErrorAction SilentlyContinue)) { New-NetFirewallRule -DisplayName "Do-more MCP DMLogger (UDP 29298)" -Direction Inbound -Protocol UDP -LocalPort 29298 -Action Allow -Profile Private,Domain -ErrorAction SilentlyContinue | Out-Null }'
        if (Test-IsAdmin) {
            Invoke-Expression $fwCmd
            Write-Ok "Firewall rule added for UDP port 29298."
        } else {
            try {
                $fwEnc = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($fwCmd))
                Start-Process powershell.exe -Verb RunAs -Wait -ArgumentList "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", $fwEnc
                Write-Ok "Elevated firewall rule request completed."
            } catch {
                Write-Warn "Firewall rule skipped (UAC cancelled or blocked)."
            }
        }
    }
}

# Optional Start Menu shortcuts (removes legacy renamed shortcuts so re-runs never leave duplicates)
if ($CreateShortcuts) {
    $smFolder = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Do-more Designer MCP"
    foreach ($legacyLnk in @(
        "Do-more MCP Doctor (Verify & Calibrate).lnk",
        "Do-more MCP Elevated HTTP Bridge (Admin).lnk"
    )) {
        $oldPath = Join-Path $smFolder $legacyLnk
        if (Test-Path $oldPath) {
            Remove-Item -Path $oldPath -Force -ErrorAction SilentlyContinue
        }
    }

    $venvPySafe = $VenvPython.Replace("'", "''")
    New-WindowsShortcut `
        -ShortcutPath (Join-Path $smFolder "Test & Verify Do-more MCP Server.lnk") `
        -TargetPath "powershell.exe" `
        -Arguments "-NoExit -NoProfile -ExecutionPolicy Bypass -Command `"& '$venvPySafe' -m domore_designer_mcp.installer_verify; & '$venvPySafe' -m domore_designer_mcp.doctor --calibrate`"" `
        -WorkingDirectory $TargetDir `
        -Description "Verify Do-more Designer 2.11.x MCP server readiness and calibrate UIA controls"

    $bridgeArgs = "-NoExit -NoProfile -ExecutionPolicy Bypass -File `"$TargetDir\start_http_bridge.ps1`""
    if ($TargetPlcIp -ne "") { $bridgeArgs += " -PlcIp `"$TargetPlcIp`"" }
    New-WindowsShortcut `
        -ShortcutPath (Join-Path $smFolder "Do-more MCP Elevated HTTP Bridge (Optional - Admin).lnk") `
        -TargetPath "powershell.exe" `
        -Arguments $bridgeArgs `
        -WorkingDirectory $TargetDir `
        -Description "Optional: Start elevated Streamable HTTP MCP bridge on http://127.0.0.1:8765/mcp (close window to stop)" `
        -RunAsAdmin

    New-WindowsShortcut `
        -ShortcutPath (Join-Path $smFolder "Open Do-more MCP Folder.lnk") `
        -TargetPath "explorer.exe" `
        -Arguments "`"$TargetDir`"" `
        -WorkingDirectory $TargetDir `
        -Description "Open Do-more Designer MCP installation folder"

    Write-Ok "Created Start Menu shortcuts in: $smFolder"
}

# ===========================================================================
# STAGE 6: END-TO-END POST-INSTALL SELF-TEST & READINESS SCORECARD
# ===========================================================================

Write-Stage -Number 6 -Total 6 -Name "Post-Install Verification"

$ReportPath = Join-Path $TargetDir "install_report.json"
$verifyArgs = @(
    "-m", "domore_designer_mcp.installer_verify",
    "--json-out", $ReportPath
)
if ($designer.Found -and $designer.ExePath) { $verifyArgs += @("--designer-exe", $designer.ExePath) }
if ($TargetPlcIp -ne "") { $verifyArgs += @("--plc-ip", $TargetPlcIp) }
if ($InstallOpcUa) { $verifyArgs += "--expect-opcua" }

Write-Info "Running live MCP stdio handshake (47 tools / 4 resources / 3 prompts) & system verification..."
& $VenvPython @verifyArgs
$VerifyExit = $LASTEXITCODE

# If Do-more Designer 2.11.x has a real visible main window open, offer instant UIA calibration
$runningDmd = Get-Process -Name "DmDesigner" -ErrorAction SilentlyContinue | Where-Object {
    $_.MainWindowHandle -ne 0 -and -not [string]::IsNullOrWhiteSpace($_.MainWindowTitle)
}
if ($runningDmd) {
    Write-Host ""
    if (Ask-YesNo -Prompt "Do-more Designer is currently open! Capture live UIA calibration profile now?" -DefaultYes $true) {
        & $VenvPython -m domore_designer_mcp.doctor --calibrate | Out-Null
        if ($LASTEXITCODE -eq 0) {
            Write-Ok "Saved UIA calibration profile to $env:USERPROFILE\.domore-designer-mcp\ui_profile.json"
        } else {
            Write-Warn "Calibration could not read Do-more Designer (check UIPI elevation if Designer runs as Admin)."
        }
    }
}

$FinalLogPath = Join-Path $TargetDir "install_log.txt"

if ($VerifyExit -eq 0) {
    Write-Host ""
    Write-Host '========================================================================' -ForegroundColor Green
    Write-Host '   ___ _   _ ____ _____  _    _     _' -ForegroundColor Green
    Write-Host '  |_ _| \ | / ___|_   _|/ \  | |   | |' -ForegroundColor Green
    Write-Host '   | ||  \| \___ \ | | / _ \ | |   | |' -ForegroundColor Green
    Write-Host '   | || |\  |___) || |/ ___ \| |___| |___' -ForegroundColor Green
    Write-Host '  |___|_| \_|____/ |_/_/   \_\_____|_____|' -ForegroundColor Green
    Write-Host ''
    Write-Host '   ____  _   _  ____ ____ _____ _____ ____  _____ ____  _' -ForegroundColor Green
    Write-Host '  / ___|| | | |/ ___/ ___| ____| ____|  _ \| ____|  _ \| |' -ForegroundColor Green
    Write-Host '  \___ \| | | | |  | |   |  _| |  _| | | | |  _| | | | | |' -ForegroundColor Green
    Write-Host '   ___) | |_| | |__| |___| |___| |___| |_| | |___| |_| |_|' -ForegroundColor Green
    Write-Host '  |____/ \___/ \____\____|_____|_____|____/|_____|____/(_)' -ForegroundColor Green
    Write-Host '========================================================================' -ForegroundColor Green
} else {
    Write-Host ""
    Write-Host '========================================================================' -ForegroundColor Red
    Write-Host '  !!!  INSTALL FINISHED WITH ERRORS - ACTION REQUIRED  !!!' -ForegroundColor Red
    Write-Host '========================================================================' -ForegroundColor Red
}

Write-Host ""
Write-Host "  Install Folder  : $TargetDir" -ForegroundColor White
Write-Host "  JSON Scorecard  : $ReportPath" -ForegroundColor White
Write-Host "  Install Log     : $FinalLogPath" -ForegroundColor White
Write-Host ""
Write-Host "  HOW THE MCP SERVER RUNS:" -ForegroundColor Yellow
if ($UseHttpBridge) {
    Write-Host "    * Mode: Elevated HTTP Bridge (manual start/stop)." -ForegroundColor White
    Write-Host "    * To START: Open Start Menu -> 'Do-more MCP Elevated HTTP Bridge (Optional - Admin)'." -ForegroundColor White
    Write-Host "    * To STOP : Press Ctrl+C or close that bridge window." -ForegroundColor White
    Write-Host "    * Then restart Antigravity / your AI client so it connects to http://127.0.0.1:8765/mcp." -ForegroundColor White
} else {
    Write-Host "    * Mode: Standard Direct (stdio) - AUTOMATICALLY MANAGED by your AI client." -ForegroundColor White
    Write-Host "    * The MCP server is NOT running right now and does NOT need a manual Start/Stop app." -ForegroundColor White
    Write-Host "    * Antigravity (or Claude/Cursor) starts and stops it automatically when you open/close it." -ForegroundColor White
    Write-Host "    * Do-more Designer does NOT need to be open first - your AI client can launch it for you." -ForegroundColor White
}
Write-Host ""
Write-Host "  NEXT STEPS:" -ForegroundColor Cyan
if ($UseHttpBridge) {
    Write-Host "    1. Launch 'Do-more MCP Elevated HTTP Bridge (Optional - Admin)' from Start Menu." -ForegroundColor White
    Write-Host "    2. Restart Antigravity / your AI client." -ForegroundColor White
} else {
    Write-Host "    1. Restart Antigravity (or Claude Desktop / Cursor) now to activate 'domore-designer-brx'." -ForegroundColor White
    Write-Host "    2. Make sure Do-more Designer 2.11.x runs normally (unelevated)." -ForegroundColor White
}
Write-Host "    3. Optional: Run 'Test & Verify Do-more MCP Server' from Start Menu anytime to re-check." -ForegroundColor White
Write-Host "    4. On your BRX PLC, set the physical mode switch to TERM and enable REST API in CPU Config." -ForegroundColor White
Write-Host ""

# Stop transcript AFTER final summary so the banner and instructions are captured in install_log.txt
try { Stop-Transcript | Out-Null } catch {}
try { Copy-Item -Path $TempLogPath -Destination $FinalLogPath -Force -ErrorAction SilentlyContinue } catch {}

if ($VerifyExit -ne 0) {
    Write-Warn "Verification reported ACTION_REQUIRED items above. Review the scorecard before starting."
    exit 1
}

exit 0
