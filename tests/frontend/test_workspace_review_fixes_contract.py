"""工作空间全链路 Review 前端修复回归契约。

锁死本轮发现并修复的 P0 / P1 / P2 前端关键不变量：
- P0-2: 抽屉与管理页点击 `.trash` 行菜单「清空回收站」优先使用被点击条目地址，绝不误清管理员个人回收站
- P1-7: 抽屉移动端长按菜单兼容伪造坐标事件且清理 longPressTimer
- P1-8: WorkspaceFilePicker 搜索打断慢目录加载时复位 dirLoading；搜索态下点击目录不走 spaceListMode
- P1-9: 抽屉类型筛选 / 含子目录搜索激活时，fetchDirectory(preserveSearch) 同步重跑 fetchRecursiveSearch
- P1-10: WorkspaceDirectorySaveDialog 目录加载失败时提供「重试」「返回根目录」防死锁
- P1-11: 抽屉团队上传防重入占锁、卸载 abort、重名 stored_name 提示；移动端滚动解锁不受 !isMobile 拦截
- P1-12: 管理页单文件拖拽不拦点文件、管理员全目录搜索移动团队文件按 team_space_id 反查空间根
- P2: TeamSpaceGrantDrawer 卸载清 ownerSearchTimer；抽屉团队回收站隐藏历史版本与复制到我的目录
"""
from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_empty_trash_preserves_clicked_trash_target():
    drawer = _read("frontend/src/components/embed/WorkspaceBrowserDrawer.vue")
    assert "const emptyTrashTargetPath = ref('')" in drawer
    assert "confirmEmptyTrash(item?.path)" in drawer
    assert "const trashRoot = emptyTrashTargetPath.value || activeTrashRootPath.value" in drawer

    manage = _read("frontend/src/views/WorkspaceManage.vue")
    assert 'if (currentRef.value.startsWith("user/"))' in manage
    assert "const askEmptyTrash = (targetItem?: FsItem | Event) => {" in manage
    assert '@empty-trash="askEmptyTrash(item)"' in manage
    assert "askEmptyTrash(item)" in manage


def test_drawer_mobile_long_press_scroll_lock_and_team_upload_guards():
    drawer = _read("frontend/src/components/embed/WorkspaceBrowserDrawer.vue")
    assert "if (typeof event.preventDefault === 'function') event.preventDefault()" in drawer
    assert "const anchorX = touch.clientX" in drawer
    assert "if (longPressTimer.value) {" in drawer
    assert "teamUploadAbort?.abort()" in drawer
    # 滚动解锁绝不能被 !isMobile 拦截
    assert "if (locked && !isMobile.value) return" in drawer
    assert "if (wasMobile && !isMobile.value) {" in drawer
    # 递归搜索与类型筛选刷新联动
    assert "if (options?.preserveSearch && isRecursiveListingActive.value)" in drawer
    # 移动端长按松手防合成 mousedown/click 误关菜单/跳转
    assert "let suppressNextClickUntil = 0" in drawer
    assert "if (Date.now() < suppressNextClickUntil) return" in drawer
    assert "if (event?.cancelable) event.preventDefault()" in drawer
    assert '@touchend="handleTouchEnd($event)"' in drawer
    # 团队上传防重入、取消检查与重名提示
    assert "if (teamUploading.value) {" in drawer
    assert "const loaded = await loadTeamDir(rebuilt)" in drawer
    assert "res.data?.data?.stored_name" in drawer
    # 团队回收站隐藏历史版本与复制到我的目录
    assert '<template v-if="!teamMenu.item.is_dir && !isTeamTrashView">' in drawer


def test_picker_save_dialog_and_grant_drawer_stability_guards():
    picker = _read("frontend/src/components/embed/WorkspaceFilePicker.vue")
    run_search = picker.split("const runSearch = async (query: string) => {", 1)[1].split(
        "const currentDirItems =", 1
    )[0]
    assert "dirLoading.value = false;" in run_search
    assert "if (spaceListMode.value && !isSearching.value) {" in picker
    assert "enterDir(row, { resetBreadcrumbs: isSearching.value });" in picker
    assert "row.teamEntry || (spaceListMode && !isSearching)" in picker
    assert "spaceListMode && !isSearching && row.permission" in picker

    dialog = _read("frontend/src/components/embed/WorkspaceDirectorySaveDialog.vue")
    assert ">重试</button>" in dialog
    assert ">返回根目录</button>" in dialog
    assert "const retryLoadDirectory = () => {" in dialog
    retry_block = dialog.split("const retryLoadDirectory = () => {", 1)[1].split(
        "const returnToRootDirectory = () => {", 1
    )[0]
    assert "activeRootKey.value !== 'mine'" in retry_block
    assert "const returnToRootDirectory = () => {" in dialog
    assert "const nameErrorMessage = ref('')" in dialog

    grant_drawer = _read("frontend/src/components/workspace/TeamSpaceGrantDrawer.vue")
    unmount = grant_drawer.split("onBeforeUnmount(() => {", 1)[1].split("})", 1)[0]
    assert "resetOwnerPicker()" in unmount
    assert "if (props.open && !isUnmounted) await loadCandidates('')" in grant_drawer


def test_manage_single_dotfile_drop_and_share_index_seq():
    manage = _read("frontend/src/views/WorkspaceManage.vue")
    assert "if (prefix && isHiddenPath(relative))" in manage
    assert "let shareIndexSeq = 0" in manage
    assert "presentPaths.has(p)" in manage
    assert "const teamIds = new Set(movable.map((entry) => entry.team_space_id || \"\"))" in manage
