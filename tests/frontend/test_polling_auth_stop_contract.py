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
        assert "stampAuthEpoch" in source, path
        assert "isStaleAuthRequest" in source, path


def test_portal_notification_bell_stops_on_401_and_prevents_modal_timer_leak():
    """站内通知铃铛必须把 401/恢复事件接到认证感知轮询控制器（定时器行为见行为测试）。"""
    source = _read("frontend/src/components/PortalNotificationBell.vue")

    assert "createNotificationPollingController" in source
    assert "onAuthExpired" in source
    assert "onAuthRestored" in source
    assert "isAuthError" in source
    assert "haltPollingForAuthExpired" in source
    assert "resetPollingForAuthRestored" in source
    assert "polling.close()" in source


def test_embed_chat_gates_active_runs_by_auth_and_halts_pollers_on_401():
    """EmbedChat 必须在鉴权通过后再启动 active-runs 轮询，401/失权时停表并通知宿主。"""
    source = _read("frontend/src/views/EmbedChat.vue")
    host_bridge = _read("frontend/src/composables/embed/useEmbedHostBridge.ts")
    auth_composable = _read("frontend/src/composables/embed/useEmbedAuth.ts")

    assert "useEmbedHostBridge(" in source
    assert "useEmbedAuth(" in source
    assert "onAuthExpired" in source
    assert "onAuthRestored" in source
    assert "resumeActiveRunsAfterAuth()" in source
    assert "activeRunsAuthReady" in source
    assert "haltBackgroundPollingForAuthExpired" in source
    assert 'postMessageToHost({ type: "AUTH_EXPIRED" })' in source
    assert "AUTH_RECOVERED" in host_bridge
    assert "recoverAuthFromHost" in source
    assert "createEmbedAuthRecoveryController" in auth_composable
    assert "resumeBackgroundPollersAfterAuth" in source
    # 候选凭据探测必须跳过全局 401 广播，避免旧令牌回落到同源 Cookie 时误报失效
    try_once = re.search(r"const tryOnce = async \([\s\S]*?\n    \};", auth_composable)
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
    assert "options?.authVerified" in persist_section
    # 恢复定时器由认证感知控制器实现，行为由 test_auth_recovery_behavior.py 验证。
    assert "createNotificationPollingController" in bell


def test_dashboard_and_chat_handle_auth_expiry_for_pollers_and_embed_bridge():
    """Dashboard 在线人数轮询接入 401 停表；Chat.vue 响应 iframe 的 AUTH_EXPIRED 核验会话。"""
    dashboard = _read("frontend/src/views/Dashboard.vue")
    chat = _read("frontend/src/views/Chat.vue")

    assert "onAuthExpired(stopOnlineUsersRefresh)" in dashboard
    assert "onAuthRestored(resumeOnlineUsersRefreshAfterAuth)" in dashboard
    assert "isAuthError(e)" in dashboard
    assert "data.type === 'AUTH_EXPIRED'" in chat
    assert "isAuthExpired" in chat
    assert "/api/portal/auth/me" in chat
    assert "AUTH_RECOVERED" in chat
    assert "INIT_FAILURE" in chat
    assert "createHostAuthRecoveryController" in chat
    assert "onAuthRestored(notifyFrameAuthRecovered)" in chat


def test_auth_epoch_cross_tab_sync_and_login_redirect_cooldown():
    """认证代次、stale 401、跨标签页同步与 beforeunload 后跳转冷却都必须是真实行为。"""
    result = _run_ts_module(
        "frontend/src/utils/authSessionEvents.ts",
        """
const listeners = new Map();
const storage = new Map();
globalThis.CustomEvent = class CustomEvent {
  constructor(type, init) { this.type = type; this.detail = init?.detail; }
};
globalThis.Event = class Event {
  constructor(type) { this.type = type; }
};
globalThis.window = {
  location: { pathname: '/dashboard', href: '/dashboard' },
  localStorage: {
    getItem: (key) => (storage.has(key) ? storage.get(key) : null),
    setItem: (key, value) => storage.set(key, String(value)),
    removeItem: (key) => storage.delete(key),
  },
  addEventListener: (type, fn) => {
    const set = listeners.get(type) || new Set();
    set.add(fn);
    listeners.set(type, set);
  },
  removeEventListener: (type, fn) => {
    listeners.get(type)?.delete(fn);
  },
  dispatchEvent: (ev) => {
    for (const fn of listeners.get(ev.type) || []) fn(ev);
    return true;
  },
};

const epochBefore = api.getAuthEpoch();
const staleConfig = {};
api.stampAuthEpoch(staleConfig);
const stampedEpoch = api.getAuthEpoch();
api.resetAuthExpired();
const epochAfterReset = api.getAuthEpoch();
const staleAfterReset = api.isStaleAuthRequest(staleConfig);
const freshConfig = {};
api.stampAuthEpoch(freshConfig);
const freshStale = api.isStaleAuthRequest(freshConfig);

const staleError = { response: { status: 401 } };
api.markStaleAuthError(staleError);
const staleErrorIsAuth = api.isAuthError(staleError);
const staleErrorIsStale = api.isStaleAuthError(staleError);

let expiredHits = 0;
let restoredHits = 0;
const offExpired = api.onAuthExpired(() => { expiredHits += 1; });
const offRestored = api.onAuthRestored(() => { restoredHits += 1; });
api.markAuthExpired();
const afterLocalExpire = api.isAuthExpired();
window.dispatchEvent({
  type: 'storage',
  key: api.AUTH_STATE_STORAGE_KEY,
  newValue: JSON.stringify({ kind: 'restored' }),
});
const afterRemoteRestore = api.isAuthExpired();
const epochAfterRemoteRestore = api.getAuthEpoch();
window.dispatchEvent({
  type: 'storage',
  key: api.AUTH_STATE_STORAGE_KEY,
  newValue: JSON.stringify({ kind: 'expired' }),
});
const afterRemoteExpire = api.isAuthExpired();
const expiredHitsAfterRemote = expiredHits;
const restoredHitsAfterRemote = restoredHits;

api.resetAuthExpired();
const realNow = Date.now;
let now = 100000;
Date.now = () => now;
window.location.href = '/dashboard';
api.redirectToLoginOnce();
const hrefFirst = window.location.href;
window.location.href = '/dashboard';
now += 10;
api.redirectToLoginOnce();
const hrefWithinCooldown = window.location.href;
now += api.LOGIN_REDIRECT_RETRY_MS;
api.redirectToLoginOnce();
const hrefAfterCooldown = window.location.href;
Date.now = realNow;
// 嵌入实例可能使用不同票据/宿主，跨标签信号既不能消费也不能写入；
// 同页内的 expired/restored 事件仍必须正常工作。
window.location.pathname = '/embed/chat';
window.dispatchEvent({
  type: 'storage',
  key: api.AUTH_STATE_STORAGE_KEY,
  newValue: JSON.stringify({ kind: 'expired', embedded: false }),
});
const portalExpiredSignalIgnored = api.isAuthExpired();
window.dispatchEvent({
  type: 'storage',
  key: api.AUTH_STATE_STORAGE_KEY,
  newValue: JSON.stringify({ kind: 'expired', embedded: true }),
});
const embedExpiredSignalApplied = api.isAuthExpired();
const storageBeforeEmbedMark = storage.get(api.AUTH_STATE_STORAGE_KEY) || null;
api.markAuthExpired();
const embeddedLocalExpired = api.isAuthExpired();
const storageAfterEmbedMark = storage.get(api.AUTH_STATE_STORAGE_KEY) || null;
api.resetAuthExpired();
const embeddedLocalRestored = !api.isAuthExpired();
const storageAfterEmbedReset = storage.get(api.AUTH_STATE_STORAGE_KEY) || null;
offExpired();
offRestored();

return {
  epochBefore,
  stampedEpoch,
  epochAfterReset,
  staleAfterReset,
  freshStale,
  staleErrorIsAuth,
  staleErrorIsStale,
  afterLocalExpire,
  afterRemoteRestore,
  epochAfterRemoteRestore,
  afterRemoteExpire,
  expiredHitsAfterRemote,
  restoredHitsAfterRemote,
  hrefFirst,
  hrefWithinCooldown,
  hrefAfterCooldown,
  portalExpiredSignalIgnored,
  embedExpiredSignalApplied,
  embeddedLocalExpired,
  embeddedLocalRestored,
  embeddedStorageUntouched:
    storageBeforeEmbedMark === storageAfterEmbedMark &&
    storageBeforeEmbedMark === storageAfterEmbedReset,
};
""",
    )
    assert result == {
        "epochBefore": 0,
        "stampedEpoch": 0,
        "epochAfterReset": 1,
        "staleAfterReset": True,
        "freshStale": False,
        "staleErrorIsAuth": False,
        "staleErrorIsStale": True,
        "afterLocalExpire": True,
        "afterRemoteRestore": False,
        "epochAfterRemoteRestore": 2,
        "afterRemoteExpire": True,
        "expiredHitsAfterRemote": 2,
        "restoredHitsAfterRemote": 1,
        "hrefFirst": "/login",
        "hrefWithinCooldown": "/dashboard",
        "hrefAfterCooldown": "/login",
        "portalExpiredSignalIgnored": False,
        "embedExpiredSignalApplied": False,
        "embeddedLocalExpired": True,
        "embeddedLocalRestored": True,
        "embeddedStorageUntouched": True,
    }


def test_active_runs_compensates_inflight_request_after_reauth():
    """旧请求在重新鉴权后迟到返回 stale 401 时，不能再次锁死，且必须补一次新代次刷新。"""
    result = _run_ts_module(
        "frontend/src/composables/chat/useActiveRuns.ts",
        """
let calls = 0;
let rejectFirst = null;
const fetchRuns = () => {
  calls += 1;
  if (calls === 1) {
    return new Promise((resolve, reject) => {
      rejectFirst = () => reject(Object.assign(new Error('stale unauthorized'), {
        response: { status: 401 },
        __nanziAuthStale: true,
      }));
    });
  }
  return Promise.resolve({
    ttlSeconds: 60,
    staleBeforeTtlSeconds: 15,
    items: [{ conversation_id: 'c-1', trace_id: 't-1', ttl_seconds: 50, state: 'active' }],
  });
};
const controller = api.createActiveRunsController(fetchRuns);
controller.start();
controller.markAuthExpired();
controller.clearAuthExpired();
controller.start();
rejectFirst();
await new Promise((resolve) => setTimeout(resolve, 10));
const result = {
  calls,
  count: controller.count.value,
  authExpired: controller.authExpired.value,
  failed: controller.failed.value,
};
controller.stop();
return result;
""",
    )
    assert result == {"calls": 2, "count": 1, "authExpired": False, "failed": False}


def test_login_page_password_failure_does_not_broadcast_session_expired():
    """登录页密码/2FA 失败的 401 不能把其它标签页的会话标成过期；登录成功仍要广播恢复。"""
    result = _run_ts_module(
        "frontend/src/utils/authSessionEvents.ts",
        """
const store = new Map();
const listeners = new Map();
globalThis.CustomEvent = class CustomEvent {
  constructor(type, init) { this.type = type; this.detail = init?.detail; }
};
globalThis.Event = class Event {
  constructor(type) { this.type = type; }
};
globalThis.window = {
  location: { pathname: '/login', href: '/login' },
  localStorage: {
    getItem: (key) => (store.has(key) ? store.get(key) : null),
    setItem: (key, value) => store.set(key, String(value)),
    removeItem: (key) => store.delete(key),
  },
  addEventListener: (type, fn) => {
    const set = listeners.get(type) || new Set();
    set.add(fn);
    listeners.set(type, set);
  },
  dispatchEvent: () => true,
};
api.markAuthExpired();
const expiredSignal = store.get(api.AUTH_STATE_STORAGE_KEY) || null;
api.resetAuthExpired();
const restoredSignal = JSON.parse(store.get(api.AUTH_STATE_STORAGE_KEY) || 'null');
return { expiredSignal, restoredKind: restoredSignal?.kind, restoredEmbedded: restoredSignal?.embedded };
""",
    )
    assert result == {
        "expiredSignal": None,
        "restoredKind": "restored",
        "restoredEmbedded": False,
    }


def test_run_status_403_releases_busy_and_retries_without_stopping():
    """403 不是全局 401：必须释放输入锁并走 unknown 退避，401 仍然立即停表。"""
    result = _run_ts_module(
        "frontend/src/composables/chat/useConversationRunStatus.ts",
        """
let calls = 0;
let mode = 'active';
const fetchStatus = async () => {
  calls += 1;
  if (mode === 'active') return { active: true, trace_id: 't-1', ttl_seconds: 50 };
  if (mode === '403') {
    const err = new Error('Forbidden');
    err.response = { status: 403 };
    throw err;
  }
  return { active: true, trace_id: 't-1', ttl_seconds: 50 };
};
const controller = api.createConversationRunStatusController(fetchStatus, 3_600_000);
await controller.refresh('conv-1');
const busyWhileActive = controller.remoteRunBusy.value;
mode = '403';
await controller.refresh('conv-1');
const result = {
  busyWhileActive,
  busyAfter403: controller.remoteRunBusy.value,
  activeAfter403: controller.remoteRunActive.value,
  statusUnknownAfter403: controller.statusUnknown.value,
  pollingAfter403: controller.isPolling(),
};
controller.stopPolling();
return result;
""",
    )
    assert result == {
        "busyWhileActive": True,
        "busyAfter403": False,
        "activeAfter403": True,
        "statusUnknownAfter403": True,
        "pollingAfter403": True,
    }
