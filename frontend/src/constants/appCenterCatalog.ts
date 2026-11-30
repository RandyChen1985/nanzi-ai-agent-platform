/**
 * 应用中心目录（Phase 0 配置源）。
 *
 * 发现 / 打开场景 App；`id` 即稳定 `app_id`（ADR §3.3.1）。
 * 不含付费、审核安装、评分评论等商店能力。
 * Phase 1 可改为服务端 `app_catalog` API。
 */

export type AppCenterStatus = "可用" | "示意" | "占位" | "停用" | "草稿"
export type AppCenterCapability = "Agent" | "事件"
export type AppCenterIcon = "approval" | "chart" | "inbox" | "tools"
export type AppCenterTone = "blue" | "emerald" | "amber" | "slate"

export interface AppCenterItem {
  /** 稳定 App 身份（app_id） */
  id: string
  name: string
  /** 卡片一行摘要 */
  description: string
  /** 详情抽屉完整说明 */
  fullDescription: string
  /** 分类（与 chips 对齐，不含「全部」「常用」） */
  category: string
  keywords: readonly string[]
  /** 目录徽标；静态种子保守为「占位」，线上以服务端 status_badge 为准 */
  status?: AppCenterStatus
  capabilities: readonly AppCenterCapability[]
  publisher: string
  /** 权限提示（目录展示；真实鉴权以服务端为准） */
  permissionsHint: string
  /** 路由 path，相对 /dashboard */
  path: string
  tone: AppCenterTone
  icon: AppCenterIcon
  /** 服务端可开判定；缺省视为可开（静态回退） */
  openable?: boolean
  app_type?: string | null
  external_url?: string | null
}

/** 遗留无用户维键（读时迁移，写时不再使用） */
export const APP_CENTER_PINNED_STORAGE_KEY_LEGACY = "app-center-pinned-ids"

/** 常用列表键前缀；完整键 = 前缀 + 用户 id */
export const APP_CENTER_PINNED_STORAGE_PREFIX = "app-center-pinned-ids:"

export const APP_CENTER_CATALOG: readonly AppCenterItem[] = [
  {
    id: "approval",
    name: "智能审批中心",
    description: "人机结合待办分流 · 外链 picc 工作台",
    fullDescription:
      "挂载于应用中心的智能审批场景 App（picc）。本期以独立 Vite 外链打开；SSO ticket 后置，需在 picc 侧配置门户 API Key 进入。",
    category: "审批协作",
    keywords: ["审批", "待办", "催办", "流转", "报销", "picc", "智能审批"],
    status: "占位",
    capabilities: ["Agent", "事件"],
    publisher: "平台内置",
    permissionsHint: "打开后跳转 picc 外链；本期无 SSO，需在 picc 登录页配置门户 API Key。",
    path: "/dashboard/apps/approval",
    tone: "blue",
    icon: "approval",
    app_type: "external",
    external_url: "http://localhost:5188",
  },
  {
    id: "expense",
    name: "费用分析",
    description: "费用概览与异常提示的只读分析入口",
    // 线上绑定优先读 catalog.bound_agent_id；未绑定时可回退环境变量 APP_CENTER_EXPENSE_AGENT_ID
    fullDescription:
      "只读费用分析入口：打开后经平台门禁调用已发布智能体，结果可在近期记录回看。需管理员完成能力绑定；不写回业务权威源。",
    category: "数据分析",
    keywords: ["费用", "分析", "异常", "报表", "财务"],
    status: "占位",
    capabilities: ["Agent"],
    publisher: "平台内置",
    permissionsHint: "只读；配置绑定 Agent 后可调用已发布能力。",
    path: "/dashboard/apps/expense",
    tone: "emerald",
    icon: "chart",
  },
  {
    id: "inbox-digest",
    name: "消息摘要",
    description: "把站内通知收成一张可读清单",
    fullDescription:
      "将站内通知收成一张可读摘要清单，便于快速扫一眼。当前为可替换壳，尚未订阅真实通知通道。",
    category: "消息通知",
    keywords: ["消息", "通知", "摘要", "inbox", "清单"],
    status: "占位",
    capabilities: ["事件"],
    publisher: "平台内置",
    permissionsHint: "打开后暂无真实消息数据；订阅通道后可替换本壳。",
    path: "/dashboard/apps/inbox-digest",
    tone: "amber",
    icon: "inbox",
  },
  {
    id: "ops-checklist",
    name: "运维检查单",
    description: "按场景打开一次性检查清单",
    fullDescription:
      "按运维场景打开一次性检查清单，适合值班前快速过一遍。当前为可替换壳，清单内容为静态参考。",
    category: "运维工具",
    keywords: ["运维", "检查", "清单", "值班", "巡检"],
    status: "占位",
    capabilities: [],
    publisher: "平台内置",
    permissionsHint: "不执行真实运维动作；清单逻辑可随场景替换。",
    path: "/dashboard/apps/ops-checklist",
    tone: "slate",
    icon: "tools",
  },
  {
    id: "platform-lab",
    name: "平台能力验收台",
    description: "矩阵试跑 · 跨域剧本 · 缺口可见 —— 验收平台能力 API",
    fullDescription:
      "独立 Vite 应用，挂在应用中心为外链入口。打开时签发一次性 ticket，Lab 侧换票升门户会话后试跑真实 API。",
    category: "平台工程",
    keywords: ["验收", "Lab", "矩阵", "剧本", "SSO", "外链"],
    status: "示意",
    capabilities: ["Agent", "事件"],
    publisher: "平台内置",
    permissionsHint: "管理员可用；打开后经 ticket SSO 进入 Lab，无需二次密码登录。",
    path: "/dashboard/apps/platform-lab",
    tone: "slate",
    icon: "tools",
    app_type: "external",
    external_url: "http://localhost:5174/lab",
  },
] as const

/** 分类 chips：全部 / 常用 + 目录里出现过的分类（去重保序） */
export const APP_CENTER_CATEGORY_CHIPS: readonly string[] = [
  "全部",
  "常用",
  ...Array.from(new Set(APP_CENTER_CATALOG.map((app) => app.category))),
]

export const APP_CENTER_STATUS_CLASS: Record<AppCenterStatus, string> = {
  可用: "bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300",
  示意: "bg-blue-50 text-blue-700 dark:bg-blue-950/40 dark:text-blue-300",
  占位: "bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300",
  停用: "bg-slate-100 text-slate-500 dark:bg-slate-800 dark:text-slate-400",
  草稿: "bg-amber-50 text-amber-700 dark:bg-amber-950/40 dark:text-amber-300",
}

/** 服务端目录行中用于计算 status 徽标的字段（与 AppCenterRecord 对齐） */
export interface AppCenterServerStatusInput {
  listing_status?: string
  runtime_enabled?: boolean
  bound_agent_id?: string | null
  status_badge?: string | null
}

export function resolveStatusBadge(
  serverRecord: AppCenterServerStatusInput | null,
  fallback: AppCenterStatus = "占位",
): AppCenterStatus {
  if (!serverRecord) return fallback
  const { listing_status, runtime_enabled, bound_agent_id, status_badge } = serverRecord
  if (status_badge) return status_badge as AppCenterStatus
  if (listing_status === "published" && runtime_enabled && bound_agent_id) return "可用"
  if (listing_status === "published" && runtime_enabled) return "示意"
  if (listing_status === "published" && !runtime_enabled) return "停用"
  if (listing_status === "draft") return "草稿"
  return fallback
}

const TILE_STATUS_BADGES = new Set<AppCenterStatus>(["可用", "示意", "停用"])

/** 磁贴角标：仅对可用/示意/停用展示，避免破坏飞书网格密度 */
export function shouldShowAppTileStatusBadge(status?: AppCenterStatus): boolean {
  return Boolean(status && TILE_STATUS_BADGES.has(status))
}

export const APP_CENTER_TONE_CLASS: Record<
  AppCenterTone,
  { iconBg: string; hoverBorder: string }
> = {
  blue: {
    iconBg: "bg-blue-50 text-blue-600 dark:bg-blue-950/50 dark:text-blue-400",
    hoverBorder: "hover:border-blue-300 dark:hover:border-blue-600/50",
  },
  emerald: {
    iconBg: "bg-emerald-50 text-emerald-600 dark:bg-emerald-950/50 dark:text-emerald-400",
    hoverBorder: "hover:border-emerald-300 dark:hover:border-emerald-600/50",
  },
  amber: {
    iconBg: "bg-amber-50 text-amber-600 dark:bg-amber-950/50 dark:text-amber-400",
    hoverBorder: "hover:border-amber-300 dark:hover:border-amber-600/50",
  },
  slate: {
    iconBg: "bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300",
    hoverBorder: "hover:border-slate-300 dark:hover:border-slate-600/50",
  },
}

function readUserScopeKey(): string {
  if (typeof localStorage === "undefined") return "anonymous"
  try {
    const raw = localStorage.getItem("user_info")
    if (!raw) return "anonymous"
    const parsed = JSON.parse(raw) as { user_id?: unknown; id?: unknown; user_name?: unknown }
    const id = parsed.user_id ?? parsed.id ?? parsed.user_name
    if (id === null || id === undefined || id === "") return "anonymous"
    return String(id)
  } catch {
    return "anonymous"
  }
}

export function pinnedStorageKeyForUser(userScope?: string): string {
  const scope = (userScope ?? readUserScopeKey()).trim() || "anonymous"
  return `${APP_CENTER_PINNED_STORAGE_PREFIX}${scope}`
}

function parsePinnedIds(raw: string | null): string[] {
  if (!raw) return []
  try {
    const parsed = JSON.parse(raw) as unknown
    if (!Array.isArray(parsed)) return []
    return parsed.filter((id): id is string => typeof id === "string")
  } catch {
    return []
  }
}

export function loadPinnedAppIds(): string[] {
  if (typeof localStorage === "undefined") return []
  const key = pinnedStorageKeyForUser()
  try {
    const scoped = parsePinnedIds(localStorage.getItem(key))
    if (scoped.length) return scoped
    // 一次性迁移遗留无用户维键，避免换号串常用
    const legacy = parsePinnedIds(localStorage.getItem(APP_CENTER_PINNED_STORAGE_KEY_LEGACY))
    if (legacy.length) {
      try {
        localStorage.setItem(key, JSON.stringify(legacy))
        localStorage.removeItem(APP_CENTER_PINNED_STORAGE_KEY_LEGACY)
      } catch {
        // 存储不可用时仍返回内存结果
      }
      return legacy
    }
    return []
  } catch {
    return []
  }
}

export function savePinnedAppIds(ids: readonly string[]): void {
  if (typeof localStorage === "undefined") return
  const key = pinnedStorageKeyForUser()
  try {
    localStorage.setItem(key, JSON.stringify([...ids]))
    localStorage.removeItem(APP_CENTER_PINNED_STORAGE_KEY_LEGACY)
  } catch {
    // 配额 / 隐私模式：调用方已更新内存态；刷新后可能不一致，属可接受降级
  }
}

export function matchesAppCenterQuery(app: AppCenterItem, query: string): boolean {
  const q = query.trim().toLowerCase()
  if (!q) return true
  const haystack = [
    app.name,
    app.description,
    app.fullDescription,
    app.category,
    app.publisher,
    ...app.keywords,
  ]
    .join(" ")
    .toLowerCase()
  return haystack.includes(q)
}
