"""Contract: 工作空间页默认落「我的目录」，公共目录走「公共资源」入口（纯公共根 + 只读标识）。"""

from pathlib import Path

import pytest


pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
PAGE = ROOT / "frontend" / "src" / "views" / "WorkspaceManage.vue"
FS_ENDPOINT = ROOT / "app" / "api" / "v1" / "endpoints" / "fs.py"
FS_ACCESS = ROOT / "app" / "utils" / "fs_access.py"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_page_mounts_into_private_workspace():
    text = _read(PAGE)
    assert 'preferUserRoot: true' in text and 'loadEntryRoot("mine"' in text, "首屏必须声明 preferUserRoot 回退与 mine 入口"
    assert 'if (options.preferUserRoot) params.prefer = "user_root"' in text


def test_page_keeps_public_resources_entry():
    text = _read(PAGE)
    assert '{ key: "public", label: "公共资源", path: "", preferPublic: true }' in text, (
        "公共资源入口不能少，且必须走 prefer=public_root（只取平台公共根）"
    )
    # 空 path 是公共资源根的合法目标：navigate 不能再把空串当无效输入
    assert "if (path === null || path === undefined) return" in text
    assert 'if (link.preferPublic) {' in text
    assert 'preferPublicRoot: true' in text and 'loadEntryRoot("pub")' in text


def test_page_marks_public_view_readonly():
    """公共资源是只读区：入口徽标 + 顶部提示条，用户一眼看到只读。"""
    text = _read(PAGE)
    assert "isPublicDir.value = Boolean(data.is_public_dir)" in text, "公共视图必须读后端 is_public_dir"
    assert "const showPublicReadonlyBadge = computed(() => isPublicDir.value)" in text
    assert ">只读</" in text, "公共资源必须打出只读标签（徽标只写「只读」，公共资源里不都是制度文件）"
    assert "公共资源由平台统一维护" in text, "只读区要有说明文案"
    assert "制度文件" not in text, "不要再用「制度文件」描述公共资源"
    assert text.count('v-if="showPublicReadonlyBadge"') == 2, "桌面端与移动端都要有只读提示条"
    assert 'v-if="link.preferPublic"' in text, "公共资源入口徽标"
    assert "LockClosedIcon" in text
    # 管理员改造后仍能进「全部用户工作区」，避免丢失全量浏览入口
    assert "全部用户工作区" in text


def test_page_search_scopes_public_view():
    text = _read(PAGE)
    assert 'if (isPublicDir.value) params.scope = "public"' in text


def test_virtual_root_stays_read_only_in_page():
    text = _read(PAGE)
    assert 'if (isVirtualRoot.value) return [{ label: "公共资源", path: "" }]' in text
    assert "&& writable.value" in text, "新建/上传必须看后端下发的 writable"
    assert "!isVirtualRoot.value && canManageItem(item)" in text
    assert "isProtectedWorkspaceEntry(" in text
    assert text.count('v-if="!isVirtualRoot || searchMode === \'all\'"') == 3, (
        "三处行操作（桌面列表 / 移动端文件流 / 卡片）在虚拟根下隐藏，"
        "但「含子目录」搜索结果要保留只读动作组（复制到我的目录是唯一允许的写操作）"
    )


def test_backend_supports_prefer_user_root_and_public_root():
    text = _read(FS_ENDPOINT)
    assert 'prefer: Optional[Literal["user_root", "public_root"]]' in text
    assert 'if prefer == "user_root" and is_fs_virtual_root(path, base_dir):' in text
    assert "preferred_root = get_user_private_workspace_root(user_info)" in text
    # `ref=pub` 与 `prefer=public_root` 解析到同一个视图，后端把两个入口合并成一条判断
    assert 'if (prefer == "public_root" or public_ref_requested) and is_fs_virtual_root(path, base_dir):' in text
    # 公共根列表移入线程池（P2#8：列表接口不得在事件循环里同步扫盘），
    # 但「prefer=public_root 分支必须给出公共根汇总列表」这条语义不变
    assert "public_items = await run_in_threadpool(_list_public_root_entries, user_info)" in text
    assert "items=public_items" in text
    assert "is_public_dir=is_public_fs_path(target_path)" in text
    # `scope` 在团队空间那期扩成了 public / team 两档；这里只锁「public 仍在枚举里」，
    # 不要写成整串精确匹配，否则每加一档范围都要改这条与「默认落点」无关的契约。
    assert 'scope: Optional[Literal["public", "team"]]' in text


def test_backend_public_roots_are_deduped_and_canonical():
    text = _read(FS_ACCESS)
    assert "def canonical_fs_path(" in text
    assert "canonical = canonical_fs_path(root)" in text, "公共根必须按 realpath 口径返回"
    assert "if name in seen_names:" in text, "同名公共根（data/skills 与 SKILLS_DIR）必须去重"

def test_public_view_refresh_and_back_keep_scope():
    """公共资源视图刷新必须延续 prefer（否则退回授权根汇总），后退回根要真回退。"""
    text = _read(PAGE)
    assert 'const currentPrefer = ref<"" | "public_root">("")' in text
    assert 'currentPrefer.value = options.preferPublicRoot ? "public_root" : ""' in text
    # 两个主刷新路径都必须带 prefer（否则退回授权根汇总）。
    # 按函数窗口断言而不是全文件计数：后续新增了其它刷新入口（如隐藏文件开关触发的
    # 重新加载），全文件 count 会随正常增长而假失败，而这里锁的是「这两条必须带」。
    for entry in (
        "const refreshCurrentView = (forceUsage = false) => {",
        "const refreshCurrentViewAsync = async (): Promise<LoadOutcome> => {",
    ):
        start = text.index(entry)
        window = text[start : start + 1200]
        assert 'preferPublicRoot: currentPrefer.value === "public_root"' in window, (
            f"{entry} 必须带上 preferPublicRoot"
        )
    assert "if (!(isVirtualRoot.value && isPublicDir.value)) {" in text, (
        "公共根子目录后退到 __public__ 时必须真的回退"
    )
    assert "公共资源里还没有可展示的内容" in text, "公共视图空态不能再提示上传"


def test_backend_public_scope_guard_and_public_path_prefixes():
    fs_text = _read(FS_ENDPOINT)
    access_text = _read(FS_ACCESS)
    assert "公共范围搜索只能限定在平台公共目录内" in fs_text, "scope=public 必须拒绝私有目录"
    assert "def get_public_path_prefixes(" in access_text, (
        "公共路径判定要包含 data 下全部公共子目录（含与 SKILLS_DIR 同名的空占位）"
    )
    assert "for root in get_public_path_prefixes(" in access_text



def test_public_view_keeps_readonly_actions_for_search_hits_and_mobile_admin_entry():
    text = _read(PAGE)
    # 公共资源根 + 含子目录搜索时，命中行必须有 ⋮（否则无法下载/复制到我的目录）
    assert "searchMode === 'all'" in text
    # 管理员在移动端也要能进「全部用户工作区」
    assert "全部用户 →" in text
    # 管理员直接浏览 data 根时公共资源 chip 仍点亮
    assert "const isAtPublicRoot = isPublicDir.value || isVirtualRoot.value" in text
