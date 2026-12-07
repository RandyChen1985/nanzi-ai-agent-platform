"""团队文件历史版本（前端契约）：入口、抽屉、回滚确认。

覆盖写前平台会把旧内容留在 `<space>/.versions/`，后端已有 `GET/POST /fs/versions*`。
没有入口的话用户看不到、也退不回去——这份副本等于不存在。

本文件钉住四件事：
1. 菜单项「历史版本」**只在团队空间文件**上出现（私有工作区没有版本机制，后端会 400）；
2. 抽屉是打开时冻结的目标快照（与授权抽屉同理，避免抽屉开着时导航展示错文件）；
3. 回滚必须走页面内确认框（不是原生 `confirm`），并明确告知「回滚也能退回来」；
4. 回滚按钮由写权限控制显隐，但后端仍会再拦一次。
"""
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
ENTRIES = ROOT / "frontend/src/utils/workspaceActionEntries.ts"
DRAWER = ROOT / "frontend/src/components/workspace/FileVersionDrawer.vue"
ROW_ACTIONS = ROOT / "frontend/src/components/workspace/WorkspaceRowActions.vue"
VIEW = ROOT / "frontend/src/views/WorkspaceManage.vue"
API = ROOT / "frontend/src/api/fsTeam.ts"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_history_entry_only_for_team_files():
    """「历史版本」只在团队空间文件上出现。"""
    entries = _read(ENTRIES)
    assert "| 'file-versions'" in entries
    assert "entry('file-versions', '历史版本', 'file-versions')" in entries
    # 条件必须是「属于团队空间」，且只在文件分支（目录没有版本）
    idx = entries.index("entry('file-versions', '历史版本', 'file-versions')")
    guard = entries[max(0, idx - 300) : idx]
    assert "ctx.teamSpaceId" in guard, "缺少团队空间判定，私有工作区也会出现该入口"
    # 目录分支不能有这个条目：在 isDir 的 return 里不该出现
    dir_return = entries.split("if (isDir) {", 1)[1].split("}", 1)[0]
    assert "file-versions" not in dir_return


def test_row_actions_forward_history_event():
    row = _read(ROW_ACTIONS)
    assert '(e: "file-versions", item: RowItem): void' in row
    assert 'case "file-versions":' in row
    assert 'emit("file-versions", props.item)' in row


def test_drawer_loads_previews_and_restores():
    drawer = _read(DRAWER)
    # 三个动作都接上真实 API（异步/确认前先局部冻结 targetPath 防快速切换文件错位）
    assert "const targetPath = props.filePath" in drawer
    assert "listFileVersions(targetPath)" in drawer
    assert "previewFileVersion(targetPath, version.version_id)" in drawer
    assert "restoreFileVersion(targetPath, version.version_id)" in drawer
    # 预览按需加载，不预拉全部版本
    assert "togglePreview" in drawer
    # 二进制版本不能硬塞进 <pre>（会显示乱码）
    assert "previewKind === 'binary'" in drawer


def test_restore_uses_in_page_confirm_and_says_it_is_reversible():
    """回滚是不可逆操作里最容易被误解的一种——必须说清「还能退回来」。"""
    drawer = _read(DRAWER)
    assert "useConfirm" in drawer
    assert "await confirm({" in drawer
    assert "confirm(" in drawer and "window.confirm" not in drawer
    # 文案必须承诺可回退（后端确实会把回滚前的内容再备份一份）
    assert "还能再退回来" in drawer or "可以再退回" in drawer
    # 后端确实备份了回滚前内容 → 前端文案不能空口承诺
    from app.utils.fs_versions import restore_file_version  # noqa: F401


def test_restore_requires_write_permission():
    drawer = _read(DRAWER)
    view = _read(VIEW)
    # 按钮显隐由 canRestore 控制
    assert 'v-if="canRestore"' in drawer
    # 页面的 canRestore 来自 my_permission，而不是「是不是 owner」
    assert 'canRestore: item.my_permission === "write"' in view
    assert "只读成员能看历史" in view


def test_view_freezes_target_and_refreshes_after_restore():
    view = _read(VIEW)
    # 冻结快照：不能直接绑实时的当前文件
    assert "const versionTarget = ref<{ path: string; name: string; canRestore: boolean } | null>(null)" in view
    assert "versionTarget.value = {" in view
    # 三处行操作入口都接上
    assert view.count('@file-versions="openVersionDrawer"') == 3
    # 回滚后刷新当前目录
    block = view.split("async function onVersionRestored() {", 1)[1].split("\n}", 1)[0]
    assert "refreshCurrentViewAsync()" in block
    # 抽屉挂载并接上事件
    assert ":file-path=\"versionTarget?.path || ''\"" in view
    assert '@restored="onVersionRestored"' in view


def test_api_layer_matches_backend_routes():
    api = _read(API)
    assert "'/api/v1/chat/fs/versions'" in api
    assert "'/api/v1/chat/fs/versions/preview'" in api
    assert "'/api/v1/chat/fs/versions/restore'" in api
    # 必须先加载再回滚：后端回滚前会备份当前内容，前端文案据此承诺可回退
    assert "backup_of_previous" in api
