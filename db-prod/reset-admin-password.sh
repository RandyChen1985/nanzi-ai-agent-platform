#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$ROOT_DIR"
if [[ -x "$ROOT_DIR/.venv/bin/python" ]]; then
    PYTHON_BIN="$ROOT_DIR/.venv/bin/python"
elif [[ -x "$ROOT_DIR/venv/bin/python" ]]; then
    PYTHON_BIN="$ROOT_DIR/venv/bin/python"
else
    PYTHON_BIN="python3"
fi

# 该目录下入口固定按 MySQL 连接（连接参数取项目根 .env / 环境变量里的 MYSQL_*）。
# 必须显式导出：否则 .env 配成 postgresql 时，脚本会误连 PostgreSQL。
export DATABASE_TYPE=mysql

exec "$PYTHON_BIN" "$ROOT_DIR/scripts/reset_admin_password.py" "$@"
