@echo off
rem Starts the code-quality MCP server through engine\launcher.py.
rem Picks CODE_QUALITY_PYTHON, or the first Python 3.12+ found. With no
rem such Python, any Python runs the launcher so it can report the problem.
setlocal
set "LAUNCHER=%~dp0..\engine\launcher.py"

if defined CODE_QUALITY_PYTHON (
    "%CODE_QUALITY_PYTHON%" "%LAUNCHER%" %*
    exit /b
)

set "CHECK=import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)"

py -3.13 -c "%CHECK%" >nul 2>&1 && goto py313
py -3.12 -c "%CHECK%" >nul 2>&1 && goto py312
python -c "%CHECK%" >nul 2>&1 && goto python
python3 -c "%CHECK%" >nul 2>&1 && goto python3
py -c "%CHECK%" >nul 2>&1 && goto py

rem No Python 3.12+: let any Python report the problem.
py -c "pass" >nul 2>&1 && goto py
python -c "pass" >nul 2>&1 && goto python
echo code-quality: Python 3.12 or newer was not found. Install it, or set CODE_QUALITY_PYTHON to its path. 1>&2
exit /b 1

:py313
py -3.13 "%LAUNCHER%" %*
exit /b
:py312
py -3.12 "%LAUNCHER%" %*
exit /b
:python
python "%LAUNCHER%" %*
exit /b
:python3
python3 "%LAUNCHER%" %*
exit /b
:py
py "%LAUNCHER%" %*
exit /b
