@echo off
rem Rebuild the backend and web images from the current source, then start the platform.
rem Data volumes are kept. Flink and MinIO images are not rebuilt (use start.cmd --build for those).
setlocal
pushd "%~dp0" || exit /b 1
where docker.exe >nul 2>nul
if errorlevel 1 set "PATH=%LOCALAPPDATA%\Programs\DockerDesktop\resources\bin;%ProgramFiles%\Docker\Docker\resources\bin;%PATH%"
set TRY=0
:build
set /a TRY+=1
echo Building images, attempt %TRY% of 6...
docker compose build api-gateway web-frontend
if not errorlevel 1 goto start
if %TRY% geq 6 goto failed
echo Build failed, usually a dropped connection to Docker Hub. Retrying in 10 seconds...
timeout /t 10 /nobreak >nul
goto build
:start
popd
call "%~dp0start.cmd" --reuse
exit /b %errorlevel%
:failed
echo Build failed 6 times. The old version is still running. Check the network or VPN, then run this again.
popd
pause
exit /b 1
