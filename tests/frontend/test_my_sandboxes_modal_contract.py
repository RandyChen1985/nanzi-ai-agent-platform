"""「我的沙箱」用户侧多沙箱治理弹层前端契约。

钉住的是**产品口径**而不是实现细节：
1. 入口只在 ≥2 台时出现（1 台时多沙箱治理无从谈起）；
2. 当前会话那台不可在此停止，只能走浮标里的「操作 → 停止关机」；
3. 停止/重启只打用户侧端点，绝不调用 `/admin/sandbox/*`；
4. 移动端是与桌面同源的紧凑顶栏（胶囊筛选，无独立搜索行）。
"""
from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
CHAT_INPUT = ROOT / "frontend/src/components/embed/ChatInput.vue"
MODAL = ROOT / "frontend/src/components/chat/MySandboxesModal.vue"
COMPOSABLE = ROOT / "frontend/src/composables/chat/useMySandboxes.ts"
EMBED_CHAT = ROOT / "frontend/src/views/EmbedChat.vue"
SANDBOX_API = ROOT / "app/api/v1/endpoints/sandbox.py"


def test_backend_exposes_user_side_endpoints():
    backend = SANDBOX_API.read_text(encoding="utf-8")
    for path in (
        "/sandbox/instances/mine",
        "/sandbox/instances/mine/stop",
        "/sandbox/instances/mine/restart",
    ):
        assert f'"{path}"' in backend or f'"/sandbox/instances/mine' in backend, f"缺少端点 {path}"
    # 用户侧端点必须按登录身份鉴权，不能挂管理权限
    start = backend.index("async def list_my_sandbox_instances_endpoint(")
    sig_end = backend.index("):", start)
    assert "Depends(require_api_key)" in backend[start:sig_end]
    assert "SANDBOX_MANAGE_PERMISSION" not in backend[start:sig_end]


def test_entry_only_rendered_when_more_than_one_sandbox():
    src = CHAT_INPUT.read_text(encoding="utf-8")
    assert "mySandboxCount?: number | null;" in src, "ChatInput 需要接收台数"
    assert "const mySandboxEntryVisible = computed(() => Number(props.mySandboxCount || 0) >= 2);" in src
    assert 'data-testid="my-sandboxes-entry"' in src
    assert "v-if=\"mySandboxEntryVisible\"" in src
    assert "emit('open-my-sandboxes')" in src
    # 面板打开才按需刷新台数（后端要扫一次容器/Pod 列表）
    assert "emit('refresh-my-sandboxes')" in src


def test_modal_talks_to_user_side_endpoints_only():
    modal = MODAL.read_text(encoding="utf-8")
    composable = COMPOSABLE.read_text(encoding="utf-8")
    assert "/admin/sandbox" not in modal, "用户侧弹层不允许出现管理端端点"
    assert "/admin/sandbox" not in composable
    assert "/api/v1/sandbox/instances/mine" in composable
    # 停止/重启是两个独立的 POST，路径由 suffix 拼出
    assert 'buildUrl(`/${action}`)' in composable


def test_current_sandbox_cannot_be_stopped_from_modal():
    modal = MODAL.read_text(encoding="utf-8")
    assert "const canSelect = (item: MySandboxItem) =>" in modal
    assert "!isCurrent(item) && !isPending(item) && !isBusy(item)" in modal
    # 当前那台只暴露终端 / 体检 / 重启，停止按钮被 canSelect 挡住
    assert "emit('current-action', 'terminal')" in modal
    assert "emit('current-action', 'health')" in modal
    assert "当前会话正在使用，请先用浮标里「操作 → 停止关机」" in modal


def test_mobile_header_is_compact_chips_without_search_row():
    modal = MODAL.read_text(encoding="utf-8")
    # 桌面保留 4 格 KPI + 搜索；移动端只有胶囊行
    assert "grid-cols-4 gap-px" in modal
    assert "md:hidden" in modal
    chips_index = modal.index("<!-- 移动端：横滑筛选胶囊（与计数合体，不额外占 KPI 高度） -->")
    chips_block = modal[chips_index : chips_index + 2200]
    assert "v-for=\"tab in tabs\"" in chips_block
    assert "type=\"text\"" not in chips_block, "移动端顶栏不应再塞搜索输入框"
    # 桌面搜索框仍保留（宽屏下按容器名/技能令牌搜有价值）
    assert "搜索容器名 / 技能令牌" in modal


def test_confirmation_is_two_step_and_hides_file_deletion():
    modal = MODAL.read_text(encoding="utf-8")
    assert "ConfirmModal" in modal
    assert "confirmAction" in modal
    assert "工作区文件保留" in modal
    # 用户侧不提供「同时删除工作区文件」，避免误删
    assert "同时删除" not in modal


def test_embed_chat_wires_modal_and_delegates_current_actions():
    src = EMBED_CHAT.read_text(encoding="utf-8")
    panels = (ROOT / "frontend/src/composables/embed/useEmbedSandboxPanels.ts").read_text(encoding="utf-8")
    assert 'import MySandboxesModal from "@/components/chat/MySandboxesModal.vue"' in src
    assert "useEmbedSandboxPanels(" in src
    assert "useMySandboxes" in panels
    assert ":my-sandbox-count=\"mySandboxCount\"" in src
    assert '@open-my-sandboxes="showMySandboxes = true"' in src
    assert '@refresh-my-sandboxes="refreshMySandboxCount"' in src
    assert ":show=\"showMySandboxes\"" in src
    # 当前会话那台的动作复用既有链路，不重复实现
    assert 'if (action === "terminal") options.openDockerTerminal();' in panels
    assert 'else if (action === "health") options.sendSandboxHealthReport();' in panels
    assert "else options.restartSandboxWorkspace();" in panels
    # 换会话就等于换了「当前那台」→ reset；沙箱状态变化只强制重拉台数（reset 会把
    # 台数清成 0，而入口要 ≥2 台才渲染，面板开着时等于入口凭空消失）
    convo_watch = panels.index("// 换会话就等于换了「当前那台」")
    assert "resetMySandboxes();" in panels[convo_watch : convo_watch + 400]
    status_watch = panels.index("watch(options.sandboxWorkspaceStatus, (status) => {")
    status_block = panels[status_watch : status_watch + 700]
    assert "resetMySandboxes()" not in status_block
    assert "force: true" in status_block
    assert "if (!mySandboxesSnapshot.value) return;" in status_block


def test_why_multiple_hint_visible_on_desktop_too():
    """说明条在桌面必须常驻：折叠按钮是 md:hidden 的，若说明块写 v-else，桌面两端都不渲染。"""
    modal = MODAL.read_text(encoding="utf-8")
    assert ":class=\"hintOpen ? 'flex' : 'hidden md:flex'\"" in modal
    hint_index = modal.index("为什么会有多台：桌面常驻")
    block = modal[hint_index : hint_index + 900]
    # 只看属性位置（注释里提到过 v-else 是允许的）
    assert "\n            v-else" not in block, (
        "说明块不能再用 v-else 挂在 md:hidden 的折叠按钮上"
    )


def test_entry_is_full_width_row_not_crammed_into_policy_line():
    """入口不能塞在「Sandbox 策略」行里。

    实机踩过：浮层实宽只有 288px，`docker（Docker 容器）` + 胶囊入口同排会把
    「Sandbox 策略」挤成两行。现在入口是沙箱块底部的一整行，策略行只留徽章（可截断）。
    """
    src = CHAT_INPUT.read_text(encoding="utf-8")
    entry = src.index('data-testid="my-sandboxes-entry"')
    row = src[entry : entry + 900]
    assert 'class="mt-1 flex w-full items-center justify-center gap-1' in row, "入口应为整行按钮"
    block = src[src.index('data-tour="sandbox-block"'):entry]
    assert "whitespace-nowrap" in block, "策略行左侧不允许折行"
    assert "max-w-[116px]" in block and "truncate" in block, "策略徽章必须可截断"


def test_mobile_safe_area_and_state_labels():
    """iOS 主屏下底栏/批量条必须让出 Home 指示条；过渡态不能一律叫「启动中」。"""
    modal = MODAL.read_text(encoding="utf-8")
    assert modal.count("env(safe-area-inset-bottom)") >= 3, "底栏、批量条、底部说明都要留安全区"
    assert "h-[100dvh]" in modal
    assert 'if (raw === "terminating") return "终止中";' in modal
    assert 'if (raw === "unknown") return "状态未知";' in modal


def test_selection_cleared_when_switching_filter():
    """切筛选要清勾选，否则会出现「已选 3 台、列表里只看得见 1 台」。"""
    modal = MODAL.read_text(encoding="utf-8")
    assert "const selectFilter = (key: FilterKey) => {" in modal
    assert "if (filter.value !== key) clearSelection();" in modal
    assert modal.count("@click=\"selectFilter(tab.key)\"") == 2
    # 重开弹层时说明条收回一行
    assert "hintOpen.value = false;" in modal


def test_actions_declare_current_instance_for_server_side_guard():
    composable = COMPOSABLE.read_text(encoding="utf-8")
    assert "current_instance_id: init.currentInstanceId" in composable
    assert "上一次操作还在进行中，请稍候" in composable
    # 请求序号：旧响应不得覆盖新快照
    assert "const seq = ++fetchSeq;" in composable
    assert "if (seq !== fetchSeq) return snapshot.value;" in composable


def test_permission_denied_is_humanized():
    """权限层拒绝时不能把英文 API 报错原样甩给普通用户。"""
    composable = COMPOSABLE.read_text(encoding="utf-8")
    assert "if (status === 403)" in composable
    assert "当前账号没有沙箱管理权限，请联系管理员开通" in composable
    assert 'notify(error.value, "warning")' in composable
