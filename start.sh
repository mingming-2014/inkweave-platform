#!/usr/bin/env bash
# InkWeave 合笔 · 云端版 Web 应用启动脚本（macOS / Linux）
set -e
cd "$(dirname "$0")"
PORT="${PORT:-8765}"
HOST="${INKWEAVE_HOST:-127.0.0.1}"
# 只在本机使用时用 127.0.0.1；部署到服务器/容器用 0.0.0.0
if [ "${INKWEAVE_PUBLIC:-0}" = "1" ]; then HOST="0.0.0.0"; fi
echo "InkWeave 合笔 启动中… http://127.0.0.1:${PORT}/"
echo "（可用环境变量 PORT / INKWEAVE_HOST 调整；数据在云端账户下）"
exec python3 -m inkweave app --out output --host "$HOST" --port "$PORT" --no-browser
