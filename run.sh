#!/bin/bash
# -----------------------------------------------------------------------------
# AlphaVacc Backend 启动脚本
# 用法:
#   开发模式: bash run.sh
#   生产模式: bash run.sh prod
# -----------------------------------------------------------------------------

set -e

cd "$(dirname "$0")"

# 默认配置（可通过环境变量覆盖）
export ALPHAVACC_HOST="${ALPHAVACC_HOST:-0.0.0.0}"
export ALPHAVACC_PORT="${ALPHAVACC_PORT:-5000}"
# export ALPHAVACC_API_KEY="your-secret-key"   # 按需启用

MODE="${1:-dev}"

if [ "$MODE" = "prod" ]; then
    echo "=========================================="
    echo " AlphaVacc Backend - Production Mode"
    echo " Listening on ${ALPHAVACC_HOST}:${ALPHAVACC_PORT}"
    echo "=========================================="
    gunicorn \
        --bind "${ALPHAVACC_HOST}:${ALPHAVACC_PORT}" \
        --workers 2 \
        --threads 4 \
        --timeout 600 \
        --keep-alive 120 \
        --access-logfile - \
        --error-logfile - \
        app:app
else
    echo "=========================================="
    echo " AlphaVacc Backend - Development Mode"
    echo " Listening on ${ALPHAVACC_HOST}:${ALPHAVACC_PORT}"
    echo "=========================================="
    python app.py
fi
