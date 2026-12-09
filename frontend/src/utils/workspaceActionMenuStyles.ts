/**
 * 工作空间「行操作菜单」的样式单一来源。
 *
 * 为什么单独成文件：同一个动作菜单有两套**交互**实现——
 *
 * - 工作空间页 `WorkspaceRowActions.vue`：跑在页面上，桌面端是跟随 `⋯` 按钮的浮层，
 *   移动端是底部动作面板；
 * - 聊天抽屉 `WorkspaceActionMenu.vue`：跑在抽屉里，按锚点坐标摆放（右键 / 长按也走它）。
 *
 * 交互不同、视觉必须一致。之前两边各写一份 class，抽屉那份漂成了「粗体 + 40px 行高 +
 * 无固定宽度 + ring」，同一个文件在抽屉里和工作空间页里看起来像两个产品（用户截图反馈）。
 * 所以把面板、条目、分隔线、表头的 class 收到这里：改一次，两处同时变。
 *
 * Tailwind 的 content 覆盖 `./src/**\/*.{vue,js,ts,jsx,tsx}`，写在 `.ts` 里的 class
 * 仍会被扫描进产物，不会因为「class 不在模板里」而丢样式。
 */

/** 面板：白卡 + 细边框 + 大圆角 + 轻阴影，深色用 gray-800 底（与抽屉外的卡片同层次）。 */
export const ACTION_MENU_PANEL_CLASS =
  'rounded-xl border border-gray-200 bg-white py-1 shadow-xl text-xs text-gray-700 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-200'

/** 面板宽度：固定 11rem，长文案一律 `truncate` + `title` 兜底，避免菜单被内容撑宽。 */
export const ACTION_MENU_WIDTH_CLASS = 'w-44'

/** 条目：紧凑行（约 28px），一行一个动作，图标 16px 固定宽。 */
export const ACTION_MENU_ITEM_CLASS =
  'flex w-full items-center gap-2 px-3 py-1.5 text-left text-xs transition-colors disabled:cursor-not-allowed disabled:opacity-40'

/** 条目配色：危险项（删除类）整行连图标一起变红。 */
export const ACTION_MENU_ITEM_TONE_CLASS = {
  danger: 'text-red-600 hover:bg-red-50 dark:text-red-400 dark:hover:bg-red-950/40',
  normal: 'text-gray-700 hover:bg-gray-50 dark:text-gray-200 dark:hover:bg-gray-700/60',
} as const

/** 分组分隔线：整行通栏（不内缩），与菜单项的左右留白错开一层。 */
export const ACTION_MENU_SEPARATOR_CLASS = 'my-1 border-t border-gray-100 dark:border-gray-700/80'

/** 表头项（如「公共目录（管理员）」）：只是说明，不是动作。 */
export const ACTION_MENU_HEADER_CLASS =
  'select-none border-b border-gray-100 px-3 py-1.5 text-[10px] font-bold text-primary/80 dark:border-gray-700/80 dark:text-primary/70'
