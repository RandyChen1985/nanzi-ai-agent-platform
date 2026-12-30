"""Contract: 快捷指令栏数据门户/知识库/工作空间胶囊支持开合切换。"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EMBED = ROOT / "frontend" / "src" / "views" / "EmbedChat.vue"
DEBUG = ROOT / "frontend" / "src" / "views" / "AgentDebug.vue"


def _assert_portal_toggle(source: str, workspace_source: str | None = None):
    assert "isDatasetPortalSlashCommand" in source
    assert "isKnowledgePortalSlashCommand" in source
    assert "isWorkspaceSlashCommand" in source
    # 已打开则关闭
    assert "if (showPortalDrawer.value)" in source or "if (options.getShowPortalDrawer())" in source
    assert "closePortalDrawer()" in source
    assert "if (showKnowledgePortal.value)" in source or "if (options.getShowKnowledgePortal())" in source
    assert "closeKnowledgePortal()" in source
    # 工作空间胶囊改由 toggleWorkspaceDrawer 统一开合（已打开则关闭，否则打开）
    assert "toggleWorkspaceDrawer();" in source
    target = workspace_source if workspace_source is not None else source
    workspace_toggle = target.split("const toggleWorkspaceDrawer = () =>", 1)[1].split("};", 1)[0]
    assert "showWorkspaceDrawer.value = false" in workspace_toggle
    assert "openWorkspaceDrawer()" in workspace_toggle


def test_embed_chat_portal_shortcuts_toggle():
    embed_src = EMBED.read_text(encoding="utf-8")
    embed_slash = (ROOT / "frontend" / "src" / "composables" / "embed" / "useEmbedSlashCommands.ts").read_text(encoding="utf-8")
    embed_panels = (ROOT / "frontend" / "src" / "composables" / "embed" / "useEmbedSandboxPanels.ts").read_text(encoding="utf-8")
    assert "useEmbedSlashCommands(" in embed_src
    assert "useEmbedSandboxPanels(" in embed_src
    _assert_portal_toggle(embed_slash, embed_panels)


def test_agent_debug_portal_shortcuts_toggle():
    _assert_portal_toggle(DEBUG.read_text(encoding="utf-8"))
