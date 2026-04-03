@echo off
title Zapret2 GUI Launcher
cd /d "%~dp0"

:: Check for Python
python --version >nul 2>&1
if errorlevel 1 (
    echo Python not found. Please install Python 3.8+ from https://python.org
    echo Make sure to check "Add Python to PATH" during installation.
    pause
    exit /b 1
)

:: Run GUI (requires admin for WinDivert)
echo Starting Zapret2 GUI...
python gui.py
pause
