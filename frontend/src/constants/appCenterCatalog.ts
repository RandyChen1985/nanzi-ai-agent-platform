/**
 * 应用中心 mock 目录（原型）。
 *
 * 只做发现 / 打开日抛型场景入口，不接真实 Agent / 事件通道。
 * 后续接 Mozi / 平台 Agent API 时，把本文件换成接口返回即可。
 */

export interface AppCenterItem {
  id: string
  name: string
  description: string
  /** 路由 path，相对 /dashboard */
  path: string
  /** 卡片色调 key */
  tone: "blue" | "emerald" | "amber" | "slate"
  badge?: string
  /** 内联 SVG 语义：approval / chart / inbox / tools */
  icon: "approval" | "chart" | "inbox" | "tools"
}

export const APP_CENTER_CATALOG: readonly AppCenterItem[] = [
  {
    id: "approval",
    name: "审批中心",
    description: "待办审批、催办与简易流转（示意）",
    path: "/dashboard/apps/approval",
    tone: "blue",
    badge: "示意",
    icon: "approval",
  },
  {
    id: "expense",
    name: "费用分析",
    description: "费用概览与异常提示的日抛分析入口",
    path: "/dashboard/apps/expense",
    tone: "emerald",
    icon: "chart",
  },
  {
    id: "inbox-digest",
    name: "消息摘要",
    description: "把站内通知收成一张可读清单",
    path: "/dashboard/apps/inbox-digest",
    tone: "amber",
    badge: "占位",
    icon: "inbox",
  },
  {
    id: "ops-checklist",
    name: "运维检查单",
    description: "按场景打开一次性检查清单（占位）",
    path: "/dashboard/apps/ops-checklist",
    tone: "slate",
    icon: "tools",
  },
] as const

export const APP_CENTER_TONE_CLASS: Record<
  AppCenterItem["tone"],
  { iconBg: string; hoverBorder: string; badge: string }
> = {
  blue: {
    iconBg: "bg-blue-50 text-blue-600 dark:bg-blue-950/50 dark:text-blue-400",
    hoverBorder: "hover:border-blue-300 dark:hover:border-blue-600/50",
    badge: "bg-blue-50 text-blue-700 dark:bg-blue-950/40 dark:text-blue-300",
  },
  emerald: {
    iconBg: "bg-emerald-50 text-emerald-600 dark:bg-emerald-950/50 dark:text-emerald-400",
    hoverBorder: "hover:border-emerald-300 dark:hover:border-emerald-600/50",
    badge: "bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300",
  },
  amber: {
    iconBg: "bg-amber-50 text-amber-600 dark:bg-amber-950/50 dark:text-amber-400",
    hoverBorder: "hover:border-amber-300 dark:hover:border-amber-600/50",
    badge: "bg-amber-50 text-amber-700 dark:bg-amber-950/40 dark:text-amber-300",
  },
  slate: {
    iconBg: "bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300",
    hoverBorder: "hover:border-slate-300 dark:hover:border-slate-600/50",
    badge: "bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300",
  },
}
