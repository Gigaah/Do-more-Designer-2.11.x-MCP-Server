@echo off
REM Stdio launcher for Do-more Designer 2.11.1 & BRX PLC MCP Server on Windows 11
setlocal
set SCRIPT_DIR=%~dp0
set VENV_PY=%SCRIPT_DIR%.venv\Scripts\python.exe

if not exist "%VENV_PY%" (
    echo [ERROR] Virtual environment not found. Run install_windows.ps1 first. 1>&2
    exit /b 1
)

"%VENV_PY%" -m domore_designer_mcp.server %*
