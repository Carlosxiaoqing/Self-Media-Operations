@echo off
chcp 65001 >nul
rem 用 Cloudflare Tunnel 把本机工作台暴露到公网（Windows）。先双击 start.bat 启动工作台，再双击本文件。
rem 默认生成临时地址（*.trycloudflare.com，每次都会变）；固定域名请见 README。
cd /d "%~dp0\.."
where cloudflared >nul 2>nul || (echo [X] 没有找到 cloudflared，请运行：winget install Cloudflare.cloudflared & pause & exit /b 1)
findstr /r /c:"^SMO_PASSWORD=..*" .env >nul 2>nul || (echo [X] 公网访问前必须在 .env 里设置 SMO_PASSWORD=你的密码，并重启工作台 & pause & exit /b 1)
if "%~1"=="" (
  echo ^> 正在创建临时公网地址，看到 https://xxxx.trycloudflare.com 后用手机/其他电脑打开即可
  cloudflared tunnel --url http://127.0.0.1:8000
) else (
  cloudflared tunnel run %1
)
pause
