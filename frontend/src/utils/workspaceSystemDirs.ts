/**
 * 「我的目录」里系统保留目录的小字说明（零运行时依赖）。
 *
 * 用户看到 `sessions` / `generated` / `sandbox` 这些名字时并不知道能不能删、是干什么的，
 * 于是要么不敢动要么误删。这里给一份**权威**说明，UI 在名称下方以浅灰小字展示。
 *
 * 说明逐条对着代码里的真实写入点写的（写错比不写更糟）：
 * - `sessions`   `get_user_sessions_dir()`：每会话一个子目录，AI 干活的地方
 * - `uploads`    `get_user_uploads_dir()`：对话里上传的附件
 * - `docs`       `get_user_docs_dir()`：AI 默认落盘文档，「我的文档」入口就是它
 * - `projects`   用户工作区根下的项目目录：成套工程（代码/多文件资料），与 docs 同级
 * - `skills`     `_personal_skills_dir()` / `get_user_personal_skills_dir()`：个人技能源，
 *                沙箱内以只读方式挂到 `/workspace/personal-skills`
 * - `sandbox`    `get_user_sandbox_dir()`：SQLite 临时演算库（技能已是只读直挂，不再复制到这里）
 * - `scratch`    容器内 `/workspace/scratch` 落到用户工作区的映射：AI 脚本中间产物
 * - `generated`  `generated_file_service` 的 publish_dir：生成产物（文生图 / 图表等）
 * - `export`     `/chat/export/data/*` 落盘：导出的表与查询结果
 *
 * 刻意**不**收录：
 * - `data` / `fonts` 等：代码里没有任何地方把它们当系统目录维护，是用户或技能自己建的；
 * - `public`：它只是容器内 `/workspace/public/docs` 的**只读挂载点**，内容来自平台
 *   `data/docs`，宿主侧这个目录永远是空的（二次挂载把内容遮住）。用户往里放文件既看不到
 *   也读不到，所以后端列表直接隐藏了它（`HIDDEN_PRIVATE_ROOT_DIR_NAMES`），不给说明；
 * - `personal-skills`：历史布局遗留（新版本技能源是 `skills/`），同样在列表里隐藏。
 */
import { normalizeWorkspacePath, parentDirectoryOf } from './workspacePath'

export const WORKSPACE_SYSTEM_DIR_HINTS: Readonly<Record<string, string>> = {
  sessions: '会话工作目录 · 每个会话一个子目录',
  uploads: '上传附件 · 对话里上传的文件',
  docs: '我的文档 · AI 默认保存文档到这里',
  projects: '我的项目 · 成套工程与多文件资料（单份报告仍放我的文档）',
  skills: '我的技能 · 技能管理里「我的技能」的真身',
  sandbox: '沙箱临时目录 · SQLite 临时演算库',
  scratch: '沙箱临时工作目录 · AI 脚本中间产物',
  generated: '生成产物 · 文生图、图表等生成文件',
  export: '数据导出 · 导出的表与查询结果',
}

export interface SystemDirHintItem {
  name?: string
  path?: string
  is_dir?: boolean
}

/**
 * 取某个条目的系统目录说明；不是「本人工作区根的直接子目录」时返回空串。
 *
 * 必须带层级判定：用户在项目子目录里自建的同名 `docs/`、`uploads/` 不是系统目录，
 * 给它挂上说明会误导用户不敢删。回收站里的同名条目同理（父目录是 `.trash`）。
 */
export function systemDirHintFor(
  item: SystemDirHintItem | null | undefined,
  userWorkspaceRoot?: string | null,
): string {
  if (!item || !item.is_dir || !item.path) return ''
  const normRoot = normalizeWorkspacePath(userWorkspaceRoot || '')
  if (!normRoot) return ''
  const normParent = normalizeWorkspacePath(parentDirectoryOf(item.path))
  if (normParent !== normRoot) return ''
  const name = String(item.name || '').trim()
  if (!name) return ''
  return WORKSPACE_SYSTEM_DIR_HINTS[name] || ''
}
