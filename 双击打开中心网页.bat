@echo off
setlocal
chcp 65001 >nul
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0deploy\open_center_web.ps1"
if errorlevel 1 (
  echo 中心网页未打开。请查看上方错误并按 docs\CENTER_WINDOWS.md 完成首次安装。
  pause
  exit /b 1
)
exit /b 0
