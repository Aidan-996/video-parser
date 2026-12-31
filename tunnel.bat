@echo off
rem VideoDL - Copyright (c) 2027 Aidan-996, MIT License
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"
title VideoDL - 公网访问(Cloudflare Tunnel)

rem 用 Cloudflare 的免费临时隧道把本机服务暴露到公网,手机 / 其他电脑也能用。
rem 解析仍然走这台电脑的网络(家庭宽带 IP),所以成功率与本地一致;电脑关机服务即停止。

if not exist ".venv\Scripts\python.exe" (
  echo [ERROR] 还没有初始化运行环境,请先双击 run.bat 完成首次安装。
  pause
  exit /b 1
)

rem 公网可见的服务必须带访问口令,否则任何人都能用你的服务和你上传的 Cookies
if not defined VIDEODL_TOKEN (
  set /p "VIDEODL_TOKEN=请设置一个访问口令(打开网页后在「设置 - 访问口令」里填写同样的内容): "
)
if not defined VIDEODL_TOKEN (
  echo [ERROR] 未设置访问口令,已退出。
  pause
  exit /b 1
)

where cloudflared >nul 2>nul
if errorlevel 1 (
  echo 未找到 cloudflared,正在用 winget 安装...
  winget install --id Cloudflare.cloudflared -e --source winget --silent --accept-package-agreements --accept-source-agreements
)

rem 配合 GitHub Pages 上的页面使用时页面与接口不同源,这里放开来源限制(接口已有口令保护)
set "VIDEODL_ORIGINS=*"

start "VideoDL 服务" ".venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8300
echo.
echo 正在建立隧道,稍下方会打印一个 https://xxxx.trycloudflare.com 地址。
echo 把它填到网页右上角「设置 - 服务地址」即可(访问口令也要填)。关闭本窗口即停止。
echo.
cloudflared tunnel --url http://127.0.0.1:8300
pause
