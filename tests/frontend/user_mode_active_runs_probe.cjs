/**
 * 真跑用户模式侧栏的运行态纯函数：解析与 active/stale 状态映射。
 * 用 esbuild 打包 TypeScript 后在 Node 里执行，避免只靠源码字符串判断分支。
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

const {
  parseActiveRunsPayload,
  buildUserModeActiveRunStates,
} = loadBundledTs("frontend/src/utils/userModeActiveRuns.ts");

const item = (conversationId, state) => ({
  conversation_id: conversationId,
  trace_id: null,
  ttl_seconds: null,
  state,
});

const out = {};

out.parsed = parseActiveRunsPayload({
  ttl_seconds: "45",
  stale_before_ttl_seconds: 15,
  items: [
    { conversation_id: "c1", trace_id: "trace-1", ttl_seconds: 30, state: "active" },
    { conversation_id: "c2", trace_id: 7, ttl_seconds: "12", state: "stale" },
    { conversation_id: "c1", state: "stale" },
    { conversation_id: "", state: "active" },
    { state: "active" },
    null,
  ],
});
out.emptyParsed = parseActiveRunsPayload({});

out.states = buildUserModeActiveRunStates([
  item("c1", "active"),
  item("c2", "stale"),
  item("c1", "active"),
  { ...item("", "active") },
  item("c3", "unknown"),
]);

console.log(JSON.stringify(out));
