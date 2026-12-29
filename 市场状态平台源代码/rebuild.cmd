@echo off
rem Same checks as start.cmd, but ask Docker to rebuild all application images.
call "%~dp0start.cmd" --build %*
exit /b %errorlevel%
