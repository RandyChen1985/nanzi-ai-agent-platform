#!/usr/bin/env bash
# 集群下事件中心 Gate 冒烟：三进程共享 DB + Redis，worker 全开，
# 入队同一事件多次 → CAS claim 恰 1 次终态；并确认本机 ./dev.sh(8002/REDIS_DB=0) 队列未被动。
#
# 用法：
#   ./docker/verify-ha-events.sh
#
# 隔离：HA 用 REDIS_DB=15；本机开发默认 REDIS_DB=0，互不抢队列。
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LOG_DIR="/tmp/nanzi-ha-events"
mkdir -p "$LOG_DIR"
export VERIFY_HA_ROOT="$ROOT"
export PYTHONPATH="$ROOT"

PORT_A="${HA_PORT_A:-8012}"
PORT_B="${HA_PORT_B:-8013}"
PORT_C="${HA_PORT_C:-8014}"
REDIS_DB_HA="${HA_REDIS_DB:-15}"
DEV_PORT="${DEV_API_PORT:-8002}"
PY="${ROOT}/.venv/bin/python"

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
  fail "${name} /health 未就绪 (port ${port})"
}

stop_pidfile() {
  local f="$1"
  if [[ -f "$f" ]]; then
    local pid
    pid="$(cat "$f" 2>/dev/null || true)"
    if [[ -n "${pid}" ]]; then
      kill "$pid" 2>/dev/null || true
      sleep 1
      kill -9 "$pid" 2>/dev/null || true
    fi
    rm -f "$f"
  fi
}

stop_port() {
  local port="$1" pids
  pids="$(lsof -nP -t -iTCP:"$port" -sTCP:LISTEN 2>/dev/null || true)"
  if [[ -n "${pids}" ]]; then
    kill $pids 2>/dev/null || true
    sleep 1
    kill -9 $pids 2>/dev/null || true
  fi
}

cleanup() {
  stop_pidfile "${LOG_DIR}/a.log.pid"
  stop_pidfile "${LOG_DIR}/b.log.pid"
  stop_pidfile "${LOG_DIR}/c.log.pid"
  local p
  for p in "$PORT_A" "$PORT_B" "$PORT_C"; do
    stop_port "$p"
  done
}

start_instance() {
  local port="$1" node_id="$2" log="$3"
  info "启动 ${node_id} @ ${port} (REDIS_DB=${REDIS_DB_HA}, EVENT_DISPATCH_WORKER=1)"
  "$PY" - "$ROOT" "$PY" "$port" "$node_id" "$REDIS_DB_HA" "$log" <<'PY'
import os, subprocess, sys
root, py, port, node_id, redis_db, log = sys.argv[1:7]
env = os.environ.copy()
env["API_SERVICE_PORT"] = port
env["NODE_ID"] = node_id
env["TASK_SCHEDULER_ENABLED"] = "false"
env["EVENT_DISPATCH_WORKER"] = "1"
env["REDIS_DB"] = redis_db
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

load_dotenv_py() {
  "$PY" - "$@" <<'PY'
import os, sys
from pathlib import Path
root = Path(os.environ["VERIFY_HA_ROOT"])
envp = root / ".env"
if envp.exists():
    for line in envp.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
# remaining args are redis_db then mode
redis_db = int(sys.argv[1])
mode = sys.argv[2]
os.environ["REDIS_DB"] = str(redis_db)

import asyncio

async def queue_len():
    from app.core import redis as r
    from app.core.config import settings
    settings.REDIS_DB = redis_db
    await r.init_redis()
    n = int(await r.redis_client.llen("nanzi:events:dispatch") or 0)
    await r.close_redis()
    print(n)

async def inject_and_wait():
    import uuid
    from datetime import datetime
    from app.core import redis as redis_mod
    from app.core.config import settings
    from app.core.orm import AsyncSessionLocal
    from app.models.event_ingress import InboundEvent
    from app.services.events.dispatch_queue import (
        DISPATCH_QUEUE_KEY,
        enqueue_event_dispatch,
    )

    settings.REDIS_DB = redis_db
    await redis_mod.init_redis()
    eid = "cluster-smoke-" + uuid.uuid4().hex[:16]
    now = datetime.utcnow()
    async with AsyncSessionLocal() as session:
        session.add(
            InboundEvent(
                id=eid,
                source_key="cluster-smoke",
                external_id=eid,
                type="cluster.smoke",
                subject="cluster smoke",
                summary="ha-events verify",
                detail="",
                link="",
                status="queued",
                route_hits=["route-cluster-smoke-nonexistent"],
                dispatch=None,
                raw_hash="smoke-" + eid,
                raw_preview="{}",
                created_at=now,
                updated_at=now,
            )
        )
        await session.commit()
    for _ in range(5):
        await enqueue_event_dispatch(eid)
    terminal = None
    for _ in range(60):
        async with AsyncSessionLocal() as session:
            ev = await session.get(InboundEvent, eid)
            if ev is not None and str(ev.status) in {"failed", "dispatched", "awaiting"}:
                terminal = (str(ev.status), ev.dispatch)
                break
        await asyncio.sleep(1)
    qlen = int(await redis_mod.redis_client.llen(DISPATCH_QUEUE_KEY) or 0)
    print("EVENT_ID=" + eid)
    if terminal:
        print("STATUS=" + terminal[0])
        print("DISPATCH=" + repr(terminal[1]))
    else:
        print("STATUS=timeout")
        print("DISPATCH=None")
    print("QLEN_HA=" + str(qlen))
    await redis_mod.close_redis()
    if not terminal:
        raise SystemExit(2)
    if terminal[0] != "failed":
        raise SystemExit(3)

async def assert_db(eid: str):
    from sqlalchemy import select, func
    from app.core.orm import AsyncSessionLocal
    from app.models.event_ingress import InboundEvent
    async with AsyncSessionLocal() as session:
        n = (
            await session.execute(
                select(func.count())
                .select_from(InboundEvent)
                .where(InboundEvent.id == eid)
            )
        ).scalar_one()
        ev = await session.get(InboundEvent, eid)
        assert n == 1, n
        assert ev is not None and ev.status == "failed"
        err = (ev.dispatch or {}).get("error") if isinstance(ev.dispatch, dict) else None
        assert err and "route" in str(err).lower(), ev.dispatch
        print("DB_OK status=failed single-row")

async def delete_event(eid: str):
    from app.core.orm import AsyncSessionLocal
    from app.models.event_ingress import InboundEvent
    async with AsyncSessionLocal() as session:
        ev = await session.get(InboundEvent, eid)
        if ev is not None:
            await session.delete(ev)
            await session.commit()

if mode == "queue_len":
    asyncio.run(queue_len())
elif mode == "inject":
    asyncio.run(inject_and_wait())
elif mode == "assert_db":
    asyncio.run(assert_db(sys.argv[3]))
elif mode == "delete":
    asyncio.run(delete_event(sys.argv[3]))
else:
    raise SystemExit("unknown mode " + mode)
PY
}

# --- 0) 本机开发服务应仍健康；记录 DB0 队列长度 ---
dev_ok=0
if curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:${DEV_PORT}/health" | grep -q 200; then
  pass "本机开发服务 /health 200 (port ${DEV_PORT}) — 验收前后对照「不受影响」"
  dev_ok=1
else
  info "本机 ${DEV_PORT} 未起，跳过「不受影响」对照（仍跑三机事件）"
fi

queue_before="$(load_dotenv_py 0 queue_len)" || queue_before="?"
info "REDIS_DB=0 队列长度(验收前)=${queue_before}"

cleanup
trap cleanup EXIT

log_a="${LOG_DIR}/a.log"
log_b="${LOG_DIR}/b.log"
log_c="${LOG_DIR}/c.log"
: >"$log_a"; : >"$log_b"; : >"$log_c"

start_instance "$PORT_A" "ha-evt-a" "$log_a"
wait_health "$PORT_A" "实例A"
start_instance "$PORT_B" "ha-evt-b" "$log_b"
wait_health "$PORT_B" "实例B"
start_instance "$PORT_C" "ha-evt-c" "$log_c"
wait_health "$PORT_C" "实例C"

result="$(load_dotenv_py "$REDIS_DB_HA" inject)" || true
echo "$result"
echo "$result" | rg -q '^STATUS=failed$' || fail "期望终态 failed（无路由快速失败），实际见上"
eid="$(echo "$result" | sed -n 's/^EVENT_ID=//p' | head -1)"
[[ -n "$eid" ]] || fail "未拿到 EVENT_ID"

hits=0
for f in "$log_a" "$log_b" "$log_c"; do
  if rg -q "$eid" "$f" 2>/dev/null; then
    hits=$((hits + 1))
  fi
done
info "日志提及该 event 的实例数=${hits}（≥1 即可；claim lost 也会打日志）"
[[ "$hits" -ge 1 ]] || fail "三机日志均未见该 event_id"

load_dotenv_py 0 assert_db "$eid"
pass "三机事件：恰 1 行终态 failed（CAS claim，无双跑）"

load_dotenv_py 0 delete "$eid"

cleanup
trap - EXIT

if [[ "$dev_ok" == "1" ]]; then
  wait_health "$DEV_PORT" "本机开发服务(验收后)"
  queue_after="$(load_dotenv_py 0 queue_len)" || queue_after="?"
  info "REDIS_DB=0 队列长度(验收后)=${queue_after}"
  if [[ "$queue_before" != "?" && "$queue_after" != "?" && "$queue_before" != "$queue_after" ]]; then
    fail "本机 REDIS_DB=0 队列长度被 HA 验收改动 (${queue_before}→${queue_after})"
  fi
  pass "本机事件队列未被动（REDIS_DB=0 长度不变）"
fi

pass "verify-ha-events 通过（三机 worker + 恰一次终态 + 本机不受影响）"
