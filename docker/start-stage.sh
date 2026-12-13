#!/bin/bash
# NanZi 预发启动（对齐 Mozi：docker-compose.stage.yml + .env.stage）
set -e

SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
cd "$SCRIPT_DIR"

COMPOSE_FILE="docker-compose.stage.yml"
ENV_FILE=".env.stage"
CONTAINER_NAME="nanzi-ai-agent"

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

echo -e "${GREEN}=== NanZi stage 启动 ===${NC}"

if [ ! -f "$ENV_FILE" ]; then
    echo -e "${RED}错误: 找不到 ${ENV_FILE}${NC}"
    echo "请在 docker/ 下准备 .env.stage（命名对齐 Mozi）"
    exit 1
fi

if ! docker images | grep -q "nanzi-ai-agent"; then
    echo -e "${YELLOW}警告: nanzi-ai-agent 镜像不存在${NC}"
    echo "请先构建镜像: ./build_linux_x86.sh <version>"
    exit 1
fi

mkdir -p data mysql-data redis-data
# HOST_DATA_DIR 为绝对路径时一并创建（DooD 沙箱需要）
mkdir -p /data/opt/nanzi-ai-agent/docker/data

compose() {
    if docker compose version >/dev/null 2>&1; then
        docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" "$@"
    else
        docker-compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" "$@"
    fi
}

echo -e "${GREEN}启动 stage 栈（API + MySQL + Redis）...${NC}"
compose up -d

echo -e "${YELLOW}等待服务启动...${NC}"
sleep 5
docker logs "$CONTAINER_NAME" 2>&1 | grep -E "(Connecting to|connected successfully|Redis|Application startup|Uvicorn)" || true
echo ""

if [ "$(docker ps -q -f name=${CONTAINER_NAME})" ]; then
    # 优先展示 .env.stage 里的 APP_PUBLIC_URL
    PUBLIC_URL="$(grep -E '^APP_PUBLIC_URL=' "$ENV_FILE" 2>/dev/null | head -n1 | cut -d= -f2-)"
    PUBLIC_URL="${PUBLIC_URL:-http://127.0.0.1:8082}"
    echo -e "${GREEN}✓ stage 启动成功${NC}"
    echo "  - 管理后台: ${PUBLIC_URL}/"
    echo "  - API 文档: ${PUBLIC_URL}/docs"
    echo "  - 健康检查: curl -sS ${PUBLIC_URL}/health 或 curl -sS http://127.0.0.1:8082/health"
    echo "  - 日志: docker logs -f ${CONTAINER_NAME}"
    echo "  - 停止: ./stop-stage.sh"
else
    echo -e "${RED}✗ API 容器未运行，请查看: docker logs ${CONTAINER_NAME}${NC}"
    exit 1
fi
