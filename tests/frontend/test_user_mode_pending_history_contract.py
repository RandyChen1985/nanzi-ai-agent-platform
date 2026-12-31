"""契约：用户模式侧栏也要显示「首轮尚未落库」的会话。

EmbedChat 自己的历史侧栏早就有临时占位（见 test_embed_pending_history_item_contract），
但用户模式侧栏在宿主页面、和挂件隔着 iframe：它只收到 CONVERSATION_ACTIVE 的会话 ID，
拿不到挂件里的首条提问，所以首轮运行期间一直空着，长回复甚至要等到结束才出现。

这里钉住跨 iframe 的补位链路，任何一环丢了占位就再次消失：

1. 挂件在新会话发出首条消息时用 CONVERSATION_PENDING 上报 id + 标题；
2. Chat.vue 只认自己 iframe 的消息，再转发成窗口事件 nanzi:conversation-pending；
3. 侧栏记住种子、合并进展示列表，并隐藏占位项的置顶 / 分享 / 删除菜单。

注意第 1 步的时机：不能依赖挂件自己的历史侧栏加载。用户模式下挂件侧栏默认关闭，
`historyLoadedOnce` 一直是 false，基于它的 pendingHistoryItem 永远为 null，就发不出上报。
改用「会话本地已知为空」+ 首条消息，库中此刻必然还没有这一轮。
"""
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]


def _source(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_embed_reports_pending_history_title_to_host() -> None:
    send = _source("frontend/src/composables/embed/useEmbedSendMessage.ts")
    embed = _source("frontend/src/views/EmbedChat.vue")
    # 不能退回到「挂件历史列表已加载」这个在用户模式下不成立的前提
    assert "watch(pendingHistoryItem" not in embed
    assert "isKnownEmptyConversation: (cid) => isKnownEmptyConversation(cid)" in embed
    # 首条消息入列时立即上报，携带会话 id 与提问原文
    assert "isKnownEmptyConversation(turnConversationId)" in send
    start = send.index("const pendingConversationId")
    block = send[
        start : send.index("options.messages.value.push(", start)
    ]
    assert "pendingConversationId" in block
    assert "isKnownEmptyConversation(turnConversationId)" in block
    report = send[
        send.index("if (pendingConversationId)") : send.index(
            "options.isProcessing.value = true;",
            send.index("if (pendingConversationId)"),
        )
    ]
    assert 'type: "CONVERSATION_PENDING"' in report
    assert "conversation_id: pendingConversationId" in report
    assert "title: messageContent" in report


def test_host_forwards_pending_event_only_from_its_iframe() -> None:
    source = _source("frontend/src/views/Chat.vue")
    # 事件处理开头已校验 event.source / origin，这里确认新分支位于该处理函数内
    assert "if (!frame || event.source !== frame) return;" in source
    assert "if (event.origin !== window.location.origin) return;" in source
    assert "data.type === 'CONVERSATION_PENDING'" in source
    assert "nanzi:conversation-pending" in source
    assert "conversationId: String(data.conversation_id" in source
    assert "title: String(data.title" in source


def test_user_mode_sidebar_merges_pending_seed_and_hides_actions() -> None:
    source = _source("frontend/src/components/layout/UserModeSidebar.vue")
    assert "mergePendingConversationHistory" in source
    assert "window.addEventListener(\"nanzi:conversation-pending\", onConversationPending)" in source
    assert "window.removeEventListener(\"nanzi:conversation-pending\", onConversationPending)" in source
    assert "displayedTasks" in source
    assert "for (const item of displayedTasks.value)" in source
    # 占位项没有 trace_id：操作菜单按钮必须隐藏，toggle 也要挡住
    assert 'v-if="!item.is_pending"' in source
    assert "if (item.is_pending) return" in source
    # 已落库后种子要被清掉，不能让旧占位反复出现
    assert "dropResolvedPendingConversations()" in source


def test_pending_seed_merge_gates_live_in_shared_pure_function() -> None:
    source = _source("frontend/src/composables/chat/useChatHistoryGroups.ts")
    assert "export const mergePendingConversationHistory" in source
    block = source[
        source.index("export const mergePendingConversationHistory") : source.index(
            "export interface PinnedConversationSnapshot"
        )
    ]
    assert "historyLoaded: options.historyLoaded" in block
    assert "keyword: options.keyword" in block
    assert "isDefaultFilters: options.isDefaultFilters" in block
