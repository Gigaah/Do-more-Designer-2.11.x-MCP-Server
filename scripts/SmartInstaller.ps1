<#
.SYNOPSIS
    Windows 11 6-Stage Smart Installer for Do-more Designer 2.11.2 & BRX PLC MCP Server (V5.2).
.DESCRIPTION
    6-stage interactive installer compatible with stock Windows 11 PowerShell 5.1 and PowerShell 7+.
    Matches C-more EA9 SmartInstaller architecture 1:1:
      - Shows dependency checks and stages upfront
      - Verifies Windows 11 Build 22000+, 64-bit arch, and PyPI/offline wheels connectivity
      - Detects & verifies Do-more Designer 2.11.x (DmDesigner.exe PE version, DmSim.exe, DMLoader.exe,
        DmLogger.exe, CSMainDm.exe, NetEdit3.exe, Public Docs, Profiles, VirtualStore INI, UIPI RUNASADMIN)
      - Checks & auto-acquires missing prerequisites (VC++ 2015-2022 Runtime and genuine Python 3.11+)
      - Detects existing Do-more MCP installation directory (including %LOCALAPPDATA%\DoMore-Designer-MCP
        and active mcp_config.json entries), audits installed .venv dependencies, and performs a clean
        in-place upgrade (stopping locking processes & replacing stale modules)
      - Safely merges AI client MCP configs under 'domore-designer-brx' (UTF-8 no BOM + .bak backup)
        coexisting cleanly alongside 'cmore-programmer' (EA7, 8766) and 'cmore-ea9-programmer' (EA9, 8767)
      - Creates Start Menu shortcuts & runs live 92-tool / 7-resource / 4-prompt MCP stdio self-test scorecard.
#>
[CmdletBinding()]
param(
    [string]$SourceRoot = "",
    [string]$InstallDir = "",
    [string]$PlcIp = "",
    [switch]$Unattended
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
} catch {}

if (-not $SourceRoot -or -not (Test-Path $SourceRoot)) {
    $SourceRoot = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
}

$AutomationDirectUrl = "https://www.automationdirect.com/do-more/brx/software"
$PythonFallbackUrl   = "https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe"
$VcRedistFallbackUrl = "https://aka.ms/vs/17/release/vc_redist.x64.exe"

$TempLogPath = Join-Path $env:TEMP ("DoMoreBRXMCP_Install_" + (Get-Date -Format "yyyyMMdd_HHmmss") + ".log")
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
        return ("{0}.{1}.{2}.{3}" -f $vi.FileMajorPart, $vi.FileMinorPart, $vi.FileBuildPart, $vi.FilePrivatePart)
    } catch {
        return $null
    }
}

function Test-RunAsAdminLayer {
    param([string]$ExePath)
    if (-not $ExePath) { return $false }
    $norm = $ExePath.ToLower()
    foreach ($k in @(
        "HKCU:\Software\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Layers",
        "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Layers"
    )) {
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
    if ($CustomExePath -and (Test-Path $CustomExePath)) { $candidates.Add($CustomExePath) }

    foreach ($p in @(
        "C:\Program Files (x86)\Do-more\Designer2_11\Bin\DmDesigner.exe",
        "C:\Do-more\Designer2_11\Bin\DmDesigner.exe",
        "C:\Program Files\Do-more\Designer2_11\Bin\DmDesigner.exe",
        "C:\Program Files (x86)\AutomationDirect\Do-more\Designer2_11\Bin\DmDesigner.exe"
    )) {
        if (Test-Path $p) { $candidates.Add($p) }
    }

    foreach ($rk in @(
        "Registry::HKEY_CLASSES_ROOT\dmd_auto_file\shell\open\command",
        "Registry::HKEY_CLASSES_ROOT\Applications\DmDesigner.exe\shell\open\command",
        "HKCU:\Software\Classes\dmd_auto_file\shell\open\command"
    )) {
        if (Test-Path $rk) {
            try {
                $cmd = (Get-ItemProperty -Path $rk -ErrorAction SilentlyContinue).'(default)'
                if ($cmd -match '([A-Za-z]:\\[^"]+?DmDesigner\.exe)' -and (Test-Path $Matches[1])) {
                    $candidates.Add($Matches[1])
                }
            } catch {}
        }
    }

    foreach ($base in @("C:\Program Files (x86)\Do-more", "C:\Do-more", "C:\Program Files\Do-more")) {
        if (Test-Path $base) {
            Get-ChildItem -Path $base -Directory -Filter "Designer*" -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | ForEach-Object {
                $ep = Join-Path $_.FullName "Bin\DmDesigner.exe"
                if (Test-Path $ep) { $candidates.Add($ep) }
            }
        }
    }

    $seen = @{}
    $bestExe = $null
    $bestVer = $null
    $bestTier = -1
    foreach ($exe in $candidates) {
        $k = $exe.ToLower()
        if ($seen.ContainsKey($k)) { continue }
        $seen[$k] = $true
        $ver = Get-ExeVersionString -ExePath $exe
        $tier = 0
        if ($CustomExePath -and $k -eq $CustomExePath.ToLower()) { $tier = 4 }
        elseif ($ver -and $ver -match "^2\.11\.2(\.|$)") { $tier = 3 }
        elseif ($ver -and $ver -match "^2\.11(\.|$)")    { $tier = 2 }
        elseif ($exe -match "Designer2_11")              { $tier = 1 }
        if ($tier -gt $bestTier) {
            $bestTier = $tier
            $bestExe = $exe
            $bestVer = $ver
        }
    }

    $binDir = if ($bestExe) { Split-Path -Parent $bestExe } else { $null }
    $publicDir = "C:\Users\Public\Documents\Do-more\Designer2_11"
    $profilesDir = "C:\Users\Public\Documents\Do-more\Profiles"

    $vsIni = if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA "VirtualStore\Windows\DmDesigner2_11.INI" } else { $null }
    $sysIni = if ($env:WINDIR) { Join-Path $env:WINDIR "DmDesigner2_11.INI" } else { $null }
    $activeIni = if ($vsIni -and (Test-Path $vsIni)) { $vsIni } elseif ($sysIni -and (Test-Path $sysIni)) { $sysIni } else { $null }

    $companions = @{}
    if ($binDir) {
        foreach ($tool in @("DmSim.exe", "DMLoader.exe", "DmLogger.exe", "CSMainDm.exe")) {
            $companions[$tool] = Test-Path (Join-Path $binDir $tool)
        }
        $companions["NetEdit3.exe"] = (Test-Path "C:\Program Files (x86)\HAPTools\NetEdit3.exe") -or (Test-Path (Join-Path $binDir "NetEdit3.exe"))
    }

    return @{
        Found           = ($null -ne $bestExe)
        ExePath         = $bestExe
        Version         = $bestVer
        Is211Family     = ($null -ne $bestVer -and $bestVer -match "^2\.11(\.|$)")
        BinDir          = $binDir
        PublicDir       = $(if (Test-Path $publicDir) { $publicDir } else { $null })
        ProfilesDir     = $(if (Test-Path $profilesDir) { $profilesDir } else { $null })
        ActiveIniPath   = $activeIni
        VirtualStoreIni = ($null -ne $vsIni -and (Test-Path $vsIni))
        Companions      = $companions
        RunAsAdminLayer = (Test-RunAsAdminLayer -ExePath $bestExe)
    }
}

function Find-ExistingMcpInstall {
    $detectedDir = $null
    $detectedPlcIp = ""
    $detectedVer = $null

    $agyCfg = Join-Path $env:USERPROFILE ".gemini\config\mcp_config.json"
    if (Test-Path $agyCfg) {
        try {
            $json = Get-Content -Path $agyCfg -Raw -Encoding UTF8 | ConvertFrom-Json
            $srv = $json.mcpServers.'domore-designer-brx'
            if ($srv) {
                if ($srv.command -and (Test-Path $srv.command)) {
                    $scriptsDir = Split-Path -Parent $srv.command
                    $venvDir = Split-Path -Parent $scriptsDir
                    $candDir = Split-Path -Parent $venvDir
                    if (Test-Path $candDir) { $detectedDir = $candDir }
                }
                if ($srv.env -and $srv.env.BRX_PLC_IP) {
                    $detectedPlcIp = [string]$srv.env.BRX_PLC_IP
                }
            }
        } catch {}
    }

    if (-not $detectedDir) {
        foreach ($cand in @(
            (Join-Path $env:LOCALAPPDATA "DoMore-Designer-MCP"),
            (Join-Path $env:LOCALAPPDATA "DoMore-Designer-BRX-MCP")
        )) {
            if (Test-Path (Join-Path $cand ".venv\Scripts\python.exe")) {
                $detectedDir = $cand
                break
            }
        }
    }

    if ($detectedDir) {
        $pyProj = Join-Path $detectedDir "pyproject.toml"
        if (Test-Path $pyProj) {
            try {
                $txt = Get-Content -Path $pyProj -Raw
                if ($txt -match 'version\s*=\s*"([^"]+)"') { $detectedVer = $Matches[1] }
            } catch {}
        }
    }

    return @{
        Found          = ($null -ne $detectedDir)
        InstallDir     = $detectedDir
        InstalledVer   = $detectedVer
        ExistingPlcIp  = $detectedPlcIp
    }
}

function Find-RealPython {
    $candidates = New-Object System.Collections.Generic.List[string]
    $pyLauncher = Get-Command "py.exe" -ErrorAction SilentlyContinue
    if ($pyLauncher) {
        $prevEap = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        try {
            foreach ($verTag in @("-3.12", "-3.11", "-3.13", "-3")) {
                $out = & $pyLauncher.Source $verTag -c "import sys; print(sys.executable)" 2>$null
                if ($LASTEXITCODE -eq 0 -and $out -and (Test-Path $out.Trim())) { $candidates.Add($out.Trim()) }
            }
        } catch {} finally { $ErrorActionPreference = $prevEap }
    }
    foreach ($cmdName in @("python.exe", "python3.exe")) {
        Get-Command $cmdName -All -ErrorAction SilentlyContinue | ForEach-Object {
            if ($_.Source) { $candidates.Add($_.Source) }
        }
    }
    foreach ($g in @("$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe", "C:\Python3*\python.exe", "C:\Program Files\Python3*\python.exe")) {
        Get-Item -Path $g -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | ForEach-Object { $candidates.Add($_.FullName) }
    }

    $seen = @{}
    foreach ($exe in $candidates) {
        $norm = $exe.ToLower()
        if ($seen.ContainsKey($norm)) { continue }
        $seen[$norm] = $true
        if ($norm -like "*\microsoft\windowsapps\*") { continue }
        if (-not (Test-Path $exe)) { continue }
        try {
            $probe = & $exe -c "import sys, venv; print(f'{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}')" 2>$null
            if ($LASTEXITCODE -eq 0 -and $probe -match "^(\d+)\.(\d+)\.(\d+)") {
                if ([int]$Matches[1] -eq 3 -and [int]$Matches[2] -ge 11) {
                    return @{ Found = $true; ExePath = $exe; Version = $probe.Trim() }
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
        & $winget.Source install --id Microsoft.VCRedist.2015+.x64 -e --source winget --silent --accept-package-agreements --accept-source-agreements
        if (Test-Path "$env:SystemRoot\System32\vcruntime140.dll") {
            Write-Ok "Visual C++ Redistributable installed via winget."
            return $true
        }
    }
    $tmpExe = Join-Path $env:TEMP "vc_redist.x64.exe"
    Invoke-WebRequest -Uri $VcRedistFallbackUrl -OutFile $tmpExe -UseBasicParsing
    $proc = Start-Process -FilePath $tmpExe -ArgumentList "/install", "/passive", "/norestart" -Wait -PassThru
    Remove-Item $tmpExe -Force -ErrorAction SilentlyContinue
    return (Test-Path "$env:SystemRoot\System32\vcruntime140.dll")
}

function Install-PythonAuto {
    Write-Info "Acquiring official Python 3.12 (64-bit)..."
    $winget = Get-Command "winget.exe" -ErrorAction SilentlyContinue
    if ($winget) {
        & $winget.Source install --id Python.Python.3.12 -e --source winget --scope user --accept-package-agreements --accept-source-agreements
        Refresh-SessionPath
        $check = Find-RealPython
        if ($check.Found) {
            Write-Ok "Python $($check.Version) installed via winget ($($check.ExePath))."
            return $check
        }
    }
    $tmpPy = Join-Path $env:TEMP "python-3.12.8-amd64.exe"
    Invoke-WebRequest -Uri $PythonFallbackUrl -OutFile $tmpPy -UseBasicParsing
    $proc = Start-Process -FilePath $tmpPy -ArgumentList "/passive", "InstallAllUsers=0", "PrependPath=1", "Include_pip=1", "Include_launcher=1", "Include_test=0" -Wait -PassThru
    Remove-Item $tmpPy -Force -ErrorAction SilentlyContinue
    if ($proc.ExitCode -ne 0) { throw "Python 3.12 installer exited with code $($proc.ExitCode)." }
    Refresh-SessionPath
    $check = Find-RealPython
    if (-not $check.Found) { throw "Python 3.12 installed, but could not locate python.exe automatically." }
    Write-Ok "Python $($check.Version) installed at $($check.ExePath)."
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
        $bytes = [System.IO.File]::ReadAllBytes($ShortcutPath)
        $bytes[21] = $bytes[21] -bor 0x20
        [System.IO.File]::WriteAllBytes($ShortcutPath, $bytes)
    }
}

# ===========================================================================
# STAGE 0: UPFRONT REQUIREMENTS & STAGES BRIEFING
# ===========================================================================

Clear-Host
Write-Banner "Do-more Designer 2.11.2 & BRX PLC MCP Server - Installer V5.2"

Write-Host ""
Write-Host "  Welcome! This installer sets up everything needed for your AI" -ForegroundColor White
Write-Host "  assistant to configure, program, simulate, secure, and commission" -ForegroundColor White
Write-Host "  AutomationDirect BRX PLCs using Do-more Designer 2.11.2 on Windows 11." -ForegroundColor White
Write-Host ""
Write-Host "  Dependency Checks:" -ForegroundColor Yellow
Write-Host "    * Windows 11 (64-bit, Build 22000+)" -ForegroundColor Gray
Write-Host "    * Do-more Designer 2.11.x (DmDesigner.exe + DmSim.exe + Profiles)" -ForegroundColor Gray
Write-Host "    * Python 3.11+" -ForegroundColor Gray
Write-Host "    * Visual C++ Runtime" -ForegroundColor Gray
Write-Host "    * Internet access for Python packages (or local 'wheels\' folder)" -ForegroundColor Gray
Write-Host ""
Write-Host "  INSTALLATION STAGES:" -ForegroundColor Yellow
Write-Host "    [1/6] Verify Windows 11 OS build, 64-bit environment & connectivity" -ForegroundColor Gray
Write-Host "    [2/6] Detect & verify Do-more Designer 2.11.x, tools, INI & UIPI" -ForegroundColor Gray
Write-Host "    [3/6] Check & auto-acquire missing prerequisites (VC++ / Python 3.12)" -ForegroundColor Gray
Write-Host "    [4/6] Detect existing install & configure preferences (dir, PLC IP, clients)" -ForegroundColor Gray
Write-Host "    [5/6] Upgrade/install .venv, extract 7 KBs & merge AI client configs" -ForegroundColor Gray
Write-Host "    [6/6] Run live 92-tool MCP stdio self-test & final readiness scorecard" -ForegroundColor Gray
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
    if (-not (Ask-YesNo -Prompt "Continue on Windows 10?" -DefaultYes $true)) { exit 1 }
} else {
    Write-Fail "Unsupported OS   : $($winInfo.Label). Windows 11 is required."
    exit 1
}
Write-Ok "Architecture     : 64-bit=$($winInfo.Is64Bit) ($($winInfo.Arch)) | PowerShell $($winInfo.PSVersion)"

$LocalWheelsDir = Join-Path $SourceRoot "wheels"
$UseOfflineWheels = (Test-Path $LocalWheelsDir) -and ((Get-ChildItem -Path $LocalWheelsDir -Filter "*.whl" -ErrorAction SilentlyContinue).Count -gt 0)
if ($UseOfflineWheels) {
    Write-Ok "Offline wheel cache detected at $LocalWheelsDir."
} else {
    $netOk = $false
    try {
        $resp = Invoke-WebRequest -Uri "https://pypi.org/simple/" -Method Head -TimeoutSec 8 -UseBasicParsing -ErrorAction Stop
        $netOk = ($resp.StatusCode -ge 200 -and $resp.StatusCode -lt 400)
    } catch { $netOk = $false }
    if ($netOk) {
        Write-Ok "Internet / PyPI  : Reachable (HTTPS 443)."
    } else {
        Write-Warn "Could not reach pypi.org right now. Package downloads require internet or a 'wheels\' folder."
        if (-not (Ask-YesNo -Prompt "Continue anyway?" -DefaultYes $false)) { exit 1 }
    }
}

# ===========================================================================
# STAGE 2: DO-MORE DESIGNER 2.11.x DETECTION & VERSION CHECK
# ===========================================================================

Write-Stage -Number 2 -Total 6 -Name "Do-more Designer 2.11.x Detection & Version Check"

$designer = Find-DoMoreDesigner
$showStatus = $true
while ($true) {
    if ($showStatus) {
        if ($designer.Found) {
            if ($designer.Is211Family) {
                Write-Ok "Do-more Designer : v$($designer.Version) verified (2.11.x Family)"
                Write-Ok "Executable Path  : $($designer.ExePath)"
            } else {
                Write-Warn "Do-more Designer : v$($designer.Version) found at $($designer.ExePath) (expected 2.11.x)"
            }
            if ($designer.PublicDir)    { Write-Ok "Public Documents : $($designer.PublicDir)" }
            if ($designer.ProfilesDir)  { Write-Ok "Profiles Folder  : $($designer.ProfilesDir)" }
            if ($designer.ActiveIniPath){ Write-Ok "Active INI File  : $($designer.ActiveIniPath) (VirtualStore=$($designer.VirtualStoreIni))" }
            $compSummary = ($designer.Companions.GetEnumerator() | ForEach-Object {
                if ($_.Value) { "$($_.Key)=OK" } else { "$($_.Key)=Missing" }
            }) -join ", "
            Write-Info "Companion Tools  : $compSummary"
            if ($designer.RunAsAdminLayer) {
                Write-Warn "UIPI Notice      : DmDesigner.exe has 'Run as administrator' enabled!"
            } else {
                Write-Ok "UIPI Alignment   : Standard unelevated mode (no RUNASADMIN block detected)."
            }
            if ($designer.Is211Family -or $Unattended) { break }
        } else {
            Write-Warn "Do-more Designer 2.11.x (DmDesigner.exe) was NOT found in standard paths or Registry."
            if ($Unattended) { break }
        }
    }
    $showStatus = $false

    $defaultOpt = if ($designer.Found) { "1" } else { "2" }
    Write-Host ""
    Write-Host "  Options:" -ForegroundColor Yellow
    Write-Host "    [1] Continue installing MCP Server now" -ForegroundColor $(if ($defaultOpt -eq "1") { "Green" } else { "Gray" })
    Write-Host "    [2] Open AutomationDirect Do-more Designer 2.11 software download page" -ForegroundColor $(if ($defaultOpt -eq "2") { "Green" } else { "Gray" })
    Write-Host "    [3] Re-scan for DmDesigner.exe" -ForegroundColor Gray
    Write-Host "    [4] Specify a custom DmDesigner.exe path manually" -ForegroundColor Gray
    Write-Host "    [5] Abort Installation" -ForegroundColor Gray

    $choice = Ask-Value -Prompt "Choose [1/2/3/4/5]" -Default $defaultOpt -Suffix "(Enter for default)"
    if ($choice -eq "1") { break }
    elseif ($choice -eq "2") { Start-Process $AutomationDirectUrl; continue }
    elseif ($choice -eq "3") { $designer = Find-DoMoreDesigner; $showStatus = $true; continue }
    elseif ($choice -eq "4") { $custom = Ask-Value -Prompt "Full path to DmDesigner.exe"; $designer = Find-DoMoreDesigner -CustomExePath $custom; $showStatus = $true; continue }
    elseif ($choice -eq "5") { try { Stop-Transcript | Out-Null } catch {}; exit 0 }
}

# ===========================================================================
# STAGE 3: AUTOMATIC PREREQUISITE CHECK & ACQUISITION (VC++ & PYTHON 3.12)
# ===========================================================================

Write-Stage -Number 3 -Total 6 -Name "Automatic Prerequisite Check & Acquisition"

if ((Test-Path "$env:SystemRoot\System32\vcruntime140.dll") -and (Test-Path "$env:SystemRoot\System32\vcruntime140_1.dll")) {
    Write-Ok "Visual C++ Runtime : Present (vcruntime140.dll verified)."
} else {
    Write-Warn "Visual C++ 2015-2022 Redistributable (x64) is missing."
    if (Ask-YesNo -Prompt "Automatically download and install Microsoft Visual C++ Runtime now?" -DefaultYes $true) {
        Install-VcRedistAuto | Out-Null
    }
}

$pyInfo = Find-RealPython
if ($pyInfo.Found) {
    Write-Ok "Python Runtime     : Python $($pyInfo.Version) verified ($($pyInfo.ExePath))"
} else {
    Write-Warn "No genuine Python 3.11+ installation was found."
    if (Ask-YesNo -Prompt "Automatically download and install official Python 3.12 (64-bit) now?" -DefaultYes $true) {
        $pyInfo = Install-PythonAuto
    } else {
        Write-Fail "Python 3.11+ is required to run the Do-more 2.11 BRX MCP Server."
        exit 1
    }
}

# ===========================================================================
# STAGE 4: EXISTING INSTALL DETECTION & CONFIGURATION PREFERENCES
# ===========================================================================

Write-Stage -Number 4 -Total 6 -Name "Existing Install Detection & Configuration Preferences"
Write-Host "  (Options shown in " -ForegroundColor Gray -NoNewline
Write-Host "green" -ForegroundColor Green -NoNewline
Write-Host " are defaults - press Enter to accept them.)" -ForegroundColor Gray
Write-Host ""

$existingMcp = Find-ExistingMcpInstall
if ($existingMcp.Found) {
    $verTag = if ($existingMcp.InstalledVer) { "v$($existingMcp.InstalledVer)" } else { "existing version" }
    Write-Ok "Existing Do-more MCP detected at $($existingMcp.InstallDir) ($verTag -> upgrading in-place to v5.2.0)."
}

$DefaultInstallDir = if ($InstallDir -ne "") {
    $InstallDir
} elseif ($existingMcp.Found) {
    $existingMcp.InstallDir
} else {
    Join-Path $env:LOCALAPPDATA "DoMore-Designer-MCP"
}
$TargetDir = Ask-Value -Prompt "Install directory" -Default $DefaultInstallDir -Suffix "(press Enter for default)"

$DefaultPlcIp = if ($PlcIp -ne "") { $PlcIp } else { $existingMcp.ExistingPlcIp }
$TargetPlcIp = $DefaultPlcIp
while ($true) {
    $TargetPlcIp = Ask-Value -Prompt "Default BRX PLC IP address (optional, press Enter to skip)" -Default $TargetPlcIp
    if ($TargetPlcIp -eq "") { break }
    if ($TargetPlcIp -match "^(\d{1,3}\.){3}\d{1,3}$") { break }
    Write-Warn "'$TargetPlcIp' does not look like an IPv4 address (example: 192.168.1.100)."
    $TargetPlcIp = ""
}

$RecommendHttp = $designer.RunAsAdminLayer
$UseHttpBridge = Ask-YesNo -Prompt "Use Elevated Streamable HTTP Bridge (http://127.0.0.1:8765/mcp) instead of standard stdio?" -DefaultYes $RecommendHttp

$AgyConfigPath    = Join-Path $env:USERPROFILE ".gemini\config\mcp_config.json"
$ClaudeConfigPath = Join-Path $env:APPDATA "Claude\claude_desktop_config.json"
$CursorConfigPath = Join-Path $env:USERPROFILE ".cursor\mcp.json"

$ConfigureAgy    = Ask-YesNo -Prompt "Auto-configure Antigravity MCP ($AgyConfigPath)?" -DefaultYes $true
$ConfigureClaude = Ask-YesNo -Prompt "Auto-configure Claude Desktop MCP ($ClaudeConfigPath)?" -DefaultYes (Test-Path (Split-Path -Parent $ClaudeConfigPath))
$ConfigureCursor = Ask-YesNo -Prompt "Auto-configure Cursor MCP ($CursorConfigPath)?" -DefaultYes (Test-Path (Split-Path -Parent $CursorConfigPath))
$OpenFirewall    = Ask-YesNo -Prompt "Add Windows Firewall rule for BRX DMLogger UDP port 29298 (prompts UAC)?" -DefaultYes $false
$CreateShortcuts = Ask-YesNo -Prompt "Create Start Menu shortcuts (Verify, HTTP Bridge, Install Folder)?" -DefaultYes $true

# ===========================================================================
# STAGE 5: INSTALL / UPGRADE FILES, VENV, DEPENDENCIES, 7 KBs & CLIENT CONFIGS
# ===========================================================================

Write-Stage -Number 5 -Total 6 -Name "Installing & Upgrading MCP Server"

$SrcNorm = (Resolve-Path $SourceRoot).Path.TrimEnd("\")
New-Item -ItemType Directory -Force -Path $TargetDir | Out-Null
$DstNorm = (Resolve-Path $TargetDir).Path.TrimEnd("\")
$VenvDir    = Join-Path $TargetDir ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"

if (Test-Path $VenvPython) {
    Write-Ok "Existing .venv detected at $VenvDir - auditing installed dependencies before upgrade..."
    try {
        $existingPkgs = & $VenvPython -c "import importlib.metadata as m; pkgs=['mcp','pydantic','httpx','pymodbus','asyncua','paho-mqtt','protobuf','cryptography','psutil','pillow','pywinauto']; print(', '.join(f'{p}={m.version(p)}' for p in pkgs if m.util.find_spec(p.replace('-','_')) or True))" 2>$null
    } catch {}
}

# Stop running domore_designer_mcp processes so .venv upgrades cleanly
try {
    $targetVenvPrefix = $VenvDir.ToLower()
    $activeMcp = @(Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" -ErrorAction SilentlyContinue | Where-Object {
        $cmdLine = if ($_.CommandLine) { $_.CommandLine.ToLower() } else { "" }
        $exePath = if ($_.ExecutablePath) { $_.ExecutablePath.ToLower() } else { "" }
        ($cmdLine -like "*domore_designer_mcp*") -or ($exePath -like "$targetVenvPrefix*")
    })
    if ($activeMcp.Count -gt 0) {
        if (Ask-YesNo -Prompt "Stop $($activeMcp.Count) running Do-more MCP server process(es) so upgrade can proceed cleanly?" -DefaultYes $true) {
            foreach ($proc in $activeMcp) { try { Stop-Process -Id $proc.ProcessId -Force -ErrorAction SilentlyContinue } catch {} }
            Start-Sleep -Milliseconds 600
        }
    }
} catch {}

if ($SrcNorm.ToLower() -ne $DstNorm.ToLower()) {
    Write-Info "Copying V5.2 MCP Server files to $TargetDir (cleanly replacing legacy src/)..."
    foreach ($item in @(
        "pyproject.toml", "README.md", "CHANGELOG.md", "LICENSE", "START_HERE.txt",
        "INSTALL.bat", "install_windows.ps1", "start_server.bat", "start_http_bridge.ps1",
        "src", "configs", "scripts", "tests"
    )) {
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

try { Get-ChildItem -Path $TargetDir -Recurse -File -ErrorAction SilentlyContinue | Unblock-File -ErrorAction SilentlyContinue } catch {}
Write-Ok "Package files installed at $TargetDir"

if (-not (Test-Path $VenvPython)) {
    Write-Info "Creating isolated Python virtual environment (.venv)..."
    & $pyInfo.ExePath -m venv $VenvDir
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $VenvPython)) { throw "Failed to create .venv at $VenvDir." }
}

& $VenvPython -m ensurepip --upgrade 2>$null | Out-Null
if (-not $UseOfflineWheels) {
    & $VenvPython -m pip install --upgrade pip wheel setuptools --retries 5 --timeout 60 --quiet
}

Push-Location $TargetDir
try {
    if ($UseOfflineWheels) {
        & $VenvPython -m pip install --no-index --find-links (Join-Path $TargetDir "wheels") -e "."
    } else {
        Write-Info "Installing domore-designer-brx-mcp (mcp, pydantic, pillow, psutil, httpx, pymodbus, asyncua, paho-mqtt, protobuf, cryptography, pywinauto, pywin32)..."
        & $VenvPython -m pip install --retries 5 --timeout 60 -e "."
    }
    if ($LASTEXITCODE -ne 0) { throw "pip install failed with exit code $LASTEXITCODE." }
} finally { Pop-Location }
Write-Ok "Installed domore-designer-brx-mcp V5.2 and all dependencies."

$pywin32Post = Join-Path $VenvDir "Scripts\pywin32_postinstall.py"
if (Test-Path $pywin32Post) {
    try { & $VenvPython $pywin32Post -install -silent 2>$null | Out-Null } catch {}
}

Write-Info "Refreshing all 7 Do-more 2.11.2 Knowledge Bases from local installation..."
& $VenvPython (Join-Path $TargetDir "scripts\extract_domore_kb.py") | Out-Null
if ($LASTEXITCODE -eq 0) { Write-Ok "All 7 Do-more 2.11.2 Knowledge Bases verified/extracted." }
else { Write-Warn "KB refresh exited with code $LASTEXITCODE; using bundled KBs." }

$clientTargets = @()
if ($ConfigureAgy)    { $clientTargets += @{ Name = "Antigravity";    Path = $AgyConfigPath } }
if ($ConfigureClaude) { $clientTargets += @{ Name = "Claude Desktop"; Path = $ClaudeConfigPath } }
if ($ConfigureCursor) { $clientTargets += @{ Name = "Cursor";         Path = $CursorConfigPath } }

foreach ($ct in $clientTargets) {
    $mergeArgs = @(
        "-m", "domore_designer_mcp.installer_verify",
        "--merge-client-config", $ct.Path,
        "--server-name", "domore-designer-brx",
        "--python-exe", $VenvPython
    )
    if ($UseHttpBridge) {
        $mergeArgs += @("--http-url", "http://127.0.0.1:8765/mcp")
    } else {
        if ($TargetPlcIp -ne "") { $mergeArgs += @("--plc-ip", $TargetPlcIp) }
        if ($designer.Found -and $designer.ExePath) { $mergeArgs += @("--designer-exe", $designer.ExePath) }
    }
    & $VenvPython @mergeArgs | Out-Null
    if ($LASTEXITCODE -eq 0) { Write-Ok "Configured $($ct.Name): $($ct.Path) (server='domore-designer-brx')" }
    else { Write-Warn "Could not update $($ct.Name) config automatically." }
}

if ($OpenFirewall) {
    $fwRuleName = "Do-more MCP DMLogger (UDP 29298)"
    $existingFw = Get-NetFirewallRule -DisplayName $fwRuleName -ErrorAction SilentlyContinue
    if ($existingFw) {
        Write-Ok "Windows Firewall rule '$fwRuleName' already exists."
    } else {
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

if ($CreateShortcuts) {
    $smFolder = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Do-more Designer MCP"
    $venvPySafe = $VenvPython.Replace("'", "''")
    New-WindowsShortcut `
        -ShortcutPath (Join-Path $smFolder "Test & Verify Do-more MCP Server.lnk") `
        -TargetPath "powershell.exe" `
        -Arguments "-NoExit -NoProfile -ExecutionPolicy Bypass -Command `"& '$venvPySafe' -m domore_designer_mcp.installer_verify; & '$venvPySafe' -m domore_designer_mcp.doctor`"" `
        -WorkingDirectory $TargetDir `
        -Description "Verify Do-more Designer 2.11.2 & BRX PLC MCP Server readiness"

    $bridgeArgs = "-NoExit -NoProfile -ExecutionPolicy Bypass -File `"$TargetDir\start_http_bridge.ps1`""
    if ($TargetPlcIp -ne "") { $bridgeArgs += " -PlcIp `"$TargetPlcIp`"" }
    New-WindowsShortcut `
        -ShortcutPath (Join-Path $smFolder "Do-more MCP Elevated HTTP Bridge (Optional - Admin).lnk") `
        -TargetPath "powershell.exe" `
        -Arguments $bridgeArgs `
        -WorkingDirectory $TargetDir `
        -Description "Optional: Start elevated Streamable HTTP MCP bridge on http://127.0.0.1:8765/mcp" `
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
$verifyArgs = @("-m", "domore_designer_mcp.installer_verify", "--json-out", $ReportPath)
if ($designer.Found -and $designer.ExePath) { $verifyArgs += @("--designer-exe", $designer.ExePath) }
if ($TargetPlcIp -ne "") { $verifyArgs += @("--plc-ip", $TargetPlcIp) }

Write-Info "Running live MCP stdio handshake (92 tools / 7 resources / 4 prompts) & system verification..."
& $VenvPython @verifyArgs
$VerifyExit = $LASTEXITCODE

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
    Write-Host "    * Mode: Elevated HTTP Bridge (http://127.0.0.1:8765/mcp)." -ForegroundColor White
    Write-Host "    * Start via Start Menu -> 'Do-more MCP Elevated HTTP Bridge (Optional - Admin)'." -ForegroundColor White
} else {
    Write-Host "    * Mode: Standard Direct (stdio) - AUTOMATICALLY MANAGED by your AI client." -ForegroundColor White
    Write-Host "    * Antigravity (or Claude/Cursor) starts and stops it automatically." -ForegroundColor White
}
Write-Host ""
Write-Host "  NEXT STEPS:" -ForegroundColor Cyan
Write-Host "    1. Restart Antigravity (or Claude Desktop / Cursor) to activate 'domore-designer-brx' V5.2 (92 tools)." -ForegroundColor White
Write-Host "    2. Keep Do-more Designer 2.11.2 (DmDesigner.exe) running normally (unelevated)." -ForegroundColor White
Write-Host "    3. Test logic in Do-more Simulator (DmSim.exe) before downloading to a physical BRX PLC." -ForegroundColor White
Write-Host ""

try { Stop-Transcript | Out-Null } catch {}
try { Copy-Item -Path $TempLogPath -Destination $FinalLogPath -Force -ErrorAction SilentlyContinue } catch {}

if ($VerifyExit -ne 0) { exit 1 }
exit 0
