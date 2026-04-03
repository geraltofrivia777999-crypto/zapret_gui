@echo off
:: Run Zapret2 GUI as Administrator (required for WinDivert driver)
cd /d "%~dp0"
powershell -Command "Start-Process python -ArgumentList 'gui.py' -Verb RunAs -WorkingDirectory '%cd%'"
