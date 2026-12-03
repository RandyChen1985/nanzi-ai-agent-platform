/**
 * 事件中心对接可运行脚本（给外部开发者本机执行）。
 * 默认密钥占位，禁止写入明文。
 */

import { SOURCE_SECRET_PLACEHOLDER } from './eventIntegrationGuide'

export interface IntegrationScriptOpts {
  origin: string
  sourceKey: string
  verifyHeader: string
  verifyPrefix?: string | null
  /** 已是 JSON 文本；缺省用 demo body */
  sampleBodyJson?: string
  pollTimeoutSec?: number
}

function defaultBodyJson(): string {
  return '{"id":"demo-1","message":"hello from partner"}'
}

function shellSingleQuote(value: string): string {
  return `'${value.replace(/'/g, `'\\''`)}'`
}

function prefixShellAssign(prefix?: string | null): string {
  const p = (prefix || '').trim()
  return p ? `PREFIX=${shellSingleQuote(p)}` : "PREFIX=''  # 无前缀则留空"
}

/** bash：HMAC 入站 → 解析 event_id → 轮询结局至终态或超时。 */
export function buildIntegrationBashScript(opts: IntegrationScriptOpts): string {
  const {
    origin,
    sourceKey,
    verifyHeader,
    verifyPrefix,
    sampleBodyJson,
    pollTimeoutSec = 120,
  } = opts
  const ingestUrl = `${origin}/api/v1/events/in/${sourceKey}`
  const body = sampleBodyJson || defaultBodyJson()
  return [
    '#!/usr/bin/env bash',
    '# NanZi 事件中心 · 对接自检脚本（改 SECRET 后在本机运行）',
    'set -euo pipefail',
    '',
    `ORIGIN=${shellSingleQuote(origin)}`,
    `INGEST_URL=${shellSingleQuote(ingestUrl)}`,
    `SECRET="\${SECRET:-${SOURCE_SECRET_PLACEHOLDER}}"`,
    prefixShellAssign(verifyPrefix),
    `VERIFY_HEADER=${shellSingleQuote(verifyHeader)}`,
    `POLL_TIMEOUT='${Number(pollTimeoutSec)}'`,
    `BODY=${shellSingleQuote(body)}`,
    '',
    `if [[ "$SECRET" == "${SOURCE_SECRET_PLACEHOLDER}" || -z "$SECRET" ]]; then`,
    '  echo "请设置环境变量 SECRET=你的来源密钥（与查结局 Bearer 同一把）" >&2',
    '  exit 2',
    'fi',
    '',
    // 兼容 macOS stdin 裸 hex 与「HMAC-SHA256(...)= hex」两种 openssl 输出
    "SIG=$(printf %s \"$BODY\" | openssl dgst -sha256 -hmac \"$SECRET\" | awk '{print $NF}')",
    'HDR_VALUE="${PREFIX}${SIG}"',
    '',
    'echo "==> 入站 POST $INGEST_URL"',
    'INGEST_HTTP=$(curl -sS -o /tmp/nanzi_ingest_body.$$ -w "%{http_code}" -X POST "$INGEST_URL" \\',
    '  -H "Content-Type: application/json" \\',
    '  -H "${VERIFY_HEADER}: ${HDR_VALUE}" \\',
    '  -d "$BODY" || true)',
    'INGEST_RESP=$(cat /tmp/nanzi_ingest_body.$$ 2>/dev/null || true)',
    'rm -f /tmp/nanzi_ingest_body.$$',
    'echo "HTTP $INGEST_HTTP"',
    'echo "$INGEST_RESP"',
    'if [[ "$INGEST_HTTP" == "401" ]]; then',
    '  echo "入站验签失败（401）：核对 SECRET / 验签头 / 是否按原始 body 签名" >&2',
    '  exit 11',
    'fi',
    'if [[ "$INGEST_HTTP" == "403" ]]; then',
    '  echo "入站 IP 未允许（403）：把本机出口 IP 写入来源 IP 策略，或请管理员设 0.0.0.0 放行" >&2',
    '  exit 12',
    'fi',
    'if [[ "$INGEST_HTTP" != "200" ]]; then',
    '  echo "入站失败 HTTP $INGEST_HTTP" >&2',
    '  exit 1',
    'fi',
    '',
    'EVENT_ID=$(printf %s "$INGEST_RESP" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get(\'event\') or d.get(\'event_id\') or (d.get(\'data\') or {}).get(\'event\') or \'\')" 2>/dev/null || true)',
    'if [[ -z "$EVENT_ID" ]]; then',
    '  echo "未能解析 event_id，请检查入站应答" >&2',
    '  exit 1',
    'fi',
    'echo "==> event_id=$EVENT_ID"',
    '',
    'OUTCOME_URL="$ORIGIN/api/v1/events/$EVENT_ID"',
    'DEADLINE=$((SECONDS + POLL_TIMEOUT))',
    'STATE=""',
    'LAST_HTTP=""',
    'while (( SECONDS < DEADLINE )); do',
    '  LAST_HTTP=$(curl -sS -o /tmp/nanzi_outcome_body.$$ -w "%{http_code}" "$OUTCOME_URL" -H "Authorization: Bearer $SECRET" || true)',
    '  OUT=$(cat /tmp/nanzi_outcome_body.$$ 2>/dev/null || true)',
    '  rm -f /tmp/nanzi_outcome_body.$$',
    '  if [[ "$LAST_HTTP" == "401" ]]; then',
    '    echo "查结局鉴权失败（401）：Bearer 密钥不对" >&2',
    '    exit 21',
    '  fi',
    '  if [[ "$LAST_HTTP" == "403" ]]; then',
    '    echo "查结局 IP 未允许（403）" >&2',
    '    exit 22',
    '  fi',
    '  if [[ "$LAST_HTTP" != "200" ]]; then',
    '    echo "    poll HTTP=${LAST_HTTP:-?}（稍后重试）"',
    '    sleep 2',
    '    continue',
    '  fi',
    '  STATE=$(printf %s "$OUT" | python3 -c "import sys,json; d=json.load(sys.stdin); runs=(d.get(\'runs\') or (d.get(\'data\') or {}).get(\'runs\') or [{}]); print((runs[0] or {}).get(\'state\') or \'\')" 2>/dev/null || true)',
    '  echo "    poll state=${STATE:-?}"',
    '  case "$STATE" in',
    '    done|failed|cancelled|paused) break ;;',
    '    # queued|running 继续轮询',
    '  esac',
    '  sleep 2',
    'done',
    '',
    'echo "==> 最终 state=${STATE:-timeout} http=${LAST_HTTP:-}"',
    'if [[ "$STATE" == "done" || "$STATE" == "cancelled" || "$STATE" == "paused" || "$STATE" == "failed" ]]; then',
    '  exit 0',
    'fi',
    'echo "轮询超时（${POLL_TIMEOUT}s）。若此前查结局一直是 HTTP 200，多半是智能体仍在跑；若曾出现 401/403 请先修鉴权/IP。" >&2',
    'exit 3',
    '',
  ].join('\n')
}

/** 同等行为的 Python 脚本（可选附带）。 */
export function buildIntegrationPythonScript(opts: IntegrationScriptOpts): string {
  const {
    origin,
    sourceKey,
    verifyHeader,
    verifyPrefix,
    sampleBodyJson,
    pollTimeoutSec = 120,
  } = opts
  const ingestUrl = `${origin}/api/v1/events/in/${sourceKey}`
  const prefix = (verifyPrefix || '').trim()
  const bodyJson = sampleBodyJson || defaultBodyJson()
  return [
    '#!/usr/bin/env python3',
    '# NanZi 事件中心 · 对接自检脚本（改 SECRET 后在本机运行）',
    'from __future__ import annotations',
    '',
    'import hashlib',
    'import hmac',
    'import json',
    'import os',
    'import sys',
    'import time',
    'import urllib.error',
    'import urllib.request',
    '',
    `ORIGIN = ${JSON.stringify(origin)}`,
    `INGEST_URL = ${JSON.stringify(ingestUrl)}`,
    `VERIFY_HEADER = ${JSON.stringify(verifyHeader)}`,
    `PREFIX = ${JSON.stringify(prefix)}`,
    `BODY = json.loads(${JSON.stringify(bodyJson)})`,
    `POLL_TIMEOUT = ${Number(pollTimeoutSec)}`,
    `SECRET = os.environ.get("SECRET", ${JSON.stringify(SOURCE_SECRET_PLACEHOLDER)})`,
    '',
    `if SECRET in ("", ${JSON.stringify(SOURCE_SECRET_PLACEHOLDER)}):`,
    '    print("请设置环境变量 SECRET=你的来源密钥", file=sys.stderr)',
    '    sys.exit(2)',
    '',
    'raw = json.dumps(BODY, ensure_ascii=False, separators=(",", ":")).encode("utf-8")',
    'sig = hmac.new(SECRET.encode("utf-8"), raw, hashlib.sha256).hexdigest()',
    'headers = {"Content-Type": "application/json", VERIFY_HEADER: f"{PREFIX}{sig}"}',
    'req = urllib.request.Request(INGEST_URL, data=raw, headers=headers, method="POST")',
    'print("==> 入站 POST", INGEST_URL)',
    'try:',
    '    with urllib.request.urlopen(req, timeout=60) as resp:',
    '        ingest = json.loads(resp.read().decode("utf-8"))',
    '        ingest_http = getattr(resp, "status", 200)',
    'except urllib.error.HTTPError as e:',
    '    body = e.read().decode("utf-8", errors="replace")',
    '    print(body, file=sys.stderr)',
    '    if e.code == 401:',
    '        print("入站验签失败（401）", file=sys.stderr)',
    '        sys.exit(11)',
    '    if e.code == 403:',
    '        print("入站 IP 未允许（403）", file=sys.stderr)',
    '        sys.exit(12)',
    '    sys.exit(1)',
    'print(json.dumps(ingest, ensure_ascii=False))',
    'event_id = ingest.get("event") or ingest.get("event_id") or (ingest.get("data") or {}).get("event")',
    'if not event_id:',
    '    print("未能解析 event_id", file=sys.stderr)',
    '    sys.exit(1)',
    'print("==> event_id=", event_id)',
    '',
    'outcome_url = f"{ORIGIN}/api/v1/events/{event_id}"',
    'deadline = time.time() + POLL_TIMEOUT',
    'state = ""',
    'while time.time() < deadline:',
    '    oreq = urllib.request.Request(',
    '        outcome_url, headers={"Authorization": f"Bearer {SECRET}"}, method="GET"',
    '    )',
    '    try:',
    '        with urllib.request.urlopen(oreq, timeout=60) as resp:',
    '            outcome = json.loads(resp.read().decode("utf-8"))',
    '    except urllib.error.HTTPError as e:',
    '        if e.code == 401:',
    '            print("查结局鉴权失败（401）", file=sys.stderr)',
    '            sys.exit(21)',
    '        if e.code == 403:',
    '            print("查结局 IP 未允许（403）", file=sys.stderr)',
    '            sys.exit(22)',
    '        print(f"    poll HTTP={e.code}", file=sys.stderr)',
    '        time.sleep(2)',
    '        continue',
    '    runs = outcome.get("runs") or (outcome.get("data") or {}).get("runs") or [{}]',
    '    state = (runs[0] or {}).get("state") or ""',
    '    print("    poll state=", state or "?")',
    '    if state in {"done", "failed", "cancelled", "paused"}:',
    '        break',
    '    time.sleep(2)',
    '',
    'print("==> 最终 state=", state or "timeout")',
    'if state in {"done", "failed", "cancelled", "paused"}:',
    '    sys.exit(0)',
    'print("轮询超时；若此前查结局 HTTP 200，多半是智能体仍在跑", file=sys.stderr)',
    'sys.exit(3)',
    '',
  ].join('\n')
}
