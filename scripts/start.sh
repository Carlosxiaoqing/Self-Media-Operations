#!/usr/bin/env bash
# 启动工作台（macOS / Linux）。用法：bash scripts/start.sh
set -e
cd "$(dirname "$0")/.."

command -v ffmpeg >/dev/null || { echo "❌ 没有找到 ffmpeg。macOS 请运行：brew install ffmpeg"; exit 1; }
PY=$(command -v python3 || command -v python) || { echo "❌ 没有找到 Python 3，请先安装：https://www.python.org/downloads/"; exit 1; }

if [ ! -d .venv ]; then
  echo "▶ 第一次运行：创建虚拟环境并安装依赖（约 1~2 分钟）"
  "$PY" -m venv .venv
fi
. .venv/bin/activate
pip install -q -r requirements.txt

[ -f .env ] || { cp .env.example .env; echo "⚠️ 已生成 .env，请按需填写（阿里云 Key、公网访问密码等）"; }
command -v claude >/dev/null || echo "⚠️ 没有找到 Claude Code（claude 命令），AI 功能暂时不可用"

echo "✅ 工作台地址：http://127.0.0.1:8000   （按 Ctrl+C 停止）"
exec uvicorn app.main:app --host 127.0.0.1 --port 8000
