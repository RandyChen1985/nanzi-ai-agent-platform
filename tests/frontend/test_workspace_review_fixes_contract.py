"""工作空间全链路 Review 前端修复回归契约。

锁死本轮发现并修复的 P0 / P1 / P2 前端关键不变量：
- P0-2: 抽屉与管理页点击 `.trash` 行菜单「清空回收站」优先使用被点击条目地址，绝不误清管理员个人回收站
- P1-7: 抽屉移动端长按菜单兼容伪造坐标事件且清理 longPressTimer
- P1-8: WorkspaceFilePicker 搜索打断慢目录加载时复位 dirLoading；搜索态下点击目录不走 spaceListMode
- P1-9: 抽屉类型筛选 / 含子目录搜索激活时，fetchDirectory(preserveSearch) 同步重跑 fetchRecursiveSearch
- P1-10: WorkspaceDirectorySaveDialog 目录加载失败时提供「重试」「返回根目录」防死锁
- P1-11: 抽屉团队上传防重入占锁、卸载 abort、重名 stored_name 提示；移动端滚动锁走引用计数 composable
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
    # 行 / 卡片 / 列表三处模板都必须把被点击的条目透传进来
    assert manage.count('@empty-trash="askEmptyTrash(item)"') == 3


def test_drawer_mobile_long_press_scroll_lock_and_team_upload_guards():
    drawer = _read("frontend/src/components/embed/WorkspaceBrowserDrawer.vue")
    assert "if (typeof event.preventDefault === 'function') event.preventDefault()" in drawer
    assert "const anchorX = touch.clientX" in drawer
    assert "if (longPressTimer.value) {" in drawer
    unmount_block = drawer.split("onUnmounted(() => {", 1)[1].split("\n})", 1)[0]
    assert "clearTimeout(longPressTimer.value)" in unmount_block
    assert "teamDirRequestSeq += 1" in unmount_block
    assert "teamUploadAbort?.abort()" in drawer
    # 移动端滚动锁改用引用计数 composable（同时锁 html/body），开关/旋转/卸载自动恢复
    assert "import { useBodyScrollLock } from '@/composables/useBodyScrollLock'" in drawer
    assert "const mobileScrollLocked = computed(() => Boolean(modelValue.value) && isMobile.value)" in drawer
    assert "useBodyScrollLock(mobileScrollLocked, { lockDocumentElement: true })" in drawer
    assert "setMobileBodyScrollLock" not in drawer
    lock = _read("frontend/src/composables/useBodyScrollLock.ts")
    assert "let activeDocumentLocks = 0" in lock
    assert "lockDocumentElement?: boolean" in lock
    # 递归搜索与类型筛选刷新联动
    assert "if (options?.preserveSearch && isRecursiveListingActive.value)" in drawer
    # 移动端长按松手防合成 mousedown/click 误关菜单/跳转（一次性消费 + 同冒泡事件去重，不吞后续真实点击）
    assert "let suppressNextClickUntil = 0" in drawer
    assert "let suppressedClickEvent: Event | null = null" in drawer
    assert "const shouldSuppressSyntheticClick = (event?: MouseEvent): boolean => {" in drawer
    assert "if (shouldSuppressSyntheticClick(event)) return" in drawer
    assert "if (event?.cancelable) event.preventDefault()" in drawer
    assert '@touchend="handleTouchEnd($event)"' in drawer
    assert drawer.count('@click="onItemRowClick(item, $event)"') == 2
    # 团队上传防重入、取消检查与重名提示
    assert "if (teamUploading.value) {" in drawer
    assert "const loaded = await loadTeamDir(rebuilt)" in drawer
    assert "res.data?.data?.stored_name" in drawer
    # 卸载 abort 后不再刷新团队目录或弹跨页 toast
    assert "let drawerUnmounted = false" in drawer
    assert "if (!drawerUnmounted && succeeded > 0 && uploadTarget && activeTeamTarget.value === uploadTarget) {" in drawer
    assert "if (drawerUnmounted || !uploadTarget) return" in drawer
    assert "if (!target || drawerUnmounted) return false" in drawer
    # 团队回收站隐藏历史版本与复制到我的目录
    assert '<template v-if="!teamMenu.item.is_dir && !isTeamTrashView">' in drawer
    # WorkspaceManage：全目录搜索态刷新时不得拿 items.value 误清子目录已展开的缩略图，
    # 且切目录清理必须在重置 searchAll / recursiveItems 之后执行
    manage = _read("frontend/src/views/WorkspaceManage.vue")
    prune_marker = 'if (thumbForced.value.size > 0 && !(options.preserveSearch && searchMode.value === "all"))'
    reset_marker = "if (!options.preserveSearch) {"
    assert prune_marker in manage
    assert manage.index(reset_marker) < manage.index(prune_marker)
    assert "const presentPaths = new Set(sourceItems.value.map((entry) => entry.path))" in manage
    assert "const presentPaths = new Set(recursiveItems.value.map((entry) => entry.path))" in manage


def test_picker_save_dialog_and_grant_drawer_stability_guards():
    picker = _read("frontend/src/components/embed/WorkspaceFilePicker.vue")
    run_search = picker.split("const runSearch = async (query: string) => {", 1)[1].split(
        "watch(keyword, (value) => {", 1
    )[0]
    assert "dirLoading.value = false;" in run_search
    assert "items.value = [];" in run_search
    assert "if (spaceListMode.value && !isSearching.value) {" in picker
    assert "if (seq !== spaceListSeq || isSearching.value) return;" in picker
    assert "enterDir(row, { resetBreadcrumbs: isSearching.value });" in picker
    assert "row.teamEntry || (spaceListMode && !isSearching)" in picker
    assert "spaceListMode && !isSearching && row.permission" in picker
    watch_block = picker.split("watch(keyword, (value) => {", 1)[1].split("\n})", 1)[0]
    # 搜索打断慢目录加载后，清空搜索词必须重新加载未缓存目录 / 根目录，避免误显示空目录
    assert "!dirCache.has(crumb.path)" in watch_block
    assert "void loadDir(crumb.path);" in watch_block
    assert "!dirCache.has(\"\")" in watch_block
    assert "void loadRoot();" in watch_block
    # 输入搜索词时作废在途搜索/目录请求并清空旧条目，避免防抖窗口回填或误点旧文件
    assert "searchSeq += 1;" in watch_block
    assert "pickerLoadSeq += 1;" in watch_block
    assert "dirLoading.value = false;" in watch_block
    assert "items.value = [];" in watch_block

    dialog = _read("frontend/src/components/embed/WorkspaceDirectorySaveDialog.vue")
    assert ">重试</button>" in dialog
    assert ">返回根目录</button>" in dialog
    assert "const retryLoadDirectory = () => {" in dialog
    retry_block = dialog.split("const retryLoadDirectory = () => {", 1)[1].split(
        "const returnToRootDirectory = () => {", 1
    )[0]
    assert "activeRootKey.value !== 'mine'" in retry_block
    assert "const failed = lastFailedTarget.value" in retry_block
    assert "void loadDirectory(failed.path, failed.root || userWorkspaceRoot.value || undefined)" in retry_block
    assert "const lastFailedTarget = ref<{ path: string; root?: string } | null>(null)" in dialog
    assert "const returnToRootDirectory = () => {" in dialog
    assert "const nameErrorMessage = ref('')" in dialog

    grant_drawer = _read("frontend/src/components/workspace/TeamSpaceGrantDrawer.vue")
    unmount = grant_drawer.split("onBeforeUnmount(() => {", 1)[1].split("})", 1)[0]
    assert "resetOwnerPicker()" in unmount
    assert "reloadSeq += 1" in unmount
    assert "candidateRequestId += 1" in unmount
    assert "if (props.open && !isUnmounted) await loadCandidates('')" in grant_drawer
    assert "if (seq !== reloadSeq) return\n    if (isUnmounted) return" in grant_drawer
    save_block = grant_drawer.split("async function save() {", 1)[1].split("\n}\n", 1)[0]
    assert save_block.count("if (isUnmounted) return") >= 2
    close_block = grant_drawer.split("async function requestClose() {", 1)[1].split("\n}\n", 1)[0]
    assert "if (isUnmounted) return" in close_block


def test_manage_single_dotfile_drop_and_share_index_seq():
    manage = _read("frontend/src/views/WorkspaceManage.vue")
    assert "if (prefix && isHiddenPath(relative))" in manage
    assert "let shareIndexSeq = 0" in manage
    assert "presentPaths.has(p)" in manage
    # 管理员浏览未授权团队空间时 team_space_id 为空：必须同时认 my_permission 并按路径兜底空间根
    assert "const isTeamSpaceEntry = (item: FsItem) =>" in manage
    assert "const teamRootPathFromItem = (item: FsItem): string => {" in manage
    assert "const teamEntries = movable.filter((entry) => isTeamSpaceEntry(entry))" in manage
    assert "const roots = new Set(teamEntries.map((entry) => teamMoveRestrictRoot([entry]) || \"\"))" in manage
    # 清空回收站目标判定必须确认 Event.path 是字符串（旧 Chromium Event 带 path 数组）
    assert 'typeof (targetItem as FsItem).path === "string"' in manage
