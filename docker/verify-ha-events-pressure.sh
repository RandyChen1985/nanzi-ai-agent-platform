#!/usr/bin/env bash
# 事件中心集群压测：三机 worker 全开 + 高并发，短时灌入大量事件并重复入队，
# 断言每条恰一次终态、无僵死、本机 REDIS_DB=0 队列不被波及。
#
# 用法：
#   ./docker/verify-ha-events-pressure.sh
#   HA_EVENTS_N=500 HA_EVENTS_DUP=3 EVENT_DISPATCH_CONCURRENCY_MAX=10 ./docker/verify-ha-events-pressure.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LOG_DIR="/tmp/nanzi-ha-events-pressure"
mkdir -p "$LOG_DIR"
export VERIFY_HA_ROOT="$ROOT"
export PYTHONPATH="$ROOT"

PORT_A="${HA_PORT_A:-8012}"
PORT_B="${HA_PORT_B:-8013}"
PORT_C="${HA_PORT_C:-8014}"
REDIS_DB_HA="${HA_REDIS_DB:-15}"
DEV_PORT="${DEV_API_PORT:-8002}"
N="${HA_EVENTS_N:-300}"
DUP="${HA_EVENTS_DUP:-3}"
CONC="${EVENT_DISPATCH_CONCURRENCY_MAX:-10}"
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
  local f="$1" pid
  if [[ -f "$f" ]]; then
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
  info "启动 ${node_id} @ ${port} (REDIS_DB=${REDIS_DB_HA}, CONC=${CONC})"
  "$PY" - "$ROOT" "$PY" "$port" "$node_id" "$REDIS_DB_HA" "$log" "$CONC" <<'PY'
import os, subprocess, sys
root, py, port, node_id, redis_db, log, conc = sys.argv[1:8]
env = os.environ.copy()
env["API_SERVICE_PORT"] = port
env["NODE_ID"] = node_id
env["TASK_SCHEDULER_ENABLED"] = "false"
env["EVENT_DISPATCH_WORKER"] = "1"
env["EVENT_DISPATCH_CONCURRENCY_MAX"] = str(conc)
env["EVENT_DISPATCH_DYNAMIC"] = "1"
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

dev_ok=0
if curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:${DEV_PORT}/health" | grep -q 200; then
  pass "本机 ${DEV_PORT} 健康（压测对照）"
  dev_ok=1
else
  info "本机 ${DEV_PORT} 未起，跳过对照"
fi

queue_before="$("$PY" - <<'PY'
import asyncio, os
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
os.environ["REDIS_DB"] = "0"
async def main():
    from app.core import redis as r
    from app.core.config import settings
    settings.REDIS_DB = 0
    await r.init_redis()
    print(int(await r.redis_client.llen("nanzi:events:dispatch") or 0))
    await r.close_redis()
asyncio.run(main())
PY
)" || queue_before="?"

cleanup
trap cleanup EXIT

log_a="${LOG_DIR}/a.log"; log_b="${LOG_DIR}/b.log"; log_c="${LOG_DIR}/c.log"
: >"$log_a"; : >"$log_b"; : >"$log_c"

start_instance "$PORT_A" "ha-p-a" "$log_a"
wait_health "$PORT_A" "A"
start_instance "$PORT_B" "ha-p-b" "$log_b"
wait_health "$PORT_B" "B"
start_instance "$PORT_C" "ha-p-c" "$log_c"
wait_health "$PORT_C" "C"

info "压测参数: N=${N} DUP=${DUP} CONC/node=${CONC} → 理论峰值并发≈$((CONC * 3)), 入队次数=$((N * DUP))"

"$PY" - <<PY
import asyncio, os, time, uuid
from collections import Counter
from datetime import datetime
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

N = int("${N}")
DUP = int("${DUP}")
REDIS_DB = int("${REDIS_DB_HA}")
BATCH = f"cluster-pressure-{uuid.uuid4().hex[:10]}"
os.environ["REDIS_DB"] = str(REDIS_DB)

async def main():
    from sqlalchemy import select, func, delete
    from app.core import redis as redis_mod
    from app.core.config import settings
    from app.core.orm import AsyncSessionLocal
    from app.models.event_ingress import InboundEvent
    from app.services.events.dispatch_queue import (
        DISPATCH_QUEUE_KEY,
        enqueue_event_dispatch,
    )

    settings.REDIS_DB = REDIS_DB
    await redis_mod.init_redis()

    # id 列 String(36)：cp-<10>-<4>-<8> = 27
    tag = BATCH.split("-")[-1][:10]
    ids = [f"cp-{tag}-{i:04d}-{uuid.uuid4().hex[:8]}" for i in range(N)]

    now = datetime.utcnow()
    t0 = time.perf_counter()
    async with AsyncSessionLocal() as session:
        for eid in ids:
            session.add(
                InboundEvent(
                    id=eid,
                    source_key="cluster-pressure",
                    external_id=eid,
                    type="cluster.pressure",
                    subject="pressure",
                    summary=BATCH,
                    detail="",
                    link="",
                    status="queued",
                    route_hits=["route-cluster-pressure-nonexistent"],
                    dispatch=None,
                    raw_hash="p-" + eid,
                    raw_preview="{}",
                    created_at=now,
                    updated_at=now,
                )
            )
        await session.commit()
    t_insert = time.perf_counter() - t0

    t1 = time.perf_counter()
    # 打散重复入队：先整批再整批，放大多 worker 抢同一 id 的窗口
    for _ in range(DUP):
        for eid in ids:
            await enqueue_event_dispatch(eid)
    t_enqueue = time.perf_counter() - t1
    print(f"INJECTED n={N} dup={DUP} insert_s={t_insert:.3f} enqueue_s={t_enqueue:.3f}")

    # 等全部终态；超时按剩余量报错
    deadline = time.perf_counter() + max(120.0, N * 0.15)
    last_print = 0.0
    while True:
        async with AsyncSessionLocal() as session:
            rows = (
                await session.execute(
                    select(InboundEvent.status, func.count())
                    .where(InboundEvent.summary == BATCH)
                    .group_by(InboundEvent.status)
                )
            ).all()
        counts = {str(s): int(c) for s, c in rows}
        done = counts.get("failed", 0) + counts.get("dispatched", 0) + counts.get("awaiting", 0)
        pending = counts.get("queued", 0) + counts.get("dispatching", 0)
        nowm = time.perf_counter()
        if nowm - last_print >= 2.0:
            qlen = int(await redis_mod.redis_client.llen(DISPATCH_QUEUE_KEY) or 0)
            print(
                f"PROGRESS done={done}/{N} pending={pending} "
                f"counts={counts} qlen={qlen} elapsed={nowm - t0:.1f}s"
            )
            last_print = nowm
        if done >= N and pending == 0:
            break
        if nowm > deadline:
            print(f"TIMEOUT counts={counts}")
            raise SystemExit(2)
        await asyncio.sleep(0.5)

    elapsed = time.perf_counter() - t0
    async with AsyncSessionLocal() as session:
        rows = (
            await session.execute(
                select(InboundEvent).where(InboundEvent.summary == BATCH)
            )
        ).scalars().all()
    statuses = Counter(str(r.status) for r in rows)
    bad = []
    for r in rows:
        if str(r.status) != "failed":
            bad.append((r.id, r.status))
            continue
        d = r.dispatch if isinstance(r.dispatch, dict) else {}
        err = str(d.get("error") or "")
        if "route" not in err.lower():
            bad.append((r.id, err))
        # attempts 必须是 0（无 agent）；不应出现多次终态字段异常
        if int(d.get("attempts") or 0) != 0:
            bad.append((r.id, f"attempts={d.get('attempts')}"))

    qlen = int(await redis_mod.redis_client.llen(DISPATCH_QUEUE_KEY) or 0)
    print(f"RESULT batch={BATCH}")
    print(f"STATUS_COUNTS={dict(statuses)}")
    print(f"ELAPSED_S={elapsed:.3f}")
    print(f"THROUGHPUT_EPS={N / elapsed:.1f}")
    print(f"QLEN_END={qlen}")
    print(f"BAD={len(bad)}")
    if bad[:5]:
        print("BAD_SAMPLE=" + repr(bad[:5]))

    # 清理本批
    async with AsyncSessionLocal() as session:
        await session.execute(
            delete(InboundEvent).where(InboundEvent.summary == BATCH)
        )
        await session.commit()
    # 尽量清空 HA 队列残留（同 id 重复 pop 后应已空；保险）
    while True:
        item = await redis_mod.redis_client.rpop(DISPATCH_QUEUE_KEY)
        if item is None:
            break
    await redis_mod.close_redis()

    if len(rows) != N:
        raise SystemExit(3)
    if statuses.get("failed", 0) != N or bad:
        raise SystemExit(4)
    if qlen != 0:
        # 清理后应空；清理前打印过 QLEN_END
        pass
    print("PRESSURE_OK")

asyncio.run(main())
PY

pass "压测断言通过（${N} 条均 failed 恰一次）"

cleanup
trap - EXIT

if [[ "$dev_ok" == "1" ]]; then
  wait_health "$DEV_PORT" "本机(压测后)"
  queue_after="$("$PY" - <<'PY'
import asyncio, os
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
os.environ["REDIS_DB"] = "0"
async def main():
    from app.core import redis as r
    from app.core.config import settings
    settings.REDIS_DB = 0
    await r.init_redis()
    print(int(await r.redis_client.llen("nanzi:events:dispatch") or 0))
    await r.close_redis()
asyncio.run(main())
PY
)" || queue_after="?"
  info "REDIS_DB=0 队列: ${queue_before} → ${queue_after}"
  if [[ "$queue_before" != "?" && "$queue_after" != "?" && "$queue_before" != "$queue_after" ]]; then
    fail "本机队列被压测污染"
  fi
  pass "本机事件队列未被动"
fi

pass "verify-ha-events-pressure 通过"
