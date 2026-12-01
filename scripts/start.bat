@echo off
chcp 65001 >nul
rem 启动工作台（Windows）。双击运行即可。
cd /d "%~dp0\.."

where ffmpeg >nul 2>nul || (echo [X] 没有找到 ffmpeg，请运行：winget install Gyan.FFmpeg ，装完重新打开本窗口 & pause & exit /b 1)
where python >nul 2>nul || (echo [X] 没有找到 Python，请从 https://www.python.org/downloads/ 安装，安装时勾选 Add Python to PATH & pause & exit /b 1)

if not exist .venv (
  echo ^> 第一次运行：创建虚拟环境并安装依赖（约 1~2 分钟）
  python -m venv .venv
)
call .venv\Scripts\activate.bat
pip install -q -r requirements.txt

if not exist .env (copy .env.example .env >nul & echo [!] 已生成 .env，请用记事本按需填写（阿里云 Key、公网访问密码等）)
where claude >nul 2>nul || echo [!] 没有找到 Claude Code（claude 命令），AI 功能暂时不可用

echo [OK] 工作台地址：http://127.0.0.1:8000   （关闭本窗口即停止）
start "" http://127.0.0.1:8000
uvicorn app.main:app --host 127.0.0.1 --port 8000
pause
