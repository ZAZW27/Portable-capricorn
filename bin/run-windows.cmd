@echo off
setlocal
set "BIN_DIR=%~dp0"
for %%I in ("%BIN_DIR%..") do set "ASSISTANT_DIR=%%~fI"
set "APP_BIN=%BIN_DIR%win-x64\Capri.exe"

if not exist "%APP_BIN%" (
    echo Capri Windows binary not built yet. Run PowerShell: "%BIN_DIR%build-windows.ps1"
    exit /b 1
)

set "CAPRI_DATA_DIR=%ASSISTANT_DIR%\data"
if not exist "%CAPRI_DATA_DIR%" mkdir "%CAPRI_DATA_DIR%"
start "" "%APP_BIN%" %*
