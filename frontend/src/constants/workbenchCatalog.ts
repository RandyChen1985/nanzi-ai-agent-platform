import type {
  WorkbenchWidget,
  WorkbenchWidgetSpan,
  WorkbenchWidgetType,
} from "@/types/workbench"

export type WorkbenchCatalogCategory = "all" | "data" | "embed" | "ai" | "status"

export const WORKBENCH_MAX_VIEWS = 8
export const WORKBENCH_MAX_WIDGETS_PER_VIEW = 24
export const WORKBENCH_MAX_QUICK_LINKS = 24
export const WORKBENCH_MAX_TODOS = 50

export interface WorkbenchCatalogItem {
  type: WorkbenchWidgetType
  category: Exclude<WorkbenchCatalogCategory, "all">
  name: string
  description: string
  tags: string[]
  defaultSpan: WorkbenchWidgetSpan
  needsConfig: boolean
  defaultTitle: string
}

export const WORKBENCH_SPAN_OPTIONS: ReadonlyArray<{
  span: WorkbenchWidgetSpan
  shortLabel: string
  fullLabel: string
}> = [
  { span: 3, shortLabel: "1/4", fullLabel: "1/4 宽（3 栏 · 适合紧凑 KPI / 便签）" },
  { span: 4, shortLabel: "1/3", fullLabel: "1/3 宽（4 栏 · 适合助手 / 资源 / 快捷入口）" },
  { span: 6, shortLabel: "1/2", fullLabel: "1/2 宽（6 栏 · 适合图表 / 活动流 / 待处理）" },
  { span: 8, shortLabel: "2/3", fullLabel: "2/3 宽（8 栏 · 适合嵌入分享网页 / 主看板）" },
  { span: 12, shortLabel: "整行", fullLabel: "整行铺满（12 栏 · 适合大型报表看板）" },
]

export const WORKBENCH_CATALOG: readonly WorkbenchCatalogItem[] = [
  {
    type: "kpi",
    category: "data",
    name: "数据指标卡（KPI）",
    description: "绑定数据门户「固化报表」最新运行快照，展示核心数字、迷你趋势线或目标进度条，并支持一键 AI 追问。",
    tags: ["固化报表", "支持刷新"],
    defaultSpan: 3,
    needsConfig: true,
    defaultTitle: "核心数据指标",
  },
  {
    type: "report_chart",
    category: "data",
    name: "固化报表迷你图",
    description: "将固化报表的最新数据以柱状对比图或紧凑明细表形式钉在工作台，快速掌握分布与走势。",
    tags: ["ChatBI", "柱状图 / 明细"],
    defaultSpan: 6,
    needsConfig: true,
    defaultTitle: "报表趋势概览",
  },
  {
    type: "embed_web",
    category: "embed",
    name: "嵌入分享网页 / 外部看板",
    description: "无缝嵌入工作空间 HTML 文件/目录分享（支持定时覆盖实时同步），或外部 BI / Grafana 网页，内置防嵌入降级兜底。",
    tags: ["文件分享 Live", "iframe 沙箱"],
    defaultSpan: 8,
    needsConfig: true,
    defaultTitle: "实时分享看板",
  },
  {
    type: "quick_ask",
    category: "ai",
    name: "AI 快捷提问 & 常用助手",
    description: "在工作台直接输入一句话带入智能助手开聊，集成个人常用指令胶囊与置顶助手列表。",
    tags: ["智能助手", "高频入口"],
    defaultSpan: 4,
    needsConfig: false,
    defaultTitle: "AI 快捷提问 & 常用助手",
  },
  {
    type: "attention",
    category: "status",
    name: "待处理与运行态",
    description: "集中展示需要处理的异常、正在运行的任务与下次定时预告；全部正常时自动收敛为一行轻提示。",
    tags: ["兼容原工作台", "状态聚合"],
    defaultSpan: 8,
    needsConfig: false,
    defaultTitle: "待处理与运行态",
  },
  {
    type: "feed",
    category: "status",
    name: "最近活动流",
    description: "聚合最近的智能对话、报表产出与定时任务执行记录，支持按类型快速筛选。",
    tags: ["兼容原工作台", "时间线"],
    defaultSpan: 8,
    needsConfig: false,
    defaultTitle: "最近活动",
  },
  {
    type: "resources",
    category: "data",
    name: "我的资源概览",
    description: "展示已授权的知识库、数据集、个人记忆、Token 消耗、技能与 MCP 服务，支持按需勾选展示项。",
    tags: ["兼容原工作台", "可筛选指标"],
    defaultSpan: 4,
    needsConfig: false,
    defaultTitle: "我的资源",
  },
  {
    type: "quick_links",
    category: "ai",
    name: "快捷入口墙",
    description: "将高频访问的数据门户、知识库、工作空间目录或外部业务系统整理成图标瓷砖墙。",
    tags: ["自定义书签", "站内 / 外链"],
    defaultSpan: 4,
    needsConfig: false,
    defaultTitle: "快捷入口",
  },
  {
    type: "notes",
    category: "ai",
    name: "个人便签 & 待办",
    description: "随手记录今日待办、会议要点或关注清单，支持直接勾选完成并随工作台自动保存。",
    tags: ["轻量待办", "持久保存"],
    defaultSpan: 4,
    needsConfig: false,
    defaultTitle: "今日待办",
  },
]

export const WORKBENCH_PRESET_OPTIONS = [
  {
    key: "classic",
    name: "经典效率（默认）",
    description: "待处理与运行态 + 最近活动 + 我的资源 + AI 快捷提问与常用助手",
  },
  {
    key: "mixed",
    name: "综合工作台",
    description: "顶部数据指标卡 + 待处理 + 嵌入分享网页 + AI 助手 + 快捷入口与便签",
  },
  {
    key: "bi",
    name: "经营数据看板",
    description: "多张固化报表 KPI 指标卡 + 报表迷你图 + 宽幅实时分享看板",
  },
] as const

export type WorkbenchPresetKey = (typeof WORKBENCH_PRESET_OPTIONS)[number]["key"]

function makeId(prefix: string): string {
  return `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`
}

export function createDefaultWidget(type: WorkbenchWidgetType): WorkbenchWidget {
  const meta = WORKBENCH_CATALOG.find((item) => item.type === type)
  const base: WorkbenchWidget = {
    id: makeId(`w-${type}`),
    type,
    title: meta?.defaultTitle || "自定义组件",
    span: meta?.defaultSpan || 4,
    config: {},
  }

  if (type === "kpi") {
    base.config = { style: "spark", accent: "blue", unit: "" }
  } else if (type === "report_chart") {
    base.config = { chart_type: "bar", max_items: 7 }
  } else if (type === "embed_web") {
    base.config = {
      source_mode: "share",
      height: "md",
      hide_chrome: false,
      clean_embed: true,
      url: "",
    }
  } else if (type === "quick_ask") {
    base.config = {
      show_input: true,
      prompts: [
        "总结我今天的待办和异常任务",
        "帮我查一下最近一份固化报表要点",
        "起草一份本周工作周报",
      ],
    }
  } else if (type === "quick_links") {
    base.config = {
      links: [
        {
          id: "lk-portal",
          name: "我的数据门户",
          subtitle: "固化报表与数据目录",
          url: "/dashboard/chat?dataset_portal=1",
          icon: "chart",
          open_in_new_tab: false,
        },
        {
          id: "lk-kb",
          name: "知识库广场",
          subtitle: "查看已授权知识库",
          url: "/dashboard/workbench?tab=square&section=knowledge&status=has",
          icon: "book",
          open_in_new_tab: false,
        },
        {
          id: "lk-skills",
          name: "技能广场",
          subtitle: "发现并启用平台技能",
          url: "/dashboard/workbench?tab=gallery",
          icon: "spark",
          open_in_new_tab: false,
        },
        {
          id: "lk-tasks",
          name: "定时任务中心",
          subtitle: "管理自动执行计划",
          url: "/dashboard/personal?tab=tasks",
          icon: "clock",
          open_in_new_tab: false,
        },
      ],
    }
  } else if (type === "notes") {
    base.config = {
      items: [
        { id: "todo-1", text: "点击右上角「自定义工作台」可拖拽调整卡片大小与顺序", done: false },
      ],
    }
  }

  return base
}

export function buildPresetWidgets(preset: WorkbenchPresetKey): WorkbenchWidget[] {
  if (preset === "bi") {
    return [
      { ...createDefaultWidget("kpi"), title: "核心数据指标 1", span: 3 },
      { ...createDefaultWidget("kpi"), title: "核心数据指标 2", span: 3 },
      { ...createDefaultWidget("kpi"), title: "核心数据指标 3", span: 3 },
      { ...createDefaultWidget("kpi"), title: "核心数据指标 4", span: 3 },
      { ...createDefaultWidget("embed_web"), title: "实时分享看板（点击配置选择分享）", span: 8 },
      { ...createDefaultWidget("report_chart"), title: "固化报表趋势图", span: 4 },
    ]
  }
  if (preset === "mixed") {
    return [
      { ...createDefaultWidget("kpi"), title: "核心业务指标", span: 3 },
      { ...createDefaultWidget("kpi"), title: "目标达成进度", span: 3, config: { style: "progress", accent: "emerald" } },
      { ...createDefaultWidget("attention"), span: 6 },
      { ...createDefaultWidget("embed_web"), title: "嵌入分享网页 / 看板", span: 8 },
      { ...createDefaultWidget("quick_ask"), span: 4 },
      { ...createDefaultWidget("feed"), span: 6 },
      { ...createDefaultWidget("quick_links"), span: 3 },
      { ...createDefaultWidget("notes"), span: 3 },
    ]
  }
  return [
    { ...createDefaultWidget("attention"), span: 8 },
    { ...createDefaultWidget("resources"), span: 4 },
    { ...createDefaultWidget("feed"), span: 8 },
    { ...createDefaultWidget("quick_ask"), span: 4 },
  ]
}
