/**
 * 真编译并 SSR 渲染 WorkbenchCatalogDrawer.vue，验证计数标签不是只写在源码里。
 * 输出 JSON 交给 pytest 断言；cwd 必须是 frontend。
 */
const fs = require("fs")
const path = require("path")
const { createRequire } = require("module")

const fromFrontend = createRequire(path.resolve("package.json"))
const { parse, compileScript } = fromFrontend("vue/compiler-sfc")
const Vue = fromFrontend("vue")
const { renderToString } = fromFrontend("@vue/server-renderer")
const esbuild = fromFrontend("esbuild")

const COMPONENT = path.resolve("src/components/workbench/WorkbenchCatalogDrawer.vue")

function compileDrawer() {
  const source = fs.readFileSync(COMPONENT, "utf8")
  const { descriptor, errors } = parse(source, { filename: COMPONENT })
  if (errors.length) throw new Error("parse: " + errors.map(String).join("; "))
  const script = compileScript(descriptor, {
    id: "workbench-catalog-drawer",
    inlineTemplate: true,
  })
  const result = esbuild.buildSync({
    stdin: {
      contents: script.content,
      resolveDir: path.dirname(COMPONENT),
      sourcefile: COMPONENT,
      loader: "ts",
    },
    bundle: true,
    write: false,
    format: "cjs",
    platform: "node",
    external: ["vue"],
    alias: { "@": path.resolve("src") },
  })
  const module = { exports: {} }
  new Function("require", "module", "exports", result.outputFiles[0].text)(
    fromFrontend,
    module,
    module.exports,
  )
  return module.exports.default
}

async function renderCounts(addedCounts) {
  const app = Vue.createSSRApp({
    render: () => Vue.h(compileDrawer(), { visible: true, addedCounts }),
  })
  const ctx = {}
  await renderToString(app, ctx)
  const html = ctx.teleports?.body || ""
  const tagPattern = /<span[^>]*data-testid="workbench-catalog-added-count"[^>]*>/g
  const tags = html.match(tagPattern) || []
  const labels = [
    ...html.matchAll(
      /data-testid="workbench-catalog-added-count"[^>]*>\s*([^<]*?)\s*</g,
    ),
  ].map((match) => match[1].trim())

  return {
    total: tags.length,
    labelCounts: labels.reduce((counts, label) => {
      counts[label] = (counts[label] || 0) + 1
      return counts
    }, {}),
    positiveTags: tags.filter((tag) => tag.includes("bg-primary/10")).length,
    neutralTags: tags.filter((tag) => tag.includes("bg-gray-50")).length,
    viewOnlyDescriptions: (html.match(/（仅统计当前视图）/g) || []).length,
    hasCurrentViewHint: html.includes("仅统计当前视图，已添加 2 次"),
  }
}

;(async () => {
  const result = {
    empty: await renderCounts({}),
    mixed: await renderCounts({ kpi: 2, notes: 1 }),
  }
  process.stdout.write(JSON.stringify(result))
})()
