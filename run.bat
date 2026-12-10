@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PY=%~dp0..\env3.10.64\Scripts\python.exe"
if not exist "%PY%" (
  echo [错误] 未找到 Python: %PY%
  pause
  exit /b 1
)
echo 启动指纹浏览器管理台 ...
echo 访问地址: http://127.0.0.1:5000
"%PY%" app.py
pause
