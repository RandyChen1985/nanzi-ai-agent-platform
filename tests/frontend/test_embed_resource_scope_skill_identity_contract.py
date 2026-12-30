"""EmbedChat 资源范围弹窗：技能必须按 scope + id 复合身份匹配，避免历史缺 scope 串选。"""

from pathlib import Path

pytestmark = __import__("pytest").mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
EMBED_CHAT = ROOT / "frontend/src/views/EmbedChat.vue"
RESOURCE_SCOPE_COMPOSABLE = ROOT / "frontend/src/composables/embed/useEmbedResourceScope.ts"


def test_embed_chat_scope_matching_uses_skill_scope_identity_key():
    assert "useEmbedResourceScope" in EMBED_CHAT.read_text(encoding="utf-8")
    source = RESOURCE_SCOPE_COMPOSABLE.read_text(encoding="utf-8")

    assert 'import { skillScopeIdentityKey } from "@/utils/skillFlowBadges"' in source
    assert "skillScopeIdentityKey(item?.scope" in source
    for marker in (
        "const resourceScopeEntryKey = (",
        "const resourceScopeEntriesMatch = (",
        "const resourceEntryMatchesOption = (",
    ):
        start = source.index(marker)
        block = source[start : start + 1200]
        assert "skillScopeIdentityKey" in block, marker


def test_remap_scope_selections_carries_matched_scope_back():
    source = RESOURCE_SCOPE_COMPOSABLE.read_text(encoding="utf-8")
    start = source.index("const remapScopeSelections =")
    block = source[start : source.index("const syncResourceScopeDraftStrings", start)]
    assert "scope: matched.scope" in block
