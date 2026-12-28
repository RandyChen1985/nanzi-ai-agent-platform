"""Contract: 工作空间支持「上传文件夹」（入口菜单 + 相对路径 + 目录层级保留）。

需求来源（用户）：「我们工作区上传到时候，支持文件夹上传吗？还是只能上传文件？」
→ 选定方案 A：入口下面加菜单，支持上传文件夹，服务端保留目录层级。

口径约定（两条容易写反的地方）：
- 队列里的 `relativePath` 是**含文件名**的相对路径（用于展示 `website/src/app.ts`）；
- 传给后端的 `relative_path` 只是**目录部分**（`website/src`），文件名始终取 multipart 的
  filename，避免「路径最后一段」与「上传文件名」不一致时以谁为准的问题。
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
PAGE = ROOT / "frontend" / "src" / "views" / "WorkspaceManage.vue"
QUEUE = ROOT / "frontend" / "src" / "utils" / "workspaceUploadQueue.ts"
PREVIEW = ROOT / "frontend" / "src" / "utils" / "workspaceFilePreview.ts"
PANEL = ROOT / "frontend" / "src" / "components" / "workspace" / "WorkspaceUploadPanel.vue"
FS_ENDPOINT = ROOT / "app" / "api" / "v1" / "endpoints" / "fs.py"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_page_exposes_folder_entry_in_upload_menu():
    text = _read(PAGE)
    assert 'ref="folderInputRef" type="file" webkitdirectory directory multiple' in text, (
        "文件夹选择器必须有 webkitdirectory，普通 input 拿不到目录树"
    )
    assert '@click="pickUploadFiles"' in text, "菜单第一项：上传文件"
    assert '@click="pickUploadFolder"' in text, "菜单第二项：上传文件夹"
    assert "上传文件夹" in text
    assert "const pickUploadFolder = () => {" in text
    assert "uploadMenuOpen" in text
    # 主按钮仍是「上传文件」：老习惯（点一下就开文件选择器）不能被菜单打断。
    # 上传中不再置灰（队列本来就支持排队并发），文案改成「继续上传」表明可以接着加。
    assert '{{ uploading ? "继续上传" : "上传文件" }}' in text
    assert ':disabled="!canCreateHere || uploading"' not in text, "上传中不该禁用入口"


def test_page_collects_relative_paths_and_filters_noise():
    text = _read(PAGE)
    assert "webkitRelativePath" in text, "文件夹选择器回填要靠 webkitRelativePath"
    assert "readEntries" in text, "拖拽目录必须循环 readEntries（每次最多一批）"
    assert "const collectDroppedFiles = async" in text
    assert "UPLOAD_NOISE_BASENAMES" in text and "UPLOAD_NOISE_DIR_NAMES" in text, (
        ".DS_Store / Thumbs.db / __MACOSX 不能进队列，否则会占进度分母"
    )
    assert "const isHiddenPath = (relativePath: string): boolean" in text, (
        "隐藏目录（.github/.vscode…）必须与后端同口径跳过，否则整批 400"
    )
    assert "isHiddenPath(relative)" in text and "isSystemNoisePath(relative)" in text
    assert "const withRelativePath = (file: File, relativePath: string)" in text
    assert "{{ task.relativePath || task.name }}" in _read(PANEL), "进度面板要显示相对路径"
    assert "已跳过" in text and "空文件夹" in text, "空目录只能统计并提示（浏览器读不到空目录）"


def test_mobile_sheet_has_folder_upload():
    text = _read(PAGE)
    assert "上传文件夹到当前目录" in text


def test_queue_and_transport_carry_relative_path():
    queue = _read(QUEUE)
    assert "relativePath: string | null" in queue
    assert "relativePath: task.relativePath" in queue, "队列必须把相对路径透传给上传器"
    assert "relativePath?: string" in queue

    preview = _read(PREVIEW)
    # params 改成条件构造：团队目录走 parent_ref、私有目录走 parent_path（H15），
    # 但「文件夹上传必须把目录部分作为 relative_path 传给后端」这条不变
    assert "params.relative_path = relativeDir" in preview, "上传请求必须带 relative_path"
    assert ".slice(0, -1)" in preview, (
        "传给后端的是目录部分（去掉文件名），避免与 multipart filename 打架"
    )
    # 显式传第三个参数 file.name：webkitdirectory 选中的 File 带有 webkitRelativePath，
    # 若省略第三参数，浏览器会把 multipart filename 设为「文件夹名/原文件名」，
    # 后端清洗 `/` 后会落盘成「文件夹名_原文件名」。
    assert "if (file.name) form.append('file', file, file.name)" in preview, (
        "uploadToWorkspaceDir 必须显式传 file.name 作为 FormData 第三参数，并防御空/undefined"
    )
    page = _read(PAGE)
    assert 'if (file.name) form.append("file", file, file.name)' in page, (
        "WorkspaceManage uploadWorkspaceFile 必须显式传 file.name 作为 FormData 第三参数，并防御空/undefined"
    )
    assert "def _strip_matching_relative_prefix(" in _read(FS_ENDPOINT), (
        "后端也必须兜底剥离与 relative_path 精确匹配的 webkitRelativePath 前缀"
    )


def test_backend_creates_nested_dirs_and_blocks_escape():
    text = _read(FS_ENDPOINT)
    assert "MAX_UPLOAD_RELATIVE_DEPTH = 20" in text
    assert "def _resolve_upload_target_dir(" in text
    assert "relative_path: Optional[str] = Query(" in text
    assert "_resolve_upload_target_dir," in text, (
        "目录解析要走线程池（建目录 + realpath 是阻塞 IO）"
    )
    assert "target_dir, created_dirs" in text
    assert "def _open_upload_target_dir_fd(target_dir: str) -> int:" in text
    assert "_publish_upload_temp(dir_fd, temp_name, storage_name)" in text, (
        "落盘必须用解析后的子目录，并经临时文件在短临界区发布"
    )
    # 三条安全边界：绝对路径、越界、软链/同名文件
    assert "文件夹上传的路径必须是相对路径" in text
    assert "上传路径超出当前目录" in text
    assert "目标路径已存在同名文件或软链" in text


def test_drag_snapshot_fix_and_browser_fallback():
    """拖拽必须在同步阶段取 entry/file；不支持 webkitdirectory 的浏览器要有兜底。"""
    text = _read(PAGE)
    assert "const snapshots: Array<{ entry: any | null; file: File | null }> = []" in text, (
        "DataTransfer 在 await 之后失效，entry/file 必须同步快照"
    )
    assert "supportsFolderUpload" in text
    assert ":disabled=\"!supportsFolderUpload\"" in text, "不支持的浏览器要禁用入口并说明原因"
    assert "选中的文件夹里没有可上传的文件" in text, "空文件夹选择不能静默无反应"


def test_backend_rejects_control_chars_and_overlong_paths():
    text = _read(FS_ENDPOINT)
    assert "MAX_UPLOAD_RELATIVE_PATH_LEN = 1024" in text
    # 文案由共用校验的 label 拼出来（create-entry="名称"，上传="文件夹名"）
    assert '_validate_path_segment_name(seg, label="文件夹名")' in text
    assert 'f"{label}含非法控制字符。"' in text, "NUL 会让 makedirs 抛 ValueError → 必须提前 400"
    assert "上传路径过长" in text


def test_segment_length_shared_with_create_entry():
    """段长必须与 create-entry 共用同一个常量与校验函数。

    曾经 create-entry 按字符判 200、文件夹上传按字节判 200：70 个中文字的目录名
    （210 字节）网页上建得出来，往里面传文件夹却被 400 拒掉。
    """
    text = _read(FS_ENDPOINT)
    assert "MAX_PATH_SEGMENT_BYTES = 255" in text, "上限要按 NAME_MAX 的字节语义取 255"
    assert "def _validate_path_segment_name(" in text, "两处必须共用同一条校验"
    assert "_validate_path_segment_name(seg, label=\"文件夹名\")" in text
    assert "_validate_path_segment_name(cleaned)" in text, "create-entry 也要走同一条校验"
    assert "len(cleaned) > 200" not in text, "create-entry 不能再按字符判长"
    assert "MAX_UPLOAD_PATH_SEGMENT_LEN" not in text, "旧的按字节判 200 的常量必须删掉"


def test_reserved_internal_dirs_blocked_on_upload_and_search():
    """列表里隐藏的 public / personal-skills，不能被「上传成功但找不到」，搜索也不能命中。"""
    backend = _read(FS_ENDPOINT)
    assert "reserved_top_names: frozenset[str] = frozenset()" in backend
    assert "reserved_top_names=reserved_top_names" in backend, "上传端点要传入保留名集合"
    assert "_is_user_workspace_root_dir(parent)" in backend, "只在工作区根上拦保留名"
    assert "是系统保留目录，不能作为上传目标" in backend
    assert "and _is_user_workspace_root_dir(norm_root)" in backend, "搜索也要剪掉隐藏目录"

    page = _read(PAGE)
    assert 'const RESERVED_UPLOAD_TOP_DIR_NAMES = new Set(["public", "personal-skills"])' in page
    assert "isReservedTopDirPath(relative, toPrivateRoot)" in page
    assert "isReservedTopDirName(dirName, toPrivateRoot)" in page
    assert "const uploadingToPrivateRoot = computed(" in page, "子目录里的同名 public 不能误伤"
    assert "const toPrivateRoot = uploadingToPrivateRoot.value" in page, "拖拽要在投放瞬间取定"


def test_hidden_dirs_skipped_and_totals_split():
    """前端过滤口径必须覆盖后端拒绝口径（隐藏段），四类跳过要分别提示。"""
    text = _read(PAGE)
    assert "隐藏目录/文件（.git / .github / .env 等）" in text
    assert "已忽略" in text and "非文件内容" in text, "拖入文字/链接不能算成「系统文件」"
    assert "当前浏览器读不到文件夹结构" in text, "webkitRelativePath 缺失时要明确提示层级会丢"
    assert "enqueue(collected.files, targetDir)" in text, "目标目录必须在投放瞬间固定"


def test_backend_validates_before_creating_dirs():
    text = _read(FS_ENDPOINT)
    # 扩展名 / 文件数校验必须在 _resolve_upload_target_dir 之前：403/413 不能留空目录
    resolve_call = "_resolve_upload_target_dir,"
    assert text.index("if ext in FORBIDDEN_UPLOAD_EXTENSIONS:") < text.index(resolve_call)
    assert text.index("_count_files_for_limit, parent") < text.index(resolve_call)
    # 段长按 UTF-8 字节判，且与 create-entry 共用（见 test_segment_length_shared_with_create_entry）
    assert "MAX_PATH_SEGMENT_BYTES = 255" in text
    assert "FileNotFoundError" in text, "并发回滚删掉新目录时要能重建一次"
    # 回滚只能删本次新建的目录，不能一路 rmdir 到父目录（会删掉用户原有的空目录）
    assert "def _prune_created_dirs(created: List[str]) -> None:" in text
    assert "_prune_empty_upload_dirs" not in text

def test_large_folder_costs_are_bounded():
    """大文件夹（几千个文件）不能把前端主线程与后端 O(N²) 遍历同时拖死。

    ① 队列：进度事件不再"每来一次就全量序列化 + 推 UI"，去重指纹改数值累加；
    ② 面板：只渲染前 N 行，且优先保留失败/进行中的（截断不能把失败项藏掉）；
    ③ 后端：目录文件数计数按目录 1 秒缓存，文件夹上传的 N 个请求不会各扫一遍子树。
    """
    queue = _read(QUEUE)
    assert "JSON.stringify(snapshot())" not in queue, "去重不能再用全量序列化"
    assert "const snapshotFingerprint = (): string => {" in queue
    assert "if (fingerprint === lastFingerprint) return" in queue
    progress_start = queue.index("const loaded = Math.max(0, Number(payload?.loaded) || 0)")
    progress_end = queue.index("onCommit:", progress_start)
    progress_block = queue[progress_start:progress_end]
    assert "notify()" not in progress_block, "进度事件不能每来一次就推 UI（几千个文件会被拖死）"
    assert "ensureTimer()" in progress_block, "进度事件只更新字段，刷新交给 400ms 定时器"

    # 行渲染与截断已收敛到公共面板组件（主页面 + 聊天抽屉共用），断言跟着搬
    panel = _read(PANEL)
    assert "const UPLOAD_PANEL_MAX_ROWS = 200" in panel
    assert 'v-for="task in group.tasks"' in panel, "面板不能全量 v-for"
    assert "hiddenUploadTaskCount" in panel, "被截断的行数要告诉用户"
    assert "const pending = all.filter((task) => task.status !== 'done')" in panel, (
        "截断必须优先保留失败/进行中的任务"
    )

    backend = _read(FS_ENDPOINT)
    # 计数与短缓存已下沉到核心层（HTTP 上传/复制与 AI 工具 `copy_to_team_space` 共用），
    # 断言跟着搬到 `app/core/upload_limits.py`，同时确认端点不再自己实现一遍。
    limits = _read(ROOT / "app" / "core" / "upload_limits.py")
    assert "COUNT_FILES_CACHE_TTL_SECONDS = 1.0" in limits
    assert "def count_files_for_limit(directory: str) -> int:" in limits
    assert "def _count_files_for_limit(directory: str) -> int:" not in backend, (
        "计数实现只能有一份，端点里不能再留一个同样的函数"
    )
    assert "count_files_under, parent, stop_above=MAX_FILES_PER_DIRECTORY" not in backend, (
        "每个上传请求不能再各扫一遍父目录子树"
    )

def test_reserved_dir_lists_match_frontend_and_backend():
    """前后端各维护一份「系统保留目录」名单，必须完全一致。

    只改一边的后果：后端拦了前端没拦 → 用户看到一片 400；前端拦了后端没拦 →
    「已跳过」却没报错，两边都成了假象。这里直接解析两份源码比对集合内容。
    """
    import re

    backend_names = set(
        re.findall(
            r'"([^"]+)"',
            re.search(
                r"HIDDEN_PRIVATE_ROOT_DIR_NAMES = frozenset\(\{(.*?)\}\)",
                _read(FS_ENDPOINT),
                re.S,
            ).group(1),
        )
    )
    frontend_names = set(
        re.findall(
            r'"([^"]+)"',
            re.search(
                r"RESERVED_UPLOAD_TOP_DIR_NAMES = new Set\(\[(.*?)\]\)",
                _read(PAGE),
                re.S,
            ).group(1),
        )
    )
    assert backend_names == {"public", "personal-skills"}
    assert frontend_names == backend_names, (
        f"前端 {sorted(frontend_names)} 与后端 {sorted(backend_names)} 的保留目录名单不一致"
    )


def test_folder_pick_explains_browser_confirm_dialog():
    """浏览器对 webkitdirectory 的确认框是强制的（JS 关不掉），必须先讲清楚再弹。

    用户反馈（截图）：「上传文件夹的确认，咋是个 alert」——原生提示无法去掉，
    但可以让用户在它出现前就知道它是什么、该点哪个按钮，并告知拖拽没有这个确认框。
    """
    text = _read(PAGE)
    assert "浏览器的安全检查" in text
    assert "继续选择" in text, "前置说明弹窗的确认按钮文案"
    assert "直接把文件夹拖进页面不会出现这个确认框" in text
    assert "也可直接把文件夹拖进来（无确认框）" in text, "菜单项要给出无确认框的替代路径"
    # 说明弹窗必须在真正打开选择器之前（confirmAction.run 里才 click）
    pick_block = text.split("const pickUploadFolder = () => {", 1)[1].split("\n}", 1)[0]
    assert "confirmAction.value = {" in pick_block
    assert pick_block.index("confirmAction.value = {") < pick_block.index("folderInputRef.value?.click()")
