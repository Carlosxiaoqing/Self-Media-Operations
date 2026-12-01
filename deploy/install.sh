#!/usr/bin/env bash
# 自媒体工作台 · 服务器一键部署（Ubuntu 22.04 / 24.04，腾讯云轻量应用服务器）
#
# 在腾讯云控制台点「登录」打开网页终端，粘贴运行：
#   curl -fsSL <本脚本地址> | sudo bash
# 重复运行即为更新/修改配置，不会丢数据。
#
# 安装内容：ffmpeg、中文字体、Python 虚拟环境、nginx（反向代理）、certbot（免费 HTTPS 证书）、
#          systemd 服务（开机自启、崩溃自动重启）、管理命令 smo。
set -euo pipefail

REPO="carlosxiaoqing/self-media-operations"
REF="${SMO_REF:-claude/inspiring-ramanujan-206gwg}"
APP=/opt/smo
DATA=/var/lib/smo
ENV_FILE=$APP/.env
PIP_MIRROR="${SMO_PIP_MIRROR:-https://mirrors.cloud.tencent.com/pypi/simple}"

say()  { printf '\n\033[1;34m▶ %s\033[0m\n' "$*"; }
ok()   { printf '\033[1;32m✔ %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m⚠ %s\033[0m\n' "$*"; }
die()  { printf '\033[1;31m✘ %s\033[0m\n' "$*"; exit 1; }

[ "$(id -u)" = 0 ] || die "请用 root 运行：在命令前加 sudo"
. /etc/os-release
[ "${ID:-}" = ubuntu ] || [ "${ID:-}" = debian ] || die "目前只支持 Ubuntu / Debian 镜像（当前：${PRETTY_NAME:-未知}）"

# 通过 curl | bash 运行时，从终端读取输入
ask() {  # ask 变量名 提示 [默认值] [secret]；预先设置了 SMO_ASK_变量名 环境变量时直接使用（无人值守部署）
  local __var=$1 __prompt=$2 __default=${3:-} __secret=${4:-} __val __preset="SMO_ASK_$1"
  if [ -n "${!__preset+x}" ]; then printf -v "$__var" '%s' "${!__preset}"; return; fi
  if [ -n "$__default" ]; then __prompt="$__prompt [回车保持不变]"; fi
  if [ "$__secret" = secret ]; then read -r -s -p "$__prompt: " __val </dev/tty; echo
  else read -r -p "$__prompt: " __val </dev/tty; fi
  printf -v "$__var" '%s' "${__val:-$__default}"
}
env_get() { [ -f "$ENV_FILE" ] && grep -E "^$1=" "$ENV_FILE" | tail -1 | cut -d= -f2- || true; }

# ------------------------------------------------------------------ 1. 收集配置
say "第 1 步：填写配置（再次运行时直接回车即保持原值）"
ask DOMAIN   "工作台域名（已备案，并已把 A 记录解析到本服务器，如 studio.example.com）" "$(env_get SMO_DOMAIN)"
[ -n "$DOMAIN" ] || die "域名不能为空"
ask EMAIL    "邮箱（用于申请免费 HTTPS 证书和到期提醒）" "$(env_get SMO_CERT_EMAIL)"
OLD_PW=$(env_get SMO_PASSWORD)
while :; do
  ask PW "设置工作台登录密码（至少 8 位，输入时不显示）" "$OLD_PW" secret
  [ ${#PW} -ge 8 ] && break; warn "密码太短，请至少 8 位"
done
ask DEEPSEEK "DeepSeek API Key（platform.deepseek.com 创建，输入时不显示）" "$(env_get DEEPSEEK_API_KEY)" secret
ask DASHSCOPE "阿里云百炼 API Key（配音用，可先留空，输入时不显示）" "$(env_get DASHSCOPE_API_KEY)" secret
TOKEN=$(env_get SMO_CAPTURE_TOKEN); [ -n "$TOKEN" ] || TOKEN=$(head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n')

# ------------------------------------------------------------------ 2. 系统依赖
say "第 2 步：安装系统软件（ffmpeg、中文字体、nginx、证书工具）"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq ffmpeg fonts-wqy-zenhei python3 python3-venv python3-pip git curl rsync unzip \
  nginx certbot python3-certbot-nginx dnsutils >/dev/null
PYV=$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' || die "Python 版本太低（$PYV），请使用 Ubuntu 22.04 或更新的镜像"
ok "系统软件就绪（Python $PYV，$(ffmpeg -version | head -1 | cut -d' ' -f1-3)）"

# ------------------------------------------------------------------ 3. 下载代码
say "第 3 步：下载工作台代码"
TMP=$(mktemp -d)
fetch_code() {
  if [ -n "${SMO_SRC:-}" ]; then cp -r "$SMO_SRC" "$TMP/src" && rm -rf "$TMP/src/.venv" "$TMP/src/data"; return; fi
  if timeout 120 git clone -q --depth 1 -b "$REF" "https://github.com/$REPO.git" "$TMP/src" 2>/dev/null; then return 0; fi
  warn "git clone 失败，改用压缩包下载"
  local url="https://codeload.github.com/$REPO/tar.gz/refs/heads/$REF"
  if timeout 180 curl -fsSL "$url" -o "$TMP/src.tgz" 2>/dev/null; then
    mkdir -p "$TMP/src" && tar -xzf "$TMP/src.tgz" -C "$TMP/src" --strip-components=1 && return 0
  fi
  # 都失败时：使用手动上传的 zip（在 GitHub 页面 Code → Download ZIP，再用网页终端的「上传文件」传到 /root）
  local z; z=$(ls -t /root/*self-media-operations*.zip /home/*/*self-media-operations*.zip 2>/dev/null | head -1 || true)
  if [ -n "$z" ]; then
    unzip -q "$z" -d "$TMP/zip" && mv "$TMP/zip"/*/ "$TMP/src" && return 0
  fi
  return 1
}
fetch_code || die "从 GitHub 下载代码失败（国内网络偶尔连不上 GitHub）。请稍后重试；或在电脑浏览器打开
  https://github.com/$REPO ，切换到分支 $REF，点 Code → Download ZIP，
  再在网页终端里用「上传文件」把 zip 传到 /root 目录，然后重新运行本命令。"
id smo >/dev/null 2>&1 || useradd --system --home "$APP" --shell /usr/sbin/nologin smo
mkdir -p "$APP" "$DATA"
rsync -a --delete --exclude .env --exclude .venv --exclude data "$TMP/src/" "$APP/"
rm -rf "$TMP"
ok "代码已更新到 $APP"

# ------------------------------------------------------------------ 4. Python 依赖
say "第 4 步：安装 Python 依赖（使用腾讯云镜像加速）"
[ -d "$APP/.venv" ] || python3 -m venv "$APP/.venv"
"$APP/.venv/bin/pip" install -q -i "$PIP_MIRROR" --upgrade pip >/dev/null
"$APP/.venv/bin/pip" install -q -i "$PIP_MIRROR" -r "$APP/requirements.txt" \
  || "$APP/.venv/bin/pip" install -q -r "$APP/requirements.txt"   # 镜像不可用时回退到官方源
ok "依赖安装完成"

# ------------------------------------------------------------------ 5. 写配置
say "第 5 步：写入配置"
umask 077
cat > "$ENV_FILE" <<EOF
# 由 deploy/install.sh 生成；修改后运行 smo restart 生效
SMO_DOMAIN=$DOMAIN
SMO_CERT_EMAIL=$EMAIL
SMO_PASSWORD=$PW
SMO_CAPTURE_TOKEN=$TOKEN
SMO_DATA_DIR=$DATA

# AI：DeepSeek（国内直连）
SMO_AI_BACKEND=deepseek
DEEPSEEK_API_KEY=$DEEPSEEK
SMO_DEEPSEEK_MODEL=$(env_get SMO_DEEPSEEK_MODEL | grep . || echo deepseek-chat)

# 配音：阿里云百炼 CosyVoice
DASHSCOPE_API_KEY=$DASHSCOPE
SMO_DASHSCOPE_REGION=cn-beijing
SMO_COSYVOICE_MODEL=cosyvoice-v3-flash
SMO_TTS_PROVIDER=cosyvoice
SMO_FONT=WenQuanYi Zen Hei
EOF
umask 022
chown -R smo:smo "$APP" "$DATA"
chmod 600 "$ENV_FILE"
ok "配置已写入 $ENV_FILE（仅 root 和 smo 可读）"

# ------------------------------------------------------------------ 6. 后台服务
say "第 6 步：配置后台服务（开机自启、崩溃自动重启）"
cat > /etc/systemd/system/smo.service <<EOF
[Unit]
Description=Self-media workbench
After=network-online.target

[Service]
User=smo
WorkingDirectory=$APP
ExecStart=$APP/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
Restart=always
RestartSec=3
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable -q smo
systemctl restart smo
for _ in $(seq 1 30); do curl -fs http://127.0.0.1:8000/api/ping >/dev/null && break; sleep 1; done
curl -fs http://127.0.0.1:8000/api/ping >/dev/null || die "服务没有启动成功，运行 smo logs 查看原因"
ok "工作台服务已启动"

# ------------------------------------------------------------------ 7. nginx + HTTPS
say "第 7 步：配置域名访问和 HTTPS 证书"
cat > /etc/nginx/sites-available/smo <<EOF
server {
    listen 80;
    server_name $DOMAIN;
    client_max_body_size 2g;              # 允许上传较大的视频素材
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_read_timeout 600s;
        proxy_send_timeout 600s;
        proxy_request_buffering off;
    }
}
EOF
ln -sf /etc/nginx/sites-available/smo /etc/nginx/sites-enabled/smo
rm -f /etc/nginx/sites-enabled/default
nginx -t -q && systemctl reload nginx

PUBLIC_IP=$(curl -fs --max-time 3 http://metadata.tencentyun.com/latest/meta-data/public-ipv4 || curl -fs --max-time 5 https://ipinfo.io/ip || true)
RESOLVED=$(dig +short A "$DOMAIN" | tail -1)
HTTPS=no
if [ -n "$PUBLIC_IP" ] && [ "$RESOLVED" != "$PUBLIC_IP" ]; then
  warn "域名 $DOMAIN 当前解析到「${RESOLVED:-无}」，而本服务器公网 IP 是 $PUBLIC_IP。
  请到域名服务商（如腾讯云 DNSPod）添加 A 记录：$DOMAIN → $PUBLIC_IP，生效后运行 smo cert 申请证书。"
elif certbot --nginx -d "$DOMAIN" -m "$EMAIL" --agree-tos --non-interactive --redirect --keep-until-expiring -q; then
  HTTPS=yes; ok "HTTPS 证书申请成功（会自动续期）"
else
  warn "HTTPS 证书申请失败。请确认：① 腾讯云控制台 → 防火墙 已放行 80 和 443 端口；② 域名已备案并解析到本机。处理后运行 smo cert"
fi

# ------------------------------------------------------------------ 8. 管理命令
install -m 755 "$APP/deploy/smo" /usr/local/bin/smo

say "第 8 步：检查 AI 和配音"
[ -n "${SMO_SKIP_CHECK:-}" ] || sudo -u smo "$APP/.venv/bin/python" -m app.services.deepseek || true

URL="http://$DOMAIN"; [ "$HTTPS" = yes ] && URL="https://$DOMAIN"
cat <<EOF

============================================================
 ✅ 部署完成

 工作台地址： $URL
 登录密码：   你刚才设置的密码
 插件口令：   $TOKEN
             （浏览器插件弹窗里：工作台地址填 $URL，口令填上面这串）

 常用命令：   smo status   查看运行状态
             smo logs     查看日志
             smo update   更新到最新代码
             smo restart  修改 .env 后重启
             smo check    检查 DeepSeek 联网搜索/看图等能力
============================================================
EOF
