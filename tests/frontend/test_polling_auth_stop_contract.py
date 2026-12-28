"""P0 防 401 轮询风暴：认证失效全局广播与核心轮询停表契约及行为测试。"""

import json
import re
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.no_infrastructure


def _read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def _run_ts_module(module_path: str, expression: str):
    script = f"""
(async () => {{
const fs = require('fs');
const ts = require('./frontend/node_modules/typescript');
const source = fs.readFileSync({json.dumps(module_path)}, 'utf8');
const code = ts.transpileModule(source, {{
  compilerOptions: {{ module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 }}
}}).outputText;
const moduleRef = {{ exports: {{}} }};
const requireModule = id => id === 'vue'
  ? {{
      ref: value => ({{ value }}),
      computed: getter => ({{ get value() {{ return getter(); }} }}),
      onUnmounted: () => {{}},
    }}
  : require(id);
new Function('module', 'exports', 'require', code)(moduleRef, moduleRef.exports, requireModule);
const api = moduleRef.exports;
const result = await (async () => {{ {expression} }})();
process.stdout.write(JSON.stringify(result));
}})().catch(error => {{ console.error(error); process.exit(1); }});
"""
    completed = subprocess.run(
        ["node", "-e", script],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(completed.stdout)


def test_active_runs_controller_halts_on_401_and_resumes_after_reauth():
    """收到 401 必须立即停表并锁定，且保留上次数据；重新鉴权清除锁后才能恢复。"""
    result = _run_ts_module(
        "frontend/src/composables/chat/useActiveRuns.ts",
        """
let calls = 0;
let authCallbacks = 0;
let mode = 'ok';
const fetchRuns = async () => {
  calls += 1;
  if (mode === 'ok') {
    return {
      ttlSeconds: 60,
      staleBeforeTtlSeconds: 15,
      items: [{ conversation_id: 'c-1', trace_id: 't-1', ttl_seconds: 50, state: 'active' }],
    };
  }
  const err = new Error('Unauthorized');
  err.response = { status: 401 };
  throw err;
};

const controller = api.createActiveRunsController(fetchRuns, {
  onAuthError: () => { authCallbacks += 1; },
});

await controller.refresh();
const countAfterOk = controller.count.value;
mode = '401';
await controller.refresh();
const callsAfter401 = calls;
const expiredAfter401 = controller.authExpired.value;
const countKeptAfter401 = controller.count.value;

// 401 熔断后，start / setOpen / refresh 都不能再发请求
controller.start();
controller.setOpen(true);
await controller.refresh();
const callsWhileLocked = calls;

// 重新鉴权成功：解除熔断后可以恢复正常刷新
mode = 'ok';
controller.clearAuthExpired();
await controller.refresh();
const callsAfterReauth = calls;
const expiredAfterReauth = controller.authExpired.value;
controller.stop();

return {
  countAfterOk,
  callsAfter401,
  expiredAfter401,
  countKeptAfter401,
  authCallbacks,
  callsWhileLocked,
  callsAfterReauth,
  expiredAfterReauth,
};
""",
    )
    assert result == {
        "countAfterOk": 1,
        "callsAfter401": 2,
        "expiredAfter401": True,
        "countKeptAfter401": 1,
        "authCallbacks": 1,
        "callsWhileLocked": 2,
        "callsAfterReauth": 3,
        "expiredAfterReauth": False,
    }


def test_run_status_controller_stops_polling_immediately_on_401():
    """run-status 轮询收到 401/403 时必须停表，不能走 markUnknown 无限退避重试。"""
    result = _run_ts_module(
        "frontend/src/composables/chat/useConversationRunStatus.ts",
        """
let calls = 0;
const fetchStatus = async () => {
  calls += 1;
  const err = new Error('Unauthorized');
  err.response = { status: 401 };
  throw err;
};
const controller = api.createConversationRunStatusController(fetchStatus, 50);
await controller.refresh('conv-1');
const pollingAfter401 = controller.isPolling();
controller.stopPolling();
return { calls, pollingAfter401 };
""",
    )
    assert result == {"calls": 1, "pollingAfter401": False}


def test_auth_session_events_deduplicates_expiry_broadcast_and_filters_probes():
    """全局认证失效事件应去重广播，且正确过滤探针请求与重复登录跳转。"""
    result = _run_ts_module(
        "frontend/src/utils/authSessionEvents.ts",
        """
const listeners = new Map();
const dispatched = [];
globalThis.CustomEvent = class CustomEvent {
  constructor(type, init) { this.type = type; this.detail = init?.detail; }
};
globalThis.Event = class Event {
  constructor(type) { this.type = type; }
};
globalThis.window = {
  location: { pathname: '/dashboard/chat', href: '/dashboard/chat' },
  addEventListener: (type, fn) => {
    const set = listeners.get(type) || new Set();
    set.add(fn);
    listeners.set(type, set);
  },
  removeEventListener: (type, fn) => {
    listeners.get(type)?.delete(fn);
  },
  dispatchEvent: (ev) => {
    dispatched.push(ev.type);
    for (const fn of listeners.get(ev.type) || []) fn(ev);
    return true;
  },
};

let expiredHits = 0;
let restoredHits = 0;
const offExpired = api.onAuthExpired(() => { expiredHits += 1; });
const offRestored = api.onAuthRestored(() => { restoredHits += 1; });

const first = api.markAuthExpired({ url: '/api/v1/chat/active-runs', status: 401 });
const second = api.markAuthExpired({ url: '/api/portal/inbox/unread-count', status: 401 });
const stateWhenExpired = api.isAuthExpired();

api.redirectToLoginOnce();
api.redirectToLoginOnce();
const hrefAfterRedirect = window.location.href;

api.resetAuthExpired();
const stateAfterReset = api.isAuthExpired();
offExpired();
offRestored();

return {
  first,
  second,
  expiredHits,
  restoredHits,
  stateWhenExpired,
  stateAfterReset,
  hrefAfterRedirect,
  ignoreHeader: api.shouldIgnoreAuthInvalidation({ url: '/api/portal/auth/user_apikey', headers: { 'x-ignore-auth-redirect': '1' } }),
  ignoreAxiosHeadersGet: api.shouldIgnoreAuthInvalidation({
    url: '/api/portal/auth/user_apikey',
    headers: { get: (name) => (name.toLowerCase() === 'x-ignore-auth-redirect' ? '1' : undefined) },
  }),
  ignoreMcp: api.shouldIgnoreAuthInvalidation({ url: '/mcp/server/1' }),
  keepMcpPortal: api.shouldIgnoreAuthInvalidation({ url: '/mcp/portal/status' }),
  keepActiveRuns: api.shouldIgnoreAuthInvalidation({ url: '/api/v1/chat/active-runs' }),
  isAuth401: api.isAuthError({ response: { status: 401 } }),
  isAuth500: api.isAuthError({ response: { status: 500 } }),
};
""",
    )
    assert result == {
        "first": True,
        "second": False,
        "expiredHits": 1,
        "restoredHits": 1,
        "stateWhenExpired": True,
        "stateAfterReset": False,
        "hrefAfterRedirect": "/login",
        "ignoreHeader": True,
        "ignoreAxiosHeadersGet": True,
        "ignoreMcp": True,
        "keepMcpPortal": False,
        "keepActiveRuns": False,
        "isAuth401": True,
        "isAuth500": False,
    }


def test_axios_and_main_broadcast_auth_expired_for_embed_and_portal_401():
    """嵌入路径与门户路径收到业务 401 都必须广播认证失效，门户走防重入跳转。"""
    for path in ("frontend/src/utils/axios.ts", "frontend/src/main.ts"):
        source = _read(path)
        assert "shouldIgnoreAuthInvalidation" in source, path
        assert "isEmbeddedAuthContext" in source, path
        assert "markAuthExpired" in source, path
        assert "redirectToLoginOnce()" in source, path


def test_portal_notification_bell_stops_on_401_and_prevents_modal_timer_leak():
    """站内通知铃铛在 401 时必须立即停表，且 modal 变体不得泄漏常驻未读轮询。"""
    source = _read("frontend/src/components/PortalNotificationBell.vue")

    assert "onAuthExpired" in source
    assert "onAuthRestored" in source
    assert "isAuthError" in source
    assert "haltPollingForAuthExpired" in source
    # modal 变体严禁启动常驻 60s 未读轮询
    start_unread = re.search(r"const startUnreadPolling = \(\) => \{([\s\S]*?)\n\};", source)
    assert start_unread, "未找到 startUnreadPolling 实现"
    assert "isModalVariant.value" in start_unread.group(1)

    refresh_active = re.search(r"const refreshWhenActive = \(\) => \{([\s\S]*?)\n\};", source)
    assert refresh_active, "未找到 refreshWhenActive 实现"
    assert "if (!isModalVariant.value) startUnreadPolling();" in refresh_active.group(1)


def test_embed_chat_gates_active_runs_by_auth_and_halts_pollers_on_401():
    """EmbedChat 必须在鉴权通过后再启动 active-runs 轮询，401/失权时停表并通知宿主。"""
    source = _read("frontend/src/views/EmbedChat.vue")

    assert "onAuthExpired" in source
    assert "resumeActiveRunsAfterAuth()" in source
    assert "activeRunsAuthReady" in source
    assert "haltBackgroundPollingForAuthExpired" in source
    assert 'postMessageToHost({ type: "AUTH_EXPIRED" })' in source
    # 候选凭据探测必须跳过全局 401 广播，避免旧令牌回落到同源 Cookie 时误报失效
    try_once = re.search(r"const tryOnce = async \([\s\S]*?\n  \};", source)
    assert try_once, "未找到 validateToken.tryOnce"
    assert '"X-Ignore-Auth-Redirect": "1"' in try_once.group(0)
    # 浏览器空闲轮询、流事件续显与运行恢复器均需在 401 时停表
    assert "stopBrowserIdleRefresh" in source
    halt_fn = re.search(r"const haltBackgroundPollingForAuthExpired = [\s\S]*?\n\};", source)
    assert halt_fn, "未找到 haltBackgroundPollingForAuthExpired"
    assert "clearStreamReplayTimer()" in halt_fn.group(0)
    assert "cancelPendingHistorySync()" in halt_fn.group(0)
    assert "clearRunRecoveryTimer" in halt_fn.group(0)


def test_spa_relogin_resets_auth_expired_and_restores_polling():
    """SPA 无刷新重新登录写入 user_info 时必须复位认证失效锁，避免轮询永久停摆。"""
    user_session = _read("frontend/src/utils/userSession.ts")
    bell = _read("frontend/src/components/PortalNotificationBell.vue")

    persist_section = user_session.split("export function persistUserInfo", 1)[1].split(
        "export function", 1
    )[0]
    assert "resetAuthExpired()" in persist_section
    assert "startUnreadPolling()" in bell.split("const resetPollingForAuthRestored", 1)[1].split("};", 1)[0]


def test_dashboard_and_chat_handle_auth_expiry_for_pollers_and_embed_bridge():
    """Dashboard 在线人数轮询接入 401 停表；Chat.vue 响应 iframe 的 AUTH_EXPIRED 核验会话。"""
    dashboard = _read("frontend/src/views/Dashboard.vue")
    chat = _read("frontend/src/views/Chat.vue")

    assert "onAuthExpired(stopOnlineUsersRefresh)" in dashboard
    assert "isAuthError(e)" in dashboard
    assert "data.type === 'AUTH_EXPIRED'" in chat
    assert "isAuthExpired()" in chat
    assert "/api/portal/auth/me" in chat
