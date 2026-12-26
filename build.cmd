@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || exit /b 1

rem No administrator rights, global installation, or execution of the game package.
if defined GW2_PYTHON goto run
set "GW2_PYTHON=.gw2-build\python-3.14.11\python.exe"
if exist "%GW2_PYTHON%" goto run
set "GW2_OFFLINE="
for %%A in (%*) do (
    if /i "%%~A"=="--offline" set "GW2_OFFLINE=1"
    if /i "%%~A"=="--play" set "GW2_OFFLINE=1"
)
echo Preparing local Python 3.14.11...
powershell.exe -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "build_support\bootstrap_python.ps1" -WorkDir "%CD%\.gw2-build"
if errorlevel 1 goto failed
if not exist "%GW2_PYTHON%" (
    echo PowerShell did not prepare Python. See client\README.md or set GW2_PYTHON.
    goto failed
)

:run
"%GW2_PYTHON%" -X utf8 -u build_support\build_client.py %*
if errorlevel 1 goto failed
popd
exit /b 0

:failed
echo Build failed or cancelled. See client\README.md for help.
if "%~1"=="" pause
popd
exit /b 1
