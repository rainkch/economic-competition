@echo off
setlocal EnableDelayedExpansion
rem Called from the package root after Docker Desktop is ready.
if not exist "offline\images.tar" (
    echo Missing offline\images.tar. Extract the complete ZIP before starting.
    exit /b 1
)
if not exist "offline\images.sha256" exit /b 1
set "IMAGES="
for /f "delims=" %%i in ('docker compose config --images ^| sort.exe') do set "IMAGES=!IMAGES! %%i"
if not defined IMAGES exit /b 1
if not exist "offline\loaded.ids" goto import
call :ids > "offline\current.tmp" || goto import
fc /b "offline\current.tmp" "offline\loaded.ids" >nul && goto ready

:import
echo Verifying the offline archive...
powershell.exe -NoProfile -NonInteractive -Command "$s=[IO.File]::OpenRead('offline\images.tar');try{$hash=[BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash($s)).Replace('-','');if($hash -ne [IO.File]::ReadAllText('offline\images.sha256').Trim()){exit 1}}finally{$s.Dispose()}"
if errorlevel 1 (
    echo Archive verification failed. Copy the entire package again.
    exit /b 1
)
echo Loading bundled Linux images. No registry connection is required.
docker image load --input "offline\images.tar" || exit /b 1
call :ids > "offline\loaded.ids" || exit /b 1
:ready
if exist "offline\current.tmp" del /q "offline\current.tmp"
echo Offline images ready.
exit /b 0

:ids
type "offline\images.sha256"
docker image inspect --format "{{.Id}}" %IMAGES% 2>nul
exit /b %errorlevel%
