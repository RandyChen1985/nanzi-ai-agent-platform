"""严格应用单个文本文件的 unified diff（``apply_team_patch`` 的纯函数部分）。

只认 ``diff -u`` 的标准输出：一对 ``---`` / ``+++`` 文件头 + 一个或多个 ``@@``
hunk。文件头里的路径只用于格式校验，**不参与定位**——目标文件由调用方给出的
``file_path`` 决定。这里不处理 git 扩展头、二进制、重命名、改 mode，遇到即拒绝。

不做 fuzz：hunk 的上下文与删除行必须与原文严格一致；行号也必须是原件里的行号
（``diff -u`` 的 ``+`` 行号按前一个 hunk 的增减自动偏移，不是用来定位的）。
"""
from __future__ import annotations

import re
from dataclasses import dataclass


class TeamPatchError(ValueError):
    """补丁格式错误，或补丁上下文与当前文件不匹配。"""


@dataclass(frozen=True)
class TeamPatchApplyResult:
    text: str
    hunks: int
    added_lines: int
    removed_lines: int
    changed: bool


_HUNK_HEADER_RE = re.compile(
    r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(?:.*)$"
)
_NO_NEWLINE_MARKER = "\\ No newline at end of file"
#: 这些行出现在首个 hunk 之前，说明拿到的不是单纯的 ``diff -u`` 补丁。
_UNSUPPORTED_HEADER_PREFIXES = (
    "diff --git ",
    "GIT binary patch",
    "Binary files ",
    "old mode ",
    "new mode ",
    "rename from ",
    "rename to ",
    "similarity index ",
    "index ",
)


def _split_content_lines(text: str) -> list[str]:
    """像文件内容那样切行，保留每行的换行符（只有 ``\\n`` 算行尾）。"""
    if not text:
        return []
    lines = text.split("\n")
    out = [line + "\n" for line in lines[:-1]]
    if lines[-1]:
        out.append(lines[-1])
    return out


def _parse_patch(patch_text: str) -> list[tuple[int, int, int, int, list[tuple[str, str]]]]:
    """把补丁解析成 ``[(old_start, old_count, new_start, new_count, entries)]``。"""
    lines = patch_text.split("\n")
    while lines and lines[-1] == "":
        lines.pop()
    while lines and lines[0] == "":
        lines.pop(0)
    if len(lines) < 3 or not lines[0].startswith("--- ") or not lines[1].startswith("+++ "):
        raise TeamPatchError(
            "补丁格式不正确：需要 diff -u 的输出（--- 文件头、+++ 文件头，然后 @@ hunk）。"
        )

    i = 2
    hunks: list[tuple[int, int, int, int, list[tuple[str, str]]]] = []
    while i < len(lines):
        line = lines[i]
        if not line.startswith("@@"):
            if line.startswith("--- ") or line.startswith("+++ ") or line.startswith("diff --git "):
                raise TeamPatchError(
                    "补丁包含多个文件头：apply_team_patch 一次只改一个文件。"
                )
            if line[:1] in {" ", "+", "-"}:
                raise TeamPatchError("补丁 hunk 的行数与声明不符（有多余的行）。")
            prefix = next(
                (p for p in _UNSUPPORTED_HEADER_PREFIXES if line.startswith(p)),
                None,
            )
            if prefix is not None:
                raise TeamPatchError(
                    "补丁包含不支持的 Git 扩展头或二进制标记（"
                    f"{prefix.strip()}）；请直接传 diff -u 的纯文本补丁。"
                )
            raise TeamPatchError(f"补丁格式不正确：第 {i + 1} 行不是 @@ hunk 头。")
        match = _HUNK_HEADER_RE.match(line)
        if not match:
            raise TeamPatchError(f"补丁格式不正确：无法解析 hunk 头 {line[:80]!r}。")
        old_start = int(match.group(1))
        old_count = int(match.group(2) or 1)
        new_start = int(match.group(3))
        new_count = int(match.group(4) or 1)
        i += 1

        entries: list[tuple[str, str]] = []
        old_used = 0
        new_used = 0

        def _consume_no_newline_marker() -> None:
            """`\\ No newline at end of file`：作用在紧邻的前一行上。"""
            if not entries:
                raise TeamPatchError("补丁格式不正确：no-newline 标记前面没有内容行。")
            tag, content = entries[-1]
            if not content.endswith("\n"):
                raise TeamPatchError(
                    "补丁格式不正确：同一行不能重复出现 no-newline 标记。"
                )
            # marker 声明对应的一侧已经到文件末尾：此时该侧在 hunk 中不能还有
            # 待消费的行。否则像「+X / marker / +Y」会被静默拼成一行。
            if tag in {" ", "-"} and old_used != old_count:
                raise TeamPatchError(
                    "补丁格式不正确：no-newline 标记只能附着在旧文件最后一行"
                    "（其后仍有旧文件内容）。"
                )
            if tag in {" ", "+"} and new_used != new_count:
                raise TeamPatchError(
                    "补丁格式不正确：no-newline 标记只能附着在新文件最后一行"
                    "（其后仍有新文件内容）。"
                )
            entries[-1] = (tag, content[:-1])

        while True:
            if old_used == old_count and new_used == new_count:
                while i < len(lines) and lines[i].startswith("\\"):
                    if lines[i].strip() != _NO_NEWLINE_MARKER:
                        raise TeamPatchError(
                            f"补丁格式不正确：无法识别的转义行 {lines[i]!r}。"
                        )
                    _consume_no_newline_marker()
                    i += 1
                break
            if i >= len(lines):
                break
            raw = lines[i]
            if raw.startswith("\\"):
                if raw.strip() != _NO_NEWLINE_MARKER or not entries:
                    raise TeamPatchError(f"补丁格式不正确：无法识别的转义行 {raw!r}。")
                _consume_no_newline_marker()
                i += 1
                continue
            tag = raw[:1]
            if tag not in {" ", "+", "-"}:
                break
            entries.append((tag, raw[1:] + "\n"))
            if tag in {" ", "-"}:
                old_used += 1
            if tag in {" ", "+"}:
                new_used += 1
            i += 1

        if not entries:
            raise TeamPatchError(f"补丁格式不正确：第 {i} 行的 hunk 没有内容。")
        if old_used != old_count or new_used != new_count:
            raise TeamPatchError(
                "补丁 hunk 的行数与声明不符："
                f"原文件应为 {old_count} 行、新文件应为 {new_count} 行，"
                f"实际 {old_used} / {new_used}。"
            )
        hunks.append((old_start, old_count, new_start, new_count, entries))

    if not hunks:
        raise TeamPatchError("补丁没有任何 hunk。")
    return hunks


def apply_unified_diff(original: str, patch_text: str) -> TeamPatchApplyResult:
    """把一个单文件 unified diff 严格应用到 ``original`` 文本上。"""
    if "\x00" in original or "\x00" in patch_text:
        raise TeamPatchError("补丁不支持二进制文件（文本中包含 NUL 字节）。")
    hunks = _parse_patch(patch_text)
    old_lines = _split_content_lines(original)
    new_lines: list[str] = []
    cursor = 0
    added = 0
    removed = 0

    for hunk_index, (old_start, old_count, new_start, new_count, entries) in enumerate(hunks):
        if old_count:
            start_index = old_start - 1
        else:
            start_index = old_start
        if start_index < 0 or start_index < cursor or start_index > len(old_lines):
            raise TeamPatchError(
                f"补丁第 {hunk_index + 1} 个 hunk 的旧文件行号越界或与前一个 hunk 重叠。"
            )
        # new_start 描述重建后的文件：hunk 之前新建了多少行必须与前面累计的一致。
        expected_new_before = new_start if new_count == 0 else new_start - 1
        actual_new_before = len(new_lines) + (start_index - cursor)
        if expected_new_before != actual_new_before:
            raise TeamPatchError(
                f"补丁第 {hunk_index + 1} 个 hunk 的新文件行号与前面的变更对不上。"
            )
        new_lines.extend(old_lines[cursor:start_index])
        cursor = start_index

        for tag, content in entries:
            if tag == "+":
                new_lines.append(content)
                added += 1
                continue
            if cursor >= len(old_lines) or old_lines[cursor] != content:
                raise TeamPatchError(
                    f"补丁上下文不匹配（第 {hunk_index + 1} 个 hunk，原文件第 {cursor + 1} 行）。"
                    "请重新读取当前文件并重新生成补丁。"
                )
            if tag == " ":
                new_lines.append(content)
            else:  # "-"
                removed += 1
            cursor += 1

    new_lines.extend(old_lines[cursor:])
    # hunk 结束时对应侧已无内容，不代表整个文件已经结束：hunk 之外还可能有
    # 未展示的尾行。重建后只要非末行缺少换行，就说明 no-newline 标记位置不合法。
    for line_index, line in enumerate(new_lines[:-1], start=1):
        if not line.endswith("\n"):
            raise TeamPatchError(
                "补丁格式不正确：no-newline 标记只能附着在文件最后一行"
                f"（重建后第 {line_index} 行之后仍有内容）。"
            )
    text = "".join(new_lines)
    return TeamPatchApplyResult(
        text=text,
        hunks=len(hunks),
        added_lines=added,
        removed_lines=removed,
        changed=text != original,
    )
