@echo off
title Do-more Designer 2.11.x ^& BRX PLC MCP Server - Installer
setlocal EnableExtensions

set "DMD_INSTALL_ROOT=%~dp0"
if "%DMD_INSTALL_ROOT:~-1%"=="\" set "DMD_INSTALL_ROOT=%DMD_INSTALL_ROOT:~0,-1%"
set "DMD_PS_SCRIPT=%DMD_INSTALL_ROOT%\scripts\SmartInstaller.ps1"

if not exist "%DMD_PS_SCRIPT%" (
    echo.
    echo [ERROR] Could not locate scripts\SmartInstaller.ps1 next to INSTALL.bat.
    echo         Make sure you extracted the entire ZIP archive before running INSTALL.bat.
    echo.
    pause
    exit /b 1
)

powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "try { Unblock-File -Path $env:DMD_PS_SCRIPT -ErrorAction SilentlyContinue } catch {}; & $env:DMD_PS_SCRIPT -SourceRoot $env:DMD_INSTALL_ROOT; exit $LASTEXITCODE"
set "DMD_EXIT=%ERRORLEVEL%"

echo.
if "%DMD_EXIT%"=="0" (
    echo Installer finished successfully. Press any key to close this window...
) else (
    echo Installer exited with code %DMD_EXIT%. Review messages above, then press any key to close...
)
pause >nul
exit /b %DMD_EXIT%
