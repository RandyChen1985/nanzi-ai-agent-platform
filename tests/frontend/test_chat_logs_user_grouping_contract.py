"""聊天日志「按用户」视图与「用户名 + 真实姓名」展示契约。

本文件钉住四条边界：

1. 用户维度聚合只走审计端点（`/api/v1/chat/admin/user-summary`，后端 require_admin），
   普通用户看不到「按用户」tab——他们本来只有自己的日志；
2. 「按用户」是两级结构：先列用户聚合卡，点进去再用 `username` 过滤出这个人的会话，
   且必须仍按会话分组（否则一个对话会被拆成一行一轮）；
3. 页面任何位置都不再裸渲染 `username`，统一走 `formatChatLogUserName`（用户名 · 真实姓名），
   否则「红框②」那类署名会继续只显示登录名；
4. `formatChatLogUserName` 的回落语义：真实姓名缺失只显示用户名，两者都缺失才是「匿名」。
"""

import json
import subprocess
from pathlib import Path

import pytest


pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
CHAT_LOGS = ROOT / "frontend/src/views/ChatLogs.vue"
AGENT_API = ROOT / "frontend/src/api/agent.ts"
PRESENTATION_TS = ROOT / "frontend/src/utils/chatLogPresentation.ts"
CHAT_ENDPOINT = ROOT / "app/api/v1/endpoints/chat.py"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_agent_api_exposes_admin_user_summary_endpoint():
    api = _read(AGENT_API)

    assert "getAdminChatUserSummary" in api
    assert "'/api/v1/chat/admin/user-summary'" in api
    # 类型必须覆盖后端聚合字段，否则页面拿不到真实姓名 / 异常数
    for field in (
        "user_key",
        "real_name",
        "session_count",
        "turn_count",
        "error_count",
        "last_active_at",
    ):
        assert field in api, field
    # 会话行也要带上真实姓名，列表与详情才能显示「用户名 · 姓名」
    assert "user_real_name" in api
    assert "sort?: string" in api


def test_chat_logs_exposes_user_view_for_admin_only():
    source = _read(CHAT_LOGS)

    assert "const viewMode = ref<'conversation' | 'turn' | 'user'>" in source
    assert "const isUserListView = computed(" in source
    assert "const isUserSessionView = computed(" in source
    # 「按用户」按钮必须受 isAdmin 门控：普通用户只有自己的日志
    assert 'v-if="isAdmin"' in source
    assert "按用户" in source
    assert "agentApi.getAdminChatUserSummary(" in source


def test_chat_logs_user_view_is_two_level_and_groups_by_conversation():
    source = _read(CHAT_LOGS)

    # 第一层：用户聚合卡 → selectUser；第二层：面包屑回用户列表
    assert "const selectUser = (" in source
    assert "const backToUserList = (" in source
    assert "用户列表" in source
    assert "@click=\"selectUser(user)\"" in source
    assert "@click=\"backToUserList\"" in source

    # 进入某个用户后仍按会话分组，并以该用户为准（覆盖高级筛选里的残留用户名）
    assert "group_by_conversation: viewMode.value !== 'turn'" in source
    # 用聚合键 user_key 而不是用户名：后者会漏掉 username 为空、只有 user_id 的历史行
    assert "params.user_key = activeUser.value.user_key" in source
    assert "params.username = activeUser.value.username" not in source

    # 归属全空的用户行不能展开：否则会拿到所有人的会话挂在一个人名下
    assert "该用户的日志缺少归属信息，无法展开会话" in source

    # 下钻时不能把「找人」关键词当正文搜索词带下去：
    # 否则「搜真实姓名 → 点进去」会拿姓名去搜正文，得到空列表而与面包屑矛盾
    assert "const userListKeyword = ref('')" in source
    assert "userListKeyword.value = filters.value.keyword" in source
    assert "filters.value.keyword = ''" in source
    assert "filters.value.keyword = userListKeyword.value" in source
    # 重置筛选必须同步清空暂存的找人关键词，避免返回用户列表时冒出旧搜索词
    reset_idx = source.index("const resetFilters =")
    assert "userListKeyword.value = ''" in source[reset_idx : reset_idx + 400]
    # 下钻看会话详情、补拉更早的轮次与导出会话都必须透传 user_key，避免共享
    # conversation_id 时混入他人轮次。三处共用 fetchConversationTurnsPage 这一个入口，
    # 所以 user_key 的口径只写一份（曾经是详情/导出各写一份，容易一处漏改）。
    assert source.count("user_key: isUserSessionView.value ? activeUser.value?.user_key || undefined : undefined") == 1
    assert source.count("const fetchConversationTurnsPage = async (") == 1
    # 1 定义 + 3 调用（首屏 / 加载更早 / 导出全量）
    assert source.count("fetchConversationTurnsPage(") == 3


def test_chat_logs_renders_user_name_with_real_name_everywhere():
    source = _read(CHAT_LOGS)
    helper = _read(PRESENTATION_TS)

    assert "formatChatLogUserName" in helper
    assert "from '@/utils/chatLogPresentation'" in source
    assert "const logUserLabel = (" in source
    assert "const userLabel = (" in source

    # 列表项、详情元信息条、用户气泡署名、导出正文四处都必须走统一口径
    assert "{{ logUserLabel(log) }}" in source
    assert "logUserLabel(activeTurn || selectedLog)" in source
    assert "{{ logUserLabel(turn) }} 提问" in source
    assert "username: logUserLabel(log)" in source

    # 反向护栏：不得再有裸渲染用户名的地方
    for legacy in (
        "{{ log.username ||",
        "{{ turn.username ||",
        "{{ activeTurn?.username ||",
    ):
        assert legacy not in source, f"仍有裸用户名渲染：{legacy}"


def test_chat_logs_user_list_supports_sorting():
    source = _read(CHAT_LOGS)

    assert "const userSort = ref<'recent' | 'sessions' | 'errors' | 'name'>('recent')" in source
    assert "const applyUserSort = (" in source
    assert 'sort: userSort.value' in source
    for option in ("最近活跃", "会话数", "异常数"):
        assert option in source, option


def test_backend_user_summary_endpoint_is_admin_only():
    source = _read(CHAT_ENDPOINT)

    assert '"/admin/user-summary"' in source
    # 端点必须同时挂 require_admin 与审计说明，避免被当成常规自隔离接口误用
    endpoint_start = source.index('"/admin/user-summary"')
    endpoint_block = source[endpoint_start : endpoint_start + 1200]
    assert "Depends(require_admin)" in endpoint_block
    # 聚合查询必须收敛在 history_query 里，不在 endpoint 内联拼 SQL
    assert "build_user_summary_query(" in source


def test_format_chat_log_user_name_runtime_behavior():
    """Node 直接转译执行 TS 纯函数，验证姓名拼接与回落语义。"""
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

const out = {
  both: api.formatChatLogUserName('demo2', '陈晓龙'),
  noRealName: api.formatChatLogUserName('zhangwei', ''),
  realNameOnlyBlank: api.formatChatLogUserName('zhangwei', '   '),
  sameName: api.formatChatLogUserName('admin', 'admin'),
  anonymous: api.formatChatLogUserName('', ''),
  nullInputs: api.formatChatLogUserName(null, null),
  padded: api.formatChatLogUserName(' demo2 ', ' 陈晓龙 '),
  realOnly: api.formatChatLogUserName('', '陈晓龙'),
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

    assert data["both"] == "demo2 · 陈晓龙"
    assert data["noRealName"] == "zhangwei"
    assert data["realNameOnlyBlank"] == "zhangwei"
    assert data["sameName"] == "admin"
    assert data["anonymous"] == "匿名"
    assert data["nullInputs"] == "匿名"
    assert data["padded"] == "demo2 · 陈晓龙"
    assert data["realOnly"] == "陈晓龙"
