@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
pushd "%~dp0"
if errorlevel 1 exit /b 1
python -X utf8 -m libraries.execution.entry
set "runExitCode=%errorlevel%"
popd
if not "%runExitCode%"=="0" pause
exit /b %runExitCode%
