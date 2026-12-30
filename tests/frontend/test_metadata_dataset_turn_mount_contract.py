"""Contract: 元数据集本轮挂载在聊天与调试入口保持一致。"""

from pathlib import Path

import pytest


pytestmark = pytest.mark.no_infrastructure


ROOT = Path(__file__).resolve().parents[2]


def _source(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_dataset_mount_composable_exposes_turn_selection_controls():
    source = _source("frontend/src/composables/useDatasetMount.ts")
    assert "activeMetadataDatasetIds" in source
    assert "syncActiveMetadataDatasetsFromInput" in source
    assert "toggleMetadataDatasetActive" in source
    assert "clearActiveMetadataDatasets" in source


def test_chat_input_renders_metadata_dataset_chip():
    source = _source("frontend/src/components/embed/ChatInput.vue")
    assert "metadata_dataset" in source
    assert "ChartBarIcon" in source
    assert "数据集" in source


def test_dataset_capability_menu_exposes_card_mount_dropdown():
    source = _source("frontend/src/components/chatbi/DatasetCapabilityMenu.vue")
    assert "仅本次" in source
    assert "本会话默认" in source
    assert "resolveDatasetIdForGroup" in source
    assert "toggle-metadata-dataset" in source
    assert "pin-metadata-dataset" in source


def test_dataset_portal_drawer_forwards_mount_events_without_top_block():
    source = _source("frontend/src/components/chatbi/DatasetPortalDrawer.vue")
    assert "本轮限定数据集" not in source
    assert "将勾选固定到会话" not in source
    assert "pin-metadata-dataset" in source
    assert "unpin-metadata-dataset" in source


def test_embed_chat_sends_turn_metadata_datasets_and_persists_pins():
    source = _source("frontend/src/views/EmbedChat.vue")
    send_source = _source("frontend/src/composables/embed/useEmbedSendMessage.ts")
    resource_scope = _source("frontend/src/composables/embed/useEmbedResourceScope.ts")
    assert "useEmbedSendMessage(" in source
    assert "metadata_dataset_ids" in send_source
    assert "useDatasetMount" in source
    assert "syncActiveMetadataDatasetsFromInput" in source
    assert "pinMetadataDatasetToSession" in source
    assert "unpinMetadataDatasetFromSession" in source
    assert "persistResourceScope" in resource_scope
    assert "const turnMetadataDatasetIds = [...options.activeMetadataDatasetIds.value]" in send_source
    # 顺序断言必须限定在发送流程内：文件里别处（身份切换重置）也会清空 uploadedFiles，
    # 用全文件 index 比较会被那个更早的位置带偏。
    send_start = send_source.index("const sendMessageInternal = async")
    send_body = send_source[send_start:send_source.index("const sendSandboxHealthReport", send_start)]
    assert send_body.index("const turnMetadataDatasetIds = [...options.activeMetadataDatasetIds.value]") < send_body.index(
        "options.chatInputRef.value.uploadedFiles = []"
    )
    assert "body.metadata_dataset_ids = turnMetadataDatasetIds" in send_source


def test_agent_debug_sends_turn_metadata_datasets_and_persists_pins():
    source = _source("frontend/src/views/AgentDebug.vue")
    assert "metadata_dataset_ids" in source
    assert "useDatasetMount" in source
    assert "syncActiveMetadataDatasetsFromInput" in source
    assert "pinMetadataDatasetToSession" in source
    assert "unpinMetadataDatasetFromSession" in source
    assert "const turnMetadataDatasetIds = [...activeMetadataDatasetIds.value]" in source
    assert source.index("const turnMetadataDatasetIds = [...activeMetadataDatasetIds.value]") < source.index("chatInputRef.value.uploadedFiles = []")
    assert "requestBody.metadata_dataset_ids = turnMetadataDatasetIds" in source
