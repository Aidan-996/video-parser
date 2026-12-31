@echo off
rem VideoDL - Copyright (c) 2027 Aidan-996, MIT License
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"
title 视频解析下载器

rem ---------- 定位 Python ----------
set "PYTHON="
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PYTHON=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not defined PYTHON ( where py >nul 2>nul && set "PYTHON=py -3" )
if not defined PYTHON ( where python >nul 2>nul && set "PYTHON=python" )
if not defined PYTHON (
  echo [ERROR] 未找到 Python,请先安装 Python 3.11+: https://www.python.org/downloads/
  pause
  exit /b 1
)

rem ---------- 首次运行:创建虚拟环境并安装依赖 ----------
if not exist ".venv\Scripts\python.exe" (
  echo [1/2] 首次运行:创建虚拟环境并安装依赖(需联网,约 1-2 分钟)...
  "%PYTHON%" -m venv .venv
  if errorlevel 1 goto fail
  ".venv\Scripts\python.exe" -m pip install -q --upgrade pip
  ".venv\Scripts\python.exe" -m pip install -q -r requirements.txt
  if errorlevel 1 goto fail
)

rem ffmpeg 是否可用由程序自动检测(含 winget 安装位置),页面上会显示状态

echo [2/2] 服务启动中: http://127.0.0.1:8300  (浏览器打开此地址使用;按 Ctrl+C 停止服务)
start "" http://127.0.0.1:8300
".venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8300
goto :eof

:fail
echo [ERROR] 依赖安装失败,请检查网络后重新运行。
pause
