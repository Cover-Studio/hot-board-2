@echo off
chcp 65001 >nul
cd /d "%~dp0"
title HotBoard - local

where py >nul 2>nul
if %errorlevel%==0 (
    py build_dict.py
    py server.py
    goto end
)
where python >nul 2>nul
if %errorlevel%==0 (
    python build_dict.py
    python server.py
    goto end
)
echo.
echo Python 3 not found. Install from https://www.python.org/downloads/
echo.

:end
pause
