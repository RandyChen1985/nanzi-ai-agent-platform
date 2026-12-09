import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";
import path from "path";
import { fileViewerRenderers } from "@file-viewer/vite-plugin";

// 构建标识：优先取部署时注入的 APP_VERSION，否则用构建时间。
// 用途是排查「线上跑的是不是这次构建」——此前嵌入页把版本号硬编码在日志里
// （`App Version: 2026-01-20-v1`），早已过期且没人维护，反而会误导排查。
const BUILD_VERSION =
  process.env.APP_VERSION || `build-${new Date().toISOString().slice(0, 19).replace(/[:T]/g, "")}`;

// https://vite.dev/config/
export default defineConfig(({ mode }) => {
  return {
    // fileViewerRenderers 自动发现已安装的 @file-viewer/preset-*，
    // 并把 Worker / WASM / 字体资产复制到 public/file-viewer/（dev 与 build 均生效）
    //
    // inject: false —— 默认行为是把「渲染器注册模块」注入 **HTML 入口**，结果是
    // index.html 会 modulepreload 全部渲染器（pdf/pdf-worker/spreadsheet/word/ofd/
    // archive…，gzip 合计约 1MB）。而文件预览只在画布的 DocumentViewer 里用到，
    // 且该组件本身就是懒加载：改由它显式 import 虚拟模块，首屏就不再为「可能打开的
    // 文档」预下载整套渲染器。嵌入挂件（iframe）对这个差别尤其敏感。
    plugins: [vue(), fileViewerRenderers({ copyAssets: true, inject: false })],
    define: {
      __APP_VERSION__: JSON.stringify(BUILD_VERSION),
    },
    resolve: {
      alias: {
        "@": path.resolve(__dirname, "./src"),
      },
    },
    esbuild: {
      // Vite 7 下 esbuild.drop 仍然有效（Vite 8 才改为 Oxc）
      drop: mode === "production" ? ["console", "debugger"] : [],
    },
    build: {
      // 关掉构建末尾的「每个 chunk 再 gzip 一遍算体积」。
      //
      // 这一步会在 Rollup 已经产出全部 chunk 之后再逐块压缩一遍，只为了打印体积表。
      // 本项目 11000+ 模块、单个 chunk 上百 MB，它会把内存峰值推到 generate 阶段之上
      // ——「Reached heap limit」经常就发生在模块转换全部完成、日志已经打出
      // `✓ N modules transformed` 之后的那几秒。关掉它不改变任何产物，只是少了体积表。
      reportCompressedSize: false,

      // 显式关闭 sourcemap，杜绝「原始代码 + 转换后代码」双份驻留导致的内存翻倍。
      sourcemap: false,

      // esbuild 压缩器内存效率远高于 terser，避免在 renderChunk 之后再叠加一次压缩内存峰值。
      minify: "esbuild",

      // 单 chunk 超过 500KB 的默认警告在这里没有意义（mermaid / echarts 等天生超标），
      // 调高只是为了避免真实问题被几十条噪音淹没。
      chunkSizeWarningLimit: 2000,

      rollupOptions: {
        // 降低并发读文件数，小幅缓解内存压力（Rollup 生态下的有效参数）。
        maxParallelFileOps: 64,

        output: {
          // 即使 sourcemap 已关闭，这一项也保留：若将来局部开启 sourcemap，
          // 可避免把完整源码嵌入 .map 文件。
          sourcemapExcludeSources: true,

          /**
           * 把几个「体量巨大、又被静态 import」的库拆成单独 chunk。
           *
           * 不拆的话它们会和业务代码一起落进同一个 chunk，Rollup 在生成阶段要把那个
           * 巨型 chunk 拼成一个字符串（崩溃栈里的 `Builtins_ArrayPrototypeJoin` 就是它），
           * 4GB 堆在这个 8GB 机器上不够用。拆开之后每个 chunk 单独生成，峰值显著下降。
           *
           * 三条刻意不做的：
           * 1. **不拆 `@scalar` 与 `@file-viewer`**：它们已经是动态 import，Vite 会自动
           *    给它们独立 chunk。手工塞进固定的 vendor 分组反而可能因为该分组被主入口
           *    引用而提前加载，把懒加载优化掉。
           * 2. **不拆 vue / vue-router / pinia**：它们被几乎所有页面依赖，
           *    单独拆容易形成 chunk 间循环引用，运行时报
           *    「Cannot access X before initialization」。
           * 3. **不拆 axios 单独成组**：虽然被广泛引用，但拆到与业务无关的独立 chunk
           *    并不会显著减小主 chunk，反而可能引入额外的跨 chunk 引用关系。
           *    这里把它归入 vendor-utils-heavy，让它与同类工具库共享。
           */
          manualChunks(id: string) {
            if (!id.includes("node_modules")) return;

            // 日志第一行直指 jszip，它是纯内存操作的库，优先单独拆分。
            if (id.includes("jszip")) return "vendor-jszip";

            if (id.includes("mermaid")) return "vendor-mermaid";

            if (id.includes("echarts") || id.includes("zrender")) return "vendor-echarts";

            // highlight.js **必须**和 codemirror 同组（同一条 if）。
            //
            // 曾经它是独立分组 `vendor-highlight`，结果首屏直接白屏卡在骨架屏：
            // 产物里出现跨 chunk 环 `vendor-highlight ⇄ vendor-codemirror`
            // （@codemirror/lang-* 与 lowlight/md-editor 双向引用 highlight.js），
            // 浏览器报 `Uncaught ReferenceError: Cannot access 'X' before initialization`。
            //
            // 原因：highlight.js 是 CJS，它自身的循环依赖本来由 Rollup 在**同一 chunk 内**
            // 正确排序；强行拆到两个 chunk 后，ESM 的深度优先初始化会让其中一个在依赖
            // 未就绪时被访问 —— 同一 chunk 内再循环也没关系，Rollup 会按依赖顺序提升。
            if (
              id.includes("@codemirror") ||
              id.includes("codemirror") ||
              id.includes("@lezer") ||
              id.includes("style-mod") ||
              id.includes("w3c-keyname") ||
              id.includes("highlight.js")
            ) {
              return "vendor-code-editor";
            }

            if (id.includes("katex")) return "vendor-katex";

            // 重型工具库归组：避免它们散落进业务 chunk，同时共享同一 chunk 减少重复。
            if (
              id.includes("lodash") ||
              id.includes("moment") ||
              id.includes("dayjs") ||
              id.includes("date-fns") ||
              id.includes("axios")
            ) {
              return "vendor-utils-heavy";
            }

            // 通用兜底：其余未被点名的依赖全部归入 vendor-others。
            //
            // 这一条非常关键。缺少兜底时，任何一个「未被点名」的 node_modules 依赖
            // 都可能因被静态 import 而落进某个业务 chunk，把它撑成巨型 chunk，
            // 在 rendering chunks 阶段拼接字符串时直接压爆堆内存。
            return "vendor-others";
          },
        },
      },
    },
    server: {
      port: 5173,
      proxy: {
        // 开发环境：将所有 /api、/mcp、/docs、/openapi.json、/.well-known 请求代理到后端
        // 生产环境：前后端同端口 8001，不需要代理
        "^/(api|mcp|docs|openapi\\.json|\\.well-known)": {
          target: "http://localhost:8001",
          changeOrigin: true,
        },
      },
    },
  };
});