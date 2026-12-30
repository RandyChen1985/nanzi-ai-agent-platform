/**
 * 真跑用户模式侧栏的运行态生命周期：安装、隐藏停表、鉴权恢复、聚焦补刷、
 * 同帧多触发单飞与卸载清理。环境用假 document/window/auth 监听器注入。
 */
const path = require("path");
const Module = require("module");

const ROOT = path.resolve(__dirname, "../..");
const esbuild = require(require.resolve("esbuild", {
  paths: [path.join(ROOT, "frontend")],
}));

function loadBundledTs(relPath) {
  const abs = path.join(ROOT, relPath);
  const { outputFiles } = esbuild.buildSync({
    entryPoints: [abs],
    bundle: true,
    format: "cjs",
    platform: "node",
    target: "node18",
    write: false,
  });
  const mod = new Module(abs, module);
  mod.filename = abs;
  mod.paths = Module._nodeModulePaths(path.dirname(abs));
  mod._compile(outputFiles[0].text, abs);
  return mod.exports;
}

(async () => {
  const { createUserModeActiveRunsRuntime } = loadBundledTs(
    "frontend/src/utils/userModeActiveRunsRuntime.ts",
  );
  const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

  let visibility = "visible";
  let expired = false;
  let calls = 0;
  const visibilityListeners = new Set();
  const focusListeners = new Set();
  const authExpiredListeners = new Set();
  const authRestoredListeners = new Set();

  const env = {
    visibilityState: () => visibility,
    addVisibilityListener: (listener) => visibilityListeners.add(listener),
    removeVisibilityListener: (listener) => visibilityListeners.delete(listener),
    addFocusListener: (listener) => focusListeners.add(listener),
    removeFocusListener: (listener) => focusListeners.delete(listener),
    isAuthExpired: () => expired,
    onAuthExpired: (listener) => {
      authExpiredListeners.add(listener);
      return () => authExpiredListeners.delete(listener);
    },
    onAuthRestored: (listener) => {
      authRestoredListeners.add(listener);
      return () => authRestoredListeners.delete(listener);
    },
  };

  const runtime = createUserModeActiveRunsRuntime(async () => {
    calls += 1;
    return {
      ttlSeconds: 60,
      staleBeforeTtlSeconds: 15,
      items: [
        {
          conversation_id: "c1",
          trace_id: "t1",
          ttl_seconds: 50,
          state: "active",
        },
      ],
    };
  }, env);

  runtime.install();
  runtime.install();
  await tick();
  const afterInstall = {
    calls,
    items: runtime.items.value.map((item) => item.conversation_id),
    visibilityListeners: visibilityListeners.size,
    focusListeners: focusListeners.size,
    authExpiredListeners: authExpiredListeners.size,
    authRestoredListeners: authRestoredListeners.size,
    listenersAfterSecondInstall: {
      visibility: visibilityListeners.size,
      focus: focusListeners.size,
      authExpired: authExpiredListeners.size,
      authRestored: authRestoredListeners.size,
    },
  };

  const focusSnapshot = [...focusListeners];

  // 同一帧触发两次 focus：控制器单飞，只应发一次请求。
  focusSnapshot.forEach((listener) => listener());
  focusSnapshot.forEach((listener) => listener());
  await tick();
  const afterDoubleFocus = calls;

  visibility = "hidden";
  [...visibilityListeners].forEach((listener) => listener());
  runtime.refreshWhenActive();
  focusSnapshot.forEach((listener) => listener());
  await tick();
  const afterHidden = calls;

  expired = true;
  [...authExpiredListeners].forEach((listener) => listener());
  runtime.refreshWhenActive();
  await tick();
  const afterExpiredHidden = calls;

  expired = false;
  [...authRestoredListeners].forEach((listener) => listener());
  await tick();
  const afterRestoredHidden = calls;

  visibility = "visible";
  [...visibilityListeners].forEach((listener) => listener());
  await tick();
  const afterVisible = calls;

  expired = true;
  [...authExpiredListeners].forEach((listener) => listener());
  runtime.refreshWhenActive();
  await tick();
  const afterExpiredVisible = calls;

  expired = false;
  [...authRestoredListeners].forEach((listener) => listener());
  await tick();
  const afterRestoredVisible = calls;

  const staleVisibilityListeners = [...visibilityListeners];
  const staleAuthRestoredListeners = [...authRestoredListeners];
  runtime.uninstall();
  const listenersAfterUninstall = {
    visibility: visibilityListeners.size,
    focus: focusListeners.size,
    authExpired: authExpiredListeners.size,
    authRestored: authRestoredListeners.size,
  };
  runtime.refreshWhenActive();
  focusSnapshot.forEach((listener) => listener());
  // 卸载前捕获的旧回调也不能再启动轮询：注入环境未必像浏览器那样真正移除监听器。
  staleVisibilityListeners.forEach((listener) => listener());
  staleAuthRestoredListeners.forEach((listener) => listener());
  await tick();
  const afterUninstall = calls;

  // 安装时页面已隐藏：不能在后台空转，重新可见后才请求。
  let hiddenInstallVisibility = "hidden";
  let hiddenInstallCalls = 0;
  const hiddenVisibilityListeners = new Set();
  const hiddenInstallRuntime = createUserModeActiveRunsRuntime(
    async () => {
      hiddenInstallCalls += 1;
      return { ttlSeconds: 60, staleBeforeTtlSeconds: 15, items: [] };
    },
    {
      visibilityState: () => hiddenInstallVisibility,
      addVisibilityListener: (listener) => hiddenVisibilityListeners.add(listener),
      removeVisibilityListener: (listener) => hiddenVisibilityListeners.delete(listener),
      addFocusListener: () => undefined,
      removeFocusListener: () => undefined,
      isAuthExpired: () => false,
      onAuthExpired: () => () => undefined,
      onAuthRestored: () => () => undefined,
    },
  );
  hiddenInstallRuntime.install();
  await tick();
  const callsWhileInstalledHidden = hiddenInstallCalls;
  hiddenInstallVisibility = "visible";
  [...hiddenVisibilityListeners].forEach((listener) => listener());
  await tick();
  const callsAfterHiddenInstallBecomesVisible = hiddenInstallCalls;
  hiddenInstallRuntime.uninstall();

  // 安装时认证已失效：先不请求；认证恢复且页面可见后才开始。
  let expiredAtInstall = true;
  let expiredInstallCalls = 0;
  const expiredInstallAuthRestoredListeners = new Set();
  const expiredInstallRuntime = createUserModeActiveRunsRuntime(
    async () => {
      expiredInstallCalls += 1;
      return { ttlSeconds: 60, staleBeforeTtlSeconds: 15, items: [] };
    },
    {
      visibilityState: () => "visible",
      addVisibilityListener: () => undefined,
      removeVisibilityListener: () => undefined,
      addFocusListener: () => undefined,
      removeFocusListener: () => undefined,
      isAuthExpired: () => expiredAtInstall,
      onAuthExpired: () => () => undefined,
      onAuthRestored: (listener) => {
        expiredInstallAuthRestoredListeners.add(listener);
        return () => expiredInstallAuthRestoredListeners.delete(listener);
      },
    },
  );
  expiredInstallRuntime.install();
  await tick();
  const callsWhileInstalledExpired = expiredInstallCalls;
  expiredAtInstall = false;
  [...expiredInstallAuthRestoredListeners].forEach((listener) => listener());
  await tick();
  const callsAfterExpiredInstallRestores = expiredInstallCalls;
  expiredInstallRuntime.uninstall();

  // 轮次结束后延迟补刷：立即触发一次旧的 active 快照，锁释放后再拿到空列表；
  // 重复调度合并，卸载时要取消未触发的补刷。
  let scheduledCalls = 0;
  let lockReleased = false;
  const scheduledRuntime = createUserModeActiveRunsRuntime(
    async () => {
      scheduledCalls += 1;
      return {
        ttlSeconds: 60,
        staleBeforeTtlSeconds: 15,
        items: lockReleased
          ? []
          : [
              {
                conversation_id: "c1",
                trace_id: "t1",
                ttl_seconds: 50,
                state: "active",
              },
            ],
      };
    },
    {
      visibilityState: () => "visible",
      addVisibilityListener: () => undefined,
      removeVisibilityListener: () => undefined,
      addFocusListener: () => undefined,
      removeFocusListener: () => undefined,
      isAuthExpired: () => false,
      onAuthExpired: () => () => undefined,
      onAuthRestored: () => () => undefined,
    },
  );
  scheduledRuntime.install();
  await tick();
  const callsBeforeTrailingRefresh = scheduledCalls;
  scheduledRuntime.scheduleRefreshWhenActive(25);
  scheduledRuntime.scheduleRefreshWhenActive(25);
  await new Promise((resolve) => setTimeout(resolve, 10));
  const callsWhileTrailingRefreshPending = scheduledCalls;
  lockReleased = true;
  await new Promise((resolve) => setTimeout(resolve, 30));
  const callsAfterTrailingRefresh = scheduledCalls;
  const itemsAfterTrailingRefresh = scheduledRuntime.items.value.length;
  scheduledRuntime.scheduleRefreshWhenActive(20);
  scheduledRuntime.uninstall();
  await new Promise((resolve) => setTimeout(resolve, 35));
  const callsAfterTrailingRefreshUninstall = scheduledCalls;

  // 延迟补刷到期时恰好有旧请求在途：旧响应落地后必须再补一次，不能被单飞吞掉。
  let overlapCalls = 0;
  let releaseFirstOverlap = null;
  const overlapRuntime = createUserModeActiveRunsRuntime(
    async () => {
      overlapCalls += 1;
      if (overlapCalls === 1) {
        return await new Promise((resolve) => {
          releaseFirstOverlap = resolve;
        });
      }
      return { ttlSeconds: 60, staleBeforeTtlSeconds: 15, items: [] };
    },
    {
      visibilityState: () => "visible",
      addVisibilityListener: () => undefined,
      removeVisibilityListener: () => undefined,
      addFocusListener: () => undefined,
      removeFocusListener: () => undefined,
      isAuthExpired: () => false,
      onAuthExpired: () => () => undefined,
      onAuthRestored: () => () => undefined,
    },
  );
  overlapRuntime.install();
  await tick();
  const overlapCallsBeforeTrailingRefresh = overlapCalls;
  overlapRuntime.scheduleRefreshWhenActive(10);
  await new Promise((resolve) => setTimeout(resolve, 25));
  releaseFirstOverlap({
    ttlSeconds: 60,
    staleBeforeTtlSeconds: 15,
    items: [
      {
        conversation_id: "c1",
        trace_id: "t1",
        ttl_seconds: 50,
        state: "active",
      },
    ],
  });
  await tick();
  await tick();
  const overlapCallsAfterInFlightResolved = overlapCalls;
  const overlapItemsAfterInFlightResolved = overlapRuntime.items.value.length;
  overlapRuntime.uninstall();

  // 本地 401 熔断不应被 visibilitychange 误清除；只有显式鉴权恢复才能解封。
  let local401Calls = 0;
  let local401Visibility = "visible";
  const local401VisibilityListeners = new Set();
  const local401AuthRestoredListeners = new Set();
  const local401Runtime = createUserModeActiveRunsRuntime(
    async () => {
      local401Calls += 1;
      const error = new Error("unauthorized");
      error.status = 401;
      throw error;
    },
    {
      visibilityState: () => local401Visibility,
      addVisibilityListener: (listener) => local401VisibilityListeners.add(listener),
      removeVisibilityListener: (listener) => local401VisibilityListeners.delete(listener),
      addFocusListener: () => undefined,
      removeFocusListener: () => undefined,
      isAuthExpired: () => false,
      onAuthExpired: () => () => undefined,
      onAuthRestored: (listener) => {
        local401AuthRestoredListeners.add(listener);
        return () => local401AuthRestoredListeners.delete(listener);
      },
    },
  );
  local401Runtime.install();
  await tick();
  const callsAfterLocal401 = local401Calls;
  local401Visibility = "hidden";
  [...local401VisibilityListeners].forEach((listener) => listener());
  local401Visibility = "visible";
  [...local401VisibilityListeners].forEach((listener) => listener());
  await tick();
  const callsAfterLocal401VisibilityBounce = local401Calls;
  [...local401AuthRestoredListeners].forEach((listener) => listener());
  await tick();
  const callsAfterLocal401AuthRestore = local401Calls;
  local401Runtime.uninstall();

  console.log(JSON.stringify({
    afterInstall,
    afterDoubleFocus,
    afterHidden,
    afterExpiredHidden,
    afterRestoredHidden,
    afterVisible,
    afterExpiredVisible,
    afterRestoredVisible,
    afterUninstall,
    listenersAfterUninstall,
    callsWhileInstalledHidden,
    callsAfterHiddenInstallBecomesVisible,
    callsWhileInstalledExpired,
    callsAfterExpiredInstallRestores,
    callsBeforeTrailingRefresh,
    callsWhileTrailingRefreshPending,
    callsAfterTrailingRefresh,
    itemsAfterTrailingRefresh,
    callsAfterTrailingRefreshUninstall,
    overlapCallsBeforeTrailingRefresh,
    overlapCallsAfterInFlightResolved,
    overlapItemsAfterInFlightResolved,
    callsAfterLocal401,
    callsAfterLocal401VisibilityBounce,
    callsAfterLocal401AuthRestore,
  }));
})().catch((error) => {
  console.error(error);
  process.exit(1);
});
