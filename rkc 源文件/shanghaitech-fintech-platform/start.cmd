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
docker compose up -d --build --wait || goto failed
echo Dashboard ready at http://localhost:3000
if /i not "%~1"=="--no-browser" start "" "http://localhost:3000"
popd
exit /b 0

:failed
echo Startup failed. Check the message above and run docker compose logs --tail 50.
popd
if /i not "%~1"=="--no-browser" pause
exit /b 1
