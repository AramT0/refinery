@echo off
rem Starts the plugin's MCP server, scripts\server.py, with REFINERY_PYTHON
rem or the first Python 3.12+ found.
setlocal
rem Or Windows would start a git.exe or py.exe of the project instead of the real one.
set "NoDefaultCurrentDirectoryInExePath=1"
set "SERVER=%~dp0..\scripts\server.py"
set "CHECK=import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)"

if defined REFINERY_PYTHON (
    "%REFINERY_PYTHON%" "%SERVER%" %*
    exit /b
)

rem py takes the newest Python, unless the user set another one.
py -c "%CHECK%" >nul 2>&1 && goto py
python -c "%CHECK%" >nul 2>&1 && goto python
python3 -c "%CHECK%" >nul 2>&1 && goto python3
py -3.13 -c "%CHECK%" >nul 2>&1 && goto py313
py -3.12 -c "%CHECK%" >nul 2>&1 && goto py312
echo refinery: Python 3.12 or newer was not found. Install it, or set REFINERY_PYTHON to its path. 1>&2
exit /b 1

:py
py "%SERVER%" %*
exit /b
:python
python "%SERVER%" %*
exit /b
:python3
python3 "%SERVER%" %*
exit /b
:py313
py -3.13 "%SERVER%" %*
exit /b
:py312
py -3.12 "%SERVER%" %*
exit /b
