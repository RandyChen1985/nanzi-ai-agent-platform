#!/bin/bash
# NanZi 预发停止（对齐 Mozi：docker-compose.stage.yml + .env.stage）
set -e

SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
cd "$SCRIPT_DIR"

COMPOSE_FILE="docker-compose.stage.yml"
ENV_FILE=".env.stage"

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

echo -e "${YELLOW}=== NanZi stage 停止 ===${NC}"

if [ ! -f "$ENV_FILE" ]; then
    echo -e "${YELLOW}未找到 ${ENV_FILE}，仍尝试 down compose${NC}"
    ENV_ARGS=()
else
    ENV_ARGS=(--env-file "$ENV_FILE")
fi

if docker compose version >/dev/null 2>&1; then
    docker compose "${ENV_ARGS[@]}" -f "$COMPOSE_FILE" down 2>/dev/null || true
else
    docker-compose "${ENV_ARGS[@]}" -f "$COMPOSE_FILE" down 2>/dev/null || true
fi

echo -e "${GREEN}✓ stage 栈已停止${NC}"
