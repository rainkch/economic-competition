@echo off
setlocal
pushd "%~dp0" || exit /b 1
set "NO_BROWSER="
set "MODE="
:options
if "%~1"=="" goto prepare
if /i "%~1"=="--no-browser" set "NO_BROWSER=1"
if /i "%~1"=="--reuse" set "MODE=reuse"
if /i "%~1"=="--build" set "MODE=build"
shift
goto options

:prepare
where docker.exe >nul 2>nul
if errorlevel 1 set "PATH=%LOCALAPPDATA%\Programs\DockerDesktop\resources\bin;%ProgramFiles%\Docker\Docker\resources\bin;%PATH%"
where docker.exe >nul 2>nul
if errorlevel 1 (
    echo Docker Desktop was not found. Install Docker Desktop and try again.
    goto failed
)
docker info >nul 2>nul
if errorlevel 1 (
    echo Starting Docker Desktop...
    docker desktop start --timeout 120 || goto failed
)
set "PULL_OPTION="
if exist "offline\" (
    docker compose config --quiet || goto failed
    if not exist "data\raw\*.zip" if not exist "data\warehouse\fintech_platform.db" (
        docker volume inspect fintech-market-source_warehouse_data >nul 2>nul || (
            echo No competition data. Copy the authorized data\raw folder first. See OFFLINE.md.
            goto failed
        )
    )
    call scripts\load-offline.cmd || goto failed
    set "PULL_OPTION=--pull never"
    goto launch
)
if not exist ".env" (
    python -c "import secrets" >nul 2>nul
    if errorlevel 1 (
        echo No host Python. Compose will generate credentials in its private volume.
    ) else (
        python scripts\gen_env.py || goto failed
    )
)
docker compose config --quiet || goto failed

set "BUILD_OPTION="
if "%MODE%"=="reuse" set "BUILD_OPTION=-Reuse"
if "%MODE%"=="build" set "BUILD_OPTION=-ForceBuild"
powershell.exe -NoProfile -NonInteractive -File ".\scripts\ensure-images.ps1" -StartPlatform %BUILD_OPTION% || goto failed
goto verify

:launch
echo Starting services. Upgrading an older warehouse may take several minutes.
echo To follow progress in another window, run docker compose logs -f init-data
docker compose up -d --no-build %PULL_OPTION% --wait || goto diagnostics
:verify
docker compose exec -T api-gateway python -c "import json,urllib.request as u,sys; r=json.load(u.urlopen('http://127.0.0.1:8000/api/v1/system/release',timeout=10)); print('Warehouse',r.get('origin'),r.get('as_of'),r.get('model_version'),'aligned=',r.get('aligned')); sys.exit(0 if r.get('aligned') else 1)" || goto diagnostics
echo Dashboard ready at http://127.0.0.1:3100
if exist ".env" echo Local login credentials are stored in .env
if not defined NO_BROWSER start "" "http://127.0.0.1:3100"
popd
exit /b 0

:diagnostics
docker compose ps -a --format "table {{.Service}}\t{{.Status}}"
docker compose logs --tail 12 init-data flink-submit web-frontend
if "%MODE%"=="reuse" echo Run start.cmd without --reuse to check for updated images.
:failed
echo Startup failed. Check the message above.
popd
if not defined NO_BROWSER pause
exit /b 1
