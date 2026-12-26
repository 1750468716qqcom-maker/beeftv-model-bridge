@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if exist ".venv\Scripts\python.exe" (
  set "btv_py=.venv\Scripts\python.exe"
  goto launch
)
py -3.13 -V >nul 2>&1
if not errorlevel 1 (
  set "btv_py=py -3.13"
  goto launch
)
py -3 -V >nul 2>&1
if not errorlevel 1 (
  set "btv_py=py -3"
  goto launch
)
python --version >nul 2>&1
if errorlevel 1 (
  echo Please install Python 3.13 for Windows from https://www.python.org/downloads/windows/
  goto failed
)
set "btv_py=python"
:launch
%btv_py% -B -X utf8 scripts\bootstrap.py %*
if errorlevel 1 goto failed
exit /b 0
:failed
if not defined BTV_NO_PAUSE pause
exit /b 1
