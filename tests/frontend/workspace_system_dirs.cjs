/**
 * 真跑 systemDirHintFor：esbuild 把 TS 打成一个 CJS 后 require，断言的是实际返回值，
 * 而不是「源码里有没有某段字符串」。
 *
 * 这条逻辑的关键在于**层级判定**：`sessions` 只有作为「本人工作区根的直接子目录」时才算
 * 系统目录；项目子目录里用户自建的 `proj/sessions`、回收站里的 `.trash/sessions`
 * 都必须拿不到说明，否则会误导用户以为这些文件夹不能删。
 */
const fs = require("fs");
const os = require("os");
const path = require("path");

const ROOT = path.resolve(__dirname, "../..");
const esbuild = require(require.resolve("esbuild", {
  paths: [path.join(ROOT, "frontend")],
}));

const entry = path.join(ROOT, "frontend/src/utils/workspaceSystemDirs.ts");
const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "workspace-sysdir-"));
const outfile = path.join(tmpDir, "bundle.cjs");
esbuild.buildSync({
  entryPoints: [entry],
  bundle: true,
  format: "cjs",
  platform: "node",
  outfile,
  logLevel: "silent",
});

const { systemDirHintFor, WORKSPACE_SYSTEM_DIR_HINTS } = require(outfile);

const failures = [];
const check = (label, actual, expected) => {
  if (actual !== expected) {
    failures.push(`${label}: 期望 ${JSON.stringify(expected)}，实际 ${JSON.stringify(actual)}`);
  }
};

const ROOT_DIR = "/app/data/agent_workspaces/alice__1";
const dir = (name, parent = ROOT_DIR) => ({ name, path: `${parent}/${name}`, is_dir: true });

// 1) 用户点名的六个目录必须都有说明
for (const name of ["sessions", "generated", "sandbox", "docs", "skills", "uploads"]) {
  const hint = systemDirHintFor(dir(name), ROOT_DIR);
  check(`${name} 有说明`, hint.length > 0, true);
}
// 2) 补充的三个系统目录
for (const name of ["scratch", "export"]) {
  check(`${name} 有说明`, systemDirHintFor(dir(name), ROOT_DIR).length > 0, true);
}
// 3) 关键文案口径（写错比不写更糟）
check(
  "sessions 文案",
  systemDirHintFor(dir("sessions"), ROOT_DIR).includes("会话"),
  true,
);
check(
  "generated 文案",
  systemDirHintFor(dir("generated"), ROOT_DIR).includes("生成产物"),
  true,
);
check(
  "skills 文案指向我的技能",
  systemDirHintFor(dir("skills"), ROOT_DIR).includes("我的技能"),
  true,
);
// 4) 层级判定：子目录 / 回收站 / 他处同名目录都不得显示
check(
  "项目子目录里的同名 sessions",
  systemDirHintFor(dir("sessions", `${ROOT_DIR}/proj`), ROOT_DIR),
  "",
);
check(
  "回收站里的同名 sessions",
  systemDirHintFor(dir("sessions", `${ROOT_DIR}/.trash`), ROOT_DIR),
  "",
);
check(
  "别的用户工作区",
  systemDirHintFor({ name: "sessions", path: "/app/data/agent_workspaces/bob__2/sessions", is_dir: true }, ROOT_DIR),
  "",
);
// 5) 非目录 / 未收录名字 / 空参数
check("文件不显示", systemDirHintFor({ name: "sessions", path: `${ROOT_DIR}/sessions`, is_dir: false }, ROOT_DIR), "");
check("未收录名字 data", systemDirHintFor(dir("data"), ROOT_DIR), "");
// public / personal-skills 已在后端列表隐藏，不该再有说明
check("public 无说明", systemDirHintFor(dir("public"), ROOT_DIR), "");
check("personal-skills 无说明", systemDirHintFor(dir("personal-skills"), ROOT_DIR), "");
check("空 root", systemDirHintFor(dir("sessions"), ""), "");
check("空 item", systemDirHintFor(null, ROOT_DIR), "");
// 6) 映射稳定：键集合固定，防止以后被悄悄删掉
const EXPECTED_KEYS = ["docs", "export", "generated", "projects", "sandbox", "scratch", "sessions", "skills", "uploads"];
check("映射键集合", Object.keys(WORKSPACE_SYSTEM_DIR_HINTS).sort().join(","), EXPECTED_KEYS.join(","));

fs.rmSync(tmpDir, { recursive: true, force: true });

if (failures.length) {
  console.error("系统目录说明行为测试失败：\n" + failures.join("\n"));
  process.exit(1);
}
console.log(`工作空间系统目录说明行为测试全部通过（${EXPECTED_KEYS.length} 个系统目录）`);
