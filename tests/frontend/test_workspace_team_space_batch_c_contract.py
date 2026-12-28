"""批次 C 前端工作空间、团队空间、抽屉、弹窗与画布二次复审修复契约。

覆盖全部 11 项回归与遗留修复点：
1. WorkspaceFilePicker 元数据缓存与展示分离、竞态复位、停用空间计数过滤；
2. WorkspaceBrowserDrawer 回收站对齐他人与团队 `.trash`；
3. WorkspaceBrowserDrawer 团队上传取消计数与 input 立即复位、超限预检；
4. TeamSpaceGrantDrawer 1 字符搜索保留部门/角色、owner 搜索 catch 竞态检查；
5. generatedFilePreview 与 workspaceFilePreview 文本透传、stale 守卫与 detail 还原；
6. WorkspaceDirectorySaveDialog 5 项改造（loadSeq、writable、excludePaths、restrictHint、allowTeamSpaces+Esc）及 WorkspaceManage 对接；
7. WorkspaceBrowserDrawer 团队 path 形态兜底、GrantDrawer 全量 props/events、停用空间收敛、递归搜索序号、isTeamEntryPath、openRecentFile、上传 watcher、团队 .trash 菜单、提交锁；
8. TeamSpaceTree 停用态与 invalidateSpaceChildren + WorkspaceManage 停用拦截、URL 同步、stale 守卫、右键 grant-directory、doneTasks watcher；
9. ConfirmHost + ShareFileDialog + WorkspaceManage 全局 Esc 穿透修复；
10. ChatCanvas + EmbedChat + AgentDebug 透传 userWorkspaceRoot、inferDataBaseDir 团队判定与非假值判断；
11. FileVersionDrawer & TeamSpaceInfoDialog 并发序号、确认前冻结目标、Esc 关闭、无主区分与逐条 scope 权限展示。
"""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.no_infrastructure


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_picker_separates_root_metadata_cache_and_filters_disabled_spaces():
    src = _read("frontend/src/components/embed/WorkspaceFilePicker.vue")
    assert "const enabledTeamSpaces = computed(" in src
    assert "space.status !== 0" in src

    load_root = src.split("const loadRoot = async () => {", 1)[1].split("const loadDir =", 1)[0]
    # 元数据写缓存必须在展示守卫之前
    assert load_root.index('dirCache.set("", rootVisibleItems)') < load_root.index(
        "if (inRootView && (seq === rootLoadSeq || navSeq === pickerLoadSeq))"
    )

    go_crumb = src.split("const goToCrumb = (index: number) => {", 1)[1].split("const runSearch =", 1)[0]
    assert "pickerLoadSeq += 1;" in go_crumb
    assert "searchSeq += 1;" in go_crumb
    assert "loading.value = rootLoading.value && !dirCache.has(\"\");" in go_crumb

    watch_kw = src.split("watch(keyword, (value) => {", 1)[1].split("const handleReset =", 1)[0]
    assert "loading.value = false;" in watch_kw


def test_drawer_trash_uses_shared_extract_and_root_entry_helpers():
    src = _read("frontend/src/components/embed/WorkspaceBrowserDrawer.vue")
    assert "isTrashRootEntry" in src
    assert "const isTrashPath = (path: string) => Boolean(extractTrashRootPath(path))" in src
    assert "isTrashRootEntry(item, userWorkspaceRoot.value)" in src

    empty_fn = src.split("const submitEmptyTrash = async () => {", 1)[1].split(
        "const isSystemProtectedDir =", 1
    )[0]
    assert "const trashRoot = emptyTrashTargetPath.value || activeTrashRootPath.value" in empty_fn
    assert "isTrashView.value" in empty_fn and "trashRoot || trashDirPath.value" in empty_fn


def test_drawer_team_upload_tracks_succeeded_canceled_resets_input_and_checks_limit():
    src = _read("frontend/src/components/embed/WorkspaceBrowserDrawer.vue")
    fn = src.split("const onTeamUploadPicked = async (event: Event) => {", 1)[1].split(
        "const teamCreateDialog =", 1
    )[0]
    assert fn.index("input.value = ''") < fn.index("if (!rawFiles.length) return")
    assert "uploadMaxBytes.value > 0" in fn
    assert "let succeeded = 0" in fn
    assert "succeeded += 1" in fn
    assert "const canceledCount = Math.max(canceled, files.length - succeeded - failed)" in fn
    assert "已上传 ${files.length} 个文件" not in fn


def test_grant_drawer_keeps_depts_roles_on_short_keyword_and_guards_owner_catch():
    src = _read("frontend/src/components/workspace/TeamSpaceGrantDrawer.vue")
    assert "candidates.value = { ...candidates.value, users: [] }" in src

    owner_fn = src.split("async function searchOwnerCandidates(keyword: string)", 1)[1].split(
        "async function assignOwner(", 1
    )[0]
    catch_block = owner_fn.split("} catch {", 1)[1]
    assert "if (props.spaceId !== spaceId || ownerKeyword.value.trim() !== keyword) return" in catch_block


def test_preview_helpers_preserve_raw_text_stale_guard_and_read_error_detail():
    gen = _read("frontend/src/utils/generatedFilePreview.ts")
    assert "transformResponse: [(data: unknown) => data]" in gen
    assert "isStale?: () => boolean" in gen
    assert "await readErrorDetail(error?.response?.data)" in gen
    assert "await describeGeneratedFileError(error, '加载产出物失败')" in gen

    ws = _read("frontend/src/utils/workspaceFilePreview.ts")
    catch_block = ws.split("console.error('加载工作空间文件失败:', err)", 1)[1].split(
        "export async function downloadWorkspaceFile(", 1
    )[0]
    assert "await readErrorDetail(err.response?.data)" in catch_block

    composable = _read("frontend/src/composables/chat/useWorkspaceCanvas.ts")
    gen_block = composable.split("const handleGeneratedFilePreview =", 1)[1].split(
        "const handleOpenCanvas =", 1
    )[0]
    assert "isStale: () => seq !== previewSeq" in gen_block
    assert "return readErrorDetail(error?.response?.data);" in composable
    assert composable.count("const detail = await errorDetailFrom(error);") >= 2


def test_directory_save_dialog_enhancements_and_manage_wiring():
    dlg = _read("frontend/src/components/embed/WorkspaceDirectorySaveDialog.vue")
    assert "let loadSeq = 0" in dlg
    assert "const currentDirWritable = ref(true)" in dlg
    assert "excludePaths?: string[]" in dlg
    assert "restrictHint?: string" in dlg
    assert "allowTeamSpaces?: boolean" in dlg
    assert "teamSpaces?: DirectorySaveTeamSpace[]" in dlg
    assert "event.key !== 'Escape'" in dlg
    assert "!currentDirWritable" in dlg

    view = _read("frontend/src/views/WorkspaceManage.vue")
    assert ':allow-team-spaces="true"' in view
    assert ':team-spaces="teamSpaces"' in view
    assert ':restrict-hint="dirActionDialog?.restrictHint || \'\'"' in view
    assert ':exclude-paths="dirActionDialog?.excludePaths || []"' in view
    ask_extract = view.split("const askExtract = (item: FsItem) => {", 1)[1].split(
        "const submitExtract =", 1
    )[0]
    assert "inWritableTeamDir" in ask_extract


def test_drawer_team_path_fallback_grant_props_and_guards():
    src = _read("frontend/src/components/embed/WorkspaceBrowserDrawer.vue")
    assert "const activeTeamTarget = computed(() => teamRef.value || teamCurrentPath.value)" in src
    assert '@click="loadTeamDir(activeTeamTarget)"' in src
    assert ':member-count="teamGrantSpace?.member_count ?? 0"' in src
    assert '@save-failed="onTeamGrantSaveFailed"' in src
    assert '@owner-changed="onTeamOwnerChanged"' in src
    assert "let recursiveSearchSeq = 0" in src
    assert "setMaxBytes: setWorkspaceUploadMaxBytes" in src
    assert "inferDataBaseDir(userWorkspaceRoot.value)" in src
    assert 'v-if="teamMenu.item.is_dir && !isTeamTrashEntry(teamMenu.item)"' in src
    assert "const renameSubmitting = ref(false)" in src
    assert "const deleteSubmitting = ref(false)" in src
    assert "const purgeSubmitting = ref(false)" in src


def test_team_space_tree_and_manage_disabled_cache_context_and_stale_guards():
    tree = _read("frontend/src/components/workspace/TeamSpaceTree.vue")
    assert ':disabled="isSpaceDisabled(space)"' in tree
    assert "if (!isSpaceDisabled(space))" in tree
    assert "async function invalidateSpaceChildren(" in tree
    assert "defineExpose({ invalidateSpaceChildren })" in tree

    view = _read("frontend/src/views/WorkspaceManage.vue")
    enter_fn = view.split("async function enterTeamSpace(space: TeamSpace) {", 1)[1].split(
        "const createSpaceDialog =", 1
    )[0]
    assert "if (space.status === 0)" in enter_fn

    meta_fn = view.split("const onSpaceMetaChanged = async () => {", 1)[1].split(
        "const renameSpaceTarget =", 1
    )[0]
    assert "loadEntryRoot('mine', { syncUrl: true })" in meta_fn

    entry_fn = view.split("const loadEntryRoot =", 1)[1].split("const navigateAddress =", 1)[0]
    assert entry_fn.count('if (outcome === "stale") return') >= 2

    ctx_build = view.split("const buildContextEntriesForItem =", 1)[1].split(
        "const contextMenuEntries =", 1
    )[0]
    assert 'key: "grant-directory"' in ctx_build
    ctx_run = view.split("const runContextMenuAction =", 1)[1].split("/* ---------------- 文件操作", 1)[0]
    assert 'case "grant-directory":' in ctx_run
    assert "askGrantDirectory(item)" in ctx_run

    upload_watch = view.split("watch(uploading, (now, before) => {", 1)[1].split("let dragDepth =", 1)[0]
    assert "const uploadTouchesCurrentView = doneTasks.some(" in upload_watch


def test_escape_penetration_and_canvas_workspace_root_guards():
    confirm_host = _read("frontend/src/components/common/ConfirmHost.vue")
    assert '@keydown.esc.stop.prevent="settle(false)"' in confirm_host
    assert "event.stopImmediatePropagation()" in confirm_host

    share = _read("frontend/src/components/ShareFileDialog.vue")
    assert "document.addEventListener('keydown', onKeydown, true)" in share
    assert "event.stopImmediatePropagation()" in share
    close_fn = share.split("function close(): void {", 1)[1].split("\n}", 1)[0]
    assert "if (submitting.value) return" in close_fn

    view = _read("frontend/src/views/WorkspaceManage.vue")
    esc_branch = view.split('if (event.key === "Escape") {', 1)[1].split("if (isTypingTarget", 1)[0]
    assert "if (confirmState.open) return" in esc_branch

    canvas = _read("frontend/src/components/embed/ChatCanvas.vue")
    assert "canShareOwnedItem({ path }, props.userWorkspaceRoot)" in canvas
    assert "data?.content === undefined || data?.content === null || data?.content === ''" in canvas

    embed = _read("frontend/src/views/EmbedChat.vue")
    assert ':user-workspace-root="userWorkspaceRoot"' in embed
    debug = _read("frontend/src/views/AgentDebug.vue")
    assert ':user-workspace-root="userWorkspaceRoot"' in debug


def test_version_drawer_and_space_info_dialog_concurrency_and_labels():
    ver = _read("frontend/src/components/workspace/FileVersionDrawer.vue")
    assert "let loadSeq = 0" in ver
    assert "if (seq !== loadSeq) return" in ver
    assert "document.addEventListener('keydown', onKeydown, true)" in ver

    info = _read("frontend/src/components/workspace/TeamSpaceInfoDialog.vue")
    assert "let loadSeq = 0" in info
    assert "if (seq !== loadSeq) return" in info
    assert "未指派（无主）" in info
    assert "scope.permission === 'write' ? '可编辑' : '只读'" in info
    assert "document.addEventListener('keydown', onKeydown, true)" in info


# =========================================================================== #
# 第三轮独立对抗性审查（批次 C：11 项实锤问题回归契约）
# =========================================================================== #


def test_r3_1_and_11_2_directory_save_dialog_dynamic_esc_overlay_guard_and_submitting_locks():
    """#1 & #11-2: 保存弹窗按 visible 动态挂 capture Esc、避让确认框并透传 submitting/blockedByOverlay。"""
    dlg = _read("frontend/src/components/embed/WorkspaceDirectorySaveDialog.vue")
    assert "onMounted(" not in dlg, "不得在 onMounted 常驻绑定 capture keydown"
    assert "blockedByOverlay?: boolean" in dlg
    assert "const { state: confirmState } = useConfirm()" in dlg
    assert "if (confirmState.open || props.blockedByOverlay) return" in dlg
    assert "bindEscListener()" in dlg
    assert "unbindEscListener()" in dlg
    assert "{ immediate: true }" in dlg
    assert ':disabled="!parentPath || loading || submitting"' in dlg
    assert ':disabled="submitting"' in dlg

    canvas = _read("frontend/src/components/embed/ChatCanvas.vue")
    save_tag = canvas.split("<WorkspaceDirectorySaveDialog", 1)[1].split("/>", 1)[0]
    assert ':submitting="saving"' in save_tag
    assert ':blocked-by-overlay="Boolean(pendingOverwrite)"' in save_tag


def test_r3_2_drawer_upload_retry_clears_announced_dedupe():
    """#2: 失败/取消任务点重试必须清除 announcedUploadTaskIds，确保重试成功后刷新目录并提示。"""
    drawer = _read("frontend/src/components/embed/WorkspaceBrowserDrawer.vue")
    assert "const retryUploadTask = (taskId: string) => {" in drawer
    assert "announcedUploadTaskIds.delete(taskId)" in drawer
    assert "retryWorkspaceUpload(taskId)" in drawer
    assert '@click="retryUploadTask(task.id)"' in drawer
    assert '@click="retryWorkspaceUpload(task.id)"' not in drawer

    watch_block = drawer.split("() => uploadSnapshot.value.aggregate.active,", 1)[1].split(
        "const copyItemPath =", 1
    )[0]
    assert "announcedUploadTaskIds.delete(task.id)" in watch_block


def test_r3_3_drawer_inline_dialogs_consume_esc_in_capture_phase():
    """#3: 抽屉内置弹窗（含提交锁定态）按 Esc 必须在 capture 阶段彻底消费，避免穿透关掉 AgentDebug 抽屉。"""
    drawer = _read("frontend/src/components/embed/WorkspaceBrowserDrawer.vue")
    assert "const { state: confirmState } = useConfirm()" in drawer
    fn = drawer.split("const onGlobalKeydown = (event: KeyboardEvent) => {", 1)[1].split(
        "let globalKeydownBound =", 1
    )[0]
    assert "if (!modelValue.value) return" in fn
    assert "if (confirmState.open) return" in fn
    assert "if (hasInlineDialog) {" in fn
    assert "event.preventDefault()" in fn
    assert "event.stopPropagation()" in fn
    assert "event.stopImmediatePropagation()" in fn
    assert "document.addEventListener('keydown', onGlobalKeydown, true)" in drawer
    assert "document.removeEventListener('keydown', onGlobalKeydown, true)" in drawer
    assert "unbindGlobalKeydown()" in drawer


def test_r3_4_and_5_picker_navigation_guard_and_independent_root_load_seq():
    """#4 & #5: 导航清空搜索词不冲掉 loading；loadRoot 独立序号防止 initialKeyword 清空后根视图永久空白。"""
    picker = _read("frontend/src/components/embed/WorkspaceFilePicker.vue")
    assert "let suppressKeywordReset = false;" in picker
    assert "const clearKeywordSilently = () => {" in picker
    assert "let rootLoadSeq = 0;" in picker
    assert "const rootLoading = ref(false);" in picker

    enter_dir = picker.split("const enterDir = (row: PickerRow, options?: { resetBreadcrumbs?: boolean }) => {", 1)[1].split(
        "const lastCrumb =", 1
    )[0]
    assert "clearKeywordSilently();" in enter_dir
    enter_space = picker.split("const enterSpace = (space: TeamSpace) => {", 1)[1].split(
        "const dirCache =", 1
    )[0]
    assert "clearKeywordSilently();" in enter_space
    go_crumb = picker.split("const goToCrumb = (index: number) => {", 1)[1].split(
        "const runSearch =", 1
    )[0]
    assert "clearKeywordSilently();" in go_crumb

    watch_kw = picker.split("watch(keyword, (value) => {", 1)[1].split("const handleReset =", 1)[0]
    assert "if (suppressKeywordReset) {" in watch_kw
    assert "if (dirLoading.value || waitingRootLoad)" in watch_kw

    load_root = picker.split("const loadRoot = async () => {", 1)[1].split("const loadDir =", 1)[0]
    assert "const seq = ++rootLoadSeq;" in load_root
    assert "!isSearching.value && !spaceListMode.value && breadcrumbs.value.length === 0" in load_root


def test_r3_6_and_7_blob_error_detail_and_html_error_page_filter():
    """#6 & #7: generatedFilePreview / useWorkspaceCanvas 异步解包 Blob 错误；httpErrorDetail 过滤反代 HTML 错误页。"""
    detail_util = _read("frontend/src/utils/httpErrorDetail.ts")
    assert "HTML_DOCUMENT_RE" in detail_util
    assert "isLikelyHtmlErrorPage" in detail_util
    assert "if (isLikelyHtmlErrorPage(text)) return undefined" in detail_util

    gen = _read("frontend/src/utils/generatedFilePreview.ts")
    assert "from '@/utils/httpErrorDetail'" in gen
    assert "export const describeGeneratedFileError = async (" in gen
    assert "await readErrorDetail(error?.response?.data)" in gen

    canvas_comp = _read("frontend/src/composables/chat/useWorkspaceCanvas.ts")
    assert 'from "@/utils/httpErrorDetail"' in canvas_comp
    assert "const errorDetailFrom = async (error: any): Promise<string | undefined> => {" in canvas_comp
    assert "return readErrorDetail(error?.response?.data);" in canvas_comp


def test_r3_8_and_11_1_drawer_recent_team_guard_disk_root_and_writable_recheck():
    """#8 & #11-1: openRecentFile 团队空间守卫 + loadTeamDir 失败复位 + 团队行高亮 + teamSpaceDiskRoot + 上传写权限复核。"""
    drawer = _read("frontend/src/components/embed/WorkspaceBrowserDrawer.vue")

    recent_fn = drawer.split("const openRecentFile = async (", 1)[1].split(
        "void loadBrowserPrefs()", 1
    )[0]
    assert "await loadTeamSpaces(true)" in recent_fn
    assert "if (!teamSpaces.value.length)" in recent_fn
    assert "extractTeamSlugFromPath(recent.path)" in recent_fn
    assert "isTeamSpaceDisabled(targetSpace)" in recent_fn
    assert "scopeTab.value = 'mine'" in recent_fn
    assert "setHighlightedPath(" in recent_fn

    load_team = drawer.split("const loadTeamDir = async (target: string) => {", 1)[1].split(
        "const teamBreadcrumbs =", 1
    )[0]
    catch_block = load_team.split("} catch (error) {", 1)[1]
    assert "activeTeamSpaceId.value = ''" in catch_block
    assert "teamRef.value = ''" in catch_block
    assert "teamCurrentPath.value = ''" in catch_block

    disk_root = drawer.split("const teamSpaceDiskRoot = (): string => {", 1)[1].split("\n}\n", 1)[0]
    assert "inferDataBaseDir(userWorkspaceRoot.value) || baseDir.value" in disk_root

    upload_fn = drawer.split("const onTeamUploadPicked = async (event: Event) => {", 1)[1].split(
        "const teamCreateDialog =", 1
    )[0]
    rebuilt_idx = upload_fn.index("await loadTeamDir(rebuilt)")
    assert "if (!teamWritable.value)" in upload_fn[rebuilt_idx:]

    team_list = drawer.split("v-for=\"item in teamDisplayItems\"", 1)[1].split("@click=\"teamOpenItem(item)\"", 1)[0]
    assert "highlightedPath === item.path" in team_list


def test_r3_9_team_space_tree_per_space_seq_prevents_swallowed_invalidation_and_stale_writes():
    """#9: TeamSpaceTree 独立 spaceLoadSeq 避免并发失效被吞及停用后旧请求回写脏缓存。"""
    tree = _read("frontend/src/components/workspace/TeamSpaceTree.vue")
    assert "const spaceLoadSeq: Record<string, number> = {}" in tree
    assert "nextSpaceLoadSeq(" in tree
    assert "isSpaceActiveEnabled(" in tree

    inv = tree.split("async function invalidateSpaceChildren(", 1)[1].split("watch(", 1)[0]
    assert "if (loadingSpaces[id]) continue" not in inv
    assert "const seq = nextSpaceLoadSeq(id)" in inv
    assert "if (seq !== spaceLoadSeq[id] || !isSpaceActiveEnabled(id)) continue" in inv

    watcher = tree.split("watch(\n  () => props.spaces,", 1)[1].split("defineExpose(", 1)[0]
    assert "nextSpaceLoadSeq(id)" in watcher


def test_r3_10_directory_save_dialog_clears_old_root_path_on_switch_and_failure():
    """#10: WorkspaceDirectorySaveDialog 切换目标根及失败时同步清空 currentPath / parentPath / userWorkspaceRoot。"""
    dlg = _read("frontend/src/components/embed/WorkspaceDirectorySaveDialog.vue")
    switch_fn = dlg.split("const switchTargetRoot = (key: string) => {", 1)[1].split(
        "const goUp =", 1
    )[0]
    assert switch_fn.count("currentPath.value = ''") >= 2
    assert switch_fn.count("parentPath.value = null") >= 2
    assert switch_fn.count("userWorkspaceRoot.value = ''") >= 2

    load_fn = dlg.split("const loadDirectory = async (", 1)[1].split("const loadRoot =", 1)[0]
    catch_block = load_fn.split("} catch (error: any) {", 1)[1]
    assert "currentPath.value = ''" in catch_block
    assert "parentPath.value = null" in catch_block
    assert "userWorkspaceRoot.value = ''" in catch_block
