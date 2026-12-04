/**
 * 工作空间菜单的**动作**图标（区别于目录树的导航图标，见 `WorkspaceTreeIcon.vue`）。
 *
 * 为什么不用 emoji：`📂 ✏️ 🗑️ 🔗` 在不同系统/字体里形状、大小、基线都不一样，
 * macOS 是彩色贴纸、Windows 是另一套，Linux 可能落到单色字形；而且 emoji 不跟随
 * `currentColor`，危险项（删除）没法跟着 `text-red-600` 一起变红，只能靠文字颜色硬补。
 *
 * 图标名与会话/管理页的动作 key 同名（`open-dir`、`rename`…），这样「加一个动作」
 * 只需要在这里加一行映射，不会出现「菜单里有动作但没图标」或者「图标张冠李戴」。
 * 只有 `header` 这种一个 key 两种形态的才带后缀。
 */
import type { Component } from "vue"
import {
  ArchiveBoxArrowDownIcon,
  ArchiveBoxIcon,
  ArrowDownTrayIcon,
  ArrowTopRightOnSquareIcon,
  ArrowUpTrayIcon,
  ArrowUturnLeftIcon,
  ClipboardDocumentIcon,
  ClockIcon,
  DocumentPlusIcon,
  EyeIcon,
  FolderArrowDownIcon,
  FolderOpenIcon,
  FolderPlusIcon,
  InboxArrowDownIcon,
  InformationCircleIcon,
  KeyIcon,
  LinkIcon,
  LockClosedIcon,
  PaperClipIcon,
  PencilSquareIcon,
  RectangleStackIcon,
  ShareIcon,
  SparklesIcon,
  TrashIcon,
} from "@heroicons/vue/24/outline"

export type WorkspaceActionIconName =
  | "open-dir"
  | "preview"
  | "download"
  | "download-zip"
  | "rename"
  | "delete"
  | "restore"
  | "purge"
  | "empty-trash"
  | "copy-path"
  | "share"
  | "copy-and-share"
  | "copy-to-workspace"
  | "copy-to-team-space"
  | "move"
  | "mount"
  | "extract"
  | "ask-ai"
  | "create-file"
  | "create-dir"
  | "upload"
  | "open"
  | "grant"
  | "grant-directory"
  | "file-versions"
  | "info"
  | "public-admin"
  | "public-readonly"

const ICONS: Record<WorkspaceActionIconName, Component> = {
  "open-dir": FolderOpenIcon,
  preview: EyeIcon,
  download: ArrowDownTrayIcon,
  /** 打包下载与「解压」方向相反：一个是把目录压成包，一个是从包里取出来。 */
  "download-zip": ArchiveBoxIcon,
  rename: PencilSquareIcon,
  delete: TrashIcon,
  restore: ArrowUturnLeftIcon,
  purge: TrashIcon,
  "empty-trash": TrashIcon,
  "copy-path": ClipboardDocumentIcon,
  share: ShareIcon,
  "copy-and-share": LinkIcon,
  "copy-to-workspace": InboxArrowDownIcon,
  /** 个人 → 团队：往外送，与「复制到我的目录」（往里收）方向相反。 */
  "copy-to-team-space": ArrowUpTrayIcon,
  move: FolderArrowDownIcon,
  mount: PaperClipIcon,
  extract: ArchiveBoxArrowDownIcon,
  "ask-ai": SparklesIcon,
  "create-file": DocumentPlusIcon,
  "create-dir": FolderPlusIcon,
  upload: ArrowUpTrayIcon,
  open: ArrowTopRightOnSquareIcon,
  grant: KeyIcon,
  "grant-directory": KeyIcon,
  info: InformationCircleIcon,
  /** 历史版本：一把时钟，与「还原回收站」的箭头区分开。 */
  "file-versions": ClockIcon,
  "public-admin": RectangleStackIcon,
  "public-readonly": LockClosedIcon,
}

/**
 * 图标名 → 组件。
 *
 * 未登记的键返回 `undefined`，由 `WorkspaceActionIcon` 决定兜底——这里刻意不做
 * 「返回一个默认图标」的静默兜底：调用方拿到 undefined 才有可能在开发期发现漏登记。
 */
export function resolveActionIcon(name: string): Component | undefined {
  return ICONS[name as WorkspaceActionIconName]
}
