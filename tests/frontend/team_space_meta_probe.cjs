/**
 * 真跑 utils/teamSpaceMeta.ts：esbuild 剥类型后直接在 Node 里执行。
 *
 * 断言的是**拼出来的文案**，不是源码里有没有某个字符串——「张三 · · 3 天前创建」
 * 这种多一个分隔符的残句，只有真跑才看得出来。
 */
const fs = require("fs");
const path = require("path");
const Module = require("module");

const ROOT = path.resolve(__dirname, "../..");
const esbuild = require(require.resolve("esbuild", {
  paths: [path.join(ROOT, "frontend")],
}));

/**
 * 编译并执行一个 .ts 模块。
 *
 * 用函数包装 + 自带的 `require` 解析表，而不是 `Module._compile` 或 esbuild bundle：
 * 前者要接管 `.ts` 解析（实测会踩 Node 的解析循环），后者在 node 23 下直接 OOM。
 * 这里只做「esbuild 剥类型 → new Function 执行」，依赖通过 resolve 表显式注入。
 */
function loadTsModule(relPath, resolve) {
  const abs = path.join(ROOT, relPath);
  const src = fs.readFileSync(abs, "utf8");
  const { code } = esbuild.transformSync(src, {
    loader: "ts",
    format: "cjs",
    target: "node18",
  });
  const mod = { exports: {} };
  const req = (name) => (resolve && Object.prototype.hasOwnProperty.call(resolve, name) ? resolve[name] : require(name));
  const fn = new Function("require", "module", "exports", "__filename", "__dirname", code);
  fn(req, mod, mod.exports, abs, path.dirname(abs));
  return mod.exports;
}

const loadTs = (relPath, resolve) => loadTsModule(relPath, resolve);

const f = loadTs("frontend/src/utils/teamSpaceMeta.ts");

// 基准时刻：12-04 15:32 → 3 天前；12-06 09:10 → 昨天
const NOW = new Date("2026-12-07T16:00:00+08:00").getTime();
const results = [];
function check(name, actual, expected) {
  const ok = actual === expected;
  results.push({ name, ok, actual, expected });
}

// 正常：名字 + 相对时间
check(
  "normal",
  f.spaceMetaLine({ owner_user_id: 7, owner_user_name: "张三", created_at: "2026-12-04T15:32:00" }, NOW),
  "张三 · 3 天前创建",
);

// 创建者已删除：name 为空但 id 还在
check(
  "deleted_owner",
  f.spaceMetaLine({ owner_user_id: 7, owner_user_name: null, created_at: "2026-12-04T15:32:00" }, NOW),
  "已删除账号 · 3 天前创建",
);

// 无主空间：id 为 0
check(
  "no_owner",
  f.spaceMetaLine({ owner_user_id: 0, owner_user_name: null, created_at: "2026-12-04T15:32:00" }, NOW),
  "未指派负责人 · 3 天前创建",
);

// 老数据没有 created_at：整段省略，不留分隔符
check(
  "no_created_at",
  f.spaceMetaLine({ owner_user_id: 7, owner_user_name: "张三", created_at: null }, NOW),
  "张三",
);

// 名字前后空格要 trim
check(
  "trim_name",
  f.spaceMetaLine({ owner_user_id: 7, owner_user_name: "  张三  ", created_at: null }, NOW),
  "张三",
);

// 时间非法字符串：relative 为空 → 只剩名字，不能出现「· 」
check(
  "bad_created_at",
  f.spaceMetaLine({ owner_user_id: 7, owner_user_name: "张三", created_at: "not-a-date" }, NOW),
  "张三",
);

// 空格分隔的后端格式也要能解析（Safari 不认 YYYY-MM-DD HH:mm:ss）
check(
  "space_separated_time",
  f.spaceCreatedRelative({ created_at: "2026-12-06 09:10:00" }, NOW),
  "昨天创建",
);

// 单独取相对时间
check("created_relative_normal", f.spaceCreatedRelative({ created_at: "2026-12-04T15:32:00" }, NOW), "3 天前创建");
check("created_relative_missing", f.spaceCreatedRelative({ created_at: null }, NOW), "");

// 悬停标题：有确切时刻
check(
  "title_with_time",
  f.spaceMetaTitle({ owner_user_id: 7, owner_user_name: "张三", created_at: "2026-12-04 15:32:00" }, NOW),
  "负责人：张三 · 2026-12-04 15:32 创建",
);
check(
  "title_without_time",
  f.spaceMetaTitle({ owner_user_id: 7, owner_user_name: "张三", created_at: null }, NOW),
  "负责人：张三",
);

// 每一段都不允许出现两个连续分隔符、前导分隔符或结尾悬空分隔符。
// 注意遍历的是快照（results.slice()）：边遍历边 push 会让同一个数组无限增长。
const separatorFailures = [];
for (const item of results.slice()) {
  const bad = /^·|·\s*·|·$/.test(String(item.actual));
  if (bad) {
    separatorFailures.push({ name: `${item.name}_separator`, ok: false, actual: item.actual, expected: "无残句" });
  }
}
results.push(...separatorFailures);

const failures = results.filter((r) => !r.ok);
console.log(JSON.stringify({ total: results.length, failures }, null, 2));
process.exit(failures.length ? 1 : 0);
