@echo off
setlocal
pushd "%~dp0" || exit /b 1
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
if not exist ".env" (
    python -c "import secrets" >nul 2>nul
    if errorlevel 1 (
        echo No host Python. Compose will generate credentials in its private volume.
    ) else (
        python scripts\gen_env.py || goto failed
    )
)
if /i "%~1"=="--reuse" (
    docker compose up -d --wait || goto failed
) else (
    docker compose up -d --build --wait || goto failed
)
docker compose exec -T api-gateway python -c "import json,urllib.request as u,sys; r=json.load(u.urlopen('http://127.0.0.1:8000/api/v1/system/release',timeout=10)); print('Warehouse',r.get('origin'),r.get('as_of'),r.get('model_version')); sys.exit(0 if r.get('aligned') else 1)" || goto failed
echo Dashboard ready at http://127.0.0.1:3100
if exist ".env" echo Local login credentials are stored in .env
if /i not "%~1"=="--no-browser" start "" "http://127.0.0.1:3100"
popd
exit /b 0

:failed
echo Startup failed. Check the message above and run docker compose logs --tail 50.
popd
if /i not "%~1"=="--no-browser" pause
exit /b 1
