@echo off
setlocal
pushd "%~dp0mt5-screen-trader" || exit /b 1
powershell.exe -NoProfile -File ".\setup-assistant.ps1"
if errorlevel 1 pause
popd
