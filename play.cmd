@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
if not exist ".gw2-build\client\.gw2-ready" (
    echo Run build.cmd first.
    pause
    popd
    exit /b 1
)
call build.cmd --play %*
set "result=%errorlevel%"
if not "%result%"=="0" pause
popd
exit /b %result%
