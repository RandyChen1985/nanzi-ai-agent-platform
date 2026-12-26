/**
 * 真渲染 KnowledgeConnectionState.vue：验证 checking / disconnected 两态
 * 在编译后的组件里确实互斥，而不是只靠源码里写了 v-if。
 *
 * 输出 JSON，断言交给 pytest。cwd 必须是 frontend。
 */
const fs = require("fs");
const path = require("path");

const fromFrontend = (name) => require(require.resolve(name, { paths: [process.cwd()] }));
const { parse, compileScript, compileTemplate } = fromFrontend("vue/compiler-sfc");
const Vue = fromFrontend("vue");
const { renderToString } = fromFrontend("@vue/server-renderer");
const esbuild = fromFrontend("esbuild");

const COMPONENT = path.resolve("src/components/knowledge/KnowledgeConnectionState.vue");

function buildComponent(source) {
  const { descriptor, errors } = parse(source, { filename: COMPONENT });
  if (errors.length) throw new Error("parse: " + errors.map(String).join("; "));

  const script = compileScript(descriptor, { id: "knowledge-connection-state" });
  const tpl = compileTemplate({
    source: descriptor.template.content,
    filename: COMPONENT,
    id: "knowledge-connection-state",
    compilerOptions: {
      bindingMetadata: script.bindings,
      expressionPlugins: ["typescript"],
    },
  });
  if (tpl.errors.length) throw new Error("template: " + tpl.errors.map(String).join("; "));

  const toComponentOptions = (code) =>
    code.replace("export default", "const __sfc =").replace("export function render", "function render");

  const bundled = esbuild.buildSync({
    stdin: {
      contents: [
        toComponentOptions(script.content),
        toComponentOptions(tpl.code),
        "__sfc.render = render;",
        "export default __sfc;",
      ].join("\n"),
      loader: "ts",
      resolveDir: path.dirname(COMPONENT),
      sourcefile: "KnowledgeConnectionState.entry.ts",
    },
    bundle: true,
    write: false,
    format: "cjs",
    platform: "node",
    target: "node18",
    external: ["vue"],
    logLevel: "silent",
  });

  const moduleRef = { exports: {} };
  const frontendRequire = (id) => require(require.resolve(id, { paths: [process.cwd()] }));
  new Function("module", "exports", "require", bundled.outputFiles[0].text)(
    moduleRef,
    moduleRef.exports,
    frontendRequire,
  );
  return moduleRef.exports.default || moduleRef.exports;
}

async function render(source, props) {
  const app = Vue.createSSRApp({ render: () => Vue.h(buildComponent(source), props) });
  return await renderToString(app);
}

function summarize(html) {
  return {
    hasFailureTitle: html.includes("知识库暂时无法使用"),
    hasCheckingTitle: html.includes("正在连接知识库引擎"),
    hasRetry: html.includes("重新连接"),
    hasGuide: html.includes("查看配置指引"),
    hasDiagnostics: html.includes("查看连接诊断"),
    hasDiagnosticError: html.includes("Simulated RAGFlow disconnect"),
    hasApiUrl: html.includes("http://ragflow.internal:9380/"),
    hasCheckingRole: html.includes('role="status"'),
    hasAriaBusyFalse: html.includes('aria-busy="false"'),
    hasAriaBusyTrue: html.includes('aria-busy="true"'),
  };
}

(async () => {
  const source = fs.readFileSync(COMPONENT, "utf8");
  const base = {
    errorMessage: "Simulated RAGFlow disconnect",
    ragflowApiUrl: "http://ragflow.internal:9380/",
    apiKeyConfigured: true,
  };
  const disconnected = summarize(await render(source, { ...base, status: "disconnected" }));
  const checking = summarize(await render(source, { ...base, status: "checking" }));
  process.stdout.write(JSON.stringify({ disconnected, checking }, null, 2));
})();
