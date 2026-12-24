@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"
title 三角洲行动 · 24H 净收益终端
echo ============================================================
echo   三角洲行动 · 24H 净收益终端 (G.T.I. PROFIT TERMINAL v2.0)
echo   正在启动本地服务并自动打开浏览器...
echo   关闭本黑窗口即停止服务，数据自动保存在 data\ 目录
echo ============================================================
echo.
py -3.11 "server.py"
if errorlevel 1 (
  echo 未检测到 py -3.11，尝试默认 python...
  python "server.py"
)
echo.
echo 服务已退出。若出现报错信息，请查看上方提示。
pause
