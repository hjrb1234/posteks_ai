@echo off
setlocal
pushd "%~dp0" || exit /b 1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0check.ps1" %*
set "CHECK_EXIT=%ERRORLEVEL%"
popd
pause
exit /b %CHECK_EXIT%
