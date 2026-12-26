"""知识库 RAGFlow 连接状态空态契约。

断连时页面此前还会渲染整块缓存工作台：左栏、统计、旧空态和新建入口都在，
用户很容易把旧数据当成当前结果。新的口径是：

- 只有 engineStatus=connected 才渲染原工作台；
- checking / disconnected 共用同一张空态（非业务空态，是连接故障空态）；
- stale 缓存响应也按 disconnected 处理，重试必须绕过 60 秒列表缓存。

原型：`prototypes/2026-12-26-knowledge-connection-failure.html`。
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
PAGE = ROOT / "frontend/src/views/KnowledgeBaseManagement.vue"
STATE = ROOT / "frontend/src/components/knowledge/KnowledgeConnectionState.vue"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _block(source: str, start: str, end: str) -> str:
    start_index = source.index(start)
    return source[start_index:source.index(end, start_index)]


def test_connection_state_is_rendered_only_when_engine_is_connected():
    page = _read(PAGE)

    assert "import KnowledgeConnectionState from '../components/knowledge/KnowledgeConnectionState.vue'" in page
    assert "const isEngineConnected = computed(() => engineStatus.value === 'connected')" in page
    assert '<KnowledgeConnectionState' in page
    assert 'v-if="!isEngineConnected"' in page
    assert '@retry="retryConnection"' in page

    # 原工作台整块门禁：断连时左栏、概览、筛选器和旧空态都不能再出现在 DOM 中
    assert re.search(
        r'<div\s+v-if="isEngineConnected"\s+'
        r'class="relative flex flex-col lg:flex-row min-h-\[calc\(100vh-16rem\)\] items-stretch',
        page,
    )
    # 手机端紧凑工具条同样不渲染；断连时改走独立的标题 + 状态条
    assert re.search(
        r'<div\s+v-if="isPhone && isEngineConnected"\s+'
        r'class="relative flex items-center gap-2 rounded-2xl border',
        page,
    )
    assert 'v-if="isPhone && !isEngineConnected"' in page

    # 页头业务操作和流程指引都不能在断连时空挂
    actions = _block(page, "操作区：窄屏一行图标", "<!-- 知识库 5 步全流程指引横幅 -->")
    assert 'v-if="isEngineConnected"' in actions
    assert 'v-if="isEngineConnected && showKnowledgeFlowGuide"' in page


def test_disconnected_page_no_longer_mounts_old_error_banner_or_cached_workbench_copy():
    page = _read(PAGE)

    for banned in (
        "RAGFlow 服务连通性故障",
        "知识库引擎当前未连接",
        "知识库引擎连接异常，当前展示的是上次成功获取的数据",
        "errorMessage && showErrorBanner",
        "showErrorBanner",
        "friendlyRagFlowError",
        "datasetsStale",
    ):
        assert banned not in page, banned


def test_stale_response_is_disconnected_and_retry_bypasses_the_list_cache():
    page = _read(PAGE)
    fetch = _block(page, "const fetchDatasets = async", "// 只读部门目录")

    match = re.search(
        r"if \(response\.data\?\.stale === true\) \{(?P<body>.*?)\n\s*\}",
        fetch,
        re.S,
    )
    assert match, "fetchDatasets 必须先识别 stale 缓存响应"
    stale_branch = match.group("body")
    assert "markEngineDisconnected(" in stale_branch
    assert "return" in stale_branch
    assert fetch.index("response.data?.stale === true") < fetch.index("datasets.value = apiData(response)")

    disconnect = _block(page, "const markEngineDisconnected =", "const retryConnection = async")
    assert "connectionAttempt += 1" in disconnect
    assert "engineStatus.value = 'disconnected'" in disconnect

    retry = _block(page, "const retryConnection = async", "const fetchDatasets = async")
    assert "await fetchDatasets(true)" in retry


def test_connection_state_component_has_loading_failure_and_recovery_actions():
    state = _read(STATE)

    for text in (
        "知识库暂时无法使用",
        "正在连接知识库引擎",
        "重新连接",
        "查看配置指引",
        "查看连接诊断",
        "复制诊断信息",
        "连接恢复前不显示上次成功获取的数据",
    ):
        assert text in state, text

    assert "type ConnectionStatus = 'checking' | 'disconnected'" in state
    assert "status: ConnectionStatus" in state
    assert "emit('retry')" in state
    assert "ragflowApiUrl" in state
    assert "apiKeyConfigured" in state
    assert "errorMessage" in state
    assert "navigator.clipboard.writeText" in state
    assert "aria-modal=\"true\"" in state
    assert "@media (prefers-reduced-motion: reduce)" in state
    assert "知识库、文档和检索暂不可用，请检查连接配置。" in state
    assert "请检查服务状态与连接配置" not in state

    for banned in ("新建知识库", "从 RAGFlow 同步", "还没有可见的知识库", "知识库概览"):
        assert banned not in state, banned


def test_connection_state_guide_has_accessible_close_and_focus_handling():
    state = _read(STATE)

    assert 'aria-labelledby="knowledge-connection-guide-title"' in state
    assert 'aria-label="关闭配置指引"' in state
    assert "document.addEventListener('keydown', onGuideKeydown)" in state
    assert "event.key === 'Escape'" in state
    assert "guideCloseButton.value?.focus({ preventScroll: true })" in state
    assert "trigger.focus({ preventScroll: true })" in state
    assert "statusHeading.value?.focus({ preventScroll: true })" in state
    assert "当前连接" in state
    assert "API Key" in state


def test_connected_refresh_keeps_workspace_and_ignores_stale_responses():
    """已连接后的刷新不应拆掉工作台，旧的并发响应也不能覆盖最新状态。"""
    page = _read(PAGE)
    fetch = _block(page, "const fetchDatasets = async", "// 只读部门目录")

    assert "let datasetRequestSeq = 0" in page
    assert "let connectionAttempt = 0" in page
    assert "const seq = ++datasetRequestSeq" in fetch
    assert "const attempt = ++connectionAttempt" in fetch
    # 下一行是关键：已确认连接时刷新只进 loading，不退到 checking 空态
    assert "if (engineStatus.value !== 'connected') engineStatus.value = 'checking'" in fetch
    assert fetch.count("seq !== datasetRequestSeq || attempt !== connectionAttempt") >= 2
    assert "if (seq === datasetRequestSeq) loading.value = false" in fetch
    assert "markEngineDisconnected(" in fetch

    # 不再用整页 checking 空态当刷新反馈，刷新按钮自己要有转圈与禁用态
    assert page.count(':disabled="loading"') >= 3
    assert page.count(":class=\"{ 'animate-spin': loading }\"") == 2


def test_library_list_stale_and_errors_switch_to_disconnected():
    """「全部知识库」走另一个列表数据源，也不能把 stale 快照当连接成功。"""
    page = _read(PAGE)
    block = _block(page, "const fetchLibraryList = async", "const onLibraryQueryInput")

    assert "const attempt = connectionAttempt" in block
    assert "if (seq !== libraryRequestSeq || attempt !== connectionAttempt) return" in block
    assert "response.data?.stale === true" in block
    assert block.index("response.data?.stale === true") < block.index("libraryRows.value = apiData(response)")
    assert "markEngineDisconnected(" in block
    stale = block.split("if (response.data?.stale === true) {", 1)[1].split("return", 1)[0]
    assert "libraryRows.value = []" in stale
    assert "libraryTotal.value = 0" in stale
    catch = block.split("catch (err) {", 1)[1].split("} finally", 1)[0]
    assert "markEngineDisconnected(" in catch
    assert "showToast(" in catch


def test_sync_failure_rechecks_connection_instead_of_only_toasting():
    """同步 POST 失败不直接判失联，但必须回拉列表验证连接；可识别的连接失败会进空态。"""
    page = _read(PAGE)
    block = _block(page, "const syncFromRagFlow = async", "const fetchRagFlowConfig")
    catch = block.split("catch (err) {", 1)[1].split("} finally", 1)[0]

    assert "extractError(err)" in catch
    assert "showToast(" in catch
    assert "await fetchDatasets(true)" in catch
    assert "errorMessage.value = extractError(err)" not in catch


def test_connection_loss_closes_business_overlays_outside_the_workspace_gate():
    """工作台外的业务弹层不能在断连后继续盖着空态（也避免重连后自己弹回来）。"""
    page = _read(PAGE)
    watcher = re.search(
        r"watch\(\s*isEngineConnected,\s*\(connected\) => \{(?P<body>.*?)\n\}\)",
        page,
        re.S,
    )
    assert watcher
    body = watcher.group("body")
    for state in (
        "showHelp.value = false",
        "showCreateModal.value = false",
        "showEditModal.value = false",
        "showDiscover.value = false",
        "showGlobalAudit.value = false",
        "showDocPreview.value = false",
        "showChunksModal.value = false",
        "showTransferOwnerModal.value = false",
        "showAddPermissionModal.value = false",
        "showEditPolicyDialog.value = false",
        "applyingDataset.value = null",
        "renamingDoc.value = null",
    ):
        assert state in body, state


def test_retry_success_moves_focus_into_restored_workspace():
    page = _read(PAGE)
    retry = _block(page, "const retryConnection = async", "const fetchDatasets = async")
    assert "await nextTick()" in retry
    assert "workspaceRoot.value?.focus({ preventScroll: true })" in retry
    assert 'ref="workspaceRoot"' in page
    assert 'aria-label="知识库工作台"' in page
    assert 'tabindex="-1"' in page

    # checking 空态换成 disconnected 空态后，刚挂载的组件也要把焦点落到新标题上
    state = _read(STATE)
    assert "immediate: true" in state


def test_copy_diagnostics_has_live_feedback_and_fallback_restores_focus():
    state = _read(STATE)
    assert ':inert="guideOpen"' in state
    assert 'aria-live="polite"' in state
    assert "copyNotice" in state
    assert "previousFocus" in state
    # 抽屉打开时 section 是 inert；live region 必须在它外面，否则读屏听不到复制反馈
    assert state.rfind("{{ copyNotice }}") > state.rfind("</section>")


def test_connected_refresh_does_not_claim_engine_is_disconnected():
    page = _read(PAGE)
    assert "const engineUnavailableNotice = (action: string) =>" in page
    assert "if (isKnowledgeEnabled.value && isEngineConnected.value && loading.value)" in page
    assert "return '知识库列表正在刷新，请稍候'" in page
    assert page.count("engineUnavailableNotice(") >= 10
    assert page.count("showToast('知识库引擎未连接，暂不能") == 0


def test_fetch_datasets_request_guard_probe_passes():
    """竞态保护要看真实执行：旧响应后到不能覆盖新连接状态，也不能提前关 loading。"""
    if not (ROOT / "frontend/node_modules").exists():
        pytest.skip("前端依赖未安装")
    proc = subprocess.run(
        ["node", "../tests/frontend/knowledge_connection_request_probe.cjs"],
        cwd=str(ROOT / "frontend"),
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


@pytest.fixture(scope="module")
def rendered_state() -> dict:
    if not (ROOT / "frontend/node_modules").exists():
        pytest.skip("前端依赖未安装")
    proc = subprocess.run(
        ["node", "../tests/frontend/knowledge_connection_state_ssr.cjs"],
        cwd=str(ROOT / "frontend"),
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return json.loads(proc.stdout)


def test_rendered_component_switches_between_checking_and_disconnected(rendered_state: dict):
    disconnected = rendered_state["disconnected"]
    checking = rendered_state["checking"]

    assert disconnected["hasFailureTitle"] is True
    assert disconnected["hasRetry"] is True
    assert disconnected["hasGuide"] is True
    assert disconnected["hasDiagnostics"] is True
    assert disconnected["hasDiagnosticError"] is True
    assert disconnected["hasApiUrl"] is True
    assert disconnected["hasAriaBusyFalse"] is True
    assert disconnected["hasCheckingTitle"] is False

    assert checking["hasCheckingTitle"] is True
    assert checking["hasCheckingRole"] is True
    assert checking["hasAriaBusyTrue"] is True
    assert checking["hasFailureTitle"] is False
    assert checking["hasRetry"] is False
    assert checking["hasGuide"] is False
    assert checking["hasDiagnostics"] is False
    assert checking["hasDiagnosticError"] is False
    assert checking["hasApiUrl"] is False
