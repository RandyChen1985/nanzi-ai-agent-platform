"""聊天日志页面方案 A（精炼文档流）重构契约。

覆盖本次 UI/UX 重构的关键设计边界：
1. 状态字典全中文化（`cancelled` 等不再以全大写英文混排在「成功/异常」旁），快捷筛选支持 `cancelled`；
2. TaskCenter 自动化任务前缀解析（剥离全局执行规则样板头，提取任务 ID 与真实指令摘要）；
3. 单行融合工具条、左侧列表可折叠、多轮快捷定位条与可折叠轨迹瀑布；
4. `chatLogPresentation.ts` 纯函数语义边界稳定。
"""

from pathlib import Path
import json
import subprocess

import pytest


pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
CHAT_LOGS = ROOT / "frontend/src/views/ChatLogs.vue"
PRESENTATION_TS = ROOT / "frontend/src/utils/chatLogPresentation.ts"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_chat_logs_uses_presentation_helpers_and_chinese_status():
    source = _read(CHAT_LOGS)
    helper = _read(PRESENTATION_TS)

    assert "from '@/utils/chatLogPresentation'" in source
    assert "getChatLogStatusMeta(" in source
    assert "parseChatLogQuery(" in source
    assert "summarizeTraceStep(" in source
    assert "countTurnToolSteps(" in source

    # 快捷筛选和高级筛选都必须覆盖已取消状态
    assert "value: 'cancelled', label: '已取消'" in source
    assert '<option value="cancelled">已取消</option>' in source

    # 状态映射必须包含 cancelled / interrupted / awaiting_* 中文标签
    assert "cancelled:" in helper
    assert "label: '已取消'" in helper
    assert "label: '待回答'" in helper
    assert "label: '待审批'" in helper


def test_chat_logs_supports_list_collapse_turn_jump_and_collapsible_trace():
    source = _read(CHAT_LOGS)

    # 左侧列表折叠开关
    assert "const isListCollapsed = ref(false)" in source
    assert 'v-show="!isListCollapsed"' in source

    # 多轮快捷定位条与平滑滚动锚点
    assert "const scrollToTurn =" in source
    assert 'chat-log-turn-${index}' in source
    assert "轮次定位" in source

    # 轨迹步骤支持单步折叠与一键全部展开/收起
    assert "const isTraceStepExpanded =" in source
    assert "const setAllTraceStepsExpanded =" in source
    assert "全部展开" in source
    assert "全部收起" in source
    assert "stepDurationPercent(" in source

    # 自动化系统执行规则默认折叠、支持按需展开原文
    assert "收起系统规则" in source
    assert "查看系统规则" in source


def test_chat_log_presentation_ts_runtime_behavior():
    """通过 Node 直接运行 TypeScript 转译后的纯函数，验证状态字典与 TaskCenter 指令提取行为。"""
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

const rawAuto = [
  '【🌐 TaskCenter 自动化全局执行规则】',
  '1. 无人值守模式：本次为后台自动触发运行。',
  '',
  '【📋 任务执行指令 - ID: 42】@主助手(Main)',
  '执行每日 10:00 知识库索引巡检并汇报失败文档。',
  '',
  '【📢 通知投递】推送到飞书群'
].join('\n');

const out = {
  cancelled: api.getChatLogStatusMeta('CANCELLED').label,
  success: api.getChatLogStatusMeta('success').label,
  awaiting: api.getChatLogStatusMeta('awaiting_user').label,
  autoParsed: api.parseChatLogQuery(rawAuto),
  humanParsed: api.parseChatLogQuery('我们有哪些目录权限'),
  stepSummaryErr: api.summarizeTraceStep({ error_message: 'HTTP 403 Forbidden' }),
  stepSummaryObj: api.summarizeTraceStep({ tool_input: JSON.stringify({ path: '/workspace/a.md' }) }),
  toolCount: api.countTurnToolSteps([
    { kind: 'log', id: 1, title: 'a', details: '', status: 'success' },
    { kind: 'text', id: 't1', textKind: 'reasoning', content: 'x', pending: false, children: [
      { kind: 'log', id: 2, title: 'b', details: '', status: 'success' },
      { kind: 'log', id: 3, title: 'c', details: '', status: 'success' },
    ]}
  ]),
  durMs: api.formatDurationMs(3600),
  durSec: api.formatDurationMs(12450),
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

    assert data["cancelled"] == "已取消"
    assert data["success"] == "成功"
    assert data["awaiting"] == "待回答"
    assert data["autoParsed"]["isAutomation"] is True
    assert data["autoParsed"]["taskId"] == "42"
    assert data["autoParsed"]["displayText"] == "执行每日 10:00 知识库索引巡检并汇报失败文档。"
    assert "TaskCenter 自动化全局执行规则" in data["autoParsed"]["systemPrefix"]
    assert data["humanParsed"]["isAutomation"] is False
    assert data["humanParsed"]["displayText"] == "我们有哪些目录权限"
    assert data["stepSummaryErr"] == "HTTP 403 Forbidden"
    assert data["stepSummaryObj"] == "/workspace/a.md"
    assert data["toolCount"] == 3
    assert data["durMs"] == "3600ms"
    assert data["durSec"] == "12.5s"


def test_chat_logs_mobile_master_detail_and_meta_strip_fix():
    """移动端（<768px）采用 Master-Detail 双态切屏，避免列表与详情上下硬劈，并修复元信息空圆点。"""
    source = _read(CHAT_LOGS)

    # 切屏状态与返回函数（返回时同步解除桌面折叠态防白屏）
    assert "const mobileDetailOpen = ref(false)" in source
    assert "const backToMobileList = () => {" in source
    assert "isListCollapsed.value = false" in source
    assert "mobileDetailOpen.value = false" in source
    assert "mobileDetailOpen.value = true" in source

    # 顶部搜索工具条：移动端隐藏重复标题/竖线，进入详情页后隐藏，2 行紧凑排布
    assert "mobileDetailOpen ? 'hidden md:block' : 'block'" in source
    assert "hidden md:flex items-center gap-2 pr-2.5 border-r border-gray-200/80 shrink-0" in source
    assert "grid grid-cols-4 md:inline-flex" in source

    # 主分栏：统一 md 断点，列表与详情互斥切换，不再保留 max-h-[40%] 上下硬劈
    assert "flex-col md:flex-row" in source
    assert "max-h-[40%]" not in source
    assert "mobileDetailOpen ? 'hidden md:flex' : 'flex'" in source
    assert "mobileDetailOpen ? 'flex' : 'hidden md:flex'" in source

    # 详情头：移动端返回按钮、标题不被右侧按钮挤没、元信息 model_id 防压扁出空圆点
    assert '@click="backToMobileList"' in source
    assert "font-mono truncate max-w-[150px] shrink-0" in source
    assert "(activeTurn?.model_id || selectedLog.model_id)?.trim()" in source
    assert "max-md:max-w-[88%]" in source

    # Review 加固：轨迹步骤头长工具名限宽截断、多轮定位条允许折行、高级筛选日期并排
    assert "truncate max-w-[140px] md:max-w-none md:shrink-0" in source
    assert "flex-wrap md:flex-nowrap items-center" in source
    assert ":class=\"isAdmin ? 'col-span-2 lg:col-span-1' : ''\"" in source


def test_chat_logs_locks_mobile_horizontal_width():
    """对话流与轨迹滚动区必须锁定横向宽度，防止宽表格或长链接撑出整屏左右滚动。"""
    source = _read(CHAT_LOGS)
    host_css = _read(ROOT / "frontend/src/styles/messageMarkdownHost.css")

    # 对话 Tab 与轨迹 Tab 滚动容器均禁止横向撑宽（表格/代码块在各自局部容器内滚动）
    assert source.count("flex-1 overflow-y-auto overflow-x-hidden custom-scrollbar min-h-0") == 2
    # AI 回复白底卡片兜底锁宽（overflow-x-clip 仅裁横向，不切图表纵向 tooltip），用户气泡长链接允许任意位置折行
    assert "rounded-2xl rounded-tl-sm border border-gray-100 bg-white px-3.5 py-3 shadow-2xs min-w-0 max-w-full overflow-x-clip" in source
    assert "chat-log-user-bubble" in source and "max-w-full shadow-sm" in source
    assert "whitespace-pre-wrap break-words [overflow-wrap:anywhere]" in source
    # 宿主样式锁死 min-width: 0 / max-width: 100% 及链接与行内代码折行
    assert "min-width: 0;" in host_css
    assert "max-width: 100%;" in host_css
    assert ".message-host .markdown-body :not(pre) > code" in host_css


