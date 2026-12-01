@echo off
cd /d "%~dp0"
title Campus Network Auto Login - Install
echo ============================================
echo   Campus Network Auto Login / Install
echo ============================================
echo.

set "PY="
where python >nul 2>nul
if %errorlevel%==0 set "PY=python"
if not defined PY (
    where py >nul 2>nul
    if %errorlevel%==0 set "PY=py"
)
if not defined PY (
    for /d %%P in ("%LOCALAPPDATA%\Programs\Python\Python3*") do (
        if exist "%%P\python.exe" set "PY=%%P\python.exe"
    )
)
if not defined PY (
    for %%V in (313 312 311 310 39) do (
        if exist "C:\Python%%V\python.exe" set "PY=C:\Python%%V\python.exe"
    )
)
if not defined PY (
    echo [ERROR] Python not found.
    echo          Install Python 3.10+ first, then run this file again.
    echo.
    pause
    exit /b 1
)

echo Using interpreter: %PY%
echo.
%PY% install_autostart.py
echo.
echo --------------------------------------------
echo Done. It will auto-login from now on.
echo To change account, edit config.ini (no restart needed).
echo --------------------------------------------
echo.
pause
