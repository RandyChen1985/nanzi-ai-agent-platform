"""认证恢复控制器与业务 fetch 401 的真实行为测试（不依赖源码字符串断言）。"""

import json
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.no_infrastructure


def _run_bundled_ts(entries: dict[str, str], expression: str):
    imports = "\n".join(
        f"import * as {name} from {json.dumps(path)};" for name, path in entries.items()
    )
    imports += "\nexport { " + ", ".join(entries) + " };"
    script = """
const esbuild = require('./frontend/node_modules/esbuild');
const path = require('path');
const fs = require('fs');
(async () => {
  const aliasPlugin = {
    name: 'alias-at',
    setup(build) {
      build.onResolve({ filter: /^@\\// }, (args) => {
        const base = path.resolve(process.cwd(), 'frontend/src', args.path.slice(2));
        for (const ext of ['', '.ts', '.vue']) {
          if (fs.existsSync(base + ext) && fs.statSync(base + ext).isFile()) {
            return { path: base + ext };
          }
        }
        return { path: base };
      });
    },
  };
  const built = await esbuild.build({
    stdin: { contents: __IMPORTS__, resolveDir: process.cwd(), loader: 'ts', sourcefile: 'entry.ts' },
    bundle: true,
    write: false,
    format: 'cjs',
    platform: 'node',
    target: 'node18',
    logLevel: 'silent',
    plugins: [aliasPlugin],
  });
  const moduleRef = { exports: {} };
  new Function('module', 'exports', 'require', built.outputFiles[0].text)(
    moduleRef,
    moduleRef.exports,
    require,
  );
  const modules = moduleRef.exports;
  const api = modules.api;
  const auth = modules.auth;
  const result = await (async () => { __EXPR__ })();
  process.stdout.write(JSON.stringify(result));
})().catch((error) => {
  console.error(error);
  process.exit(1);
});
"""
    script = script.replace("__IMPORTS__", json.dumps(imports)).replace("__EXPR__", expression)
    completed = subprocess.run(
        ["node", "-e", script],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        raise AssertionError(f"Node 行为测试脚本失败:\n{completed.stderr}\n{completed.stdout}")
    return json.loads(completed.stdout)


RECOVERY_MODULES = {
    "api": "./frontend/src/utils/authRecovery.ts",
    "auth": "./frontend/src/utils/authSessionEvents.ts",
}


def test_notification_polling_controller_halts_and_restores_timers():
    """铃铛 401 后两个定时器必须真停，恢复后按当前 open/modal 状态重建。"""
    result = _run_bundled_ts(
        RECOVERY_MODULES,
        """
let unreadTicks = 0;
let listTicks = 0;
let nextId = 0;
const timers = new Map();
const fakeSetInterval = (fn) => {
  const id = ++nextId;
  timers.set(id, fn);
  return id;
};
const fakeClearInterval = (id) => {
  timers.delete(id);
};
const state = { modal: false, open: false, hidden: false, authExpired: false };
const controller = api.createNotificationPollingController({
  isModal: () => state.modal,
  isOpen: () => state.open,
  isHidden: () => state.hidden,
  isAuthExpired: () => state.authExpired,
  onUnreadTick: () => { unreadTicks += 1; },
  onListTick: () => { listTicks += 1; },
  setIntervalFn: fakeSetInterval,
  clearIntervalFn: fakeClearInterval,
});
const tickAll = () => {
  for (const fn of [...timers.values()]) fn();
};

controller.startUnread();
tickAll();
const afterStart = { unreadTicks, listTicks, timers: timers.size };

controller.halt();
const timersAfterHalt = timers.size;
tickAll();
const afterHalt = { unreadTicks, listTicks };

state.authExpired = true;
controller.reset();
tickAll();
const whileExpired = { unreadTicks, listTicks, timers: timers.size };

state.authExpired = false;
state.open = true;
controller.reset();
tickAll();
const afterRestore = { unreadTicks, listTicks };

state.open = false;
controller.close();
tickAll();
const afterCloseTick = { unreadTicks, listTicks };

state.modal = true;
state.open = false;
controller.halt();
controller.reset();
const timersModalClosed = timers.size;
state.open = true;
controller.reset();
const timersModalOpen = timers.size;
controller.stopAll();

return {
  afterStart,
  timersAfterHalt,
  afterHalt,
  whileExpired,
  afterRestore,
  afterCloseTick,
  timersModalClosed,
  timersModalOpen,
};
""",
    )
    assert result == {
        "afterStart": {"unreadTicks": 1, "listTicks": 0, "timers": 1},
        "timersAfterHalt": 0,
        "afterHalt": {"unreadTicks": 1, "listTicks": 0},
        "whileExpired": {"unreadTicks": 1, "listTicks": 0, "timers": 0},
        "afterRestore": {"unreadTicks": 1, "listTicks": 1},
        "afterCloseTick": {"unreadTicks": 2, "listTicks": 1},
        "timersModalClosed": 0,
        "timersModalOpen": 1,
    }


def test_online_users_polling_controller_stops_and_resumes_for_admin_only():
    """在线人数轮询 401 后不再 tick；认证恢复只在当前仍是管理员时重建。"""
    result = _run_bundled_ts(
        RECOVERY_MODULES,
        """
let ticks = 0;
let nextId = 0;
const timers = new Map();
const fakeSetInterval = (fn) => {
  const id = ++nextId;
  timers.set(id, fn);
  return id;
};
const fakeClearInterval = (id) => {
  timers.delete(id);
};
const state = { authExpired: false, hidden: false, admin: true };
const controller = api.createOnlineUsersPollingController({
  isAuthExpired: () => state.authExpired,
  isHidden: () => state.hidden,
  isAdmin: () => state.admin,
  onTick: () => { ticks += 1; },
  setIntervalFn: fakeSetInterval,
  clearIntervalFn: fakeClearInterval,
});
const tickAll = () => {
  for (const fn of [...timers.values()]) fn();
};

const started = controller.start();
tickAll();
const ticksAfterStart = ticks;

controller.stop();
tickAll();
const ticksAfterStop = ticks;

state.authExpired = true;
const resumeWhileExpired = controller.resume();
state.authExpired = false;
state.admin = false;
const resumeForNonAdmin = controller.resume();
state.admin = true;
const resumed = controller.resume();
tickAll();
const ticksAfterResume = ticks;

state.hidden = true;
tickAll();
const ticksWhileHidden = ticks;
state.hidden = false;
state.authExpired = true;
tickAll();
const timersAfterExpiredTick = timers.size;
state.authExpired = false;
const resumedAfterExpired = controller.resume();
tickAll();
const ticksAfterSecondResume = ticks;
controller.stop();

return {
  started,
  ticksAfterStart,
  ticksAfterStop,
  resumeWhileExpired,
  resumeForNonAdmin,
  resumed,
  ticksAfterResume,
  ticksWhileHidden,
  timersAfterExpiredTick,
  resumedAfterExpired,
  ticksAfterSecondResume,
};
""",
    )
    assert result == {
        "started": True,
        "ticksAfterStart": 1,
        "ticksAfterStop": 1,
        "resumeWhileExpired": False,
        "resumeForNonAdmin": False,
        "resumed": True,
        "ticksAfterResume": 2,
        "ticksWhileHidden": 2,
        "timersAfterExpiredTick": 0,
        "resumedAfterExpired": True,
        "ticksAfterSecondResume": 3,
    }


def test_host_and_embed_auth_recovery_handshake_does_not_loop():
    """宿主 AUTH_EXPIRED->AUTH_RECOVERED 成功；iframe 重鉴权失败回 INIT_FAILURE 时不再恢复。"""
    result = _run_bundled_ts(
        RECOVERY_MODULES,
        """
let framePosts = [];
const frame = {
  postMessage: (message, targetOrigin) => {
    framePosts.push({ message, targetOrigin });
  },
};
let hostAuthExpired = false;
let redirects = 0;
let probes = 0;
const probeResolvers = [];
const host = api.createHostAuthRecoveryController({
  isAuthExpired: () => hostAuthExpired,
  isLoginPage: () => false,
  getFrame: () => frame,
  getFrameOrigin: () => 'https://portal.example',
  probeSession: () => {
    probes += 1;
    return new Promise((resolve) => probeResolvers.push(resolve));
  },
  redirectToLogin: () => { redirects += 1; },
});

let embedAuthExpired = true;
let embedHasPermission = false;
let embedReinitCalls = 0;
let initFailureReports = 0;
const embed = api.createEmbedAuthRecoveryController({
  isAuthExpired: () => embedAuthExpired,
  hasPermission: () => embedHasPermission,
  reinitialize: async () => { embedReinitCalls += 1; },
  reportInitFailure: () => { initFailureReports += 1; },
});

const firstProbe = host.handle({ recoverIfValid: true });
probeResolvers.shift()();
await firstProbe;
const postsAfterRecovered = framePosts.length;

await embed.recoverFromHost();
const secondProbe = host.handle({ recoverIfValid: false });
probeResolvers.shift()();
await secondProbe;
const postsAfterInitFailure = framePosts.length;

framePosts = [];
const pendingA = host.handle({ recoverIfValid: true });
const pendingB = host.handle({ recoverIfValid: true });
const pendingC = host.handle({ recoverIfValid: true });
probeResolvers.shift()();
await Promise.all([pendingA, pendingB, pendingC]);
const postsAfterConcurrentRecovery = framePosts.length;

hostAuthExpired = true;
await host.handle({ recoverIfValid: true });
const redirectsAfterHostExpired = redirects;

return {
  probes,
  postsAfterRecovered,
  embedReinitCalls,
  initFailureReports,
  postsAfterInitFailure,
  postsAfterConcurrentRecovery,
  redirectsAfterHostExpired,
  recoveredMessage: framePosts.length ? framePosts[0].message : null,
};
""",
    )
    assert result == {
        "probes": 3,
        "postsAfterRecovered": 1,
        "embedReinitCalls": 1,
        "initFailureReports": 1,
        "postsAfterInitFailure": 1,
        "postsAfterConcurrentRecovery": 1,
        "redirectsAfterHostExpired": 1,
        "recoveredMessage": {"type": "AUTH_RECOVERED"},
    }


def test_fetch_auth_failure_requires_current_epoch():
    """fetch 401 只有当前代次广播；旧代次忽略；门户路径同时清理并跳登录。"""
    result = _run_bundled_ts(
        RECOVERY_MODULES,
        """
const makeStorage = (backing) => ({
  getItem: (key) => (backing.has(key) ? backing.get(key) : null),
  setItem: (key, value) => backing.set(key, String(value)),
  removeItem: (key) => backing.delete(key),
  get length() { return backing.size; },
  key: (index) => Array.from(backing.keys())[index] ?? null,
});
const local = new Map();
const session = new Map();
const listeners = new Map();
globalThis.Event = class Event {
  constructor(type) { this.type = type; }
};
globalThis.CustomEvent = class CustomEvent {
  constructor(type, init) { this.type = type; this.detail = init?.detail; }
};
globalThis.window = {
  location: { pathname: '/embed/chat', href: '/embed/chat' },
  localStorage: makeStorage(local),
  sessionStorage: makeStorage(session),
  addEventListener: (type, fn) => {
    const set = listeners.get(type) || new Set();
    set.add(fn);
    listeners.set(type, set);
  },
  removeEventListener: (type, fn) => {
    listeners.get(type)?.delete(fn);
  },
  dispatchEvent: (event) => {
    for (const fn of listeners.get(event.type) || []) fn(event);
    return true;
  },
};

let expiredEvents = 0;
const off = auth.onAuthExpired(() => { expiredEvents += 1; });

const epoch0 = auth.getAuthEpoch();
const embedHandled = api.handleFetchAuthExpiredResponse({ status: 401 }, epoch0, '/api/embed/business');
const embedExpired = auth.isAuthExpired();
const embedHref = globalThis.window.location.href;

auth.resetAuthExpired();
const epoch1 = auth.getAuthEpoch();
const staleHandled = api.handleFetchAuthExpiredResponse({ status: 401 }, epoch0, '/api/stale');
const staleExpired = auth.isAuthExpired();
const non401Handled = api.handleFetchAuthExpiredResponse({ status: 403 }, epoch1, '/api/forbidden');

globalThis.window.location.pathname = '/dashboard';
globalThis.window.location.href = '/dashboard';
local.set('user_info', '{"id":1}');
const portalHandled = api.handleFetchAuthExpiredResponse({ status: 401 }, epoch1, '/api/portal/business');
const portalExpired = auth.isAuthExpired();
const portalHref = globalThis.window.location.href;
const portalStorageCleared = !local.has('user_info');
off();

return {
  embedHandled,
  embedExpired,
  embedHref,
  staleHandled,
  staleExpired,
  non401Handled,
  portalHandled,
  portalExpired,
  portalHref,
  portalStorageCleared,
  expiredEvents,
};
""",
    )
    assert result == {
        "embedHandled": True,
        "embedExpired": True,
        "embedHref": "/embed/chat",
        "staleHandled": False,
        "staleExpired": False,
        "non401Handled": False,
        "portalHandled": True,
        "portalExpired": True,
        "portalHref": "/login",
        "portalStorageCleared": True,
        "expiredEvents": 2,
    }


def test_resume_external_execution_stream_applies_epoch_aware_401_handler():
    """真实调用 resumeExternalExecutionStream：当前代次 401 触发失效，旧代次 401 只报错。"""
    result = _run_bundled_ts(
        {
            "api": "./frontend/src/utils/agentscopeSseHandlers.ts",
            "auth": "./frontend/src/utils/authSessionEvents.ts",
        },
        """
const makeStorage = (backing) => ({
  getItem: (key) => (backing.has(key) ? backing.get(key) : null),
  setItem: (key, value) => backing.set(key, String(value)),
  removeItem: (key) => backing.delete(key),
  get length() { return backing.size; },
  key: (index) => Array.from(backing.keys())[index] ?? null,
});
globalThis.Event = class Event {
  constructor(type) { this.type = type; }
};
globalThis.CustomEvent = class CustomEvent {
  constructor(type, init) { this.type = type; this.detail = init?.detail; }
};
globalThis.window = {
  location: { pathname: '/embed/chat', href: '/embed/chat' },
  localStorage: makeStorage(new Map()),
  sessionStorage: makeStorage(new Map()),
  addEventListener: () => {},
  removeEventListener: () => {},
  dispatchEvent: () => true,
};

let mode = 'current';
globalThis.fetch = async () => {
  if (mode === 'stale') auth.resetAuthExpired();
  return { ok: false, status: 401 };
};

let currentError = '';
try {
  await api.resumeExternalExecutionStream({ requestId: 'r1', output: 'x', onEvent: () => {} });
} catch (error) {
  currentError = error.message;
}
const expiredAfterCurrent = auth.isAuthExpired();

auth.resetAuthExpired();
mode = 'stale';
let staleError = '';
try {
  await api.resumeExternalExecutionStream({ requestId: 'r2', output: 'x', onEvent: () => {} });
} catch (error) {
  staleError = error.message;
}
const expiredAfterStale = auth.isAuthExpired();

return { currentError, expiredAfterCurrent, staleError, expiredAfterStale };
""",
    )
    assert result == {
        "currentError": "外部执行恢复失败: HTTP 401",
        "expiredAfterCurrent": True,
        "staleError": "外部执行恢复失败: HTTP 401",
        "expiredAfterStale": False,
    }


def test_agent_debug_completions_fetch_uses_epoch_aware_auth_handler():
    source = (ROOT / "frontend/src/views/AgentDebug.vue").read_text(encoding="utf-8")

    assert "handleFetchAuthExpiredResponse" in source
    assert "const requestAuthEpoch = getAuthEpoch();" in source
    assert 'handleFetchAuthExpiredResponse(response, requestAuthEpoch, "/api/v1/chat/completions")' in source
