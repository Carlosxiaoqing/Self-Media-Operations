#!/usr/bin/env bash
# 用 Cloudflare Tunnel 把本机工作台暴露到公网（macOS / Linux）。需要先运行 start.sh。
# 不带参数：临时地址（*.trycloudflare.com，每次启动都会变，适合先试用）
# 带参数：  bash scripts/tunnel.sh 隧道名   —— 使用你在 Cloudflare 上配置好的固定域名隧道
set -e
cd "$(dirname "$0")/.."
command -v cloudflared >/dev/null || { echo "❌ 没有找到 cloudflared。macOS 请运行：brew install cloudflared"; exit 1; }
grep -q '^SMO_PASSWORD=..*' .env 2>/dev/null || { echo "❌ 公网访问前必须在 .env 里设置 SMO_PASSWORD=你的密码，并重启工作台"; exit 1; }
if [ -n "$1" ]; then
  exec cloudflared tunnel run "$1"
else
  echo "▶ 正在创建临时公网地址，看到 https://xxxx.trycloudflare.com 后用手机/其他电脑打开即可"
  exec cloudflared tunnel --url http://127.0.0.1:8000
fi
