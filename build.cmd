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
echo Preparing local Python 3.14.11 from python.org, verified by SHA-256...
powershell.exe -NoLogo -NoProfile -NonInteractive -Command ^
  "$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue';" ^
  "$dir='.gw2-build\python-3.14.11'; $zip='.gw2-build\downloads\python-3.14.11-embed-amd64.zip';" ^
  "$hash='52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964';" ^
  "New-Item -ItemType Directory -Force '.gw2-build\downloads' | Out-Null;" ^
  "if (!(Test-Path -LiteralPath $zip) -or (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ne $hash) {" ^
  "  if ($env:GW2_OFFLINE) { throw 'Missing cached Python. Connect once or set GW2_PYTHON.' };" ^
  "  [Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12;" ^
  "  Invoke-WebRequest -UseBasicParsing -Uri 'https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip' -OutFile $zip };" ^
  "if ((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ne $hash) { throw 'Python checksum mismatch' };" ^
  "$tmp='.gw2-build\python-'+[Guid]::NewGuid().ToString('N');" ^
  "Expand-Archive -LiteralPath $zip -DestinationPath $tmp; [IO.Directory]::Move((Resolve-Path -LiteralPath $tmp).Path,(Join-Path $pwd $dir))"
if errorlevel 1 goto failed

:run
"%GW2_PYTHON%" -X utf8 -u tools\build_client.py %*
if errorlevel 1 goto failed
popd
exit /b 0

:failed
echo Build failed or cancelled. See client\README.md for help.
if "%~1"=="" pause
popd
exit /b 1
