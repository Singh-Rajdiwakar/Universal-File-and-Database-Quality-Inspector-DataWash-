@echo off
setlocal
cd /d "%~dp0"
title DataWash - Data Quality Inspector
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" launch.py
  goto done
)
where py >nul 2>nul
if not errorlevel 1 (
  py -3 launch.py
  goto done
)
where python >nul 2>nul
if not errorlevel 1 (
  python launch.py
  goto done
)
echo Install 64-bit Python 3.12, 3.13 or 3.14 from python.org, then try again.
pause
exit /b 1
:done
if errorlevel 1 (
  echo.
  echo DataWash could not start. See README.md for the manual setup.
  pause
  exit /b 1
)
endlocal
