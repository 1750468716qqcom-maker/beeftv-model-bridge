@echo off
setlocal
set "BTV_NO_PAUSE=1"
call "%~dp0start.cmd" --update
set "btv_exit=%errorlevel%"
pause
exit /b %btv_exit%
