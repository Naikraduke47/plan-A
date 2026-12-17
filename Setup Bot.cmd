@echo off
setlocal
set "PSModulePath=%SystemRoot%\System32\WindowsPowerShell\v1.0\Modules"
pushd "%~dp0" || exit /b 1
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy RemoteSigned -File ".\installer\setup-zip.ps1"
set "result=%errorlevel%"
if not "%result%"=="0" (
  echo Extract the entire trusted GitHub ZIP and check Windows permissions before retrying.
  pause
)
popd
exit /b %result%
