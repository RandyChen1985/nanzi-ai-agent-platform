#!/usr/bin/env node
/**
 * 构建级 SFC 检查：对每个 .vue 走一遍
 *   parse → compileScript({ inlineTemplate: true }) → esbuild.transformSync(loader: 'ts')
 *
 * 这是 plugin-vue + vite 实际做的事。能抓到 `vue-tsc`、
 * `@vue/compiler-sfc` 的 parse/compileTemplate、以及 compile_vue_templates.cjs
 * 全都放过、只有真正构建时才炸的写法（例如把 HTML 注释写在开始标签的属性位置）。
 *
 * 用法（必须在 frontend/ 下跑，才能解析到 node_modules）：
 *   node ../tests/frontend/vue_sfc_build_check.cjs            # 全量，列出每个失败文件
 *   node ../tests/frontend/vue_sfc_build_check.cjs --quiet    # 只输出一行 JSON 汇总
 */
const fs = require('fs');
const path = require('path');
const { createRequire } = require('module');

const ROOT = path.join(__dirname, '../..');
// 脚本在 tests/ 下，依赖装在 frontend/node_modules，必须显式按 frontend 解析
const frontendRequire = createRequire(path.join(ROOT, 'frontend/package.json'));
const { parse, compileScript } = frontendRequire('@vue/compiler-sfc');
const esbuild = frontendRequire('esbuild');

const quiet = process.argv.includes('--quiet');
const root = path.join(ROOT, 'frontend/src');

const files = [];
(function walk(dir) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) walk(full);
    else if (entry.name.endsWith('.vue')) files.push(full);
  }
})(root);

const failures = [];
for (const file of files) {
  const src = fs.readFileSync(file, 'utf8');
  const rel = path.relative(root, file);
  try {
    const { descriptor, errors } = parse(src, { filename: file });
    if (errors.length) throw new Error(errors[0].message);
    const sfcFs = { fileExists: (f) => fs.existsSync(f), readFile: (f) => fs.readFileSync(f, 'utf8') };
    const code = compileScript(descriptor, { id: 'sfc-check', inlineTemplate: true, fs: sfcFs }).content;
    esbuild.transformSync(code, { loader: 'ts', sourcefile: file });
  } catch (e) {
    failures.push({ file: rel, message: String(e.message || e).split('\n').slice(0, 3).join(' | ') });
  }
}

if (!quiet) {
  for (const f of failures) console.error(`✗ ${f.file}\n    ${f.message}`);
  if (failures.length) {
    console.error(`\n${failures.length}/${files.length} 个 SFC 无法通过构建级检查`);
  } else {
    console.log(`✓ ${files.length} 个 SFC 全部通过构建级检查`);
  }
}

console.log(JSON.stringify({ checked: files.length, failed: failures.length, failures }));
process.exit(failures.length ? 1 : 0);
