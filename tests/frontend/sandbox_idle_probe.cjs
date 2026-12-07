/**
 * 真跑 utils/sandboxIdle.ts：esbuild 剥类型后直接在 Node 里执行。
 *
 * 断言的是**实际格式化结果**，不是源码里有没有某个字符串——「剩余 26 分 45 秒后回收」
 * 这种句子最容易在拼接时多空格 / 丢单位 / 出现负时间，只有真跑才看得出来。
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

const f = loadTs("frontend/src/utils/sandboxIdle.ts");

const out = {};
const check = (name, actual, expected) => {
  out[name] = { actual, expected, ok: actual === expected };
};

// ---- 解析：字段缺失按「未知」，不补零 ----
const empty = f.parseSandboxIdleSnapshot({ status: "running", uptime_seconds: 7 });
check("parse_known_false", empty.known, false);
check("parse_idle_null", empty.idleSeconds, null);
check("parse_multiplier_default", empty.idleMultiplier, 1);

const full = f.parseSandboxIdleSnapshot({
  idle_seconds: 192.7,
  idle_seconds_left: 1608.2,
  effective_idle_seconds: 1800,
  idle_multiplier: 2,
  refcount: 1,
  busy: true,
  last_used_at: "2026-12-06T12:00:00+00:00",
});
check("parse_known_true", full.known, true);
check("parse_floor_idle", full.idleSeconds, 192);
check("parse_floor_left", full.idleSecondsLeft, 1608);
check("parse_multiplier", full.idleMultiplier, 2);
check("parse_refcount", full.refcount, 1);
check("parse_busy", full.busy, true);

// 字符串数字也要吃（后端偶尔把 int 序列化成字符串）
const asString = f.parseSandboxIdleSnapshot({ idle_seconds: "120", effective_idle_seconds: "1800" });
check("parse_string_idle", asString.idleSeconds, 120);
check("parse_string_effective", asString.effectiveIdleSeconds, 1800);

// 负的剩余夹到 0，不能透出负数
const negative = f.parseSandboxIdleSnapshot({ idle_seconds: 2400, idle_seconds_left: -14, effective_idle_seconds: 1800 });
check("parse_negative_left", negative.idleSecondsLeft, 0);

// ---- 时长格式 ----
check("dur_seconds", f.formatSandboxDuration(48), "48 秒");
check("dur_minutes", f.formatSandboxDuration(1620), "27 分");
check("dur_minutes_seconds", f.formatSandboxDuration(1605), "26 分 45 秒");
check("dur_hours", f.formatSandboxDuration(3 * 3600 + 12 * 60), "3 小时 12 分");
check("dur_null", f.formatSandboxDuration(null), "");

// ---- 剩余文案 ----
check("left_normal", f.formatSandboxIdleLeftText(1605), "剩余 26 分 45 秒后回收");
check("left_seconds", f.formatSandboxIdleLeftText(45), "剩余 45 秒后回收");
// 归零≠立刻销毁：回收器每 60 秒巡检一次，文案要把这段抖动说出来
// 副行「精简」密度：分钟进位取整，<60 秒才显示秒
check("compact_minutes", f.formatSandboxIdleCompactText(1730), "29 分");
check("compact_exact_minute", f.formatSandboxIdleCompactText(1680), "28 分");
check("compact_seconds", f.formatSandboxIdleCompactText(40), "40 秒");
check("compact_zero", f.formatSandboxIdleCompactText(0), "0 秒");
check("compact_unknown", f.formatSandboxIdleCompactText(null), "");
check("left_overdue", f.formatSandboxIdleLeftText(0), "已超阈值 · 约 1 分钟内回收");
check("left_overdue_negative", f.formatSandboxIdleLeftText(-30), "已超阈值 · 约 1 分钟内回收");
check(
  "left_overdue_custom_interval",
  f.formatSandboxIdleLeftText(0, false, 600),
  "已超阈值 · 约 10 分钟内回收"
);
check("left_busy", f.formatSandboxIdleLeftText(1605, true), "执行中 · 结束前不会回收");
check("left_unknown", f.formatSandboxIdleLeftText(null), "");

// ---- 最后活动 ----
check("last_just_now", f.formatSandboxLastUsedText(1), "最后活动 刚刚");
check("last_seconds", f.formatSandboxLastUsedText(12), "最后活动 12 秒前");
check("last_minutes", f.formatSandboxLastUsedText(192), "最后活动 3 分 12 秒前");
check("last_busy", f.formatSandboxLastUsedText(192, true), "执行中");

// ---- 阈值文案（会话引用倍数必须写出来）----
check("thr_plain", f.formatSandboxThresholdText(1800, 1), "阈值 30 分");
// 后端当前倍数是 1.2（配置 30 分 → 生效 36 分）；前端只按后端给的倍数显示，不假设固定值
check("thr_multiplied", f.formatSandboxThresholdText(2160, 1.2), "阈值 36 分（会话引用 ×1.2）");
check("thr_multiplied_integer", f.formatSandboxThresholdText(3600, 2), "阈值 60 分（会话引用 ×2）");
check("thr_unknown", f.formatSandboxThresholdText(null, 1), "");

// ---- 进度与色调 ----
check("ratio_half", f.sandboxIdleRatio(900, 1800), 0.5);
check("ratio_overflow", f.sandboxIdleRatio(3600, 1800), 1);
check("ratio_zero_threshold", f.sandboxIdleRatio(100, 0), 0);
check("tone_ok", f.sandboxIdleTone({ ratio: 0.2, idleSecondsLeft: 1400 }), "ok");
check("tone_warn", f.sandboxIdleTone({ ratio: 0.65, idleSecondsLeft: 600 }), "warn");
check("tone_crit_by_ratio", f.sandboxIdleTone({ ratio: 0.9, idleSecondsLeft: 300 }), "crit");
check("tone_crit_by_left", f.sandboxIdleTone({ ratio: 0.5, idleSecondsLeft: 45 }), "crit");
check("tone_busy", f.sandboxIdleTone({ busy: true, ratio: 0, idleSecondsLeft: 1800 }), "busy");

// 输出
const failures = Object.entries(out).filter(([, v]) => !v.ok);
console.log(JSON.stringify({ total: Object.keys(out).length, failures }, null, 2));
process.exit(failures.length ? 1 : 0);
