/**
 * 真跑 `utils/promptLayout.ts`：esbuild 剥类型后在 Node 里执行，断言的是归一结果，
 * 不是「源码里有没有某个变量名」。
 *
 * 变更动机：历史 legacy 环境的灰度残留（`legacy + 20`）如果继续按原比例生效，
 * 等于在管理员不知情时把新布局放到一部分会话上；前端展示必须与后端
 * `resolve_prompt_layout_config` 完全同口径，否则会出现「界面 0%、线上 100%」。
 */
const fs = require("fs");
const path = require("path");
const Module = require("module");

const ROOT = path.resolve(__dirname, "../..");
const esbuild = require(require.resolve("esbuild", {
  paths: [path.join(ROOT, "frontend")],
}));

function loadTs(relPath) {
  const abs = path.join(ROOT, relPath);
  const src = fs.readFileSync(abs, "utf8");
  const { code } = esbuild.transformSync(src, {
    loader: "ts",
    format: "cjs",
    target: "node18",
  });
  const mod = new Module(abs, module);
  mod.filename = abs;
  mod.paths = Module._nodeModulePaths(path.dirname(abs));
  mod._compile(code, abs);
  return mod.exports;
}

const {
  PROMPT_LAYOUT_MODE_KEY,
  PROMPT_LAYOUT_ROLLOUT_KEY,
  collectLegacyLayoutSyncKeys,
  normalizeLayoutMode,
  normalizePromptLayoutConfig,
  normalizeRolloutPercent,
  normalizeRolloutPercentForSave,
} = loadTs("frontend/src/utils/promptLayout.ts");

let failed = 0;
const check = (label, actual, expected) => {
  const ok = actual === expected;
  if (!ok) failed += 1;
  console.log(`${ok ? "PASS" : "FAIL"} ${label}: ${JSON.stringify(actual)} (期望 ${JSON.stringify(expected)})`);
};

const cases = [
  // [mode, rollout, 期望 mode, 期望 rollout, 期望 legacyNormalized]
  ["legacy", "0", "enabled", "100", true],
  ["legacy", "20", "enabled", "100", true],
  ["legacy", "100", "enabled", "100", true],
  ["LEGACY", "37", "enabled", "100", true],
  ["", "0", "enabled", "100", true],
  ["  ", "50", "enabled", "100", true],
  ["unsupported", "Infinity", "enabled", "100", true],
  ["enabled", "0", "enabled", "0", false],
  ["enabled", "50", "enabled", "50", false],
  ["enabled", "", "enabled", "0", false],
  ["enabled", "101", "enabled", "0", false],
  ["observe", "100", "observe", "100", false],
  ["observe", "abc", "observe", "0", false],
];

for (const [mode, rollout, expMode, expRollout, expLegacy] of cases) {
  const result = normalizePromptLayoutConfig(mode, rollout);
  check(`normalize(${JSON.stringify(mode)}, ${JSON.stringify(rollout)}).mode`, result.mode, expMode);
  check(`normalize(${JSON.stringify(mode)}, ${JSON.stringify(rollout)}).rollout`, result.rollout, expRollout);
  check(
    `normalize(${JSON.stringify(mode)}, ${JSON.stringify(rollout)}).legacyNormalized`,
    result.legacyNormalized,
    expLegacy
  );
}

check("normalizeRolloutPercent(42)", normalizeRolloutPercent(42), "42");
check("normalizeRolloutPercent(' 42 ')", normalizeRolloutPercent(" 42 "), "42");
check("normalizeRolloutPercent(null)", normalizeRolloutPercent(null), "0");
check("normalizeRolloutPercent('12.5')", normalizeRolloutPercent("12.5"), "0");
check("normalizeRolloutPercent('-1')", normalizeRolloutPercent("-1"), "0");

// 保存前校验：绝不把空串/小数/越界静默变成 '0' 关掉全平台新布局
check("normalizeRolloutPercentForSave('', '100')", normalizeRolloutPercentForSave("", "100"), "100");
check("normalizeRolloutPercentForSave('', '50')", normalizeRolloutPercentForSave("", "50"), "50");
check("normalizeRolloutPercentForSave('abc', '80')", normalizeRolloutPercentForSave("abc", "80"), "80");
check("normalizeRolloutPercentForSave('33.5', '100')", normalizeRolloutPercentForSave("33.5", "100"), "34");
check("normalizeRolloutPercentForSave('120', '50')", normalizeRolloutPercentForSave("120", "50"), "100");
check("normalizeRolloutPercentForSave('-5', '50')", normalizeRolloutPercentForSave("-5", "50"), "0");
check("normalizeRolloutPercentForSave('0', '100')", normalizeRolloutPercentForSave("0", "100"), "0");
check("normalizeRolloutPercentForSave('', '')", normalizeRolloutPercentForSave("", ""), "100");

// 布局模式单一事实源归一
check("normalizeLayoutMode('enabled')", normalizeLayoutMode("enabled"), "enabled");
check("normalizeLayoutMode('OBSERVE')", normalizeLayoutMode("OBSERVE"), "observe");
check("normalizeLayoutMode('legacy')", normalizeLayoutMode("legacy"), "enabled");
check("normalizeLayoutMode('')", normalizeLayoutMode(""), "enabled");

// 老库 legacy 归一后成对补推：无论只改 mode 还是只改 rollout，另一项都必须一并落库
check(
  "collectLegacyLayoutSyncKeys([mode], true)",
  JSON.stringify(collectLegacyLayoutSyncKeys([PROMPT_LAYOUT_MODE_KEY], true)),
  JSON.stringify([PROMPT_LAYOUT_ROLLOUT_KEY])
);
check(
  "collectLegacyLayoutSyncKeys([rollout], true)",
  JSON.stringify(collectLegacyLayoutSyncKeys([PROMPT_LAYOUT_ROLLOUT_KEY], true)),
  JSON.stringify([PROMPT_LAYOUT_MODE_KEY])
);
check(
  "collectLegacyLayoutSyncKeys([mode, rollout], true)",
  JSON.stringify(collectLegacyLayoutSyncKeys([PROMPT_LAYOUT_MODE_KEY, PROMPT_LAYOUT_ROLLOUT_KEY], true)),
  JSON.stringify([])
);
check(
  "collectLegacyLayoutSyncKeys([other_key], true)",
  JSON.stringify(collectLegacyLayoutSyncKeys(["agent_max_iterations"], true)),
  JSON.stringify([])
);
check(
  "collectLegacyLayoutSyncKeys([mode], false)",
  JSON.stringify(collectLegacyLayoutSyncKeys([PROMPT_LAYOUT_MODE_KEY], false)),
  JSON.stringify([])
);

if (failed > 0) {
  console.error(`${failed} 项断言失败`);
  process.exit(1);
}
console.log("全部通过");
