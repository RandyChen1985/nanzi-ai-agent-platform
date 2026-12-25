"""SKILL.md Frontmatter 解析与技能附件隐式指令构建。"""
from __future__ import annotations

import logging
import os
import re
from typing import Any, Dict, List, Optional

from app.utils.group_name import GROUP_NAME_MAX_LEN, normalize_group_name

logger = logging.getLogger(__name__)

USER_MESSAGE_CONTEXT_DIVIDER = "\n\n---\n\n"

# 平台前端/后端在 USER_MESSAGE_CONTEXT_DIVIDER 后拼接的附件提示特征。
# 只有分隔符后出现这些已知特征时才视为平台附件上下文块，避免误截用户自己写的 Markdown `---`。
_ATTACHMENT_CONTEXT_MARKERS = (
    "用户本轮已",
    "用户本轮挂载的技能",
    "skills meta 为：",
    "💡 以下引用的是历史记忆",
    "<system_injected_attachments>",
    "<backend_injected_attachments>",
)


def extract_plain_user_query(text: Optional[str]) -> str:
    """提取剥离平台附件提示块后的纯用户提问文本。

    前端（``useChatAttachments.appendAttachmentContext``）与后端（``enrich_messages_with_skill_meta``）
    会在 ``\\n\\n---\\n\\n`` 之后拼接技能/知识库/文件等附件说明，这些说明本身带有
    「技能」「执行」「加载」等词。若直接拿整段字符串去做意图判定、工具促发或技能扫描，
    会触发 ``PLATFORM_SELF_HELP`` 误拦截并强推文档检索。

    只在分隔符后确实命中平台附件提示特征时才截断，普通 Markdown 水平线不受影响。
    """
    raw = str(text or "")
    if not raw:
        return ""
    if USER_MESSAGE_CONTEXT_DIVIDER not in raw:
        return raw.strip()
    user_part, ctx_part = raw.split(USER_MESSAGE_CONTEXT_DIVIDER, 1)
    if any(marker in ctx_part for marker in _ATTACHMENT_CONTEXT_MARKERS):
        return user_part.strip()
    return raw.strip()


SKILL_RESOURCE_LIST_MAX_ENTRIES = 200
SKILL_RESOURCE_LIST_MAX_DEPTH = 4
SKILL_READ_MAX_CHARS = 56_000


def format_skill_resource_tree(
    skill_dir: str,
    *,
    max_entries: int = SKILL_RESOURCE_LIST_MAX_ENTRIES,
    max_depth: int = SKILL_RESOURCE_LIST_MAX_DEPTH,
) -> str:
    """列出技能包内附带资源（路径相对技能目录，排除 SKILL.md 与隐藏项）。

    由预载注入与 ``read_skill_instruction`` 共用，确保模型预载完 SKILL.md 后即可直接
    知道 ``references/``、``scripts/`` 等相对路径，不必为拿清单再重读一次 SKILL.md。
    """
    if not skill_dir or not os.path.isdir(skill_dir):
        return ""
    entries: list[str] = []
    truncated = False
    root = os.path.abspath(skill_dir)
    for current, dirnames, filenames in os.walk(root, followlinks=False):
        depth = 0 if current == root else os.path.relpath(current, root).count(os.sep) + 1
        dirnames[:] = sorted(
            name for name in dirnames if not name.startswith(".") and name != "__pycache__"
        )
        if depth >= max_depth:
            if dirnames:
                truncated = True
            dirnames[:] = []
        rel_dir = os.path.relpath(current, root)
        for filename in sorted(filenames):
            if filename.startswith(".") or filename == "SKILL.md":
                continue
            if len(entries) >= max_entries:
                truncated = True
                break
            rel = filename if rel_dir == os.curdir else os.path.join(rel_dir, filename)
            entries.append(rel.replace(os.sep, "/"))
        if len(entries) >= max_entries:
            break
    if not entries and not truncated:
        return ""
    lines = [f"- {entry}" for entry in entries]
    if truncated:
        lines.append(
            f"- …（清单已截断：最多列 {max_entries} 条 / "
            f"{max_depth} 层；需要完整目录请用 directory_tree_navigator 或 Bash）"
        )
    return "\n".join(lines)


def clip_skill_text(text: str, *, max_chars: int = SKILL_READ_MAX_CHARS) -> tuple[str, int]:
    """把超长技能正文裁成「70% 开头 + 30% 结尾」，并显式标注中间省略字符数。

    技能尾部的「禁止事项 / 输出格式 / 异常处理 / <HARD-GATE>」最容易在简单头部截断时
    丢失，预载与 ``read_skill_instruction`` 共用本函数以保留首尾关键规则。
    """
    if max_chars <= 0 or len(text) <= max_chars:
        return text, 0
    head_chars = int(max_chars * 0.7)
    tail_chars = max_chars - head_chars
    omitted = len(text) - max_chars
    marker = f"\n… [中间省略 {omitted} 字符；共 {len(text)} 字符] …\n"
    return f"{text[:head_chars]}{marker}{text[-tail_chars:]}", omitted

# `enabled` 的真值白名单。与 SkillPolicy._parse_bool_config 同一语义：只认这些为「启用」。
_TRUTHY_FLAGS = frozenset({"1", "true", "yes", "on"})


def is_skill_enabled(meta: Optional[Dict[str, Any]], default: bool = True) -> bool:
    """技能是否启用——全平台**唯一**的判定来源。

    ``enabled`` 在 frontmatter / JSON 里本来是字符串（``"true"`` / ``"false"``），但人工编辑
    SKILL.md 时完全可能写成 ``False``、``TRUE``。此前有三套口径：运行时 ``skill_resolver``
    用大小写敏感的 ``!= "false"``、技能注入用白名单解析、而智能体作用域候选清单用大小写
    不敏感的 ``.lower() != "false"``。

    最直接的后果是「列不出来所以禁不掉」：SKILL.md 里手写 ``enabled: False`` 时运行时
    **照样加载**（敏感比较认不出），唯独候选清单把它剔除，于是管理员在弹框里看不到它，
    自然也无法禁用它。三套合并成一套后，这类口径漂移不会再出现。
    """
    if not meta:
        return default
    raw = meta.get("enabled")
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() in _TRUTHY_FLAGS


#: SKILL.md 顶部 YAML Frontmatter 的**唯一**匹配口径（解析与改写共用）。
#:
#: 必须容忍两种尾部写法，否则「文件看起来有 frontmatter，但平台认不出来」：
#:
#: * 闭合分隔符后还有正文（常规写法）；
#: * 闭合分隔符就是文件结尾、后面没有换行——手写 SKILL.md 的常见形态。旧正则要求
#:   闭合符后必须跟着换行，于是这类文件被当成「没有 frontmatter」：列表里按
#:   ``enabled: true`` 显示、点「禁用」却返回 400，永远禁不掉。
_FRONTMATTER_RE = re.compile(
    # 闭合分隔符必须从**行首**开始。旧写法把其前面的换行设为可选，
    # 于是 `description: foo ---` / `# ------` 这种行尾也会被当成闭合；
    # 后面的 `enabled: false` 被截在块外，默认值把禁用技能当启用。
    r"^---[ \t]*\r?\n(?:(.*?)\r?\n)?---[ \t]*(?:\r?\n|$)",
    re.DOTALL,
)

#: 需要对 frontmatter **原文/偏移量**做改写（而不是只读字段）的调用方复用它，
#: 别各自再抄一份正则——抄出来的每一份都曾把「闭合符在文件末尾」判成「没有 frontmatter」。
SKILL_FRONTMATTER_PATTERN = _FRONTMATTER_RE


def _frontmatter_root_indent(block: str) -> int:
    """frontmatter 块根映射的缩进。

    以第一条真正的映射内容行确定根缩进：不能取「所有行最小缩进」，注释行/flow 集合
    或 quoted scalar 的续行可以在第 0 列，会把根键误判成嵌套，导致 enabled=false
    被解析回默认 true。完全没有内容（仅空行/注释）时返回 0。
    """
    for raw in block.splitlines():
        stripped = raw.lstrip(" \t")
        if not stripped or stripped.startswith("#"):
            continue
        return len(raw) - len(stripped)
    return 0


def _frontmatter_strip_root_indent(raw_line: str, base_indent: int) -> str:
    """只对确实以根缩进空白开头的行剥离根缩进；顶格续行保持原样，不能被截字。"""
    if base_indent and raw_line[:base_indent].strip(" \t") == "":
        return raw_line[base_indent:]
    return raw_line


def parse_skill_frontmatter_text(skill_id: str, content: str) -> Dict[str, str]:
    """从 SKILL.md **文本**解析 frontmatter（与 :func:`parse_skill_frontmatter` 同一口径）。

    单独暴露出来是给「内容已读进内存」的调用方用（沙箱预铺、收录前检查、发布快照预览）：
    它们此前各自复制了一份更严格的正则，于是同一条 SKILL.md 在平台解析里「有 frontmatter」、
    在预铺里却「缺 name/description」被丢弃。
    """
    meta: Dict[str, str] = {
        "id": skill_id,
        "name": skill_id,
        "description": "",
        "enabled": "true",
    }
    text = str(content or "").lstrip("\ufeff")
    match = _FRONTMATTER_RE.match(text)
    if match:
        block = match.group(1) or ""
        base_indent = _frontmatter_root_indent(block)
        for raw_line in block.splitlines():
            line = _frontmatter_strip_root_indent(raw_line, base_indent)
            # 与根映射同缩进的才是顶层键值；更深缩进是嵌套 YAML 子块，不能
            # 让其中的同名键（如 metadata:\n  enabled: false）污染顶层。
            if line and line[0] in (" ", "\t"):
                continue
            if ":" in line:
                key, value = line.split(":", 1)
                meta[key.strip().lower()] = value.strip().strip('"').strip("'")
    if "enabled" not in meta:
        meta["enabled"] = "true"
    return meta


def _is_top_level_frontmatter_key(line: str, wanted_lower: str) -> bool:
    """判断一行是否为顶层（零缩进）的目标 YAML 键（兼容 `key : value` 冒号前空白写法）。"""
    if not line or line[0] in (" ", "\t") or ":" not in line:
        return False
    return line.split(":", 1)[0].strip().lower() == wanted_lower


def _atomic_write_text(file_path: str, content: str) -> None:
    """以同文件系统的隐藏临时文件 + os.replace 原子覆写 SKILL.md。

    优先把临时文件放在**技能目录的父目录**（避免污染技能目录触发快照隐藏文件校验）；
    若父目录只读或与技能目录跨文件系统（EXDEV），自动回退到技能目录同级临时文件；
    同时对 NFS/FUSE 等不支持 chmod 的卷容错。
    """
    import errno
    import tempfile

    abs_path = os.path.abspath(file_path)
    skill_dir = os.path.dirname(abs_path) or "."
    parent_dir = os.path.dirname(skill_dir) or skill_dir
    try:
        original_mode = os.stat(abs_path).st_mode & 0o777
    except OSError:
        original_mode = 0o644

    candidate_dirs = [parent_dir] if parent_dir == skill_dir else [parent_dir, skill_dir]
    last_exc: OSError | None = None
    for idx, tmp_dir in enumerate(candidate_dirs):
        tmp_path: str | None = None
        try:
            fd, tmp_path = tempfile.mkstemp(prefix=".skill-md-", dir=tmp_dir)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(content)
            try:
                os.chmod(tmp_path, original_mode)
            except OSError:
                pass
            os.replace(tmp_path, abs_path)
            return
        except OSError as exc:
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
            last_exc = exc
            # 仅在首个候选父目录遇到跨卷/只读/权限问题时回退同目录临时文件
            if idx == 0 and exc.errno in (errno.EXDEV, errno.EACCES, errno.EROFS, errno.EPERM):
                continue
            raise
    if last_exc is not None:
        raise last_exc


def parse_skill_frontmatter(skill_id: str, skill_md_path: str) -> Dict[str, str]:
    """从 SKILL.md 顶部 YAML Frontmatter 提取 name / description 等元数据。"""
    if os.path.islink(skill_md_path):
        # 不读软链目标（防读库外文件）；同时不能按「无 frontmatter 默认 enabled」处理，
        # 否则列表/发现会把这个软链技能当启用技能铺进沙箱。标成禁用即从发现中排除。
        meta = parse_skill_frontmatter_text(skill_id, "")
        meta["enabled"] = "false"
        return meta
    if not os.path.exists(skill_md_path):
        return parse_skill_frontmatter_text(skill_id, "")
    try:
        with open(skill_md_path, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read(32768)
        return parse_skill_frontmatter_text(skill_id, content)
    except Exception:
        return parse_skill_frontmatter_text(skill_id, "")


def toggle_skill_enabled_in_file(skill_md_path: str, enabled: bool) -> bool:
    """在 SKILL.md 的 YAML Frontmatter 中修改或插入 enabled 状态。

    没有 frontmatter 时**补一份**而不是失败：``parse_skill_frontmatter`` 在所有情况下
    都给出 ``enabled``（缺省 ``"true"``），也就是说第三方导入 / 手写的纯 Markdown 技能
    在列表里就是「已启用」。旧实现在这里返回 ``False``，调用方只能报 400，于是那种技能
    **永远禁不掉**——列表说启用、按钮点不动，且没有任何别的入口能改。
    """
    if not os.path.exists(skill_md_path) or os.path.islink(skill_md_path):
        return False
    try:
        with open(skill_md_path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
        # 与 parse_skill_frontmatter 同样的 BOM 容忍：BOM 留在原处会让 ^--- 匹配失败，
        # 从而把「有 frontmatter」误判成「没有」并再补一份重复的块。
        content = content.lstrip("\ufeff")
        enabled_line = f"enabled: {str(bool(enabled)).lower()}"

        match = _FRONTMATTER_RE.match(content)
        if match:
            yaml_block = match.group(1) or ""
            rest_content = content[match.end():]

            new_lines = []
            has_enabled = False
            base_indent = _frontmatter_root_indent(yaml_block)
            for raw_line in yaml_block.splitlines():
                line = _frontmatter_strip_root_indent(raw_line, base_indent)
                if _is_top_level_frontmatter_key(line, "enabled"):
                    if not has_enabled:
                        new_lines.append(enabled_line)
                        has_enabled = True
                    continue
                new_lines.append(line)

            if not has_enabled:
                new_lines.append(enabled_line)

            new_yaml_block = "\n".join(new_lines)
            new_content = f"---\n{new_yaml_block}\n---\n{rest_content}"
        else:
            # 纯 Markdown / 无 frontmatter：整份正文原样保留，只补一个最小 frontmatter。
            body = content.lstrip("\n")
            new_content = f"---\n{enabled_line}\n---\n\n{body}"

        _atomic_write_text(skill_md_path, new_content)
        # 启用/禁用必须立刻生效：技能发现有 10 秒 TTL 缓存，不清的话禁用后的技能
        # 还能被沙箱拉起来执行（缓存键只看目录 mtime，改文件内容不动它）。
        try:
            from app.services.ai.runtime.agentscope.workspace import (
                invalidate_skill_discovery_cache,
            )

            invalidate_skill_discovery_cache(reason="toggle_skill_enabled")
        except Exception:  # noqa: BLE001 - 缓存失效失败不该让开关写入回滚
            pass
        return True
    except Exception:
        pass
    return False


#: 业务分组在 SKILL.md frontmatter 里的键名。
#:
#: 为什么分组存**文件**而不是建表：技能本体就是目录 + SKILL.md（列表由扫目录解析得出），
#: 它能被直接编辑、导入导出、分享给同事、发布成平台版本。这些路径都会搬运文件，却不会
#: 顺带更新数据库——分组一旦落在库里，搬运一次就丢一次，双源必然漂移。写进 frontmatter
#: 则复制/分享/发布天然带着走，且解析层是通用键值，连迁移都不需要。
SKILL_GROUP_KEY = "group"

#: 分组名长度上限。与 `meta_datasets.group_name` 的 VARCHAR(64) 对齐，避免同一套「业务
#: 分组」在两类资源上长度口径不同；frontmatter 本身不限长，超长直接截断而不是报错。
SKILL_GROUP_MAX_LEN = GROUP_NAME_MAX_LEN


def normalize_skill_group(raw: Any) -> Optional[str]:
    """分组名归一：直接复用 `app/utils/group_name.py` 的同一份实现。

    技能这边只多一层顾虑——换行必须折掉：值会被原样写进 frontmatter，而 frontmatter 是
    逐行 ``key: value`` 解析的，带换行的值会把后面半行变成新的键，等于把文件写坏。
    统一实现里 `str.split()` 已经把所有空白（含换行、制表符、连续空格）折成单个空格，
    比原先只折 ``[\r\n]+`` 更严；否则「研发效能\tA」会带着制表符进页签。
    """
    return normalize_group_name(raw)


def get_skill_group(meta: Optional[Dict[str, Any]]) -> Optional[str]:
    """从解析后的 frontmatter 取业务分组（缺失 / 空白 → ``None``）。"""
    if not meta:
        return None
    return normalize_skill_group(meta.get(SKILL_GROUP_KEY))


def build_default_skill_md(
    name: str,
    description: str,
    group: Optional[str] = None,
) -> str:
    """新建技能时的默认 SKILL.md（平台技能与个人技能**共用这一份**）。

    此前两个接口各拼一份完全相同的字符串，加字段就得改两处、漏一处就是「个人技能能填
    分组、平台技能填了丢」。分组为空时输出与历史模板逐字一致，不需要回填旧文件。
    """
    safe_name = " ".join(str(name or "").split())
    safe_desc = " ".join(str(description or "").split())
    lines = [
        "---",
        f"name: {safe_name}",
        f"description: {safe_desc}",
    ]
    normalized = normalize_skill_group(group)
    if normalized:
        lines.append(f"{SKILL_GROUP_KEY}: {normalized}")
    lines.extend(
        [
            "---",
            "",
            f"# {safe_name}",
            "",
            "在此处编写该技能的具体战术规范、操作流程与 <HARD-GATE> 红线守则。",
        ]
    )
    return "\n".join(lines) + "\n"


def set_skill_group_in_file(skill_md_path: str, group: Optional[str]) -> bool:
    """在 SKILL.md 的 frontmatter 里设置（或清除）业务分组，返回是否写成功。

    与 :func:`toggle_skill_enabled_in_file` 同一套做法：只动 frontmatter 里那一行，
    正文一个字节都不碰。**不做整文件覆盖**——调用方拿着列表数据覆盖 SKILL.md，
    稍有时序差（期间有人在网页编辑器里改过）就会把用户的正文冲掉。

    ``group`` 传空/空白表示清除该行（回到「未分组」）；文件没有 frontmatter 时按需补一份。
    """
    if not os.path.exists(skill_md_path) or os.path.islink(skill_md_path):
        return False
    try:
        with open(skill_md_path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
        # 与解析侧同样的 BOM 容忍：BOM 留在原处会让 ^--- 匹配失败，从而误判「没有
        # frontmatter」并再补一份重复的块。
        content = content.lstrip("\ufeff")
        normalized = normalize_skill_group(group)

        match = _FRONTMATTER_RE.match(content)
        if match:
            yaml_block = match.group(1) or ""
            rest_content = content[match.end():]

            new_lines: List[str] = []
            has_group = False
            base_indent = _frontmatter_root_indent(yaml_block)
            for raw_line in yaml_block.splitlines():
                line = _frontmatter_strip_root_indent(raw_line, base_indent)
                if _is_top_level_frontmatter_key(line, SKILL_GROUP_KEY):
                    if not has_group:
                        has_group = True
                        if normalized:
                            new_lines.append(f"{SKILL_GROUP_KEY}: {normalized}")
                    # 归一为空 = 删除这一行，重复顶层键一并去重
                    continue
                new_lines.append(line)

            if not has_group and normalized:
                new_lines.append(f"{SKILL_GROUP_KEY}: {normalized}")

            new_content = f"---\n" + "\n".join(new_lines) + f"\n---\n{rest_content}"
        else:
            if not normalized:
                # 没有 frontmatter 也就没有分组可改：直接视为成功，避免前端报「保存失败」
                return True
            body = content.lstrip("\n")
            new_content = f"---\n{SKILL_GROUP_KEY}: {normalized}\n---\n\n{body}"

        _atomic_write_text(skill_md_path, new_content)
        try:
            from app.services.ai.runtime.agentscope.workspace import (
                invalidate_skill_discovery_cache,
            )

            invalidate_skill_discovery_cache(reason="set_skill_group")
        except Exception:
            pass
        return True
    except Exception:
        logger.warning("[SkillGroup] 写入技能分组失败：%s", skill_md_path, exc_info=True)
        return False


def set_skill_frontmatter_field_in_file(
    skill_md_path: str,
    key: str,
    value: str,
    *,
    only_if_exists: bool = False,
) -> bool:
    """设置 / 覆盖 SKILL.md **顶层** frontmatter 的单个字段，原子写盘。

    用于平台技能重命名后同步 ``platform_skill_id``：目录名变了但 SKILL.md 里仍写着
    旧值，后续按 frontmatter 反查归属就会失配。只动顶层同名键，嵌套 YAML 子块保持
    原样；不做整文件重写，正文一个字节不碰。

    当 ``only_if_exists=True`` 时，仅在原 frontmatter 已经存在该顶层键时才写盘更新，
    不存在（或无 frontmatter）视为无需同步直接返回 ``True``，不污染手工/导入的普通技能。
    """
    if not key or not os.path.exists(skill_md_path) or os.path.islink(skill_md_path):
        return False
    try:
        with open(skill_md_path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
        content = content.lstrip("\ufeff")
        match = _FRONTMATTER_RE.match(content)
        if not match:
            return True if only_if_exists else False
        wanted = key.strip().lower()
        block = match.group(1) or ""
        base_indent = _frontmatter_root_indent(block)
        new_lines: List[str] = []
        has_field = False
        for raw_line in block.splitlines():
            line = _frontmatter_strip_root_indent(raw_line, base_indent)
            if _is_top_level_frontmatter_key(line, wanted):
                if not has_field:
                    new_lines.append(f"{key}: {value}")
                    has_field = True
                # 重复的顶层同名字段只保留第一份，防止历史上重复注入扩散
                continue
            new_lines.append(line)
        if not has_field:
            if only_if_exists:
                return True
            new_lines.append(f"{key}: {value}")
        new_content = f"---\n" + "\n".join(new_lines) + f"\n---\n{content[match.end():]}"
        _atomic_write_text(skill_md_path, new_content)
        return True
    except Exception:
        logger.warning(
            "[SkillMetadata] 写入 frontmatter 字段 %s 失败：%s",
            key,
            skill_md_path,
            exc_info=True,
        )
        return False


def format_skill_meta_text(meta: Dict[str, str]) -> str:
    """将 Frontmatter 格式化为隐式指令中的 meta 摘要。"""
    name = (meta.get("name") or meta.get("id") or "").strip()
    desc = (meta.get("description") or "").strip()
    parts: List[str] = []
    if name:
        parts.append(f"name: {name}")
    if desc:
        parts.append(f"description: {desc}")
    return ", ".join(parts) if parts else "（无 SKILL.md Frontmatter 元数据）"


# 挂载提示的固定开头：新文案、历史升级与清洗侧的身份识别都以它为锚点。
SKILL_HINT_PREFIX = "用户本轮已调用生态技能工作流："
# 历史格式的后半句：`…，对应的物理描述文件绝对路径是：/app/data/skills/<id>/SKILL.md。`
_LEGACY_HINT_TAIL = "，对应的物理描述文件绝对路径是："


def _skill_directory_hint(skill_dir: Optional[str] = None) -> str:
    """技能目录怎么找：调用方确知真实目录就给路径，否则指向技能资源读取工具。"""
    if skill_dir:
        return f"该技能目录的真实路径是：{skill_dir}"
    return (
        "如需读取该技能附带的脚本或资源（references/、scripts/ 等），"
        "请调用 read_skill_instruction 获取该技能的资源清单，再用 path 参数按需读取"
        "（例如 path=\"references/rules.md\"）；技能目录布局不保证可由技能 ID 推导，不要猜测固定路径"
    )


def _skill_hint_headline(skill_id: str, display_name: str, directory_hint: str) -> str:
    """挂载提示的说明行（不含 meta 行）——新文案与历史升级共用这一份口径。"""
    return (
        f"{SKILL_HINT_PREFIX}{display_name}（技能 ID：{skill_id}）。"
        f"其 SKILL.md 正文已随本轮上下文预载（以 System Prompt 中 [Active Skills Loaded] "
        f"的实际状态为准：已预载则直接按指令执行，若因数量上限仅加载摘要则按提示读取完整说明后再执行）；"
        f"{directory_hint}。"
    )


def build_skill_attachment_hint(
    skill_id: str,
    *,
    skill_name: Optional[str] = None,
    meta_override: Optional[Dict[str, Any]] = None,
    skill_dir: Optional[str] = None,
) -> str:
    """构建技能挂载隐式指令（技能 id、Frontmatter meta 与「正文已预载」说明）。

    **刻意不再拼 SKILL.md 的绝对路径。** 曾经写死的
    ``/app/data/skills/<技能 id>/SKILL.md`` 只在「平台容器 + 公共技能根」这一种组合下成立：

    - 个人技能的真身在 ``agent_workspaces/<user_key>/skills/<id>/``（见
      ``skill_resolver.get_user_personal_skills_dir``）；
    - Docker/K8s 沙箱里连 ``/app/data`` 都没有，只有挂到 ``/workspace`` 的用户工作区。

    模型照抄这条路径去 Read 只会拿到 ``File does not exist``——而技能正文本来就由
    ``SkillInjector`` 预载进上下文，这次读取纯属多余。只有需要读技能附带的脚本/资源时才
    需要目录，那时用平台内置的 ``list_accessible_directories`` 取真实位置；
    ``skill_dir`` 是给「调用方确知真实目录」场景的显式覆盖（不给就退回清单工具指引）。
    """
    if meta_override:
        meta = {
            "id": skill_id,
            "name": str(meta_override.get("name") or skill_id),
            "description": str(meta_override.get("description") or ""),
        }
    else:
        from app.core.config import settings

        skill_md_path = os.path.join(settings.SKILLS_DIR, skill_id, "SKILL.md")
        meta = parse_skill_frontmatter(skill_id, skill_md_path)

    display_name = (skill_name or meta.get("name") or skill_id).replace(" (技能)", "")
    meta_text = format_skill_meta_text(meta)
    headline = _skill_hint_headline(skill_id, display_name, _skill_directory_hint(skill_dir))
    return f"{headline}\nskills meta 为：{meta_text}"


def enrich_messages_with_skill_meta(messages: List[Dict[str, Any]]) -> None:
    """若最后一条 user 消息挂载技能但隐式指令缺少 meta，则补全或重建技能上下文块。"""
    if not messages:
        return
    last = messages[-1]
    files = last.get("files") or []
    skill_files = [f for f in files if f.get("type") == "skill"]
    if not skill_files:
        return
    content = last.get("content") or ""
    if "skills meta 为：" in content:
        return

    hints = []
    for sf in skill_files:
        skill_id = sf.get("url")
        if not skill_id:
            continue
        skill_name = (sf.get("filename") or "").replace(" (技能)", "")
        meta_override = sf.get("skillMeta") or sf.get("skill_meta")
        hints.append(
            build_skill_attachment_hint(
                skill_id,
                skill_name=skill_name,
                meta_override=meta_override,
            )
        )
    if not hints:
        return

    context_block = "\n\n".join(hints)
    if USER_MESSAGE_CONTEXT_DIVIDER in content:
        user_part, _ctx = content.split(USER_MESSAGE_CONTEXT_DIVIDER, 1)
        user_part = user_part.strip()
        if user_part:
            last["content"] = f"{user_part}{USER_MESSAGE_CONTEXT_DIVIDER}{context_block}"
        else:
            last["content"] = f"{USER_MESSAGE_CONTEXT_DIVIDER}{context_block}"
    elif content.strip():
        last["content"] = f"{content.strip()}{USER_MESSAGE_CONTEXT_DIVIDER}{context_block}"
    else:
        last["content"] = f"{USER_MESSAGE_CONTEXT_DIVIDER}{context_block}"


# 隐式指令里的「这条提示指向哪个技能」有两种形状，清洗时必须都认：
#
# 1. **新格式**（本模块 build_skill_attachment_hint 与前端 useChatAttachments 同源生成）：
#    `（技能 ID：<技能 id>）`——提示里不再出现任何文件系统路径；
# 2. **历史格式**（禁用这个特性上线之前就已落库的老会话）：`/app/data/skills/<技能 id>/SKILL.md`。
#
# 只认新格式会让老会话的提示清洗失效（那段 content 会随上下文窗口进模型），
# 只认旧格式则新提示完全无法定位技能——两条都必须留着。
SKILL_ID_MARKER_RE = re.compile(r"技能 ID[:：]\s*([^\s，,。；;、）)]+)")
SKILL_MD_ABSOLUTE_PATH_RE = re.compile(r"/app/data/skills/([^/\s]+)/SKILL\.md")

# 上下文块内部各条附件提示之间的分隔（前端 contextLines.join("\n\n") 与本模块 hints 拼接同源）
_CONTEXT_HINT_SEPARATOR = "\n\n"

FORBIDDEN_SKILL_ATTACHMENT_NOTICE = (
    "用户本轮挂载的技能「{skill_id}」已被管理员禁用，不可使用；"
    "其技能描述文件不可读取，禁止尝试读取或检索该技能的任何文件。"
)
DISABLED_SKILL_ATTACHMENT_NOTICE = (
    "用户本轮挂载的技能「{skill_id}」当前已停用（enabled=false），本轮不可使用；"
    "请勿假装已预载该技能或凭记忆编造其步骤。"
)


def forbidden_skill_attachment_notice(skill_id: str) -> str:
    """被禁技能的挂载说明：明确"不可用、不可读"，且**不带任何绝对路径**。"""
    return FORBIDDEN_SKILL_ATTACHMENT_NOTICE.format(skill_id=str(skill_id or "").strip())


def disabled_skill_attachment_notice(skill_id: str) -> str:
    """已停用技能的挂载说明：明确已停用，防止模型以为正文已预载而产生幻觉。"""
    return DISABLED_SKILL_ATTACHMENT_NOTICE.format(skill_id=str(skill_id or "").strip())


def _skill_attachment_id(item: Any) -> str:
    if not isinstance(item, dict) or item.get("type") != "skill":
        return ""
    return str(item.get("url") or "").strip()


# 技能来源口径（scope）的唯一取值。前端技能 chip 与 ``resource_scope`` 用
# ``global``/``personal``（对应 ``skill_resolver.SCOPE_GLOBAL/SCOPE_PERSONAL``），
# 历史载荷与文档里还出现过同义的 ``public``，这里一并认。
SKILL_SCOPE_PERSONAL = "personal"
SKILL_SCOPE_PUBLIC = "public"
_PERSONAL_SCOPE_ALIASES = frozenset({"personal"})
_PUBLIC_SCOPE_ALIASES = frozenset({"public", "global", "platform"})


def normalize_skill_scope(raw: Any, *, source: str = "") -> Optional[str]:
    """技能来源标记的**唯一**解析入口：``"personal"`` / ``"public"`` / ``None``（未指定）。

    为什么需要这一层：
    - 前端 ``EmbedChat.handleSelectSkill`` 把 scope 同时写进附件与 ``skillMeta``，取值是
      ``global``/``personal``；聊天接口又用 ``msg.model_dump()`` 把它带回服务端；
    - 历史载荷/文档里还有 ``public`` 这种同义写法，个人侧只认 ``personal``；
    - scope 决定"这一份技能属于谁"（个人技能按个人库解析、且永不属于公共禁用集合），
      因此任何**未知取值都按未指定处理**（等同公共口径）而绝不抛异常：它来自客户端载荷，
      不能因为一个拼错的值让整轮对话 500。

    ``source`` 只用于日志定位（如 ``ChatFile.scope``）；未知取值记 warning，便于发现契约漂移。
    """
    if raw is None:
        return None
    text = str(raw).strip().lower()
    if not text:
        return None
    if text in _PERSONAL_SCOPE_ALIASES:
        return SKILL_SCOPE_PERSONAL
    if text in _PUBLIC_SCOPE_ALIASES:
        return SKILL_SCOPE_PUBLIC
    logger.warning(
        "[SkillScope] 未知技能 scope=%r（来源：%s），按未指定（公共口径）处理",
        raw,
        source or "unknown",
    )
    return None


def is_personal_skill_scope(raw: Any) -> bool:
    """scope 是否指向个人技能（唯一判定来源：:func:`normalize_skill_scope`）。

    只认 ``personal``：其余取值（``global``/``public``/未知/缺省）都是公共口径。
    这样即使载荷写错，方向也是"当成公共技能"（既有行为），不会误把公共技能当个人技能放行。
    """
    return normalize_skill_scope(raw) == SKILL_SCOPE_PERSONAL


def is_personal_skill_attachment(item: Any) -> bool:
    """挂载项是否指向**个人技能**（个人技能与公共技能可能同名）。

    公开出来给 `services.ai.skills.policy` 复用：两处过滤（上下文清洗、显式挂载丢弃）
    必须同口径——只禁公共技能，同名个人技能不连坐。曾经因为各写一份，显式挂载那条
    漏了 scope 判定，同名个人技能被静默丢弃。

    scope 可能出现在附件顶层（``ChatFile.scope``）或 ``skillMeta``/``skill_meta`` 里
    （前端两处都发，历史消息不一定），因此两处都看；判定统一走
    :func:`is_personal_skill_scope`，不在这里再写一份字符串比较。
    """
    if not isinstance(item, dict):
        return False
    scopes = [item.get("scope")]
    meta = item.get("skillMeta") or item.get("skill_meta")
    if isinstance(meta, dict):
        scopes.append(meta.get("scope"))
    return any(is_personal_skill_scope(scope) for scope in scopes)


def _legacy_hint_display_name(line: str, skill_id: str) -> str:
    """从历史提示行里取显示名（取不到就退回技能 id）。"""
    body = line[len(SKILL_HINT_PREFIX):] if line.startswith(SKILL_HINT_PREFIX) else line
    name = body.split(_LEGACY_HINT_TAIL, 1)[0].replace(" (技能)", "").strip()
    return name or skill_id


def upgrade_legacy_skill_mount_hints(messages: List[Dict[str, Any]]) -> int:
    """把历史消息里带 SKILL.md 死路径的挂载提示就地升级成新文案，返回改写的消息条数。

    老会话里那段提示带着 ``/app/data/skills/<id>/SKILL.md``——对个人技能与 Docker/K8s
    沙箱都不成立，模型每轮都可能照抄着读一次、失败一次再绕过。这里只改**内存里的这一份
    快照**，不回写数据库：历史是用户自己的记录，读取侧净化即可（与禁用清洗同一原则）。

    只重写说明行，紧随的 ``skills meta 为：`` 行原样保留——重建 meta 要反过来解析旧文本，
    稍有歧义就会把 description 弄丢。
    """
    if not messages:
        return 0
    upgraded = 0
    for message in messages:
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if not isinstance(content, str) or not content:
            continue
        # 绝大多数消息不含旧提示：先整串快速判断一次，避免每条消息都拆行
        if SKILL_MD_ABSOLUTE_PATH_RE.search(content) is None:
            continue
        lines = content.split("\n")
        changed = False
        for index, line in enumerate(lines):
            if not line.startswith(SKILL_HINT_PREFIX):
                continue
            matched = SKILL_MD_ABSOLUTE_PATH_RE.search(line)
            if matched is None:
                continue
            skill_id = matched.group(1)
            lines[index] = _skill_hint_headline(
                skill_id,
                _legacy_hint_display_name(line, skill_id),
                _skill_directory_hint(),
            )
            changed = True
        if changed:
            message["content"] = "\n".join(lines)
            upgraded += 1
    return upgraded


# 兼容旧调用点的私有别名（实现只有上面那一份）
_skill_attachment_is_personal = is_personal_skill_attachment


def _skill_ids_in_hint_line(line: str) -> set[str]:
    """提取一行挂载提示指向的技能 id（新格式标记 + 历史绝对路径两种都要认）。"""
    return {
        str(skill_id).strip()
        for skill_id in (
            list(SKILL_ID_MARKER_RE.findall(line))
            + list(SKILL_MD_ABSOLUTE_PATH_RE.findall(line))
        )
        if str(skill_id).strip()
    }


def _rewrite_forbidden_skill_hints(
    content: str,
    blocked_ids: set[str],
    *,
    notice_builder=forbidden_skill_attachment_notice,
    casefold: bool = True,
) -> str:
    if not blocked_ids:
        return content
    blocked_exact = {str(skill_id).strip() for skill_id in blocked_ids}
    blocked_fold = {skill_id.casefold() for skill_id in blocked_exact}
    parts = content.split(_CONTEXT_HINT_SEPARATOR)
    rewritten: list[str] = []
    changed = False
    for part in parts:
        hit_ids: set[str] = set()
        # 只摘掉**属于被禁技能的那些行**，绝不整段替换：分段是按空行切的，用户完全可能
        # 在同段里追加自己的话（"把 /app/data/skills/gamma/SKILL.md 的流程跑一遍"）。
        # 整段替换会连用户原文一起删掉——模型看不到原始问题、user_query 被换成禁令文案
        # 影响路由与技能扫描，而且改写结果会写进历史、不可恢复。
        kept_lines: list[str] = []
        # 挂载提示是「说明行 + skills meta 行」一组：说明行被摘掉后，紧跟的 meta 行
        # 同样属于该技能（描述也是要一起收口的内容），必须一起摘掉。
        drop_following_meta = False
        for line in part.split("\n"):
            line_ids = {
                skill_id
                for skill_id in _skill_ids_in_hint_line(line)
                if (skill_id.casefold() in blocked_fold if casefold else skill_id in blocked_exact)
            }
            if line_ids:
                hit_ids |= line_ids
                drop_following_meta = True
                continue
            if drop_following_meta and line.strip().startswith("skills meta 为："):
                drop_following_meta = False
                continue
            drop_following_meta = False
            kept_lines.append(line)
        if not hit_ids:
            rewritten.append(part)
            continue
        changed = True
        notice = "\n".join(
            notice_builder(skill_id) for skill_id in sorted(hit_ids)
        )
        body = "\n".join(kept_lines).strip()
        rewritten.append(f"{body}\n{notice}" if body else notice)
    if not changed:
        return content
    return _CONTEXT_HINT_SEPARATOR.join(rewritten)


def sanitize_disabled_skill_context(
    messages: List[Dict[str, Any]],
    disabled_ids: Optional[Any] = None,
    *,
    disabled_scoped_ids: Optional[Any] = None,
) -> int:
    """就地清洗已停用（enabled=false）技能的挂载附件与提示文本，返回被移除的附件个数。

    与 :func:`sanitize_forbidden_skill_context` 同口径：停用技能不该在用户消息里继续
    保留「已随本轮上下文预载」的假提示，否则模型会空等预载或编造步骤。

    ``disabled_scoped_ids`` 是上下文步骤算出的 ``{(scope, skill_id)}``（scope 为
    ``personal`` / ``global``）：个人技能停用只清个人附件，不能连坐同名平台技能，
    反之亦然。技能 ID 按原始大小写精确比较（平台允许 ``Foo`` 与 ``foo`` 并存）。
    旧调用方只传 ``disabled_ids`` 时保留历史「不区分作用域」的含义。
    """
    disabled = {
        str(skill_id).strip()
        for skill_id in (disabled_ids or ())
        if str(skill_id).strip()
    }
    disabled_scoped: set[tuple[str, str]] = set()
    for entry in disabled_scoped_ids or ():
        if not isinstance(entry, (tuple, list)) or len(entry) != 2:
            continue
        raw_scope, raw_id = entry
        skill_id = str(raw_id or "").strip()
        if not skill_id:
            continue
        scope = (
            "personal"
            if normalize_skill_scope(raw_scope, source="disabled_skill_context") == "personal"
            else "global"
        )
        disabled_scoped.add((scope, skill_id))
    if not disabled and not disabled_scoped:
        return 0

    removed = 0
    # 正文提示没有 scope 字段；停用集合已经由上下文步骤按真实作用域算出，不能
    # 因为旧消息没有 files（或只留了正文提示）就跳过清洗。但若本条消息明确
    # 保留了同 ID 的另一作用域启用技能（如个人技能启用、同名全局技能停用），
    # 不能把正文里的合法提示误写成「已停用」。
    content_blocked_ids = set(disabled) | {
        skill_id for _scope, skill_id in disabled_scoped
    }
    for message in messages:
        if not isinstance(message, dict):
            continue
        files = message.get("files")
        kept: list[Any] = []
        kept_skill_ids: set[str] = set()
        removed_here = 0
        if isinstance(files, list):
            for item in files:
                if not (isinstance(item, dict) and item.get("type") == "skill"):
                    kept.append(item)
                    continue
                att_id = _skill_attachment_id(item)
                scope = "personal" if _skill_attachment_is_personal(item) else "global"
                if att_id and (att_id in disabled or (scope, att_id) in disabled_scoped):
                    removed_here += 1
                    continue
                if att_id:
                    kept_skill_ids.add(att_id)
                kept.append(item)
            if removed_here:
                message["files"] = kept
                removed += removed_here

        # 不区分作用域传入的 disabled 仍强制清洗；仅按 scoped 停用的 ID 在本条消息
        # 明确保留了同 ID 启用技能附件时不误伤正文提示。
        effective_content_blocked = set(disabled) | (content_blocked_ids - kept_skill_ids)
        if effective_content_blocked:
            content = message.get("content")
            if isinstance(content, str) and content:
                rewritten = _rewrite_forbidden_skill_hints(
                    content,
                    effective_content_blocked,
                    notice_builder=disabled_skill_attachment_notice,
                    casefold=False,
                )
                if rewritten != content:
                    message["content"] = rewritten
    return removed

def sanitize_forbidden_skill_context(
    messages: List[Dict[str, Any]],
    forbidden_ids: Optional[Any],
) -> int:
    """就地清洗被禁技能的挂载项与提示文本，返回被移除的附件个数。

    必须在 ``memory_service.add_message``（落库）与 ``enrich_messages_with_skill_meta``
    （依据 files 重建提示）**之前**调用：挂载提示会点名技能（新格式是「技能 ID」，
    历史格式还带着 SKILL.md 绝对路径），落库之后这段文本会随上下文窗口反复进模型。

    两条处理，缺一不可：
    1. ``files`` 里被禁技能附件直接移除（模型看不到"已挂载"这件事）；
    2. 已生成的提示文本改写成明确的不可用说明——只删附件不改文本的话，历史里旧提示
       仍会让模型以为该技能可用（历史格式还会把绝对路径一并带进模型）。

    个人技能（scope=personal）不受影响：产品口径是"禁的是平台发布的那一份"，
    用户自建的同名技能照旧可用，因此同名 id 先按 scope 排除再算禁用集合。
    "哪些附件属于个人技能"依据 :func:`is_personal_skill_attachment`（顶层 ``scope`` 与
    ``skillMeta.scope`` 两处都看，取值由 :func:`normalize_skill_scope` 归一），
    与 `services.ai.skills.policy.drop_forbidden_skill_items` 同一判定——两处若各写一套，
    显式挂载那条就会漏掉 scope 判定、把同名个人技能静默丢掉。
    """
    forbidden = {
        str(skill_id).strip()
        for skill_id in (forbidden_ids or ())
        if str(skill_id).strip()
    }
    if not forbidden or not messages:
        return 0
    forbidden_fold = {sid.casefold() for sid in forbidden}

    removed = 0
    for message in messages:
        if not isinstance(message, dict):
            continue
        files = message.get("files")
        skill_items = (
            [item for item in files if isinstance(item, dict) and item.get("type") == "skill"]
            if isinstance(files, list)
            else []
        )
        personal_ids_fold = {
            _skill_attachment_id(item).casefold()
            for item in skill_items
            if _skill_attachment_is_personal(item)
        }
        # 不能把「整条消息中某个 id 有个人版」当成该 id 全部免清洗：同一消息可以
        # 同时挂个人版与平台版（SkillCascadeMenu 明确支持同名双挂）。附件按 scope
        # 逐项判定；文本提示拿不到可靠的 scope 时，对仍存在全局版附件的 ID 一并重写，
        # 宁可让同 ID 个人版的提示也消失，也不能把被禁全局版提示留给模型。
        blocked_ids = {
            sid for sid in forbidden if sid.casefold() not in personal_ids_fold
        }
        for item in skill_items:
            if _skill_attachment_is_personal(item):
                continue
            att_id = _skill_attachment_id(item)
            if att_id and att_id.casefold() in forbidden_fold:
                blocked_ids.add(att_id)
        if not blocked_ids:
            continue

        if isinstance(files, list):
            kept = [
                item
                for item in files
                if not (
                    isinstance(item, dict)
                    and item.get("type") == "skill"
                    and not _skill_attachment_is_personal(item)
                    and _skill_attachment_id(item).casefold() in forbidden_fold
                )
            ]
            if len(kept) != len(files):
                removed += len(files) - len(kept)
                message["files"] = kept

        content = message.get("content")
        if isinstance(content, str) and content:
            rewritten = _rewrite_forbidden_skill_hints(content, blocked_ids)
            if rewritten != content:
                message["content"] = rewritten
    return removed
