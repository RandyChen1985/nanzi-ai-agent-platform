import os
import os.path
import logging
import re
import sqlite3
import pandas as pd
import json
import uuid
import ast
from bs4 import BeautifulSoup
from playwright.async_api import async_playwright
from typing import Optional, Dict, List, Any, Tuple
from app.core.context import get_current_agent_context
from app.services.ai.tools.tool_compat import tool

logger = logging.getLogger(__name__)

_LEGACY_SANDBOX_DIR = os.path.join("data", "sandbox")


def _resolve_sqlite_scratchpad_dir() -> str:
    """优先使用当前用户私有 sandbox；无 Agent 上下文时回退旧公共目录（单测/脚本）。"""
    from app.core.context import get_current_agent_context
    from app.utils.fs_access import get_user_sandbox_dir

    ctx = get_current_agent_context()
    if ctx and ctx.user_id is not None:
        user_info = {
            "user_id": ctx.user_id,
            "role": "admin" if ctx.is_admin else "user",
        }
        sandbox_dir = get_user_sandbox_dir(user_info)
        if sandbox_dir:
            return sandbox_dir
    return _LEGACY_SANDBOX_DIR


# 会话 id 只允许这四类字符：路径分隔符、"."、".." 全被排除，从源头断掉目录穿越。
_SQLITE_SESSION_ID_RE = re.compile(r"[^A-Za-z0-9_-]")
_SQLITE_SESSION_ID_MAX_LEN = 64

# ATTACH 能把任意 .db 文件（含平台其它用户的记忆只读副本）挂进当前连接，
# DETACH 则允许「挂上来读一把再卸掉」的绕过手法，两者一起拒绝。
_DENIED_SQLITE_ACTIONS = frozenset({sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH})


def _authorize_sqlite_action(action, arg1, arg2, db_name, trigger) -> int:
    """SQLite 授权回调：只拦截跨库挂载，常规表读写全部放行。"""
    if action in _DENIED_SQLITE_ACTIONS:
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


def _skip_spaces(sql: str, index: int) -> int:
    while index < len(sql) and sql[index].isspace():
        index += 1
    return index


def _match_keyword(sql: str, index: int, keyword: str) -> bool:
    """按词边界匹配关键字，避免 "recursivefoo" 被当成 "recursive"。"""
    if not sql.startswith(keyword, index):
        return False
    end = index + len(keyword)
    if end < len(sql) and (sql[end].isalnum() or sql[end] in "_$"):
        return False
    return True


def _skip_quoted(sql: str, index: int) -> int:
    """跳过一个 '...' / "..." / `...` / [...] 字面量，返回其后的下标。"""
    quote = sql[index]
    closer = "]" if quote == "[" else quote
    index += 1
    while index < len(sql):
        if sql[index] == closer:
            # SQL 中两个连续引号表示转义（'' / "" / ``），不结束字面量
            if quote != "[" and index + 1 < len(sql) and sql[index + 1] == closer:
                index += 2
                continue
            return index + 1
        index += 1
    return len(sql)


def _skip_paren_group(sql: str, index: int) -> int:
    """index 指向 '('，返回配对 ')' 之后的下标；不配对返回 -1。"""
    depth = 0
    while index < len(sql):
        ch = sql[index]
        if ch in "'\"`[":
            index = _skip_quoted(sql, index)
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return index + 1
        index += 1
    return -1


def _skip_cte_prefix(sql: str) -> int:
    """跳过 ``WITH [RECURSIVE] name [(cols)] AS [NOT] [MATERIALIZED] (...) [, ...]``。

    返回 CTE 定义之后主语句的起始下标；结构不合法时返回 -1。
    """
    index = _skip_spaces(sql, len("with"))
    if _match_keyword(sql, index, "recursive"):
        index = _skip_spaces(sql, index + len("recursive"))
    while True:
        if index < len(sql) and sql[index] in "\"`[":
            index = _skip_quoted(sql, index)
        else:
            start = index
            while index < len(sql) and (sql[index].isalnum() or sql[index] in "_$"):
                index += 1
            if start == index:
                return -1
        index = _skip_spaces(sql, index)
        # 可选的列名清单：name(a, b) AS (...)
        if index < len(sql) and sql[index] == "(":
            index = _skip_paren_group(sql, index)
            if index < 0:
                return -1
            index = _skip_spaces(sql, index)
        if not _match_keyword(sql, index, "as"):
            return -1
        index = _skip_spaces(sql, index + len("as"))
        if _match_keyword(sql, index, "not"):
            index = _skip_spaces(sql, index + len("not"))
        if _match_keyword(sql, index, "materialized"):
            index = _skip_spaces(sql, index + len("materialized"))
        if index >= len(sql) or sql[index] != "(":
            return -1
        index = _skip_paren_group(sql, index)
        if index < 0:
            return -1
        index = _skip_spaces(sql, index)
        if index < len(sql) and sql[index] == ",":
            index = _skip_spaces(sql, index + 1)
            continue
        return index


def _strip_sql_comments(sql: str) -> str:
    """去掉 SQL 注释后再做只读判定。

    注释可以出现在语句最前面（如 "-- 查一下\\nSELECT ..."），不剥掉就会把纯查询
    误判成写操作。扫描时跳过带引号的字面量，避免把 ``'a--b'`` 这类字符串内容当成
    注释删掉、破坏 CTE 括号配对。
    """
    sql = sql or ""
    out: List[str] = []
    index = 0
    while index < len(sql):
        ch = sql[index]
        if ch in "'\"`[":
            end = _skip_quoted(sql, index)
            out.append(sql[index:end])
            index = end
            continue
        if sql.startswith("--", index):
            newline = sql.find("\n", index)
            index = len(sql) if newline < 0 else newline
            out.append(" ")
            continue
        if sql.startswith("/*", index):
            end = sql.find("*/", index + 2)
            index = len(sql) if end < 0 else end + 2
            out.append(" ")
            continue
        out.append(ch)
        index += 1
    return "".join(out)


def _is_read_only_sql(sql: str) -> bool:
    """判定一条 SQL 是否会返回结果集（SELECT，或 WITH ... SELECT 形式的 CTE 查询）。

    旧实现用 ``sql.strip().upper().startswith("SELECT")``，导致 ``WITH ... SELECT``
    被当成写操作：既拿不到查询结果，还会多一次 conn.commit()。这里改为剥注释后按
    关键字判定，并显式跳过 CTE 定义部分，确认主语句确实是 SELECT（``WITH ... DELETE``
    这类写语句仍然判为写）。
    """
    body = _strip_sql_comments(sql).strip().lower()
    if not body:
        return False
    if re.match(r"select\b", body):
        return True
    if not re.match(r"with\b", body):
        return False
    main_index = _skip_cte_prefix(body)
    if main_index < 0:
        return False
    return bool(re.match(r"select\b", body[main_index:]))


@tool
def sqlite_scratchpad(sql: str, session_id: str, import_data: str = None) -> str:
    """
    会话隔离的轻量 SQLite 数据分析临时沙箱，用于执行数据清洗、多维 SQL 分析等，主库无污染。
    
    Args:
        sql: 要在 SQLite 中执行的 SQL 语句（SELECT / WITH ... SELECT 会返回结果表格）。
        session_id: 隔离会话的标识符，只允许字母、数字、下划线和短横线 (如 123、conv_abc-1)。
        import_data: 可选的 JSON 序列化数据（字典格式）。键为临时表名，值为字典列表（数据行）。
    """
    raw_session_id = str(session_id or "")
    safe_session_id = _SQLITE_SESSION_ID_RE.sub("", raw_session_id)
    # 为什么"清洗后与原值不一致就拒绝"而不是静默替换成安全值：'a/b' 与 'ab' 会落到
    # 同一个 db 文件，模型会误以为自己换到了另一个会话，既掩盖了越权尝试又制造串会话脏数据。
    if (
        not safe_session_id
        or safe_session_id != raw_session_id
        or len(safe_session_id) > _SQLITE_SESSION_ID_MAX_LEN
    ):
        return (
            "session_id 非法：只允许字母、数字、下划线和短横线，长度不超过 "
            f"{_SQLITE_SESSION_ID_MAX_LEN}。"
        )

    db_dir = os.path.realpath(_resolve_sqlite_scratchpad_dir())
    os.makedirs(db_dir, exist_ok=True)
    db_path = os.path.realpath(os.path.join(db_dir, f"sess_{safe_session_id}.db"))
    # 纵深防御：即使白名单将来被放宽，最终落盘路径也不允许逃出用户沙箱目录。
    if os.path.dirname(db_path) != db_dir:
        return "拒绝访问：SQLite 会话文件必须位于当前用户的沙箱目录内。"

    conn = None
    try:
        conn = sqlite3.connect(db_path)
        # 建连后立刻装授权回调，后续所有语句（含 import_data 触发的 SQL）都受它约束。
        conn.set_authorizer(_authorize_sqlite_action)
        
        # 1. 检查并导入临时数据
        if import_data:
            try:
                data_dict = json.loads(import_data)
                if isinstance(data_dict, dict):
                    for table_name, rows in data_dict.items():
                        if isinstance(rows, list) and len(rows) > 0:
                            df = pd.DataFrame(rows)
                            df.to_sql(table_name, conn, if_exists="replace", index=False)
            except Exception as import_err:
                return f"导入临时数据失败: {str(import_err)}"
                
        # 2. 执行 SQL 语句
        if _is_read_only_sql(sql):
            df_res = pd.read_sql_query(sql, conn)
            if df_res.empty:
                return "执行成功，查询结果为空。"
            try:
                return df_res.to_markdown(index=False)
            except ImportError:
                return df_res.to_string(index=False)
        else:
            cursor = conn.cursor()
            cursor.execute(sql)
            conn.commit()
            return f"SQL 语句执行成功。受影响行数: {cursor.rowcount}"
            
    except Exception as e:
        return f"SQLite 沙箱执行异常: {str(e)}"
    finally:
        if conn:
            conn.close()

async def _hydrate_team_acl_snapshot(user_info: Optional[Dict[str, Any]]) -> None:
    """列出团队目录前确保 `user_info` 里有授权快照（Redis 优先，未命中才回源）。

    本工具从 Agent 上下文拼出来的身份字典**不含** `fs_acl`，而 `is_team_path_allowed`
    是同步纯函数。不补这一次，团队路径对所有人（含被授权的人）都会判拒；补失败也
    只是判拒（fail-closed），不会误放行。
    """
    if not isinstance(user_info, dict):
        return
    try:
        # 同 `read_image`：用版本号驱动的刷新，长会话撤权后下一次列目录就看不到已撤掉的团队目录
        # （review H12）。有快照也要进来，版本没变时只有一次 Redis GET。
        from app.services.fs_share_access import refresh_acl_snapshot_if_stale

        await refresh_acl_snapshot_if_stale(user_info)
    except Exception:
        logger.debug("[directory_tree] priming fs acl snapshot failed", exc_info=True)


@tool
async def directory_tree_navigator(path: str, suffix: str = None, keyword: str = None) -> str:
    """
    分层或递归检索目标目录下的结构，支持按文件后缀和文件名关键字过滤。
    管理员可导航项目根目录与数据目录；普通用户仅允许导航授权根目录（公共目录、本人私有工作区及已授权的团队空间）。
    该工具只返回目录元数据，不读取文件内容。
    已知目标目录只需要查看树结构时使用；如果不确定可访问范围、权限或 Docker/宿主机路径映射，应先使用 list_accessible_directories。
    
    Args:
        path: 检索目标目录路径 (如 app/services)。
        suffix: 可选的后缀过滤 (如 .py)。
        keyword: 可选的文件名关键字模糊检索。
    """
    try:
        ctx = get_current_agent_context()
        is_admin = bool(getattr(ctx, "is_admin", False))
        user_info = None
        if ctx is not None and getattr(ctx, "user_id", None) is not None:
            dimensions = getattr(ctx, "user_dimensions", None) or {}
            user_name = None
            if isinstance(dimensions, dict):
                raw_name = dimensions.get("user_name") or dimensions.get("username")
                user_name = str(raw_name).strip() if raw_name is not None else None
                user_name = user_name or None
            user_info = {
                "user_id": ctx.user_id,
                "id": ctx.user_id,
                "user_name": user_name,
                "username": user_name,
                "role": "admin" if is_admin else "user",
            }

        from app.services.ai.runtime.agentscope.workspace import default_workspace_root
        from app.utils.fs_access import (
            get_team_root,
            get_user_private_workspace_root,
            is_other_user_workspace_path,
            is_team_fs_path,
            is_team_path_allowed,
        )

        workspace_root = os.path.realpath(default_workspace_root())
        private_workspace_root = get_user_private_workspace_root(user_info)
        if private_workspace_root:
            private_workspace_root = os.path.realpath(private_workspace_root)

        def is_hidden_workspace_path(candidate: str) -> bool:
            """避免从上层目录递归时泄露其他用户工作区。"""
            if is_admin:
                return False
            normalized = os.path.realpath(candidate)
            if normalized == workspace_root:
                return False
            if not normalized.startswith(workspace_root + os.sep):
                return False
            if private_workspace_root and (
                normalized == private_workspace_root
                or normalized.startswith(private_workspace_root + os.sep)
            ):
                return False
            return True

        project_root = os.path.abspath(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))))
        import posixpath

        raw_input = str(path or "").strip()
        translated_input = raw_input
        extra_allowed_roots: list[str] = []
        if raw_input == "/workspace" or raw_input.startswith("/workspace/"):
            norm_logical = posixpath.normpath(raw_input)
            if norm_logical != "/workspace" and not norm_logical.startswith("/workspace/"):
                return "安全拦截：普通用户只能导航公共目录和自己的私有工作区，禁止访问其他用户目录。"
            if norm_logical == "/workspace/public/docs" or norm_logical.startswith("/workspace/public/docs/"):
                from app.utils.fs_paths import get_data_base_dir

                docs_root = os.path.realpath(os.path.join(get_data_base_dir(), "docs"))
                rel = norm_logical[len("/workspace/public/docs") :].lstrip("/\\")
                candidate = os.path.realpath(os.path.join(docs_root, rel))
                try:
                    inside_docs = os.path.commonpath((candidate, docs_root)) == docs_root
                except ValueError:
                    inside_docs = False
                if not inside_docs:
                    return f"安全拦截：路径越界！禁止导航 {path}。"
                translated_input = candidate
                extra_allowed_roots.append(docs_root)
            else:
                if not private_workspace_root:
                    return f"安全拦截：无法定位当前用户工作区，禁止导航 {path}。"
                rel = norm_logical[len("/workspace") :].lstrip("/\\")
                candidate = os.path.realpath(os.path.join(private_workspace_root, rel))
                try:
                    inside_ws = os.path.commonpath((candidate, private_workspace_root)) == private_workspace_root
                except ValueError:
                    inside_ws = False
                if not inside_ws:
                    return "安全拦截：普通用户只能导航公共目录和自己的私有工作区，禁止访问其他用户目录。"
                translated_input = candidate
                extra_allowed_roots.append(private_workspace_root)

        abs_path = os.path.realpath(os.path.abspath(translated_input))
        # 授权根 = 用户真正可访问的那些（data 根 / 公共根 / 本人工作区 / 有授权的团队根），
        # 不再是「项目根 + 整个 /app」：后者会把源码、`.env`、其他挂载一并纳入导航范围
        # （review P2#10）。管理员对应的就是 data 根。
        from app.utils.fs_access import (
            get_allowed_fs_roots,
            is_forbidden_platform_skill_path,
        )
        from app.utils.fs_paths import get_data_base_dir

        data_base_real = os.path.realpath(get_data_base_dir())
        hidden_shared_dirs = (
            os.path.realpath(os.path.join(data_base_real, "uploads")),
            os.path.realpath(os.path.join(data_base_real, "generated_files")),
        )

        def is_hidden_shared_path(candidate: str) -> bool:
            """对非管理员隐藏全局共享 `data/uploads` 与 `data/generated_files`。"""
            if is_admin:
                return False
            real_candidate = os.path.realpath(candidate)
            return any(
                real_candidate == hidden_dir
                or real_candidate.startswith(hidden_dir + os.sep)
                for hidden_dir in hidden_shared_dirs
            )

        allowed_roots = [
            *[os.path.realpath(root) for root in get_allowed_fs_roots(user_info)],
            *[os.path.realpath(root) for root in extra_allowed_roots],
        ]
        # 仅管理员允许导航项目源码根目录；普通用户严格收口在授权根目录内，
        # 避免枚举仓库源码、`.env` 与其他非用户数据目录。
        if is_admin:
            allowed_roots.insert(0, os.path.realpath(project_root))

        # 团队路径的授权由后面的 `is_team_path_allowed` 严格判定（快照里可能只有某个空间），
        # 这里不当成「根之外」直接拒——否则只授权子目录的成员连空间根都进不去。
        team_root_early = os.path.realpath(get_team_root())
        at_team = abs_path == team_root_early or abs_path.startswith(team_root_early + os.sep)
        if not at_team and not any(
            os.path.commonpath((abs_path, root)) == root
            for root in allowed_roots
        ):
            return f"安全拦截：禁止导航授权范围之外的路径 {path}！"

        if not is_admin and is_hidden_shared_path(abs_path):
            return f"安全拦截：禁止导航全局共享目录 {path}！"

        if not is_admin and is_forbidden_platform_skill_path(abs_path, user_info):
            return f"安全拦截：该技能已被平台禁用，禁止导航 {path}！"

        if not is_admin and (
            is_hidden_workspace_path(abs_path)
            or (
                abs_path != workspace_root
                and is_other_user_workspace_path(abs_path, user_info)
            )
        ):
            return "安全拦截：普通用户只能导航公共目录和自己的私有工作区，禁止访问其他用户目录。"

        # 团队空间：`<data>/team/...` 在 `/app` 之下，上面的通用根校验放行整片团队目录树。
        # 必须按 fs_acl 快照单独收口：空间根/授权前缀的祖先可进（遍历放行），
        # 未授权空间与兄弟目录一律拒绝；没有身份上下文时按未授权处理。
        team_root = os.path.realpath(get_team_root())
        in_team = abs_path == team_root or abs_path.startswith(team_root + os.sep)
        if in_team:
            # 管理员不看快照（`is_team_path_allowed` 对 admin 恒 True），省一次 Redis/DB。
            if not is_admin:
                await _hydrate_team_acl_snapshot(user_info)
            if not is_team_path_allowed(abs_path, user_info):
                return f"安全拦截：无权访问团队空间路径 {path}（该空间未授权给当前用户）。"

        if not os.path.exists(abs_path):
            return f"错误：路径 {path} 不存在。"
            
        if not os.path.isdir(abs_path):
            return f"错误：{path} 不是一个目录。"

        result_lines = []
        for root, dirs, files in os.walk(abs_path, topdown=True):
            depth = root.replace(abs_path, '').count(os.sep)
            if depth > 4:
                dirs[:] = []
                continue

            # 团队空间的点目录（`.versions` 历史副本、`.trash` 回收站）对谁都不展示：
            # 与 HTTP 侧 `/fs/list` 的 `name.startswith(".")` 过滤同一口径。
            # 必须**逐目录**判：从 `<data>` 进来的那次调用 `in_team` 是 False，
            # 只看入参会把 `data/team/<slug>/.versions` 整片列出来（review P2#10）。
            in_team_here = is_team_fs_path(root) or root.startswith(team_root + os.sep)
            if in_team_here:
                dirs[:] = [d for d in dirs if not d.startswith(".")]

            # 软链：普通用户不展示也不递归（目标可能在授权根之外，名字/大小/类型都是泄露，
            # 下面 `os.path.getsize` 还会沿软链去读目标元数据）。但管理员要保留——
            # `data/docs/platform -> 外部目录` 这类运维布局是 fs_access 明文支持的，
            # 对管理员整片隐藏等于让他排查不到（review P1 复核）。
            if not is_admin:
                dirs[:] = [
                    d for d in dirs if not os.path.islink(os.path.join(root, d))
                ]
                files = [f for f in files if not os.path.islink(os.path.join(root, f))]

            if not is_admin:
                dirs[:] = [
                    directory
                    for directory in dirs
                    if not is_hidden_workspace_path(os.path.join(root, directory))
                    and not is_hidden_shared_path(os.path.join(root, directory))
                    and not is_forbidden_platform_skill_path(
                        os.path.join(root, directory), user_info
                    )
                ]
                # 团队剪枝必须**逐目录**判，不能只看入参：从 `<data>` 进来时 `in_team`
                # 为 False，`data/team/<未授权空间>` 会被当普通目录整片列出来
                # （名称 + 文件大小，直接违反「未授权空间列不出」）。
                dirs[:] = [
                    directory
                    for directory in dirs
                    if not is_team_fs_path(os.path.join(root, directory))
                    or is_team_path_allowed(os.path.join(root, directory), user_info)
                ]
                
            indent = "  " * depth
            rel_dir = os.path.basename(root) or root
            
            filtered_files = []
            for f in files:
                if in_team_here and f.startswith("."):
                    continue
                if suffix and not f.endswith(suffix):
                    continue
                if keyword and keyword.lower() not in f.lower():
                    continue
                entry_path = os.path.join(root, f)
                if not is_admin and (
                    is_hidden_shared_path(entry_path)
                    or is_forbidden_platform_skill_path(entry_path, user_info)
                ):
                    continue
                if not is_admin and is_team_fs_path(entry_path) and not is_team_path_allowed(
                    entry_path, user_info
                ):
                    continue
                filtered_files.append(f)
                
            if filtered_files or dirs:
                result_lines.append(f"{indent}📂 {rel_dir}/")
                for f in sorted(filtered_files):
                    f_path = os.path.join(root, f)
                    try:
                        sz = os.path.getsize(f_path)
                        sz_str = f"{round(sz/1024, 1)} KB" if sz > 1024 else f"{sz} Bytes"
                    except:
                        sz_str = "unknown"
                    result_lines.append(f"{indent}  📄 {f} ({sz_str})")
                    
        if not result_lines:
            return "检索完成，目录为空或没有匹配过滤条件的文件。"
            
        return "\n".join(result_lines[:200])
    except Exception as e:
        return f"导航目录树失败: {str(e)}"

@tool
async def web_renderer_and_snapshot(url: str) -> str:
    """
    通过 Playwright 无头模式异步加载渲染外部网页，捕获视口截图保存为本地媒体工件，并提取干净的可读文本返回。
    适用于 Vision 双模态识图与纯文本分析。
    
    Args:
        url: 待渲染与抓取的外部网页合法链接 URL。
    """
    try:
        from app.services.ai.tools.system_tools import validate_url
        validate_url(url)
    except Exception as e:
        return f"安全拦截：URL 校验未通过: {str(e)}"

    media_dir = "data/uploads/media"
    os.makedirs(media_dir, exist_ok=True)
    snapshot_filename = f"web_{uuid.uuid4().hex[:12]}.png"
    snapshot_path = os.path.join(media_dir, snapshot_filename)
    
    async with async_playwright() as p:
        try:
            browser = await p.chromium.launch(
                headless=True,
                args=["--no-sandbox", "--disable-setuid-sandbox", "--disable-dev-shm-usage"]
            )
            context = await browser.new_context(
                viewport={"width": 1280, "height": 800},
                user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
            )
            page = await context.new_page()

            from app.services.ai.tools.outbound_http_guard import goto_public_page

            await goto_public_page(page, url, wait_until="networkidle", timeout=25000)
            await page.screenshot(path=snapshot_path, full_page=False)
            
            html_content = await page.content()
            await browser.close()
            
            soup = BeautifulSoup(html_content, "html.parser")
            for script_or_style in soup(["script", "style", "header", "footer", "nav", "iframe"]):
                script_or_style.extract()
                
            text_lines = [line.strip() for line in soup.get_text().splitlines() if line.strip()]
            cleaned_text = "\n".join(text_lines[:150])
            
            return (
                f"### 网页渲染成功！\n"
                f"📸 视觉截图已保存为媒体工件，物理路径：`{snapshot_path}`\n\n"
                f"📝 **网页核心提取文本**：\n"
                f"```text\n"
                f"{cleaned_text}\n"
                f"```"
            )
        except Exception as err:
            return f"网页抓取渲染失败: {str(err)}"

@tool
def code_syntax_linter(code: str, language: str = "python") -> str:
    """
    静态检测输入的 Python 源码语法合规性与排错，提前拦截语法错误和拼写异常。
    
    Args:
        code: 待检测的源码字符串内容。
        language: 编程语言类型。目前仅原生支持 "python"。
    """
    language = language.lower()
    if language != "python":
        return f"提示：当前静态检测仅原生支持 python 语法分析，跳过对 {language} 的静态分析。"
        
    try:
        ast.parse(code)
        return "🎉 静态语法检测通过！未发现 Python 语法错误。"
    except SyntaxError as e:
        return (
            f"❌ 发现 Python 语法错误！\n"
            f"错误描述: {e.msg}\n"
            f"出错位置: 第 {e.lineno} 行，第 {e.offset} 列\n"
            f"错误代码片段:\n```python\n{e.text or ''}```"
        )
    except Exception as general_err:
        return f"分析代码时发生异常: {str(general_err)}"


@tool
async def fetch_static_web_url(url: str) -> str:
    """
    极速、轻量地直接拉取外部静态网页（如新闻、Markdown、技术文档、JSON数据接口等），
    自动剥离网页噪音，提取干净的文本内容返回。
    适用于无需 JS 动态渲染的快速内容抓取，响应极快（通常 <300ms）。
    
    Args:
        url: 待抓取的外部静态网页合法链接 URL。
    """
    try:
        from app.services.ai.tools.system_tools import validate_url
        validate_url(url)
    except Exception as e:
        return f"安全拦截：URL 校验未通过: {str(e)}"
        
    try:
        import httpx
        from bs4 import BeautifulSoup
        
        headers = {
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        }
        from app.services.ai.tools.outbound_http_guard import send_outbound_http_request

        async with httpx.AsyncClient(timeout=10.0, trust_env=False) as client:
            response = await send_outbound_http_request(
                client, "GET", url, headers=headers
            )
            
            # 1. 应对 JSON 数据接口
            content_type = response.headers.get("Content-Type", "").lower()
            if "application/json" in content_type:
                return f"### 抓取成功！(数据格式: JSON)\n\n```json\n{response.text[:8000]}\n```"
            
            # 2. 应对 HTML 网页，使用 BeautifulSoup 脱水提纯
            soup = BeautifulSoup(response.text, "html.parser")
            for script_or_style in soup(["script", "style", "header", "footer", "nav", "iframe"]):
                script_or_style.extract()
                
            text_lines = [line.strip() for line in soup.get_text().splitlines() if line.strip()]
            cleaned_text = "\n".join(text_lines[:150])
            
            return (
                f"### 静态网页拉取成功！(轻量通道)\n\n"
                f"📝 **页面提炼内容**：\n"
                f"```text\n"
                f"{cleaned_text}\n"
                f"```"
            )
    except Exception as err:
        return f"静态抓取失败，建议尝试使用慢通道 'web_renderer_and_snapshot' 工具。错误: {str(err)}"


_BAIDU_SEARCH_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


def _baidu_search_url(query: str) -> str:
    import urllib.parse

    return f"https://www.baidu.com/s?wd={urllib.parse.quote(query)}"


def _shared_browser_search_fallback(query: str, *, failed_channels: str) -> str:
    """生成切换到右侧共享浏览器的明确下一步，保留现有会话与面板事件链路。"""
    search_url = _baidu_search_url(query)
    return (
        f"未能检索到任何相关结果（{failed_channels}）。"
        "请不要继续重复当前搜索；请改用右侧共享浏览器继续处理："
        f"调用 browser_open，参数为 {{\"url\": {json.dumps(search_url, ensure_ascii=False)}}}。"
        "打开后调用 browser_snapshot，根据快照中的 target_ref 使用 browser_fill 和 browser_click；"
        "如果页面出现验证码，请暂停自动操作并交给人工接管。"
    )


def _parse_baidu_serp_html(html_content: str, max_results: int) -> List[Dict[str, Any]]:
    soup = BeautifulSoup(html_content, "html.parser")
    content_left = soup.find(id="content_left")
    if not content_left:
        return []

    results = content_left.find_all(
        class_=lambda x: x and ("result" in x or "c-container" in x)
    )
    parsed_results: List[Dict[str, Any]] = []
    for res in results:
        if len(parsed_results) >= max_results:
            break

        title_el = res.find("h3", class_="t")
        if not title_el:
            title_el = res.find(class_=lambda x: x and "title" in x)

        a_tag = title_el.find("a") if title_el else res.find("a")
        if not a_tag:
            continue

        title_text = a_tag.get_text().strip()
        link = a_tag.get("href", "").strip()

        abstract_el = res.find(class_=lambda x: x and "abstract" in x)
        if not abstract_el:
            abstract_el = res.find(class_=lambda x: x and "c-span-last" in x)

        abstract_text = abstract_el.get_text().strip() if abstract_el else "无简短摘要描述。"
        abstract_text = abstract_text.replace("\xa0", " ")

        if title_text and link:
            parsed_results.append(
                {
                    "title": title_text,
                    "link": link,
                    "abstract": abstract_text,
                }
            )
    return parsed_results


async def _extract_content_from_baidu_link(baidu_link: str) -> Optional[dict]:
    try:
        import httpx
        from app.services.ai.tools.outbound_http_guard import send_outbound_http_request

        headers = {"User-Agent": _BAIDU_SEARCH_USER_AGENT}
        async with httpx.AsyncClient(timeout=6.0, trust_env=False) as client:
            response = await send_outbound_http_request(
                client, "GET", baidu_link, headers=headers
            )
            real_url = str(response.url)

            soup = BeautifulSoup(response.text, "html.parser")
            for script_or_style in soup(["script", "style", "header", "footer", "nav", "iframe"]):
                script_or_style.extract()

            text_lines = [line.strip() for line in soup.get_text().splitlines() if line.strip()]
            cleaned_text = "\n".join(text_lines)

            if len(cleaned_text) > 600:
                cleaned_text = cleaned_text[:600] + "\n...(余下网页正文已省略)"

            return {
                "real_url": real_url,
                "content": cleaned_text,
            }
    except Exception as err:
        logger.warning("[web_search_baidu] Failed to extract from %s: %s", baidu_link, err)
        return None


async def _enrich_baidu_results_with_top_content(
    parsed_results: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    import asyncio

    if not parsed_results:
        return parsed_results

    extraction_tasks = [
        _extract_content_from_baidu_link(item["link"]) for item in parsed_results[:2]
    ]
    extraction_results = await asyncio.gather(*extraction_tasks)
    for idx, ext_res in enumerate(extraction_results):
        if ext_res:
            parsed_results[idx]["real_url"] = ext_res["real_url"]
            parsed_results[idx]["extracted_content"] = ext_res["content"]
    return parsed_results


def _format_baidu_search_markdown(
    query: str,
    parsed_results: List[Dict[str, Any]],
    *,
    title_prefix: str,
) -> str:
    md_lines = [f"### 🔍 {title_prefix} (关于: '{query}')\n"]
    for idx, item in enumerate(parsed_results, 1):
        display_link = item.get("real_url") or item["link"]
        md_lines.append(f"{idx}. **[{item['title']}]({display_link})**")
        md_lines.append(f"   > 📝 摘要: {item['abstract']}\n")

    extracted_sections = []
    for idx, item in enumerate(parsed_results[:2], 1):
        if item.get("extracted_content"):
            extracted_sections.append(
                f"#### 📄 网页 {idx}: {item['title']}\n"
                f"* **真实源链接**: {item['real_url']}\n"
                f"* **网页提炼正文 (前600字)**:\n"
                f"```text\n"
                f"{item['extracted_content']}\n"
                f"```"
            )

    if extracted_sections:
        md_lines.append("\n---\n")
        md_lines.append("### 📄 自动提取的网页全文提炼 (Top-2 网页深度正文)\n")
        md_lines.extend(extracted_sections)

    return "\n".join(md_lines)


async def web_search_baidu_raw(query: str, max_results: int = 3) -> List[Dict[str, Any]]:
    """
    通过模拟浏览器访问百度，在互联网上实时检索关于特定问题、最新事实，返回结构化的网页结果列表。
    """
    search_url = _baidu_search_url(query)

    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=True,
                args=["--no-sandbox", "--disable-setuid-sandbox", "--disable-dev-shm-usage"],
            )
            context = await browser.new_context(
                viewport={"width": 1280, "height": 800},
                user_agent=_BAIDU_SEARCH_USER_AGENT,
            )
            page = await context.new_page()
            from app.services.ai.tools.outbound_http_guard import goto_public_page

            await goto_public_page(
                page, search_url, wait_until="domcontentloaded", timeout=20000
            )
            try:
                await page.wait_for_selector("#content_left", timeout=8000)
            except Exception as select_err:
                logger.warning("Timeout waiting for #content_left: %s", select_err)

            html_content = await page.content()
            await browser.close()
    except Exception as e:
        logger.error("[web_search_baidu_raw] Playwright error: %s", e)
        return []

    parsed_results = _parse_baidu_serp_html(html_content, max_results)
    return await _enrich_baidu_results_with_top_content(parsed_results)


async def web_search_baidu_http_raw(
    query: str,
    max_results: int = 3,
    *,
    deep_fetch: bool = False,
) -> List[Dict[str, Any]]:
    """
    使用 httpx 直接抓取百度结果页 HTML（无 Playwright），返回结构化结果。
    """
    import httpx

    search_url = _baidu_search_url(query)
    headers = {
        "User-Agent": _BAIDU_SEARCH_USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    try:
        from app.services.ai.tools.outbound_http_guard import send_outbound_http_request

        async with httpx.AsyncClient(timeout=10.0, trust_env=False) as client:
            response = await send_outbound_http_request(
                client, "GET", search_url, headers=headers
            )
            response.raise_for_status()
            html_content = response.text
    except Exception as e:
        logger.error("[web_search_baidu_http_raw] httpx error: %s", e)
        return []

    parsed_results = _parse_baidu_serp_html(html_content, max_results)
    if deep_fetch:
        return await _enrich_baidu_results_with_top_content(parsed_results)
    return parsed_results


@tool
async def web_search_baidu_http(
    query: str,
    max_results: int = 6,
    deep_fetch: bool = False,
) -> str:
    """
    轻量百度联网搜索（httpx 直接抓取结果页，无需启动浏览器）。
    适合优先使用：延迟通常明显低于 Playwright 版 web_search_baidu。
    英文/国际资讯可改用 web_search_bing_http。
    若本工具无结果或疑似被反爬拦截，先改用较慢的 web_search_baidu；仍失败时改用右侧共享浏览器的 browser_open。
    需要阅读某个结果正文时，可对真实 URL 调用 fetch_static_web_url。

    Args:
        query: 检索关键词（例如 '智能体 智能运营'）。
        max_results: 返回的最多结果条数，默认 6 条。
        deep_fetch: 是否并发抓取 Top-2 结果页正文（默认 False，更快）。
    """
    try:
        parsed_results = await web_search_baidu_http_raw(
            query,
            max_results=max_results,
            deep_fetch=deep_fetch,
        )
        if not parsed_results:
            return _shared_browser_search_fallback(
                query,
                failed_channels="百度 HTTP 搜索无结果，web_search_baidu 尚未尝试",
            )
        return _format_baidu_search_markdown(
            query,
            parsed_results,
            title_prefix="百度 HTTP 搜索结果",
        )
    except Exception as e:
        return _shared_browser_search_fallback(
            query,
            failed_channels=f"百度 HTTP 搜索异常：{str(e)}",
        )


@tool
async def web_search_baidu(query: str, max_results: int = 6) -> str:
    """
    通过 Playwright 无头浏览器访问百度做联网检索（较慢，适合 HTTP 轻量通道失败时的兜底）。
    优先尝试更快的 web_search_baidu_http；本工具会渲染结果页并对 Top-2 链接自动抽取正文。
    若仍无结果或遇到验证码，改用右侧共享浏览器的 browser_open。
    不需要商业 API Key。

    Args:
        query: 检索关键词（例如 '智能体 智能运营'）。
        max_results: 返回的最多结果条数，默认 6 条。
    """
    try:
        parsed_results = await web_search_baidu_raw(query, max_results=max_results)
        if not parsed_results:
            return _shared_browser_search_fallback(
                query,
                failed_channels="百度 HTTP 与 Playwright 搜索均无结果",
            )
        return _format_baidu_search_markdown(
            query,
            parsed_results,
            title_prefix="百度搜索结果",
        )
    except Exception as e:
        return _shared_browser_search_fallback(
            query,
            failed_channels=f"百度 HTTP 与 Playwright 搜索异常：{str(e)}",
        )


def _parse_bing_serp_html(html_content: str, max_results: int) -> List[Dict[str, Any]]:
    soup = BeautifulSoup(html_content, "html.parser")
    blocks = soup.select("li.b_algo")
    parsed_results: List[Dict[str, Any]] = []
    for block in blocks:
        if len(parsed_results) >= max_results:
            break
        a_tag = block.select_one("h2 a")
        if not a_tag:
            continue
        title_text = a_tag.get_text().strip()
        link = (a_tag.get("href") or "").strip()
        if not title_text or not link:
            continue
        if link.startswith("/"):
            link = f"https://www.bing.com{link}"

        snippet_el = (
            block.select_one("p.b_algoSlug")
            or block.select_one("p.b_lineclamp2")
            or block.select_one("div.b_caption p")
        )
        abstract_text = (
            snippet_el.get_text().strip().replace("\xa0", " ")
            if snippet_el
            else "无简短摘要描述。"
        )
        parsed_results.append(
            {
                "title": title_text,
                "link": link,
                "abstract": abstract_text,
            }
        )
    return parsed_results


async def web_search_bing_http_raw(
    query: str,
    max_results: int = 3,
    *,
    deep_fetch: bool = False,
) -> List[Dict[str, Any]]:
    """使用 httpx 抓取 Bing 结果页 HTML（无 Playwright）。"""
    import urllib.parse
    import httpx

    search_url = (
        "https://www.bing.com/search?"
        f"q={urllib.parse.quote(query)}&setlang=zh-hans&mkt=zh-CN"
    )
    headers = {
        "User-Agent": _BAIDU_SEARCH_USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    try:
        from app.services.ai.tools.outbound_http_guard import send_outbound_http_request

        async with httpx.AsyncClient(timeout=10.0, trust_env=False) as client:
            response = await send_outbound_http_request(
                client, "GET", search_url, headers=headers
            )
            response.raise_for_status()
            html_content = response.text
    except Exception as e:
        logger.error("[web_search_bing_http_raw] httpx error: %s", e)
        return []

    parsed_results = _parse_bing_serp_html(html_content, max_results)
    if deep_fetch:
        return await _enrich_baidu_results_with_top_content(parsed_results)
    return parsed_results


@tool
async def web_search_bing_http(
    query: str,
    max_results: int = 6,
    deep_fetch: bool = False,
) -> str:
    """
    轻量 Bing 联网搜索（httpx 直接抓取结果页，无需浏览器）。
    适合英文、国际资讯与技术资料；中文日常检索优先用更快的 web_search_baidu_http。
    无结果时可改试 web_search_baidu_http / web_search_baidu。
    需要阅读某个结果正文时，可对真实 URL 调用 fetch_static_web_url。

    Args:
        query: 检索关键词（例如 'AgentScope ReAct tooling'）。
        max_results: 返回的最多结果条数，默认 6 条。
        deep_fetch: 是否并发抓取 Top-2 结果页正文（默认 False，更快）。
    """
    try:
        parsed_results = await web_search_bing_http_raw(
            query,
            max_results=max_results,
            deep_fetch=deep_fetch,
        )
        if not parsed_results:
            return (
                "未能检索到任何相关结果，请尝试简化或更换关键词；"
                "中文检索可改用 web_search_baidu_http，或较慢的 web_search_baidu。"
            )
        return _format_baidu_search_markdown(
            query,
            parsed_results,
            title_prefix="Bing HTTP 搜索结果",
        )
    except Exception as e:
        return f"Bing HTTP 网页检索异常失败: {str(e)}"
