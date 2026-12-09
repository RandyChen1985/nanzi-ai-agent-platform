from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "frontend/src/components/embed/WorkspaceBrowserDrawer.vue"


def test_workspace_browser_uses_semantic_icons_and_refresh_action():
    source = SOURCE.read_text(encoding="utf-8")

    assert "ArrowPathIcon" in source
    assert "XMarkIcon" in source
    assert '@click="refreshDirectory()"' in source
    assert ':disabled="loading"' in source


def test_workspace_browser_exposes_list_and_grid_modes_with_list_default():
    source = SOURCE.read_text(encoding="utf-8")

    assert "type ViewMode = 'list' | 'grid'" in source
    assert "const viewMode = ref<ViewMode>('list')" in source
    assert "切换到列表视图" in source
    assert "切换到文件夹视图" in source


def test_workspace_browser_grid_reuses_display_items_and_existing_interactions():
    source = SOURCE.read_text(encoding="utf-8")

    assert "viewMode === 'grid'" in source
    assert 'v-else class="flex-1 overflow-y-auto custom-scrollbar' in source
    assert 'v-for="item in paginatedDisplayItems"' in source
    assert '@dblclick="handleDoubleClick(item)"' in source
    assert '@contextmenu="handleItemContextMenu($event, item)"' in source
    assert "toggleMultiSelect(item)" in source


def _body(source: str, marker: str) -> str:
    """取 `const xxx = (` 起到首个行首 `}` 为止的函数体。"""
    return source.split(marker, 1)[1].split("\n}", 1)[0]


def test_unpreviewable_file_gets_a_toast_instead_of_silence():
    """双击 .zip / 字体 / 无扩展名文件不能毫无反应。

    历史行为：`handleDoubleClick` 里是 `if (canPreviewWorkspaceFile(item.name)) previewItem(item)`，
    不可预览时直接走出函数——界面一动不动，用户只能猜「是不是卡住 / 没点上」。
    工作空间页对同一动作会弹「该格式不支持预览，请下载后查看」，抽屉必须给同一句反馈。
    """
    source = SOURCE.read_text(encoding="utf-8")

    # 旧分支：可预览才调 previewItem，不可预览静默返回
    assert "if (canPreviewWorkspaceFile(item.name)) {\n    previewItem(item)\n  }\n}" not in source

    # 双击入口一律交给 previewItem（内部判定 + 提示），不再自己短路
    dbl = _body(source, "const handleDoubleClick = (")
    assert "fetchDirectory(item.path)" in dbl
    assert "previewItem(item)" in dbl
    assert "canPreviewWorkspaceFile" not in dbl

    # 提示收敛在一个函数里，两条入口（个人 tab 双击 / 团队 tab 单击）共用
    notify = _body(source, "const notifyUnpreviewable = (")
    assert "showToast(UNPREVIEWABLE_HINT, 'warning')" in notify
    assert "const UNPREVIEWABLE_HINT = '该格式不支持预览，请下载后查看'" in source

    preview = _body(source, "const previewItem = (")
    assert "if (!canPreviewWorkspaceFile(displayName)) {\n    notifyUnpreviewable()" in preview

    team = _body(source, "const teamOpenItem = (")
    assert "notifyUnpreviewable()" in team


def test_unpreviewable_hint_matches_the_workspace_page():
    """抽屉与工作空间页对同一件事说同一句话，改一处忘另一处会让人以为是两个问题。"""
    drawer = SOURCE.read_text(encoding="utf-8")
    page = (ROOT / "frontend/src/views/WorkspaceManage.vue").read_text(encoding="utf-8")

    assert "该格式不支持预览，请下载后查看" in page
    assert "该格式不支持预览，请下载后查看" in drawer
    # 旧文案（把「类型」说成不支持，也没告诉用户怎么办）不许残留
    assert "不支持预览该类型的文件" not in drawer
