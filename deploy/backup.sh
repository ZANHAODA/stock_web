#!/bin/sh
# SQLite 每日备份：用 .backup 做一致性快照（运行中也可安全执行）
set -eu

DB="${DB_PATH:-/data/stock_web.db}"
OUT="${BACKUP_DIR:-/backups}"
KEEP="${KEEP_DAYS:-14}"

if [ ! -f "$DB" ]; then
  echo "[backup] 未找到数据库：$DB"
  exit 0
fi

mkdir -p "$OUT"
STAMP="$(date +%Y%m%d-%H%M%S)"
TARGET="$OUT/stock_web-$STAMP.db"

sqlite3 "$DB" ".backup '$TARGET'"
gzip -f "$TARGET"

# 只保留最近 KEEP 天
find "$OUT" -name 'stock_web-*.db.gz' -mtime +"$KEEP" -delete

echo "[backup] 完成：$TARGET.gz（保留 $KEEP 天）"

# 可选：上传到对象存储（GCS / Oracle Object Storage / R2），在宿主机配置 rclone 后取消注释
# if command -v rclone >/dev/null 2>&1; then
#   rclone copy "$TARGET.gz" remote:stock-web-backup/ || true
# fi
