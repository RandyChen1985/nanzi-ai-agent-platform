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
export const WORKBENCH_MAX_MULTI_KPI = 5
export const WORKBENCH_MAX_MILESTONES = 10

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
  // ==================== 二期 12 款扩展组件 ====================
  {
    type: "multi_kpi",
    category: "data",
    name: "多指标通栏看板",
    description: "在一张通栏卡片中横向并排展示 2~5 个固化报表核心指标与环比，高密度大屏质感。",
    tags: ["固化报表", "多指标"],
    defaultSpan: 12,
    needsConfig: true,
    defaultTitle: "核心经营指标总览",
  },
  {
    type: "kb_search",
    category: "ai",
    name: "知识库直搜卡",
    description: "在工作台直接检索已授权知识库文档片段，支持一键带着原文片段向 AI 提问。",
    tags: ["知识库检索", "带片段问 AI"],
    defaultSpan: 6,
    needsConfig: false,
    defaultTitle: "知识库直搜",
  },
  {
    type: "workspace_recent",
    category: "ai",
    name: "工作空间产物 & 我的分享",
    description: "直看最近工作区文件与在线分享，支持复制链接及一键将 HTML 分享钉成嵌入网页卡。",
    tags: ["工作空间", "一键钉选"],
    defaultSpan: 6,
    needsConfig: false,
    defaultTitle: "工作空间 & 我的分享",
  },
  {
    type: "task_runner",
    category: "ai",
    name: "定时任务 & 一键触发",
    description: "展示个人定时任务状态与下次执行时间，免跳转直接在工作台手动触发立即执行。",
    tags: ["定时任务", "一键重跑"],
    defaultSpan: 6,
    needsConfig: false,
    defaultTitle: "我的定时任务",
  },
  {
    type: "token_quota",
    category: "data",
    name: "Token 消耗与配额",
    description: "环形进度展示本月 Token 消耗、限额与剩余可用额度，直观掌握使用节奏。",
    tags: ["配额观测", "实时统计"],
    defaultSpan: 6,
    needsConfig: false,
    defaultTitle: "我的 Token 配额",
  },
  {
    type: "metric_alert",
    category: "data",
    name: "指标异动监控",
    description: "盯紧固化报表订阅与告警红线，展示连续失败/活跃状态并支持一键巡检与 AI 归因。",
    tags: ["报表订阅", "异动巡检"],
    defaultSpan: 4,
    needsConfig: false,
    defaultTitle: "指标异动监控",
  },
  {
    type: "scenario_launcher",
    category: "ai",
    name: "场景与 /指令启动台",
    description: "聚合平台场景模板与高频斜杠指令，点一下即可启动分析、周报或诊断流程。",
    tags: ["场景模板", "斜杠指令"],
    defaultSpan: 4,
    needsConfig: false,
    defaultTitle: "场景与快捷指令",
  },
  {
    type: "inbox_feed",
    category: "status",
    name: "收件箱与团队公告",
    description: "在工作台直接查看未读通知、报表订阅摘要与系统公告，支持单条与全部标为已读。",
    tags: ["站内消息", "快捷已读"],
    defaultSpan: 4,
    needsConfig: false,
    defaultTitle: "收件箱",
  },
  {
    type: "connector_health",
    category: "status",
    name: "连接器与引擎健康",
    description: "一览知识库引擎、主模型实例与已启用 MCP 连接器在线状态与响应情况。",
    tags: ["MCP", "系统健康"],
    defaultSpan: 4,
    needsConfig: false,
    defaultTitle: "连接器与引擎健康",
  },
  {
    type: "memory_pin",
    category: "status",
    name: "AI 个人记忆速览",
    description: "查看与快速维护 AI 记住的你的长期工作偏好与业务口径，对话时自动生效。",
    tags: ["长期记忆", "个性化"],
    defaultSpan: 4,
    needsConfig: false,
    defaultTitle: "AI 个人记忆",
  },
  {
    type: "markdown_note",
    category: "ai",
    name: "Markdown 看板公告",
    description: "自由编写项目说明、会议摘要或常用 Prompt 文档，支持安全预览与随时编辑。",
    tags: ["Markdown", "持久保存"],
    defaultSpan: 4,
    needsConfig: false,
    defaultTitle: "看板说明",
  },
  {
    type: "focus_countdown",
    category: "ai",
    name: "专注计时 & 倒计时",
    description: "内置 25 分钟番茄专注钟与自定义项目里程碑倒计时，稳住个人节奏。",
    tags: ["番茄钟", "倒计时"],
    defaultSpan: 4,
    needsConfig: false,
    defaultTitle: "专注与里程碑",
  },
  {
    type: "access_requests",
    category: "status",
    name: "访问申请与审批",
    description: "查看我提交的知识库与数据集访问申请；管理员可直接处理「待我审批」的申请，支持通过、驳回与撤回。",
    tags: ["审批闭环", "知识库 / 数据集"],
    defaultSpan: 8,
    needsConfig: false,
    defaultTitle: "访问申请与审批",
  },
  {
    type: "team_recent",
    category: "ai",
    name: "团队空间最近更新",
    description: "按时间查看团队空间里最近更新的文件，支持按空间筛选与搜索，点击直达工作空间中的对应位置。",
    tags: ["团队协作", "最近文件"],
    defaultSpan: 8,
    needsConfig: false,
    defaultTitle: "团队空间最近更新",
  },
  {
    type: "favorites",
    category: "data",
    name: "我的收藏",
    description: "把已收藏的报表与知识库汇总到工作台，一键打开、取消收藏，或将收藏加入快捷入口。",
    tags: ["报表收藏", "知识库收藏"],
    defaultSpan: 4,
    needsConfig: false,
    defaultTitle: "我的收藏",
  },
]

export type WorkbenchPresetCategory = "all" | "general" | "data" | "knowledge" | "ops" | "blank"

export interface WorkbenchPresetOption {
  key: "classic" | "mixed" | "bi" | "research" | "ops" | "focus" | "showcase" | "blank"
  name: string
  defaultViewName: string
  category: Exclude<WorkbenchPresetCategory, "all">
  badge: string
  accent: "blue" | "violet" | "emerald" | "amber" | "rose" | "slate"
  description: string
  suitableFor: string
}

export const WORKBENCH_PRESET_OPTIONS: readonly WorkbenchPresetOption[] = [
  {
    key: "classic",
    name: "经典效率（默认）",
    defaultViewName: "日常总览",
    category: "general",
    badge: "默认推荐",
    accent: "blue",
    description: "待处理与运行态 + 最近活动 + 我的资源 + AI 快捷提问与常用助手",
    suitableFor: "日常办公 · 兼顾待办收口与 AI 对话",
  },
  {
    key: "mixed",
    name: "综合工作台",
    defaultViewName: "综合工作台",
    category: "general",
    badge: "全能组合",
    accent: "violet",
    description: "顶部双 KPI 指标 + 待处理 + 嵌入分享网页 + AI 助手 + 快捷入口与便签",
    suitableFor: "业务骨干 · 一屏看数、看页、问 AI",
  },
  {
    key: "bi",
    name: "经营数据大屏",
    defaultViewName: "经营数据大屏",
    category: "data",
    badge: "数据大屏",
    accent: "emerald",
    description: "多指标通栏看板 + 实时分享大屏 + 固化报表对比图 + 指标异动监控",
    suitableFor: "管理层 / 数据分析 · 盯指标与异常",
  },
  {
    key: "research",
    name: "深度研究 & 知识台",
    defaultViewName: "研究与知识",
    category: "knowledge",
    badge: "知识与 AI",
    accent: "blue",
    description: "知识库直搜 + AI 快捷提问 + 工作空间产物与分享 + 场景指令 + 个人记忆与说明",
    suitableFor: "研究 / 咨询 / 写作 · 查资料并沉淀产出",
  },
  {
    key: "ops",
    name: "研发与运维监控台",
    defaultViewName: "研发运维监控",
    category: "ops",
    badge: "运维值守",
    accent: "rose",
    description: "定时任务一键触发 + 指标异动监控 + 连接器健康灯 + Token 配额 + 收件箱",
    suitableFor: "研发 / 平台管理员 · 实时盯任务与引擎状态",
  },
  {
    key: "focus",
    name: "项目推进 & 专注台",
    defaultViewName: "项目专注",
    category: "general",
    badge: "个人专注",
    accent: "amber",
    description: "番茄钟与里程碑倒计时 + 今日待办 + Markdown 公告 + 工作空间产物 + 收件箱",
    suitableFor: "项目负责人 · 推进里程碑与个人日程",
  },
  {
    key: "showcase",
    name: "全屏沉浸式网页看板",
    defaultViewName: "网页看板",
    category: "data",
    badge: "展示汇报",
    accent: "violet",
    description: "整行 12 栏高展嵌入网页 + 多指标通栏 + Markdown 看板说明与快捷入口",
    suitableFor: "汇报演示 / HTML 实时看板 / 外部 BI 系统",
  },
  {
    key: "blank",
    name: "空白画布（从零搭建）",
    defaultViewName: "自定义视图",
    category: "blank",
    badge: "自由搭建",
    accent: "slate",
    description: "创建空白 12 栏画布，按自己的习惯从 24 款组件库自由挑选拼装",
    suitableFor: "进阶自定义 · 从零打造专属布局",
  },
] as const

export type WorkbenchPresetKey = WorkbenchPresetOption["key"]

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
      items: [],
    }
  } else if (type === "multi_kpi") {
    base.config = { metrics: [] }
  } else if (type === "kb_search") {
    base.config = { default_dataset_id: "", top_n: 4 }
  } else if (type === "workspace_recent") {
    base.config = { tab: "shares", limit: 5 }
  } else if (type === "task_runner") {
    base.config = { limit: 5 }
  } else if (type === "metric_alert") {
    base.config = { limit: 5 }
  } else if (type === "scenario_launcher") {
    base.config = { mode: "all", limit: 6 }
  } else if (type === "inbox_feed") {
    base.config = { unread_only: false, limit: 6 }
  } else if (type === "markdown_note") {
    base.config = {
      content: "### 本周工作重点\n- **核心目标**：梳理并同步重点业务指标\n- **待确认**：检查定时任务与分享看板更新状态",
    }
  } else if (type === "focus_countdown") {
    base.config = {
      focus_minutes: 25,
      milestones: [],
    }
  } else if (type === "access_requests") {
    base.config = { limit: 5 }
  } else if (type === "team_recent") {
    base.config = { limit: 8, days: 7 }
  } else if (type === "favorites") {
    base.config = { limit: 6 }
  }

  return base
}

export function buildPresetWidgets(preset: WorkbenchPresetKey): WorkbenchWidget[] {
  if (preset === "blank") {
    return []
  }
  if (preset === "bi") {
    return [
      { ...createDefaultWidget("multi_kpi"), title: "核心经营指标总览", span: 12 },
      { ...createDefaultWidget("embed_web"), title: "实时分享看板（点击配置选择文件）", span: 8 },
      { ...createDefaultWidget("report_chart"), title: "固化报表趋势图", span: 4 },
      { ...createDefaultWidget("metric_alert"), title: "指标异动监控", span: 4 },
      {
        ...createDefaultWidget("report_chart"),
        title: "重点业务明细表",
        span: 8,
        config: { chart_type: "table", max_items: 8 },
      },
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
  if (preset === "research") {
    return [
      { ...createDefaultWidget("kb_search"), span: 6 },
      { ...createDefaultWidget("quick_ask"), span: 6 },
      { ...createDefaultWidget("workspace_recent"), span: 6 },
      { ...createDefaultWidget("scenario_launcher"), span: 3 },
      { ...createDefaultWidget("memory_pin"), span: 3 },
      { ...createDefaultWidget("markdown_note"), title: "研究笔记 & 看板说明", span: 6 },
      { ...createDefaultWidget("notes"), title: "调研清单", span: 6 },
    ]
  }
  if (preset === "ops") {
    return [
      { ...createDefaultWidget("task_runner"), span: 6 },
      { ...createDefaultWidget("metric_alert"), span: 6 },
      { ...createDefaultWidget("connector_health"), span: 4 },
      { ...createDefaultWidget("token_quota"), span: 4 },
      { ...createDefaultWidget("inbox_feed"), span: 4 },
      { ...createDefaultWidget("attention"), span: 8 },
      { ...createDefaultWidget("quick_links"), span: 4 },
    ]
  }
  if (preset === "focus") {
    return [
      { ...createDefaultWidget("focus_countdown"), span: 4 },
      { ...createDefaultWidget("notes"), title: "今日关键待办", span: 4 },
      { ...createDefaultWidget("markdown_note"), title: "项目推进备忘", span: 4 },
      { ...createDefaultWidget("workspace_recent"), span: 8 },
      { ...createDefaultWidget("inbox_feed"), span: 4 },
      { ...createDefaultWidget("quick_ask"), span: 4 },
      { ...createDefaultWidget("quick_links"), span: 4 },
      { ...createDefaultWidget("feed"), span: 4 },
    ]
  }
  if (preset === "showcase") {
    const heroEmbed = createDefaultWidget("embed_web")
    heroEmbed.title = "主展实时网页看板"
    heroEmbed.span = 12
    heroEmbed.config = { ...heroEmbed.config, height: "lg" }
    return [
      heroEmbed,
      { ...createDefaultWidget("multi_kpi"), title: "关键配套指标", span: 12 },
      { ...createDefaultWidget("markdown_note"), title: "看板口径说明", span: 6 },
      { ...createDefaultWidget("quick_links"), title: "关联系统直达", span: 6 },
    ]
  }
  return [
    { ...createDefaultWidget("attention"), span: 8 },
    { ...createDefaultWidget("resources"), span: 4 },
    { ...createDefaultWidget("feed"), span: 8 },
    { ...createDefaultWidget("quick_ask"), span: 4 },
  ]
}
