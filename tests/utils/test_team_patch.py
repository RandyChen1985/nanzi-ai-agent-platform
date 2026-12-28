"""`apply_team_patch` 的纯函数部分：严格应用单个文件的 unified diff。"""
from __future__ import annotations

import pytest

from app.utils.team_patch import TeamPatchError, apply_unified_diff


def _diff(body: str, *, old_header: str = "a/doc.md", new_header: str = "b/doc.md") -> str:
    return f"--- {old_header}\n+++ {new_header}\n{body}"


def test_single_hunk_replaces_target_lines():
    original = "one\ntwo\nthree\n"
    patch = _diff("@@ -1,3 +1,3 @@\n one\n-two\n+TWO\n three\n")

    result = apply_unified_diff(original, patch)

    assert result.text == "one\nTWO\nthree\n"
    assert result.hunks == 1
    assert result.added_lines == 1
    assert result.removed_lines == 1
    assert result.changed is True


def test_multiple_hunks_use_original_line_numbers_when_first_hunk_adds_a_line():
    original = "a\nb\nc\nd\ne\nf\ng\nh\ni\nj\n"
    patch = _diff(
        "@@ -1,2 +1,3 @@\n a\n+new\n b\n"
        "@@ -8,3 +9,3 @@\n h\n-i\n+I\n j\n"
    )

    result = apply_unified_diff(original, patch)

    assert result.text == "a\nnew\nb\nc\nd\ne\nf\ng\nh\nI\nj\n"
    assert result.hunks == 2
    assert result.added_lines == 2
    assert result.removed_lines == 1


def test_zero_old_line_hunk_inserts_after_the_given_line():
    original = "a\nb\n"
    patch = _diff("@@ -1,0 +2,1 @@\n+x\n")

    result = apply_unified_diff(original, patch)

    assert result.text == "a\nx\nb\n"
    assert result.added_lines == 1
    assert result.removed_lines == 0


def test_empty_file_can_be_populated_by_an_insertion_hunk():
    patch = _diff("@@ -0,0 +1,2 @@\n+one\n+two\n")

    result = apply_unified_diff("", patch)

    assert result.text == "one\ntwo\n"


def test_context_mismatch_is_rejected():
    patch = _diff("@@ -1,2 +1,2 @@\n one\n-two\n+TWO\n")

    with pytest.raises(TeamPatchError, match="上下文"):
        apply_unified_diff("one\nTWO\n", patch)


def test_multiple_file_headers_are_rejected():
    patch = _diff("@@ -1 +1 @@\n-a\n+b\n") + _diff("@@ -1 +1 @@\n-c\n+d\n")

    with pytest.raises(TeamPatchError, match="多个文件"):
        apply_unified_diff("a\n", patch)


def test_hunk_content_that_looks_like_a_file_header_is_not_a_header():
    """删除以 `-- ` 开头的行时，补丁行是 `--- …`，不能误判成第二个文件头。"""
    original = "keep\n-- foo\nend\n"
    patch = _diff("@@ -1,3 +1,2 @@\n keep\n--- foo\n end\n")

    assert apply_unified_diff(original, patch).text == "keep\nend\n"

    added = apply_unified_diff("keep\nend\n", _diff("@@ -1,2 +1,3 @@\n keep\n+++ bar\n end\n"))
    assert added.text == "keep\n++ bar\nend\n"


def test_binary_and_mode_metadata_are_rejected():
    with pytest.raises(TeamPatchError):
        apply_unified_diff("a\n", "diff --git a/x b/x\nGIT binary patch\n")
    with pytest.raises(TeamPatchError):
        apply_unified_diff(
            "a\n",
            "--- a/x\n+++ b/x\nold mode 100644\nnew mode 100755\n"
            "@@ -1 +1 @@\n-a\n+b\n",
        )


def test_hunk_line_counts_must_match_content():
    patch = _diff("@@ -1,2 +1,2 @@\n-a\n+b\n")

    with pytest.raises(TeamPatchError, match="行数"):
        apply_unified_diff("a\n", patch)


def test_no_newline_at_end_of_file_marker_is_supported():
    patch = _diff(
        "@@ -1,2 +1,2 @@\n a\n-b\n\\ No newline at end of file\n"
        "+B\n\\ No newline at end of file\n"
    )

    result = apply_unified_diff("a\nb", patch)

    assert result.text == "a\nB"


def test_no_newline_marker_at_old_eof_before_added_lines_is_supported():
    """旧文件在 hunk 中段结束（后面只有新增行）时，marker 是合法的。"""
    patch = _diff(
        "@@ -1 +1,2 @@\n"
        "-a\n"
        "\\ No newline at end of file\n"
        "+a\n"
        "+b\n"
    )

    result = apply_unified_diff("a", patch)

    assert result.text == "a\nb\n"


def test_no_newline_marker_only_on_old_side_is_supported():
    patch = _diff(
        "@@ -1,2 +1,2 @@\n"
        " a\n"
        "-b\n"
        "\\ No newline at end of file\n"
        "+B\n"
    )

    result = apply_unified_diff("a\nb", patch)

    assert result.text == "a\nB\n"


def test_crlf_no_newline_marker_round_trips():
    patch = _diff(
        "@@ -1,2 +1,2 @@\n"
        " a\r\n"
        "-b\n"
        "\\ No newline at end of file\n"
        "+B\r\n"
    )

    result = apply_unified_diff("a\r\nb", patch)

    assert result.text == "a\r\nB\r\n"


def test_no_newline_marker_must_not_appear_in_the_middle_of_a_hunk():
    """marker 贴着新增行时，后面不能再有新增行；否则会静默把两行拼在一起。"""
    patch = _diff(
        "@@ -1,2 +1,4 @@\n"
        " a\n"
        "+X\n"
        "\\ No newline at end of file\n"
        "+Y\n"
        " b\n"
    )

    with pytest.raises(TeamPatchError, match="no-newline"):
        apply_unified_diff("a\nb\n", patch)


def test_no_newline_marker_at_hunk_end_but_not_file_end_is_rejected():
    """hunk 恰好结束不代表文件结束；后面仍有未涉及行时不能声明新文件 EOF。"""
    patch = _diff(
        "@@ -1 +1 @@\n"
        "-a\n"
        "+x\n"
        "\\ No newline at end of file\n"
    )

    with pytest.raises(TeamPatchError, match="no-newline"):
        apply_unified_diff("a\nb\nc\n", patch)


def test_crlf_content_round_trips():
    patch = _diff("@@ -1,2 +1,2 @@\n a\r\n-b\r\n+B\r\n")

    result = apply_unified_diff("a\r\nb\r\n", patch)

    assert result.text == "a\r\nB\r\n"


def test_nul_byte_is_rejected():
    with pytest.raises(TeamPatchError, match="二进制"):
        apply_unified_diff("a\x00b\n", _diff("@@ -1 +1 @@\n-a\n+b\n"))


def test_null_only_change_is_reported_as_unchanged():
    patch = _diff("@@ -1,2 +1,2 @@\n a\n-b\n+b\n")

    result = apply_unified_diff("a\nb\n", patch)

    assert result.text == "a\nb\n"
    assert result.changed is False
    assert result.added_lines == 1
    assert result.removed_lines == 1


def test_team_write_guard_extension_and_control_char_helpers():
    """高危扩展名（含尾随点/空白/大小写）与控制字符判定共享函数保持单一口径。"""
    from app.utils.team_write_guard import (
        forbidden_extension_for_name,
        has_control_chars,
        is_forbidden_team_extension,
    )

    for bad in ("a.exe", "a.EXE.", "a.php . .", "run.BAT ", "x.cmd.."):
        assert is_forbidden_team_extension(bad) is True, bad
        assert forbidden_extension_for_name(bad) in {".exe", ".php", ".bat", ".cmd"}

    for ok in ("report.md", "script.py", "archive.tar.gz", "notes.txt."):
        assert is_forbidden_team_extension(ok) is False, ok
        assert forbidden_extension_for_name(ok) is None

    for ctrl in ("bad\nname.txt", "a\x00b", "tab\tfile", "bell\x07", "del\x7f"):
        assert has_control_chars(ctrl) is True, repr(ctrl)
    for clean in ("正常文件名.md", "report-2026_v1.txt", "a b.md"):
        assert has_control_chars(clean) is False, clean


def test_team_file_write_lock_serializes_and_cleans_up_refcount(tmp_path):
    """路径级写互斥锁确保并发串行、退出后释放锁表项且不污染目标业务目录。"""
    import threading
    import time

    from app.utils import team_write_guard

    target = tmp_path / "doc.md"
    target.write_text("init", encoding="utf-8")
    active = 0
    max_active = 0
    guard = threading.Lock()

    def worker():
        nonlocal active, max_active
        with team_write_guard.team_file_write_lock(str(target)):
            with guard:
                active += 1
                max_active = max(max_active, active)
            time.sleep(0.03)
            with guard:
                active -= 1

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5)
        assert not t.is_alive()

    assert max_active == 1
    assert team_write_guard._TEAM_WRITE_LOCKS == {}
    assert [p.name for p in tmp_path.iterdir()] == ["doc.md"]
