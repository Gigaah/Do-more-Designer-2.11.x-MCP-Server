@echo off
title Do-more Designer 2.11.2 & BRX PLC MCP Server - Installer V5.0
setlocal EnableExtensions

set "DOMORE_INSTALL_ROOT=%~dp0"
if "%DOMORE_INSTALL_ROOT:~-1%"=="\" set "DOMORE_INSTALL_ROOT=%DOMORE_INSTALL_ROOT:~0,-1%"
set "DOMORE_PS_SCRIPT=%DOMORE_INSTALL_ROOT%\scripts\SmartInstaller.ps1"

if not exist "%DOMORE_PS_SCRIPT%" (
    echo.
    echo [ERROR] Could not locate scripts\SmartInstaller.ps1 next to INSTALL.bat.
    echo         Make sure you extracted the entire package before running INSTALL.bat.
    echo.
    pause
    exit /b 1
)

powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "try { Unblock-File -Path $env:DOMORE_PS_SCRIPT -ErrorAction SilentlyContinue } catch {}; & $env:DOMORE_PS_SCRIPT -SourceRoot $env:DOMORE_INSTALL_ROOT; exit $LASTEXITCODE"
set "DOMORE_EXIT=%ERRORLEVEL%"

echo.
if "%DOMORE_EXIT%"=="0" (
    echo Installer finished successfully. Press any key to close this window...
) else (
    echo Installer exited with code %DOMORE_EXIT%. Review messages above, then press any key to close...
)
pause >nul
exit /b %DOMORE_EXIT%
