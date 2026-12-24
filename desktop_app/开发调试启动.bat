@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"
start "" ".venv\Scripts\pythonw.exe" "main.py"
