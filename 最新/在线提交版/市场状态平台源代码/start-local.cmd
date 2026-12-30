@echo off
setlocal
pushd "%~dp0" || exit /b 1
chcp 65001 >nul
set "PYTHONUTF8=1"
set "PYTHONDONTWRITEBYTECODE=1"
where python.exe >nul 2>nul || goto failed
python -B -m scripts.serve_local %*
if errorlevel 1 goto failed
popd
exit /b 0
:failed
echo Check Python and data/warehouse. See README.md for setup.
popd
if /i not "%~1"=="--check" pause
exit /b 1
