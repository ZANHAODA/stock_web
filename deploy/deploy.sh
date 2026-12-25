#!/usr/bin/env bash
# 一条命令部署 / 更新：Docker + Caddy(HTTPS) + SQLite + 每日备份
#
# 用法（在服务器上，代码已解压到 /opt/stock_web）：
#   sudo bash deploy/deploy.sh                # 先用 IP 访问（HTTP）
#   sudo bash deploy/deploy.sh stock.xx.com   # 绑定域名（Caddy 自动签 HTTPS）
#
# 可重复执行：已装 Docker 会跳过安装，已存在 .env 不会覆盖，等于「更新并重启」。

set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEPLOY_DIR="$APP_DIR/deploy"
DOMAIN_ARG="${1:-}"
PORT=8000

info() { printf '\033[1;36m[deploy]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[warn]\033[0m %s\n' "$*"; }
fail() { printf '\033[1;31m[error]\033[0m %s\n' "$*" >&2; exit 1; }

[ -f "$APP_DIR/backend/main.py" ] || fail "请在项目根目录执行（未找到 backend/main.py）：$APP_DIR"
[ -f "$DEPLOY_DIR/docker-compose.yml" ] || fail "缺少 deploy/docker-compose.yml"

# ---------------------------------------------------------------- 1. Docker
if ! command -v docker >/dev/null 2>&1; then
  info "未检测到 Docker，开始安装（约 1 分钟）..."
  if command -v apt-get >/dev/null 2>&1; then
    curl -fsSL https://get.docker.com | sh
  elif command -v dnf >/dev/null 2>&1; then
    curl -fsSL https://get.docker.com | sh
  elif command -v yum >/dev/null 2>&1; then
    curl -fsSL https://get.docker.com | sh
  else
    fail "未知发行版，请手动安装 Docker 后重跑"
  fi
  systemctl enable --now docker >/dev/null 2>&1 || true
fi

DOCKER="docker"
if ! docker info >/dev/null 2>&1; then
  if [ "$(id -u)" -eq 0 ]; then
    DOCKER="docker"
  else
    DOCKER="sudo docker"
  fi
fi

if ! $DOCKER compose version >/dev/null 2>&1; then
  info "安装 docker compose 插件..."
  if command -v apt-get >/dev/null 2>&1; then
    $DOCKER run --rm -v /usr/local/lib/docker/cli-plugins:/plugins alpine:3.20 \
      sh -c "apk add --no-cache curl >/dev/null && curl -fsSL -o /plugins/docker-compose \
      https://github.com/docker/compose/releases/latest/download/docker-compose-linux-\$(uname -m)"
    chmod +x /usr/local/lib/docker/cli-plugins/docker-compose 2>/dev/null || true
  fi
  $DOCKER compose version >/dev/null 2>&1 || fail "docker compose 安装失败，请手动安装 compose 插件"
fi

# ---------------------------------------------------------------- 2. 内存兜底
MEM_MB="$(awk '/MemTotal/ {printf "%d", $2/1024}' /proc/meminfo 2>/dev/null || echo 4096)"
if [ "$MEM_MB" -lt 1800 ] && [ ! -f /swapfile ]; then
  warn "内存仅 ${MEM_MB}MB，创建 2GB swap 以免构建时 OOM..."
  fallocate -l 2G /swapfile 2>/dev/null || dd if=/dev/zero of=/swapfile bs=1M count=2048 status=none
  chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

# ---------------------------------------------------------------- 3. .env
if [ -n "$DOMAIN_ARG" ]; then
  SITE_ADDR="$DOMAIN_ARG"
elif [ -f "$DEPLOY_DIR/.env" ]; then
  SITE_ADDR="$(grep -E '^DOMAIN=' "$DEPLOY_DIR/.env" | head -1 | cut -d= -f2-)"
else
  SITE_ADDR=":80"
fi

if [ ! -f "$DEPLOY_DIR/.env" ]; then
  info "生成 deploy/.env（DOMAIN=$SITE_ADDR）"
  cat > "$DEPLOY_DIR/.env" <<EOF
DOMAIN=$SITE_ADDR
TZ=Asia/Shanghai
EOF
elif [ -n "$DOMAIN_ARG" ] && [ "$SITE_ADDR" != "$(grep -E '^DOMAIN=' "$DEPLOY_DIR/.env" | head -1 | cut -d= -f2-)" ]; then
  info "更新 deploy/.env 的 DOMAIN -> $SITE_ADDR"
  sed -i "s|^DOMAIN=.*|DOMAIN=$SITE_ADDR|" "$DEPLOY_DIR/.env"
fi

mkdir -p "$APP_DIR/backend/data" "$DEPLOY_DIR/backups"

# ---------------------------------------------------------------- 4. 判断是否启用隧道
USE_TUNNEL=0
if grep -qE '^TUNNEL_TOKEN=.+' "$DEPLOY_DIR/.env" 2>/dev/null; then
  USE_TUNNEL=1
  TUNNEL_HOST="$(grep -E '^TUNNEL_HOST=' "$DEPLOY_DIR/.env" | head -1 | cut -d= -f2- || true)"
  info "检测到 TUNNEL_TOKEN：启用 Cloudflare Tunnel，HTTPS 由 Cloudflare 提供，停用 Caddy"
  $DOCKER compose stop caddy >/dev/null 2>&1 || true
fi

# ---------------------------------------------------------------- 5. 构建启动
cd "$DEPLOY_DIR"
info "构建并启动（首次约 2~5 分钟）..."
if [ "$USE_TUNNEL" -eq 1 ]; then
  $DOCKER compose --profile tunnel up -d --build
else
  $DOCKER compose up -d --build
fi

# ---------------------------------------------------------------- 5. 等待健康检查
info "等待服务就绪..."
READY=0
for i in $(seq 1 60); do
  if curl -fsS "http://127.0.0.1:${PORT}/api/health" >/tmp/health.json 2>/dev/null; then
    READY=1
    break
  fi
  sleep 2
done
if [ "$READY" -ne 1 ]; then
  $DOCKER compose logs --tail 40 web
  fail "服务启动超时，见上方日志"
fi

# ---------------------------------------------------------------- 6. 结果
PUBLIC_IP="$(curl -fsS --max-time 5 https://api.ipify.org 2>/dev/null || hostname -I | awk '{print $1}')"
if [ "$USE_TUNNEL" -eq 1 ]; then
  URL="${TUNNEL_HOST:+https://$TUNNEL_HOST}"
  [ -z "$URL" ] && URL="https://<你的 Cloudflare 域名>（见 Cloudflare 隧道 Public Hostname）"
elif [ "${SITE_ADDR#:}" != "$SITE_ADDR" ]; then
  URL="http://${PUBLIC_IP}"
else
  URL="https://${SITE_ADDR}"
fi

echo
info "部署完成 ✅  访问地址：$URL"
info "健康检查：$(cat /tmp/health.json)"
[ "$USE_TUNNEL" -eq 1 ] && info "查看隧道状态：docker compose logs -f tunnel"
echo
cat <<EOF
常用命令（在 $DEPLOY_DIR 目录）：
  docker compose ps                  # 查看容器状态
  docker compose logs -f web         # 实时日志
  docker compose restart web         # 重启
  docker compose exec backup ls -l /backups   # 查看备份

数据库：$APP_DIR/backend/data/stock_web.db（SQLite，自动建表，无需手写 SQL）
EOF
