"""聊天日志里 AI 产物 / 用户附件的可达性契约。

背景（用户反馈）：「聊天里的文件能 canvas 打开，聊天日志里打不开文件信息」。
排查结论是两条独立的缺陷，这里各钉一条：

1. **只读宿主没有画布回调时，链接点了没反应**：`MessageRenderer` 对 PDF / Office /
   图片 / HTML / CSV 链接是先 `emit('open-canvas')` 再 `preventDefault()`；聊天日志、
   公开分享会话、智能体历史弹窗都不挂 CanvasPanel，于是「既没画布，也没浏览器打开」。
   修法是与 `canPreviewGeneratedFile` 同一套原则：**未接线就退回浏览器默认行为**。
2. **用户提问尾部的附件上下文块被当正文显示**：历史行存的是拼接后的全文，
   日志页直接渲染会把「其安全托管后的服务器绝对路径是：/app/data/upload/…」摆到
   审计页上（既读不懂也是路径泄漏），必须与聊天页一样只显示用户真正写下的正文。
"""

import json
import subprocess
from pathlib import Path

import pytest


pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
RENDERER = ROOT / "frontend/src/components/MessageRenderer.vue"
PRESENTATION_TS = ROOT / "frontend/src/utils/chatLogPresentation.ts"
CHAT_LOGS = ROOT / "frontend/src/views/ChatLogs.vue"
MODAL = ROOT / "frontend/src/components/chat/LogFilePreviewModal.vue"
COMPOSABLE = ROOT / "frontend/src/composables/useReadonlyFilePreview.ts"
SHARED_CONVERSATION = ROOT / "frontend/src/views/SharedConversation.vue"
SHARED_FILE = ROOT / "frontend/src/views/SharedFile.vue"
AGENT_HISTORY_MODAL = ROOT / "frontend/src/components/agent/AgentHistoryModal.vue"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_renderer_falls_back_to_browser_when_host_has_no_canvas():
    source = _read(RENDERER)

    # 判定必须存在，且与 canPreviewGeneratedFile 同一套写法（读 vnode.props 的监听）
    assert "const canOpenCanvas = Boolean(" in source
    assert "getCurrentInstance()?.vnode.props?.onOpenCanvas" in source

    # PDF / Office / 图片 / HTML / CSV 链接分支：无画布宿主时直接 return，不拦默认行为
    assert "if (!canOpenCanvas) return;" in source
    # 图片点击预览同理：没有画布宿主时不要吞掉点击（否则父级 <a> 也收不到）
    assert "const imgEl = target.closest('img');\n  if (imgEl && canOpenCanvas) {" in source


def test_renderer_keeps_canvas_emission_when_host_is_wired():
    """反向保护：接了画布回调的宿主（EmbedChat / AgentDebug）行为不能被改坏。"""
    source = _read(RENDERER)

    assert "emit('open-canvas', {" in source
    assert "emit('preview-generated-file'" in source
    # 拦截发生后仍然要阻止默认行为，避免「画布打开了 + 浏览器又跳一次」
    assert "event.preventDefault();\n          event.stopPropagation();\n          return;" in source


def test_chat_logs_renders_query_through_parse_helper():
    """日志页正文必须走 parseChatLogQuery（内部会剥离附件上下文块）。"""
    source = _read(CHAT_LOGS)

    assert "parseChatLogQuery(turn.query).displayText" in source
    assert "parseChatLogQuery(log.query).displayText" in source


def test_strip_attachment_context_runtime_behavior():
    """Node 直接转译执行 TS 纯函数，验证附件上下文块的剥离与误伤保护。"""
    ts_runner = r"""
const fs = require('fs');
const ts = require('./frontend/node_modules/typescript');
const src = fs.readFileSync('./frontend/src/utils/chatLogPresentation.ts', 'utf8');
const { outputText } = ts.transpileModule(src, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 }
});
const mod = { exports: {} };
new Function('exports', 'require', 'module', outputText)(mod.exports, require, mod);
const api = mod.exports;

const withAttachment = [
  '帮我看看这份合同有什么风险',
  '',
  '---',
  '',
  '用户本轮已上传文件附件：合同.docx，其安全托管后的服务器绝对路径是：/app/data/upload/xxx/合同.docx。'
].join('\n');

const skillAttachment = [
  '用这个技能跑一下',
  '',
  '---',
  '',
  '用户本轮已选择知识库，dataset_id：kb-123。你必须在本轮回复前调用 search_knowledge_base 工具检索后再作答。'
].join('\n');

const userDivider = [
  '第一段需求',
  '',
  '---',
  '',
  '第二段需求（用户自己写的分隔线，不是附件上下文）'
].join('\n');

const userDividerWithAttachment = [
  '第一段需求',
  '',
  '---',
  '',
  '第二段需求',
  '',
  '---',
  '',
  '用户本轮已上传文件附件：合同.docx，其安全托管后的服务器绝对路径是：/app/data/upload/xxx/合同.docx。'
].join('\n');

const serverImageAttachment = [
  '帮我看图',
  '',
  '---',
  '',
  '用户本轮已从服务器挂载图片：架构图.png，该图片已作为视觉多模态输入随消息一并发送（源路径：/data/docs/架构图.png）。'
].join('\n');

const ecoSkillAttachment = [
  '执行技能',
  '',
  '---',
  '',
  '用户本轮已调用生态技能工作流：日报助手（技能 ID：sk-1）。其 SKILL.md 正文已随本轮上下文预载。'
].join('\n');

const forbiddenSkillAttachment = [
  '执行被禁技能',
  '',
  '---',
  '',
  '用户本轮挂载的技能「财务审计」：已被管理员停用；其技能描述文件不可读取。'
].join('\n');

const plain = '没有什么特别的问题';

const out = {
  withAttachment: { text: api.stripAttachmentContext(withAttachment), parsed: api.parseChatLogQuery(withAttachment).displayText },
  skillAttachment: api.stripAttachmentContext(skillAttachment),
  userDivider: api.stripAttachmentContext(userDivider),
  userDividerWithAttachment: api.stripAttachmentContext(userDividerWithAttachment),
  serverImageAttachment: api.stripAttachmentContext(serverImageAttachment),
  ecoSkillAttachment: api.stripAttachmentContext(ecoSkillAttachment),
  forbiddenSkillAttachment: api.stripAttachmentContext(forbiddenSkillAttachment),
  plain: api.stripAttachmentContext(plain),
  empty: api.stripAttachmentContext(''),
};
console.log(JSON.stringify(out));
"""
    proc = subprocess.run(
        ["node", "-e", ts_runner],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(proc.stdout.strip())

    assert data["withAttachment"]["text"] == "帮我看看这份合同有什么风险"
    # parseChatLogQuery 的展示文本里不再出现内部绝对路径
    assert data["withAttachment"]["parsed"] == "帮我看看这份合同有什么风险"
    assert "/app/data/upload" not in data["withAttachment"]["parsed"]
    assert data["skillAttachment"] == "用这个技能跑一下"
    # 用户自己写的分隔线不能被当成附件上下文裁掉
    assert data["userDivider"] == userDivider_expected()
    # 用户自写分隔线 + 末尾附件块：保留用户两段正文，只裁末尾附件块
    assert data["userDividerWithAttachment"] == "第一段需求\n\n---\n\n第二段需求"
    # 服务器挂载图片 / 生态技能 / 被禁技能都要剥离
    assert data["serverImageAttachment"] == "帮我看图"
    assert data["ecoSkillAttachment"] == "执行技能"
    assert data["forbiddenSkillAttachment"] == "执行被禁技能"
    assert data["plain"] == "没有什么特别的问题"
    assert data["empty"] == ""


def userDivider_expected() -> str:
    return "第一段需求\n\n---\n\n第二段需求（用户自己写的分隔线，不是附件上下文）"


def test_chat_logs_wires_artifact_preview_modal():
    """日志页必须把 open-canvas 接到只读预览弹窗（否则又回到「点了没反应」）。"""
    source = _read(CHAT_LOGS)

    assert "LogFilePreviewModal" in source
    assert '@open-canvas="handleCanvasPreview"' in source
    assert '@preview-generated-file="handleGeneratedFilePreview"' in source
    # readonly 仍然保留：日志页不该出现 citation 角标 / quick 按钮这些依赖聊天会话的能力
    assert "readonly" in source


def test_log_file_preview_modal_dispatches_by_type():
    modal = _read(MODAL)

    # PDF / 图片 / Office / HTML 四条内嵌链路
    assert 'inlineKind === \'pdf\'' in modal
    assert 'inlineKind === \'image\'' in modal
    assert 'inlineKind === \'document\'' in modal
    assert 'inlineKind === \'html\'' in modal
    # Office 复用聊天画布同一套渲染器，避免两处预览表现不一致
    assert 'components/embed/DocumentViewer.vue' in modal
    # 其它类型给出打开 / 下载出口
    assert '该类型暂不支持内嵌预览' in modal


def test_log_file_preview_modal_sandbox_and_url_guards():
    modal = _read(MODAL)

    # HTML 预览只给脚本权限，不给同源权限：日志里可能是任意来源页面拼出的产物
    assert 'sandbox="allow-scripts allow-forms allow-popups"' in modal
    assert 'allow-same-origin' not in modal
    # canvas:// 这类内部协议 iframe/img 都加载不了，必须走「不支持内嵌」而不是空白页
    assert 'isLoadableUrl' in modal
    assert "url.startsWith('/api/')" in modal
    # 兼容同源完整 URL、防竞态 AbortController + loadSeq、Blob 报错走 readErrorDetail、不可加载地址不展示下载按钮
    assert "isSameOriginManagedUrl" in modal
    assert "new AbortController()" in modal
    assert "readErrorDetail" in modal
    assert 'v-if="isLoadableUrl && downloadUrl"' in modal
    assert ':src="isExternalHttpUrl ? fileUrl : undefined"' in modal
    # 公开分享页复用弹窗：必须带 X-Ignore-Auth-Redirect 防止 401 踢去 /login；PDF 兜底 MIME；Esc 捕获阻断与滚动锁还原
    assert "'X-Ignore-Auth-Redirect': '1'" in modal
    assert "ignore-auth-redirect" in modal
    assert "type: 'application/pdf'" in modal
    assert "event.stopImmediatePropagation()" in modal
    assert "syncBodyScrollLock" in modal
    # useReadonlyFilePreview 两条入口都必须归一产物链接为同源相对路径，避免带旧 host 变空白或跨站失败
    composable = _read(COMPOSABLE)
    assert "normalizeGeneratedFileHref(payload.url)" in composable
    assert "normalizeGeneratedFileHref(payload.content)" in composable


def test_attachment_card_and_preview_wiring():
    """日志页要能从提问文本还原附件卡片，并点开预览。"""
    source = _read(CHAT_LOGS)

    assert "parseAttachmentHints" in source
    assert "const attachmentsByTurn = computed(" in source
    assert "const openAttachmentPreview = (" in source
    assert "attachmentsByTurn[turn.id]" in source
    # 附件下载必须走 fs/download：预览接口按扩展名白名单放行，zip 之类会在那里 400
    assert "buildWorkspaceDownloadUrl(attachment.path" in source
    assert "resolveFsPreviewUrl(attachment.path" in source


def test_detail_bubble_no_longer_falls_back_to_raw_query():
    """详情正文不能再用裸 turn.query 兜底（否则附件上下文里的服务器路径照样露出来）。"""
    source = _read(CHAT_LOGS)

    assert ": (turn.query || '(空)')" not in source
    assert "parseChatLogQuery(turn.query).displayText || '(空)'" in source


def test_readonly_hosts_share_one_preview_wiring():
    """四个只读宿主必须走同一份接线，避免各自判定漂移。"""
    composable = _read(COMPOSABLE)

    assert "export function useReadonlyFilePreview()" in composable
    assert "handleCanvasPreview" in composable
    assert "handleGeneratedFilePreview" in composable

    for host in (CHAT_LOGS, SHARED_CONVERSATION, SHARED_FILE, AGENT_HISTORY_MODAL):
        source = _read(host)
        assert "useReadonlyFilePreview" in source, host
        assert '@open-canvas="handleCanvasPreview"' in source, host
        assert '@preview-generated-file="handleGeneratedFilePreview"' in source, host
        assert "<LogFilePreviewModal" in source, host


def test_parse_attachment_hints_runtime_behavior():
    """Node 真转译执行：从拼接后的提问文本里还原附件（文件名 + 服务器路径）。"""
    ts_runner = r"""
const fs = require('fs');
const ts = require('./frontend/node_modules/typescript');
const src = fs.readFileSync('./frontend/src/utils/chatLogPresentation.ts', 'utf8');
const { outputText } = ts.transpileModule(src, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 }
});
const mod = { exports: {} };
new Function('exports', 'require', 'module', outputText)(mod.exports, require, mod);
const api = mod.exports;

const uploaded = [
  '帮我看看这份合同有什么风险',
  '',
  '---',
  '',
  '用户本轮已上传文件附件：合同.docx，其安全托管后的服务器绝对路径是：/app/data/upload/7f3a/合同.docx。'
].join('\n');

const imageAndLocal = [
  '对比这两张图',
  '',
  '---',
  '',
  '用户本轮已上传图片：截图.png，该图片已作为视觉多模态输入随消息一并发送（托管路径：/app/data/upload/aa/截图.png）。',
  '',
  '用户本轮已从服务器挂载图片：拓扑.png，该图片已作为视觉多模态输入随消息一并发送（源路径：/data/docs/拓扑.png）。',
  '',
  '用户本轮已挂载服务器本地文件：报表.xlsx，其真实的绝对路径是：/data/reports/报表.xlsx。',
  '',
  '用户本轮已挂载服务器本地目录：素材库，其真实的绝对路径是：/data/reports/素材库。'
].join('\n');

const kbOnly = [
  '查一下知识库',
  '',
  '---',
  '',
  '用户本轮已选择知识库，dataset_id：kb-123。你必须在本轮回复前调用 search_knowledge_base 工具检索后再作答。'
].join('\n');

const headerOnly = '📄 已挂载附件：旧附件.pdf\n\n直接看这个文件';

const out = {
  uploaded: api.parseAttachmentHints(uploaded),
  imageAndLocal: api.parseAttachmentHints(imageAndLocal),
  kbOnly: api.parseAttachmentHints(kbOnly),
  headerOnly: api.parseAttachmentHints(headerOnly),
  empty: api.parseAttachmentHints(''),
};
console.log(JSON.stringify(out));
"""
    proc = subprocess.run(
        ["node", "-e", ts_runner],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(proc.stdout.strip())

    assert data["uploaded"] == [
        {"filename": "合同.docx", "path": "/app/data/upload/7f3a/合同.docx", "kind": "file"}
    ]
    assert [(item["filename"], item["kind"]) for item in data["imageAndLocal"]] == [
        ("截图.png", "image"),
        ("拓扑.png", "image"),
        ("报表.xlsx", "file"),
        ("素材库", "dir"),
    ]
    # 知识库 / 数据集类附件没有文件路径，不该被当成文件卡片
    assert data["kbOnly"] == []
    # 正文里那行只有文件名、没有路径
    assert data["headerOnly"] == [{"filename": "旧附件.pdf", "path": "", "kind": "file"}]
    assert data["empty"] == []


def test_readonly_path_open_enabled_for_logged_in_hosts_only():
    """文档路径后的 [打开] 按钮仅对已登录的日志页 / 历史弹窗放行，公开分享页绝不开启。"""
    renderer = _read(RENDERER)
    assert "enablePathOpen?: boolean" in renderer
    assert "if (props.enablePathOpen)" in renderer
    assert "injectPathOpenLinksOnly(" in renderer

    composable = _read(COMPOSABLE)
    assert "export function extractCanvasFilePath(" in composable
    assert "export function resolveWorkspaceCanvasPreviewPayload(" in composable

    for logged_in_host in (CHAT_LOGS, AGENT_HISTORY_MODAL):
        source = _read(logged_in_host)
        assert "enable-path-open" in source, logged_in_host
        assert "resolveWorkspaceCanvasPreviewPayload(" in source, logged_in_host

    # 反向护栏：公开分享页没有登录态，绝不能开启服务器路径「打开」入口
    for public_host in (SHARED_CONVERSATION, SHARED_FILE):
        source = _read(public_host)
        assert "enable-path-open" not in source, public_host
        assert "resolveWorkspaceCanvasPreviewPayload" not in source, public_host


def test_user_sort_select_has_no_fixed_height():
    """排序下拉不能设固定高度。

    实测（macOS Chrome + 项目真实 Tailwind 产物）：`h-6` 的 `<select>` 内容盒
    装不下 10.5px 文字的行高，文字上下各被切掉一截，用户截图里只露出「最近活跃」
    的上半截。原生 select 的内边距由控件自己决定，固定高度必然有平台差异，
    统一靠 `py` 撑开（与同页 pageSize 下拉一致）。
    """
    source = _read(CHAT_LOGS)
    anchor = source.index('v-model="userSort"')
    block = source[anchor : anchor + 400]

    assert 'h-6' not in block
    assert 'py-0.5' in block
