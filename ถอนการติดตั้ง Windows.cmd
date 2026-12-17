@echo off
setlocal
set "PSModulePath=%SystemRoot%\System32\WindowsPowerShell\v1.0\Modules"
pushd "%~dp0" || exit /b 1
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy RemoteSigned -File ".\mt5-screen-trader\uninstall.ps1"
set "result=%errorlevel%"
if not "%result%"=="0" pause
popd
exit /b %result%
