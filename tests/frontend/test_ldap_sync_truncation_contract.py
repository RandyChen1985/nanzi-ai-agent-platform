"""LDAP 目录截断提示契约。

目录单次拉取上限由后端返回（directory_limit，默认 5000）。接口返回 truncated
时，前端各入口都要显式提示 —— 否则表现是「同步成功但少了一批人」「预览显示
的就这么多人」。同时截断要能进同步日志详情（定时同步没有前端）。
"""

import re
from pathlib import Path

SYNC_DRAWER = Path("frontend/src/components/LdapUserSyncDrawer.vue")
DIAG_DRAWER = Path("frontend/src/components/LdapDiagnosticsDrawer.vue")
SYNC_LOG_PANEL = Path("frontend/src/components/SyncLogPanel.vue")
SYNC_LOG_DETAIL = Path("frontend/src/components/SyncLogDetail.vue")


def _src(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_sync_drawer_surfaces_directory_list_truncation():
    src = _src(SYNC_DRAWER)
    # 接口字段必须真正绑定到条件渲染与文案，而不是只声明了变量
    assert re.search(r'v-if="directoryTruncated"', src)
    assert re.search(
        r"directoryTruncated\.value\s*=\s*Boolean\(res\.data\?\.data\?\.truncated\)",
        src,
    )
    # 加载开始与失败时都要清掉旧状态（两个 location）
    assert len(re.findall(r"directoryTruncated\.value\s*=\s*false", src)) >= 2
    assert "directoryLimit" in src
    assert "目录返回达 {{ directoryLimit }} 条上限，列表只包含前 {{ directoryLimit }} 人" in src


def test_sync_drawer_surfaces_retag_truncation():
    src = _src(SYNC_DRAWER)
    assert re.search(r'v-if="retagResult\.truncated"', src)
    assert (
        "目录返回达 {{ retagResult.directory_limit || 5000 }} 条上限，超出部分未纳入本次归位判断"
        in src
    )


def test_diagnostics_drawer_surfaces_preview_truncation():
    src = _src(DIAG_DRAWER)
    assert re.search(r'v-if="previewResult\.truncated"', src)
    assert (
        "目录返回达 {{ previewResult.directory_limit || 5000 }} 条上限"
        in src
    )
    # 表格本身只渲染前 20 条，文案不能让人误以为下面列出了 5000 条
    assert "本表只展示前 {{ previewList.length }} 条" in src


def test_sync_log_exposes_truncation_in_detail():
    detail = _src(SYNC_LOG_DETAIL)
    assert "detail?.detail?.truncated" in detail
    assert "超出部分未处理" in detail
    panel = _src(SYNC_LOG_PANEL)
    # 仅 warnings/truncated 的记录没有 failed/skipped，也不能被判定为不可展开
    assert "has_detail" in panel
    assert "row.has_detail" in panel
