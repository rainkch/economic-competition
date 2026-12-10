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
    python scripts\gen_env.py || goto failed
)
if /i "%~1"=="--build" (
    docker compose up -d --build --wait || goto failed
) else (
    docker compose up -d --wait || goto failed
)
echo Dashboard ready at http://127.0.0.1:3100
if exist ".env" (
    for /f "tokens=1,2 delims==" %%A in (.env) do (
        if "%%A"=="ADMIN_DEFAULT_PASSWORD" echo [JWT Admin Login]   username: admin   password: %%B
        if "%%A"=="ANALYST_DEFAULT_PASSWORD" echo [JWT Analyst Login] username: analyst password: %%B
    )
)
if /i not "%~1"=="--no-browser" start "" "http://127.0.0.1:3100"
popd
exit /b 0

:failed
echo Startup failed. Check the message above and run docker compose logs --tail 50.
popd
if /i not "%~1"=="--no-browser" pause
exit /b 1
