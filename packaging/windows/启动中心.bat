@echo off
setlocal
chcp 65001 >nul
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0launcher.ps1"
if errorlevel 1 (
  echo.
  echo 启动未完成，请查看上方错误信息或联系维护人员。已有数据不会被清除。
  pause
  exit /b 1
)
exit /b 0
