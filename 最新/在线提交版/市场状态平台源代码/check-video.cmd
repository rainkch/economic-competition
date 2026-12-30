@echo off
setlocal
chcp 65001 >nul
set "PYTHONUTF8=1"
if "%~1"=="" goto usage
python -B "%~dp0scripts\check_video.py" "%~f1"
set "rc=%errorlevel%"
if /i not "%~2"=="--no-pause" pause
exit /b %rc%
:usage
echo Drag one MP4 recording onto check-video.cmd to check it.
pause
exit /b 2
