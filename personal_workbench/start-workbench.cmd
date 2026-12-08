@echo off
setlocal
set "PSCORE=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\native\powershell\pwsh.exe"
if not exist "%PSCORE%" set "PSCORE=pwsh.exe"
"%PSCORE%" -NoProfile -File "%~dp0start.ps1"
if errorlevel 1 pause
