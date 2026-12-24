@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"
title 打包纯净单文件 EXE - 三角洲 24H 净收益桌面版
".venv\Scripts\python.exe" "build_exe.py"
echo.
pause
