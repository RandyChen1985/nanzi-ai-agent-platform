#!/usr/bin/env bash
# Gate0/1 Docker 路径验收：多实例调度 Leader / Standby / 杀主接管。
#
# 用法：
#   ./verify-ha-gate01.sh                 # 默认 process（2 台）
#   ./verify-ha-gate01.sh process         # 2 台：8012/8013
#   ./verify-ha-gate01.sh process3        # 3 台：8012/8013/8014
#   ./verify-ha-gate01.sh docker          # compose 双容器（需已 up）
#   ./verify-ha-gate01.sh docker3         # compose 三容器（需 ha 示例含 C 且已 up）
#
# process* 使用 REDIS_DB=15，避免打扰本机 ./dev.sh（REDIS_DB=0 / 8002）。
set -euo pipefail

MODE="${1:-process}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DOCKER_DIR="$(cd "$(dirname "$0")" && pwd)"
LOG_DIR="/tmp/nanzi-ha-gate01"
mkdir -p "$LOG_DIR"

PORT_A="${HA_PORT_A:-8012}"
PORT_B="${HA_PORT_B:-8013}"
PORT_C="${HA_PORT_C:-8014}"
REDIS_DB_HA="${HA_REDIS_DB:-15}"
PY="${ROOT}/.venv/bin/python"
export PYTHONPATH="$ROOT"

pass() { echo "✅ $*"; }
fail() { echo "❌ $*" >&2; exit 1; }
info() { echo "→ $*"; }

wait_health() {
  local port="$1" name="$2" i code
  for i in $(seq 1 60); do
    code="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:${port}/health" || true)"
    if [[ "$code" == "200" ]]; then
      pass "${name} /health 200 (port ${port})"
      return 0
    fi
    sleep 2
  done
  fail "${name} /health 未在时限内就绪 (port ${port}, last=${code:-none})"
}

expect_log() {
  local file="$1" pattern="$2" label="$3" i
  for i in $(seq 1 60); do
    if rg -q "$pattern" "$file" 2>/dev/null; then
      pass "$label"
      return 0
    fi
    sleep 2
  done
  fail "$label — 未在日志匹配: $pattern (file=$file)"
}

start_process_instance() {
  local port="$1" node_id="$2" log="$3"
  info "启动 process 实例 ${node_id} @ ${port} (REDIS_DB=${REDIS_DB_HA})"
  "$PY" - "$ROOT" "$PY" "$port" "$node_id" "$REDIS_DB_HA" "$log" <<'PY'
import os, subprocess, sys
root, py, port, node_id, redis_db, log = sys.argv[1:7]
env = os.environ.copy()
env["API_SERVICE_PORT"] = port
env["NODE_ID"] = node_id
env["TASK_SCHEDULER_ENABLED"] = "true"
env["REDIS_DB"] = redis_db
env["EVENT_DISPATCH_WORKER"] = env.get("EVENT_DISPATCH_WORKER") or "0"
env["PYTHONPATH"] = root
with open(log, "w", encoding="utf-8") as fh:
    proc = subprocess.Popen(
        [py, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", port],
        cwd=root,
        stdin=subprocess.DEVNULL,
        stdout=fh,
        stderr=subprocess.STDOUT,
        env=env,
        start_new_session=True,
    )
open(log + ".pid", "w", encoding="utf-8").write(str(proc.pid))
print(proc.pid)
PY
}

stop_pidfile() {
  local pidfile="$1"
  if [[ -f "$pidfile" ]]; then
    local pid
    pid="$(cat "$pidfile")"
    if kill -0 "$pid" 2>/dev/null; then
      kill "$pid" 2>/dev/null || true
      sleep 2
      kill -9 "$pid" 2>/dev/null || true
    fi
    rm -f "$pidfile"
  fi
}

stop_port() {
  local port="$1"
  local pids
  pids="$(lsof -nP -t -iTCP:"$port" -sTCP:LISTEN 2>/dev/null || true)"
  if [[ -n "${pids}" ]]; then
    kill $pids 2>/dev/null || true
    sleep 1
    kill -9 $pids 2>/dev/null || true
  fi
}

cleanup_process() {
  stop_pidfile "${LOG_DIR}/a.log.pid"
  stop_pidfile "${LOG_DIR}/b.log.pid"
  stop_pidfile "${LOG_DIR}/c.log.pid"
  local p
  for p in "$PORT_A" "$PORT_B" "$PORT_C"; do
    stop_port "$p"
  done
}

count_takeover() {
  local n=0 f
  for f in "$@"; do
    if [[ -f "$f" ]] && rg -q "接管调度器 Leader|已接管调度器 Leader" "$f" 2>/dev/null; then
      n=$((n + 1))
    fi
  done
  echo "$n"
}

wait_exactly_one_takeover() {
  local label="$1"
  shift
  local i n
  for i in $(seq 1 60); do
    n="$(count_takeover "$@")"
    if [[ "$n" -eq 1 ]]; then
      # 必须用 ${label}：macOS bash 3.2 会把 $label（ 里的全角括号粘进变量名
      pass "${label}: exactly 1 takeover"
      return 0
    fi
    if [[ "$n" -gt 1 ]]; then
      fail "${label}: split-brain (${n} takeovers)"
    fi
    sleep 2
  done
  fail "${label}: timeout with no takeover (count=$(count_takeover "$@"))"
}

run_process_mode() {
  local nodes="${1:-2}"
  [[ -x "$PY" ]] || fail "缺少 $PY，请先在仓库根建 .venv"
  cleanup_process
  local log_a="${LOG_DIR}/a.log" log_b="${LOG_DIR}/b.log" log_c="${LOG_DIR}/c.log"
  : >"$log_a"
  : >"$log_b"
  : >"$log_c"

  start_process_instance "$PORT_A" "ha-gate01-a" "$log_a"
  wait_health "$PORT_A" "实例A"
  expect_log "$log_a" "Application startup complete|Uvicorn running" "实例A 已启动"

  start_process_instance "$PORT_B" "ha-gate01-b" "$log_b"
  wait_health "$PORT_B" "实例B"
  expect_log "$log_b" "lock:scheduler_leader|Standby 待命" "实例B 进入 Standby"

  if [[ "$nodes" -ge 3 ]]; then
    start_process_instance "$PORT_C" "ha-gate01-c" "$log_c"
    wait_health "$PORT_C" "实例C"
    expect_log "$log_c" "lock:scheduler_leader|Standby 待命" "实例C 进入 Standby"
  fi

  info "停止 Leader(A)，等待剩余节点中恰 1 台接管…"
  stop_pidfile "${LOG_DIR}/a.log.pid"
  stop_port "$PORT_A"

  if [[ "$nodes" -ge 3 ]]; then
    wait_exactly_one_takeover "三机杀主后" "$log_b" "$log_c"
    # 未接管的那台应仍是 Standby（允许已有 Standby 日志；禁止第二份接管）
    if rg -q "接管调度器 Leader|已接管调度器 Leader" "$log_b" 2>/dev/null; then
      wait_health "$PORT_B" "新 Leader(B)"
      if rg -q "接管调度器 Leader|已接管调度器 Leader" "$log_c" 2>/dev/null; then
        fail "B 与 C 都出现接管日志"
      fi
      pass "实例C 保持 Standby（未抢到租约）"
      wait_health "$PORT_C" "仍存活的 Standby(C)"
    else
      wait_health "$PORT_C" "新 Leader(C)"
      pass "实例B 保持 Standby（未抢到租约）"
      wait_health "$PORT_B" "仍存活的 Standby(B)"
    fi
    pass "process3 模式 Gate1 通过（3 机 + 一主两备 + 杀主唯一接管；REDIS_DB=${REDIS_DB_HA}）"
  else
    expect_log "$log_b" "接管调度器 Leader|已接管调度器 Leader" "实例B 已接管 Leader 租约"
    wait_health "$PORT_B" "接管后的实例B"
    pass "process 模式 Gate1 通过（双实例 + Standby + 杀主接管；REDIS_DB=${REDIS_DB_HA}）"
  fi

  info "清理验收进程…"
  cleanup_process
}

run_docker_mode() {
  local nodes="${1:-2}"
  local compose="${DOCKER_DIR}/docker-compose.ha.example.yml"
  [[ -f "$compose" ]] || fail "缺少 $compose"
  command -v docker >/dev/null || fail "未安装 docker"
  info "检查 compose 容器健康…"
  wait_health 8082 "docker A (8082)"
  wait_health 8083 "docker B (8083)"
  if [[ "$nodes" -ge 3 ]]; then
    wait_health 8084 "docker C (8084)"
  fi

  local log_b log_c
  log_b="$(docker logs nanzi-ai-agent-ha-b 2>&1 || true)"
  echo "$log_b" | rg -q "lock:scheduler_leader|Standby 待命" \
    || fail "容器 B 日志未见 Standby"
  if [[ "$nodes" -ge 3 ]]; then
    log_c="$(docker logs nanzi-ai-agent-ha-c 2>&1 || true)"
    echo "$log_c" | rg -q "lock:scheduler_leader|Standby 待命" \
      || fail "容器 C 日志未见 Standby"
    pass "docker3 模式：三 /health + B/C Standby 已见"
    info "杀主：docker stop nanzi-ai-agent-ha-a；再查 B/C 日志，应恰一台出现「接管」"
  else
    pass "docker 模式：双 /health + B Standby 已见"
    info "杀主：docker stop nanzi-ai-agent-ha-a && docker logs -f nanzi-ai-agent-ha-b | rg 接管"
  fi
  pass "docker 模式 Gate1 冒烟通过（接管步骤见上方手工命令）"
}

case "$MODE" in
  process) run_process_mode 2 ;;
  process3) run_process_mode 3 ;;
  docker) run_docker_mode 2 ;;
  docker3) run_docker_mode 3 ;;
  *)
    echo "用法: $0 [process|process3|docker|docker3]" >&2
    exit 2
    ;;
esac
