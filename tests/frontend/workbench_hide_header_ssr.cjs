/**
 * 真渲染工作台代表卡片：验证隐藏头部是模板条件生效，而不是字符串里写了个字段。
 *
 * 覆盖全部 21 张标准卡片、聚合卡片（待处理与运行态，空态 + 子卡片）
 * 以及「最近活动」只藏标题、筛选条仍保留；同时验证隐藏头部后正文导航入口仍在。
 * 源码契约负责覆盖全部 24 种卡片。
 * 输出 JSON，断言交给 pytest。cwd 必须是 frontend。
 */
const fs = require("fs");
const path = require("path");

const fromFrontend = (name) => require(require.resolve(name, { paths: [process.cwd()] }));
const { parse, compileScript, compileTemplate } = fromFrontend("vue/compiler-sfc");
const Vue = fromFrontend("vue");
const { renderToString } = fromFrontend("@vue/server-renderer");
const esbuild = fromFrontend("esbuild");

const WORKBENCH = path.resolve("src/components/workbench");
const components = {
  KpiWidget: "WorkbenchKpiWidget.vue",
  QuickAskWidget: "WorkbenchQuickAskWidget.vue",
  AttentionBundle: "WorkbenchAttentionBundle.vue",
  Feed: "WorkbenchFeed.vue",
  WorkspaceRecentWidget: "WorkbenchWorkspaceRecentWidget.vue",
  MarkdownNoteWidget: "WorkbenchMarkdownNoteWidget.vue",
  MultiKpiWidget: "WorkbenchMultiKpiWidget.vue",
  Attention: "WorkbenchAttention.vue",
  Agents: "WorkbenchAgents.vue",
  ReportChartWidget: "WorkbenchReportChartWidget.vue",
  AccessRequestsWidget: "WorkbenchAccessRequestsWidget.vue",
  ConnectorHealthWidget: "WorkbenchConnectorHealthWidget.vue",
  EmbedWebWidget: "WorkbenchEmbedWebWidget.vue",
  FavoritesWidget: "WorkbenchFavoritesWidget.vue",
  FocusCountdownWidget: "WorkbenchFocusCountdownWidget.vue",
  InboxWidget: "WorkbenchInboxWidget.vue",
  KbSearchWidget: "WorkbenchKbSearchWidget.vue",
  MemoryPinWidget: "WorkbenchMemoryPinWidget.vue",
  MetricAlertWidget: "WorkbenchMetricAlertWidget.vue",
  NotesWidget: "WorkbenchNotesWidget.vue",
  QuickLinksWidget: "WorkbenchQuickLinksWidget.vue",
  ScenarioLauncherWidget: "WorkbenchScenarioLauncherWidget.vue",
  TaskRunnerWidget: "WorkbenchTaskRunnerWidget.vue",
  TeamRecentWidget: "WorkbenchTeamRecentWidget.vue",
  TokenQuotaWidget: "WorkbenchTokenQuotaWidget.vue",
};
const frontendRequire = (id) => require(require.resolve(id, { paths: [process.cwd()] }));

const toComponentOptions = (code) =>
  code.replace("export default", "const __sfc =").replace("export function render", "function render");

function compileVueFile(filename) {
  const source = fs.readFileSync(filename, "utf8");
  const { descriptor, errors } = parse(source, { filename });
  if (errors.length) throw new Error("parse: " + errors.map(String).join("; "));

  const script = compileScript(descriptor, { id: "workbench-hide-header-ssr" });
  const tpl = compileTemplate({
    source: descriptor.template.content,
    filename,
    id: "workbench-hide-header-ssr",
    compilerOptions: {
      bindingMetadata: script.bindings,
      expressionPlugins: ["typescript"],
    },
  });
  if (tpl.errors.length) throw new Error("template: " + tpl.errors.map(String).join("; "));

  return [
    toComponentOptions(script.content),
    toComponentOptions(tpl.code),
    "__sfc.render = render;",
    "export default __sfc;",
  ].join("\n");
}

const vueSfcPlugin = {
  name: "vue-sfc",
  setup(build) {
    build.onLoad({ filter: /\.vue$/ }, (args) => ({
      contents: compileVueFile(args.path),
      loader: "ts",
      resolveDir: path.dirname(args.path),
    }));
  },
};

// SSR 只验证模板与组件接线，样式和字体资源不参与渲染；空加载避免 CSS 内的字体被 esbuild 追踪。
const cssStubPlugin = {
  name: "css-stub",
  setup(build) {
    build.onLoad({ filter: /\.css$/ }, () => ({ contents: "", loader: "js" }));
  },
};

const virtualStubPlugin = {
  name: "virtual-stub",
  setup(build) {
    build.onResolve({ filter: /^virtual:file-viewer-renderers$/ }, () => ({
      path: "virtual:file-viewer-renderers",
      namespace: "virtual-stub",
    }));
    build.onLoad({ filter: /.*/, namespace: "virtual-stub" }, () => ({
      contents: "export {};",
      loader: "js",
    }));
  },
};

async function buildComponents() {
  const bundled = await esbuild.build({
    stdin: {
      contents: Object.entries(components)
        .map(([name, file]) => `import ${name} from ${JSON.stringify(path.join(WORKBENCH, file))};`)
        .concat(`export { ${Object.keys(components).join(", ")} };`)
        .join("\n"),
      loader: "ts",
      resolveDir: WORKBENCH,
      sourcefile: "WorkbenchHideHeader.entry.ts",
    },
    bundle: true,
    write: false,
    format: "cjs",
    platform: "node",
    target: "node18",
    external: ["vue"],
    alias: { "@": path.resolve("src") },
    plugins: [vueSfcPlugin, cssStubPlugin, virtualStubPlugin],
    logLevel: "silent",
  });

  const moduleRef = { exports: {} };
  new Function("module", "exports", "require", bundled.outputFiles[0].text)(
    moduleRef,
    moduleRef.exports,
    frontendRequire,
  );
  return moduleRef.exports;
}

const widget = (id, type, title, extra = {}) => ({
  id,
  type,
  title,
  span: 4,
  config: {},
  ...extra,
});

const item = (id, title, status) => ({
  id,
  type: "task",
  title,
  status,
  action: "open_task",
  target: { task_id: id },
});

const agent = {
  id: "agent-1",
  name: "经营分析助手",
  description: "整理经营数据",
  action: "open_agent",
  target: { agent_id: "agent-1" },
};

const emptyPayload = {
  mode: "active",
  attention: [],
  latest_results: [],
  resume_items: [],
  recent_tasks: [],
  favorite_agents: [],
  recommended_scenarios: [],
  running_items: [],
  next_scheduled_item: null,
  personal_resources: [],
  source_status: {},
  generated_at: "2026-12-28T10:00:00Z",
};
const filledPayload = {
  ...emptyPayload,
  attention: [item("attention-1", "待确认的任务内容", "pending")],
  running_items: [item("running-1", "运行中的任务内容", "running")],
};

(async () => {
  const {
    KpiWidget,
    QuickAskWidget,
    AttentionBundle,
    Feed,
    WorkspaceRecentWidget,
    MarkdownNoteWidget,
    MultiKpiWidget,
    Attention,
    Agents,
    ReportChartWidget,
    AccessRequestsWidget,
    ConnectorHealthWidget,
    EmbedWebWidget,
    FavoritesWidget,
    FocusCountdownWidget,
    InboxWidget,
    KbSearchWidget,
    MemoryPinWidget,
    MetricAlertWidget,
    NotesWidget,
    QuickLinksWidget,
    ScenarioLauncherWidget,
    TaskRunnerWidget,
    TeamRecentWidget,
    TokenQuotaWidget,
  } = await buildComponents();
  const render = (Component, props) =>
    renderToString(Vue.createSSRApp({ render: () => Vue.h(Component, props) }));

  const kpi = await render(KpiWidget, { widget: widget("kpi", "kpi", "测试指标标题") });
  const kpiHidden = await render(KpiWidget, {
    widget: widget("kpi", "kpi", "测试指标标题", { hide_header: true }),
  });

  const quickAskProps = {
    widget: widget("ask", "quick_ask", "AI 快捷提问", {
      config: { show_input: true, prompts: ["帮我总结"] },
    }),
    agents: [agent],
  };
  const quickAsk = await render(QuickAskWidget, quickAskProps);
  const quickAskHidden = await render(QuickAskWidget, {
    ...quickAskProps,
    widget: { ...quickAskProps.widget, hide_header: true },
  });

  const attentionFilled = await render(AttentionBundle, { payload: filledPayload });
  const attentionFilledHidden = await render(AttentionBundle, {
    payload: filledPayload,
    hideHeader: true,
  });
  const attentionEmpty = await render(AttentionBundle, { payload: emptyPayload, title: "今日待处理" });
  const attentionEmptyHidden = await render(AttentionBundle, {
    payload: emptyPayload,
    title: "今日待处理",
    hideHeader: true,
  });

  const feed = await render(Feed, { items: [] });
  const feedHidden = await render(Feed, { items: [], hideHeader: true });

  const workspaceProps = {
    widget: widget("workspace", "workspace_recent", "我的空间卡片"),
  };
  const workspace = await render(WorkspaceRecentWidget, workspaceProps);
  const workspaceHidden = await render(WorkspaceRecentWidget, {
    ...workspaceProps,
    widget: { ...workspaceProps.widget, hide_header: true },
  });

  const markdownProps = {
    widget: widget("markdown", "markdown_note", "看板说明示例", { config: { content: "" } }),
  };
  const markdown = await render(MarkdownNoteWidget, markdownProps);
  const markdownHidden = await render(MarkdownNoteWidget, {
    ...markdownProps,
    widget: { ...markdownProps.widget, hide_header: true },
  });
  const markdownFilledHidden = await render(MarkdownNoteWidget, {
    widget: widget("markdown-filled", "markdown_note", "看板说明示例", {
      hide_header: true,
      config: { content: "### 公告\n- 本周发布" },
    }),
  });

  const multiKpiProps = {
    widget: widget("multi-kpi", "multi_kpi", "多指标卡片", {
      config: { metrics: [{ id: "m1", label: "未绑定指标", report_id: "" }] },
    }),
  };
  const multiKpi = await render(MultiKpiWidget, multiKpiProps);
  const multiKpiHidden = await render(MultiKpiWidget, {
    ...multiKpiProps,
    widget: { ...multiKpiProps.widget, hide_header: true },
  });

  const reportChartHidden = await render(ReportChartWidget, {
    widget: widget("report-hidden", "report_chart", "隐藏报表标题", {
      hide_header: true,
      config: { report_id: "report-1" },
    }),
  });
  const attentionHidden = await render(Attention, {
    items: [item("attention-1", "待确认的任务内容", "pending")],
    hideHeader: true,
  });
  const agentsHidden = await render(Agents, { agents: [agent], hideHeader: true });

  const extendedStandardSpecs = [
    ["AccessRequestsWidget", AccessRequestsWidget, "access_requests", "隐藏-访问申请", "我提交的"],
    ["ConnectorHealthWidget", ConnectorHealthWidget, "connector_health", "隐藏-连接器健康", "连接器管理"],
    ["EmbedWebWidget", EmbedWebWidget, "embed_web", "隐藏-嵌入网页", "尚未绑定分享网页或外部看板"],
    ["FavoritesWidget", FavoritesWidget, "favorites", "隐藏-我的收藏", "加入快捷入口"],
    ["FocusCountdownWidget", FocusCountdownWidget, "focus_countdown", "隐藏-专注", "个人数据暂时不可用"],
    ["InboxWidget", InboxWidget, "inbox_feed", "隐藏-收件箱", "收件箱为空"],
    ["KbSearchWidget", KbSearchWidget, "kb_search", "隐藏-知识搜索", "暂无可用知识库"],
    ["MemoryPinWidget", MemoryPinWidget, "memory_pin", "隐藏-记忆", "暂无长期偏好记忆"],
    ["MetricAlertWidget", MetricAlertWidget, "metric_alert", "隐藏-指标告警", "暂无报表指标订阅监控"],
    ["NotesWidget", NotesWidget, "notes", "隐藏-待办", "个人数据暂时不可用"],
    ["QuickLinksWidget", QuickLinksWidget, "quick_links", "隐藏-快捷入口", "暂无快捷入口"],
    [
      "ReportChartWidget",
      ReportChartWidget,
      "report_chart",
      "隐藏-报表",
      "详情 →",
      { report_id: "report-1" },
    ],
    [
      "ScenarioLauncherWidget",
      ScenarioLauncherWidget,
      "scenario_launcher",
      "隐藏-场景",
      "暂无可用的场景模板或斜杠指令",
    ],
    ["TaskRunnerWidget", TaskRunnerWidget, "task_runner", "隐藏-定时任务", "暂无定时任务"],
    ["TeamRecentWidget", TeamRecentWidget, "team_recent", "隐藏-团队最近", "搜索文件名或目录"],
    ["TokenQuotaWidget", TokenQuotaWidget, "token_quota", "隐藏-Token配额", "<section"],
  ];
  const extendedStandardCards = {};
  for (const [name, Component, type, title, marker, config] of extendedStandardSpecs) {
    const html = await render(Component, {
      widget: widget(`hide-${type}`, type, title, {
        hide_header: true,
        ...(config ? { config } : {}),
      }),
    });
    extendedStandardCards[name] = !html.includes(title) && html.includes(marker);
  }

  process.stdout.write(
    JSON.stringify({
      checks: {
        kpiHeaderShownByDefault: kpi.includes("测试指标标题"),
        kpiHeaderHiddenAndBodyKept:
          !kpiHidden.includes("测试指标标题") &&
          kpiHidden.includes("尚未绑定固化报表") &&
          kpiHidden.includes("pt-3"),
        quickAskBothHeadersHiddenAndContentKept:
          quickAsk.includes("AI 快捷提问") &&
          quickAsk.includes("常用助手") &&
          !quickAskHidden.includes("AI 快捷提问") &&
          !quickAskHidden.includes("常用助手") &&
          quickAskHidden.includes("帮我总结") &&
          quickAskHidden.includes("经营分析助手"),
        attentionChildHeadersHiddenAndRowsKept:
          attentionFilled.includes("需要你处理") &&
          attentionFilled.includes("正在运行") &&
          !attentionFilledHidden.includes("需要你处理") &&
          !attentionFilledHidden.includes("正在运行") &&
          attentionFilledHidden.includes("待确认的任务内容") &&
          attentionFilledHidden.includes("运行中的任务内容"),
        attentionEmptyHeaderHiddenAndBodyKept:
          attentionEmpty.includes("今日待处理") &&
          !attentionEmptyHidden.includes("今日待处理") &&
          attentionEmptyHidden.includes("今天没有待处理事项"),
        feedOnlyHeaderHidden:
          feed.includes("最近活动") &&
          !feedHidden.includes("最近活动") &&
          feedHidden.includes("全部") &&
          feedHidden.includes("还没有任何活动记录"),
        workspaceTabsStayAccessibleWhenHeaderHidden:
          workspace.includes("我的空间卡片") &&
          workspaceHidden.includes("我的分享") &&
          workspaceHidden.includes("工作区文件") &&
          workspaceHidden.includes('data-testid="workspace-content-tabs-fallback"') &&
          !workspaceHidden.includes("我的空间卡片"),
        reportChartHiddenKeepsOpenReportInBody:
          !reportChartHidden.includes("隐藏报表标题") &&
          reportChartHidden.includes('data-testid="report-chart-content-open-report"') &&
          reportChartHidden.includes("详情 →"),
        attentionHiddenKeepsViewAllInBody:
          !attentionHidden.includes("需要你处理") &&
          attentionHidden.includes('data-testid="attention-content-view-all"') &&
          attentionHidden.includes("全部任务 →") &&
          attentionHidden.includes("待确认的任务内容"),
        agentsHiddenKeepsViewAllInBody:
          !agentsHidden.includes("常用助手") &&
          agentsHidden.includes('data-testid="agents-content-view-all"') &&
          agentsHidden.includes("全部助手 →") &&
          agentsHidden.includes("经营分析助手"),
        markdownAvoidsDeadEditPromptWhenHeaderHidden:
          markdown.includes("点击「编辑」写下看板公告") &&
          markdownHidden.includes("点击「编辑」写下看板公告") &&
          !markdownHidden.includes("恢复头部后编辑") &&
          !markdownHidden.includes("sm:opacity-0") &&
          markdownHidden.includes('data-testid="markdown-hidden-header-edit-button"') &&
          markdownFilledHidden.includes('data-testid="markdown-hidden-header-edit-button"'),
        multiKpiAvoidsDeadConfigPromptWhenHeaderHidden:
          multiKpi.includes("点击右上角配置") &&
          !multiKpiHidden.includes("点击右上角配置") &&
          multiKpiHidden.includes("请进入编辑模式配置"),
      },
      extendedStandardCards,
    }),
  );
})();
