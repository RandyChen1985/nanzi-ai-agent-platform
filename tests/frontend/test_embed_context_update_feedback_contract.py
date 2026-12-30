"""UPDATE_CONTEXT / SYNC_STATE 的更新回执与调试台反馈契约。

调试台曾经只打印一行 `TX: UPDATE_CONTEXT`，组件端是否收到、哪些字段被身份过滤静默
剔除都不可见，用户点击后「感觉没生效」。这里锁定：

* 合并逻辑集中在纯函数模块，并由组件把 appliedKeys / ignoredKeys 返回给桥接层；
* 桥接层对 UPDATE_CONTEXT / SYNC_STATE 都回发 `CONTEXT_UPDATED` 回执（非法 payload 也要回执）；
* 调试台处理回执，给出可见的生效/忽略/超时反馈与协议说明；
* 集成指南记录了新事件。

行为验证见 `tests/frontend/embed_business_context.mjs`。
"""

import shutil
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
EMBED_CHAT = ROOT / "frontend/src/views/EmbedChat.vue"
BRIDGE = ROOT / "frontend/src/composables/embed/useEmbedHostBridge.ts"
DEBUGGER = ROOT / "frontend/src/views/WidgetDebugger.vue"
CONTEXT_UTIL = ROOT / "frontend/src/utils/embedBusinessContext.ts"
GUIDE = ROOT / "docs/md/embed_integration_guide.md"
RUNNER = ROOT / "app/services/ai/runners/assistant_agent_runner.py"
COMMON = ROOT / "app/services/ai/executors/common.py"


def _src(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _run_node(script: str) -> str:
    proc = subprocess.run(
        ["node", "--experimental-strip-types", "--no-warnings", script],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return proc.stdout


@pytest.mark.skipif(shutil.which("node") is None, reason="需要 node 才能执行纯函数行为测试")
def test_business_context_merge_and_ack_via_node():
    assert "embed_business_context: all assertions passed" in _run_node(
        "tests/frontend/embed_business_context.mjs"
    )


def test_embedchat_returns_merge_summary_for_acknowledgement():
    src = _src(EMBED_CHAT)
    assert 'from "@/utils/embedBusinessContext"' in src
    # 旧的本地合并实现已迁出，避免两份规则漂移
    assert "const sanitizeBusinessValue =" not in src
    merge_start = src.index("const mergeBusinessContext = (rawContext: unknown) => {")
    merge_body = src[merge_start : src.index("// Network", merge_start)]
    assert "mergeEmbedBusinessContext(" in merge_body
    assert "appliedKeys" in merge_body
    assert "ignoredKeys" in merge_body
    assert "return {" in merge_body
    # 旧调用方（INIT_CONFIG / page_info）仍然走同一个入口
    assert "mergeBusinessContext(data.business_context)" in src
    assert "mergeBusinessContext(data.page_info)" in src


def test_host_bridge_acknowledges_both_context_commands():
    src = _src(BRIDGE)
    assert 'from "@/utils/embedBusinessContext"' in src
    assert "postMessageToHost(" in src
    helper_start = src.index("const applyHostBusinessContext = (")
    helper_body = src[helper_start : src.index("const handlePostMessage =", helper_start)]
    # 成功、payload 非法、合并异常三条路径都要回执
    assert helper_body.count("buildContextUpdatedAck(") == 3
    assert "onMergeBusinessContext(" in helper_body
    assert "invalid_payload" in helper_body
    assert "merge_failed" in helper_body
    # 两条下行命令都必须走同一个回执入口
    assert 'applyHostBusinessContext("SYNC_STATE", data.payload)' in src
    assert 'applyHostBusinessContext("UPDATE_CONTEXT", data.payload || data.context)' in src


def test_widget_debugger_surfaces_context_update_result():
    src = _src(DEBUGGER)
    assert "CONTEXT_UPDATED" in src
    assert "applied_keys" in src
    assert "ignored_keys" in src
    assert "contextFeedback" in src
    # 不能再只有一条 TX 日志：要有等待确认、超时兜底
    assert "等待组件确认" in src
    assert "未确认" in src
    # 明确说明身份字段被忽略、下一条消息才进入提示词
    assert "身份、权限、令牌类字段会被忽略" in src
    assert "下一条消息" in src
    # 解析失败与空对象/非对象要有明确提示
    assert "JSON 对象" in src


def test_embedding_guide_documents_context_updated_event():
    guide = _src(GUIDE)
    assert "`CONTEXT_UPDATED`" in guide
    assert "applied_keys" in guide
    assert "ignored_keys" in guide
    assert "invalid_payload" in guide
    assert "下一条消息" in guide


def test_native_agent_path_keeps_injected_runtime_context():
    """有工具的原生 Agent 路径不能丢掉历史里的 system 注入（业务上下文）。

    回归背景：AssembleStep 把 injected_context 作为 system 消息插入 history，
    归一化后位于 runtime_messages[0]；原生 Agent 传的是原始 system_content，
    输入又用 runtime_messages[1:] 跳过首条系统消息，导致调试台注入「生效」
    但模型完全看不到。必须改为从归一化后的 runtime_messages 取 system 内容。
    """
    runner = _src(RUNNER)
    common = _src(COMMON)

    assert "def resolve_native_system_content(" in common
    assert "native_system_content = resolve_native_system_content(" in runner
    assert "native_system_content = system_content" not in runner
    # 输入侧仍然跳过合并后的首条 system，避免重复发送
    assert "runtime_messages[1:]" in runner


def test_context_util_keeps_security_boundary_documented():
    util = _src(CONTEXT_UTIL)
    assert "AUTHENTICATED_IDENTITY_KEYS" in util or "RESERVED_KEYS" in util
    assert "trim().toLowerCase()" in util
    assert "sanitizeBusinessValue" in util
