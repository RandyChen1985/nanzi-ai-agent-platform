/**
 * 真跑 utils/teamSpaceSelection.ts。
 *
 * 覆盖的正是线上出过的那类 bug：两个团队空间同时高亮（拿「当前空间根路径」去和每一行
 * 比前缀，同一个值对每行都成立）。断言的是**实际返回的三态**，不是源码里有没有某个字符串。
 */
const fs = require("fs");
const path = require("path");

const ROOT = path.resolve(__dirname, "../..");
const esbuild = require(require.resolve("esbuild", {
  paths: [path.join(ROOT, "frontend")],
}));

function loadTsModule(relPath) {
  const abs = path.join(ROOT, relPath);
  const src = fs.readFileSync(abs, "utf8");
  const { code } = esbuild.transformSync(src, { loader: "ts", format: "cjs", target: "node18" });
  const mod = { exports: {} };
  const fn = new Function("require", "module", "exports", code);
  fn(require, mod, mod.exports);
  return mod.exports;
}

const { resolveSpaceSelection: sel } = loadTsModule("frontend/src/utils/teamSpaceSelection.ts");

const ROOT_PATH = "/data/agent_workspaces/admin/team/dev";
const results = [];
function check(name, actual, expected) {
  results.push({ name, ok: actual === expected, actual, expected });
}

// 核心回归：不是当前空间 → 一律 none（两个空间都亮就是这个没门住）
check("other_space_with_same_path", sel(false, ROOT_PATH, "/data/x/team/dev"), "none");
check("other_space_no_path", sel(false, ROOT_PATH, ""), "none");
check("other_space_undefined_paths", sel(false, undefined, undefined), "none");

// 当前空间：在根上 / 在子目录里
check("current_at_root", sel(true, ROOT_PATH, ROOT_PATH), "root");
check("current_in_child", sel(true, ROOT_PATH, `${ROOT_PATH}/ttt`), "ancestor");
check("current_deep_child", sel(true, ROOT_PATH, `${ROOT_PATH}/a/b/c`), "ancestor");

// 尾部斜杠容错
check("trailing_slash_root", sel(true, `${ROOT_PATH}/`, ROOT_PATH), "root");
check("trailing_slash_child", sel(true, ROOT_PATH, `${ROOT_PATH}/ttt/`), "ancestor");

// 相似前缀不能被误判成子目录：/team/dev2 不是 /team/dev 的下级
check("similar_prefix_not_child", sel(true, ROOT_PATH, "/data/agent_workspaces/admin/team/dev2"), "root");
check("similar_prefix_child", sel(true, ROOT_PATH, "/data/agent_workspaces/admin/team/dev2/x"), "root");

// 拿不到路径：只知道是当前空间 → root（不细分，但不会错亮别的行）
check("no_root_path", sel(true, "", ROOT_PATH), "root");
check("no_current_path", sel(true, ROOT_PATH, ""), "root");
check("both_empty", sel(true, "", ""), "root");

// 同一批行只允许有一个 root/ancestor
const rows = [
  { id: "dev", isCurrent: true },
  { id: "qa", isCurrent: false },
];
const states = rows.map((r) => sel(r.isCurrent, ROOT_PATH, `${ROOT_PATH}/ttt`));
check("only_one_highlighted", states.filter((s) => s !== "none").length, 1);

const failures = results.filter((r) => !r.ok);
console.log(JSON.stringify({ total: results.length, failures }, null, 2));
process.exit(failures.length ? 1 : 0);
