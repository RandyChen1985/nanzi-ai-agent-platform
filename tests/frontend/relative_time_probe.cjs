/**
 * 真跑 utils/date.ts 的 formatRelativeTime：esbuild 剥掉类型后在 Node 里执行，
 * 断言的是实际输出文案，不是源码里有没有某段字符串。
 *
 * 概览「最近失败」原来只渲染 HH:mm，昨天的失败和今天下午的看起来一模一样；
 * 相对时间的边界（59 秒 / 60 秒 / 24 小时 / 跨年）必须钉死，否则「刚刚」会在
 * 边界上闪成「0 分钟前」这类残句。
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

const { formatRelativeTime } = loadTs("frontend/src/utils/date.ts");

const pad = (n) => String(n).padStart(2, "0");
/** 与后端 isoformat 一致：无时区的本地墙上时间 */
const localIso = (d) =>
  `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T` +
  `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;

// 固定「现在」= 2026-11-30 16:52:00（本地时区），保证断言与运行环境无关
const nowDate = new Date(2026, 10, 30, 16, 52, 0, 0);
const now = nowDate.getTime();
const at = (monthOffsetDays, hour, minute) => {
  const d = new Date(2026, 10, 30, hour, minute, 0, 0);
  d.setDate(d.getDate() + monthOffsetDays);
  return localIso(d);
};

const out = {
  now,
  just_now: formatRelativeTime(localIso(new Date(now - 30 * 1000)), now),
  fifty_nine_seconds: formatRelativeTime(localIso(new Date(now - 59 * 1000)), now),
  one_minute: formatRelativeTime(localIso(new Date(now - 60 * 1000)), now),
  five_minutes: formatRelativeTime(localIso(new Date(now - 5 * 60 * 1000)), now),
  three_hours: formatRelativeTime(at(0, 13, 52), now),
  yesterday: formatRelativeTime(at(-1, 9, 5), now),
  three_days_ago: formatRelativeTime(at(-3, 11, 22), now),
  last_year: formatRelativeTime("2025-12-31T20:00:00", now),
  legacy_space_format: formatRelativeTime("2026-11-30 16:50:00", now),
  future: formatRelativeTime(localIso(new Date(now + 30 * 1000)), now),
  empty: formatRelativeTime("", now),
  invalid: formatRelativeTime("not-a-time", now),
  nullish: formatRelativeTime(null, now),
};

process.stdout.write(JSON.stringify(out));
