from typing import Dict, Any, Optional, List
from dataclasses import replace
import asyncio
import inspect
import re
import time
import logging
from app.services.ai.tools.data_api import get_dataset_schema, execute_sql_query
from app.services.ai.tools.dashboard_tools import update_dashboard_context
from app.services.ai.tools.generic_api import GenericApiToolFactory
from app.services.ai.tools.mcp_factory import McpToolFactory
from app.services.ai.tools.system_tools import get_current_model, system_http_request, SYSTEM_IMPLICIT_TOOLS
from app.services.ai.tools.knowledge_tool import search_knowledge_base
from app.services.ai.tools.knowledge_admin_tools import (
    create_knowledge_base,
    upload_document_to_knowledge_base,
)
from app.services.ai.tools.example_search_tool import search_qa_examples
from app.services.ai.tools.task_manager_tools import (
    create_recurring_task, get_my_tasks, cancel_task, 
    start_task, pause_task, run_task_manually
)
from app.services.ai.tools.notification_tools import (
    list_notification_channels,
    send_dingtalk_message,
    send_email,
    send_feishu_message,
    send_portal_notification,
    send_wechat_work_message,
)
# Import Jira Tools
from app.services.ai.tools.jira_tools import JiraSearchTool, JiraCreateIssueTool, JiraGetProjectsTool
from app.services.ai.tools.system_executive_tools import (
    read_file, read_image, write_file, search_text, exec_command, manage_process, list_process,
    create_skills, write_skill_file, import_skill_from_sandbox,
    list_available_skills, read_skill_instruction
)
from app.services.ai.tools.advanced_auxiliary_tools import (
    sqlite_scratchpad, directory_tree_navigator, web_renderer_and_snapshot, code_syntax_linter,
    fetch_static_web_url, web_search_baidu, web_search_baidu_http, web_search_bing_http
)
from app.services.ai.tools.memory_ltm_tools import (
    update_user_preference, fetch_user_long_term_memory, delete_user_preference
)
from app.services.ai.tools.memory_search_tool import memory_search
from app.services.ai.tools.resource_catalog_tools import (
    list_accessible_datasets,
    list_accessible_directories,
    list_accessible_knowledge_bases,
    list_available_agents,
)
from app.services.ai.tools.credential_catalog_tools import list_my_credentials
from app.services.ai.tools.user_info_tools import get_myinfo
from app.services.ai.tools.user_confirmation_tools import request_user_confirmation
from app.services.ai.tools.user_question_tools import ask_user_question
from app.services.ai.tools.image_generation_tool import edit_image, generate_image
from app.services.ai.tools.invoice_recognition_tool import recognize_invoice
from app.services.ai.tools.weaver_workflow_detail_tool import get_weaver_workflow_detail
from app.services.ai.tools.ecology10_expense_detail_tool import get_ecology10_expense_detail
from app.services.ai.tools.named_sql_query_tool import run_named_sql_query
from app.services.ai.tools.session_status import get_runtime_capabilities, session_status
from app.services.ai.tools.agent_delegate_tool import sub_agent_call, sub_agent_batch_call
from app.services.ai.tools.todo_tools import todo_write
from app.services.ai.tools.browser_tools import (
    browser_back,
    browser_check_auth,
    browser_click,
    browser_close_tab,
    browser_download,
    browser_drag,
    browser_execute_js,
    browser_export_pdf,
    browser_extract_table,
    browser_fill,
    browser_forward,
    browser_get_cookies,
    browser_get_network_logs,
    browser_handle_dialog,
    browser_hover,
    browser_open,
    browser_press,
    browser_read_visible,
    browser_reload,
    browser_scroll,
    browser_select_option,
    browser_set_cookies,
    browser_slider_drag,
    browser_snapshot,
    browser_switch_tab,
    browser_tabs,
    browser_upload,
    browser_wait_for,
)
from app.services.ai.tools.excel_document_tool import excel_document_read, excel_document_write
from app.services.ai.tools.word_document_tool import word_document_read, word_document_write
from app.services.ai.tools.workspace_transfer_tools import copy_to_team_space
from app.services.ai.tools.generated_file_tool import publish_generated_file
from app.services.ai.tools.platform_lab_diagnoser_tools import (
    app_executions_lookup,
    lab_call_logs_search,
    lab_contract_lookup,
    platform_audit_search,
)
from app.models.tool import SysApiTool
from app.models.script_tool import SysScriptTool
from app.services.ai.tools.script_tool_factory import ScriptToolFactory
from app.services.ai.tools.script_tool_builtins import get_builtin_script_tool
from app.models.mcp import McpServer, McpToolCache
from app.core.orm import AsyncSessionLocal
from sqlalchemy import and_, or_, select

logger = logging.getLogger(__name__)

from app.services.ai.grounding.models import EvidenceType


def tool_config_name(item: Any) -> str:
    """从版本 ``tools`` 元素里取工具名。

    支持三种形态：字符串（历史）、dict（DB JSON 直出）、``ToolConfigItem``（运行时对象）。
    名称缺失或全空白都视为无效元素，调用方据此跳过。
    """
    if isinstance(item, str):
        return item.strip()
    if isinstance(item, dict):
        return str(item.get("name") or "").strip()
    return str(getattr(item, "name", "") or "").strip()


def _parse_tool_config_dict(item: dict[str, Any], *, context: str, logger: Any) -> Any:
    """把版本 JSON 里的工具配置 dict 转成 ``ToolConfigItem``，单个字段非法不连坐。

    历史 JSON 里的 ``timeout_seconds`` 可能是脏值（0、负数、字符串），Pydantic 校验会
    整条失败；若因此丢弃整份配置，「工具描述覆盖」这种完全无关的设置也会一起失效——
    界面上配了、模型看到旧描述。这里剔除非法超时再试一次，把其余配置保住。
    """
    from app.schemas.agent import ToolConfigItem

    try:
        return ToolConfigItem(**item)
    except Exception as exc:  # noqa: BLE001 - 脏数据不该中断整轮工具装配
        logger.warning("Failed to parse %s tool config dict: %s", context, exc)

    relaxed = {key: value for key, value in item.items() if key != "timeout_seconds"}
    if relaxed == item:
        return None
    try:
        return ToolConfigItem(**relaxed)
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Failed to parse %s tool config dict after dropping timeout_seconds: %s",
            context,
            exc,
        )
        return None


AGENTSCOPE_BUILTIN_TOOL_ALIASES: Dict[str, str] = {
    "exec_command": "Bash",
    "bash": "Bash",
    "Bash": "Bash",
    "read_file": "Read",
    "read": "Read",
    "Read": "Read",
    "write_file": "Write",
    "write": "Write",
    "Write": "Write",
    "edit_file": "Edit",
    "edit": "Edit",
    "Edit": "Edit",
    "search_text": "Grep",
    "grep": "Grep",
    "Grep": "Grep",
    "glob_files": "Glob",
    "glob": "Glob",
    "Glob": "Glob",
}

#: 需要显式声明权限档位的工具（``read`` 自动放行 / ``ask`` 要用户确认）。
#:
#: 名字沿用 ``OFFICE_`` 是因为最初只有 Office 读写工具；现在它承载所有「静态工具」的
#: 档位覆盖，新加写类工具一律在这里登记，不要指望 `_infer_native_permission_scope`
#: 猜对——默认值是 ``ask``，但静默依赖默认值会让「这条为什么弹确认框」变成考古。
TOOL_PERMISSION_SCOPE_OVERRIDES = {
    "excel_document_read": "read",
    "excel_document_write": "ask",
    "word_document_read": "read",
    "word_document_write": "ask",
    # 把本人工作区的目录整体推进团队空间：影响全团队可见范围，必须人工确认。
    "copy_to_team_space": "ask",
}

# Tool capability metadata. Grounding policy consumes abstract evidence types only;
# adding a tool does not require changing request or response rules.
TOOL_EVIDENCE_TYPES = {
    "get_dataset_schema": frozenset({EvidenceType.INTERNAL_DATA}),
    "execute_sql_query": frozenset({EvidenceType.INTERNAL_DATA}),
    "search_knowledge_base": frozenset({EvidenceType.INTERNAL_KNOWLEDGE}),
    "search_qa_examples": frozenset({EvidenceType.INTERNAL_KNOWLEDGE}),
    "jira_search": frozenset({EvidenceType.INTERNAL_KNOWLEDGE}),
    "jira_get_projects": frozenset({EvidenceType.INTERNAL_KNOWLEDGE}),
    "fetch_static_web_url": frozenset({EvidenceType.PUBLIC_WEB}),
    "web_search_baidu": frozenset({EvidenceType.PUBLIC_WEB}),
    "web_search_baidu_http": frozenset({EvidenceType.PUBLIC_WEB}),
    "web_search_bing_http": frozenset({EvidenceType.PUBLIC_WEB}),
    "system_http_request": frozenset({EvidenceType.PUBLIC_WEB}),
    "get_current_time": frozenset({EvidenceType.RUNTIME_STATE}),
    "get_current_model": frozenset({EvidenceType.RUNTIME_STATE}),
    "resolve_relative_dates": frozenset({EvidenceType.RUNTIME_STATE}),
    "get_my_tasks": frozenset({EvidenceType.RUNTIME_STATE}),
    "list_process": frozenset({EvidenceType.RUNTIME_STATE}),
    "manage_process": frozenset({EvidenceType.RUNTIME_STATE}),
    "exec_command": frozenset({EvidenceType.RUNTIME_STATE}),
    "read_file": frozenset({EvidenceType.USER_FILE}),
    "read_image": frozenset({EvidenceType.USER_FILE}),
    "recognize_invoice": frozenset({EvidenceType.USER_FILE}),
    "get_weaver_workflow_detail": frozenset({EvidenceType.INTERNAL_DATA}),
    "get_ecology10_expense_detail": frozenset({EvidenceType.INTERNAL_DATA}),
    "run_named_sql_query": frozenset({EvidenceType.INTERNAL_DATA}),
    "search_text": frozenset({EvidenceType.USER_FILE}),
    "excel_document_read": frozenset({EvidenceType.USER_FILE}),
    "word_document_read": frozenset({EvidenceType.USER_FILE}),
    "memory_search": frozenset({EvidenceType.CONVERSATION_MEMORY}),
    "fetch_user_long_term_memory": frozenset({EvidenceType.CONVERSATION_MEMORY}),
    "get_myinfo": frozenset({EvidenceType.INTERNAL_DATA}),
    "request_user_confirmation": frozenset({EvidenceType.RUNTIME_STATE}),
    "ask_user_question": frozenset({EvidenceType.RUNTIME_STATE}),
    "session_status": frozenset({EvidenceType.RUNTIME_STATE}),
    "get_runtime_capabilities": frozenset({EvidenceType.RUNTIME_STATE}),
    "list_accessible_datasets": frozenset({EvidenceType.INTERNAL_DATA}),
    "list_accessible_knowledge_bases": frozenset({EvidenceType.INTERNAL_KNOWLEDGE}),
    "list_available_agents": frozenset({EvidenceType.RUNTIME_STATE}),
    "list_accessible_directories": frozenset({EvidenceType.RUNTIME_STATE}),
    # 凭据清单属于用户自己的配置数据，不是外部事实
    "list_my_credentials": frozenset({EvidenceType.RUNTIME_STATE}),
    # 消息群清单同样是用户自己的配置数据，不是外部事实
    "list_notification_channels": frozenset({EvidenceType.RUNTIME_STATE}),
    "list_available_skills": frozenset({EvidenceType.RUNTIME_STATE}),
    "read_skill_instruction": frozenset({EvidenceType.RUNTIME_STATE}),
    "publish_generated_file": frozenset({EvidenceType.USER_FILE}),
}

# 工具取证策略：
# "non_empty"（默认）：仅在工具返回非空结果时记录凭证。
# "allow_empty_success"：成功调用即使返回空结果也记录；错误和失败始终不记录
#        （记忆检索、知识库搜索、文件读取 —— 未找到也应允许模型如实回答）。
TOOL_EVIDENCE_POLICY: dict[str, str] = {
    # 数据查询：查询成功但返回空行 = "暂无数据"，属于合法事实依据
    "execute_sql_query": "allow_empty_success",
    "get_dataset_schema": "allow_empty_success",
    "list_accessible_datasets": "allow_empty_success",
    "list_accessible_knowledge_bases": "allow_empty_success",
    "list_available_agents": "allow_empty_success",
    "list_accessible_directories": "allow_empty_success",
    "list_my_credentials": "allow_empty_success",
    "list_notification_channels": "allow_empty_success",
    "list_available_skills": "allow_empty_success",
    "read_skill_instruction": "allow_empty_success",
    # 记忆/知识/文件检索：查无结果 = "未找到"，属于合法事实依据
    "memory_search": "allow_empty_success",
    "fetch_user_long_term_memory": "allow_empty_success",
    "get_myinfo": "allow_empty_success",
    "request_user_confirmation": "allow_empty_success",
    "ask_user_question": "allow_empty_success",
    "search_knowledge_base": "allow_empty_success",
    "search_qa_examples": "allow_empty_success",
    "jira_search": "allow_empty_success",
    "read_file": "allow_empty_success",
    "read_image": "allow_empty_success",
    "recognize_invoice": "allow_empty_success",
    "get_weaver_workflow_detail": "structured_success",
    "get_ecology10_expense_detail": "structured_success",
    "run_named_sql_query": "structured_success",
    "search_text": "allow_empty_success",
    "excel_document_read": "allow_empty_success",
    "word_document_read": "allow_empty_success",
}


_MCP_READ_ACTION_RE = re.compile(
    r"^\s*(?:get|list|search|query|fetch|find|lookup|read|retrieve|inspect|check|"
    r"current|describe|show|view|status|history|detail)s?(?:\b|[_./-])|"
    r"^\s*(?:获取|查询|搜索|检索|读取|列出|查看|检查|详情|状态)",
    re.IGNORECASE,
)
_MCP_MUTATION_ACTION_RE = re.compile(
    r"(?:^|[_./-])(?:create|add|update|edit|patch|delete|remove|write|set|send|book|"
    r"purchase|order|cancel|start|stop|restart|run|execute|invoke|upload|move|"
    r"copy|rename)(?:\b|[_./-])|"
    r"(?:创建|新增|添加|更新|修改|编辑|删除|移除|写入|设置|发送|预订|"
    r"购买|下单|取消|启动|停止|重启|执行|调用|上传|移动|复制|重命名)",
    re.IGNORECASE,
)


def _is_read_only_mcp_tool(*, name: str, description: str) -> bool:
    """Conservatively recognize retrieval-style MCP tools from their metadata.

    MCP annotations are not persisted in the current cache schema, so only an
    explicit retrieval verb is accepted. Mutation verbs take precedence.
    """
    action_name = str(name or "").rsplit(":", 1)[-1]
    description_text = str(description or "")
    candidates = (action_name, description_text)
    if any(_MCP_MUTATION_ACTION_RE.search(candidate) for candidate in candidates):
        return False
    return any(_MCP_READ_ACTION_RE.search(candidate) for candidate in candidates)


def resolve_tool_evidence_types(*names: str) -> frozenset[EvidenceType]:
    """Resolve abstract evidence types for a configured or runtime tool name.

    Lookup order:
    1. Direct key in ``TOOL_EVIDENCE_TYPES`` (e.g. ``exec_command``).
    2. AgentScope builtin native name and every alias that maps to it
       (e.g. ``bash`` / ``Bash`` -> ``exec_command`` -> ``runtime_state``).
    """
    collected: set[EvidenceType] = set()
    visited: set[str] = set()

    def _collect_for_key(key: str) -> None:
        if not key or key in visited:
            return
        visited.add(key)
        evidence_types = TOOL_EVIDENCE_TYPES.get(key)
        if evidence_types:
            collected.update(evidence_types)

    for name in names:
        if not name:
            continue
        _collect_for_key(name)
        native_name = AGENTSCOPE_BUILTIN_TOOL_ALIASES.get(name, name)
        _collect_for_key(native_name)
        for alias, target in AGENTSCOPE_BUILTIN_TOOL_ALIASES.items():
            if target == native_name:
                _collect_for_key(alias)

    return frozenset(collected)


def resolve_tool_evidence_policy(*names: str) -> str:
    """Resolve evidence policy through configured, native, and reverse aliases."""
    candidates: list[str] = []
    for name in names:
        if not name:
            continue
        native_name = AGENTSCOPE_BUILTIN_TOOL_ALIASES.get(name, name)
        candidates.extend((name, native_name))
        candidates.extend(
            alias
            for alias, target in AGENTSCOPE_BUILTIN_TOOL_ALIASES.items()
            if target == native_name
        )
    for candidate in candidates:
        policy = TOOL_EVIDENCE_POLICY.get(candidate)
        if policy:
            return policy
    return "non_empty"


class ToolRegistry:
    """
    Registry for managing available tools for agents.
    Allows mapping string identifiers (from DB config) to actual runtime tool objects.
    """
    
    # Core tools available by default or for recovery
    DEFAULT_TOOL_SET = ["get_dataset_schema", "execute_sql_query"]

    #: 受系统总开关控制的工具：配置项关闭时**整个平台都不下发**。
    #:
    #: 为什么在注册表层拦而不是「下发了再报错」：模型看不到这个工具，就不会先规划
    #: 一步生成、再收到一句「功能未开启」，白烧一轮上下文与 token。这是「工具默认
    #: 不勾选」之外的第一道闸——系统没开，任何智能体都调不到。
    CONFIG_GATED_TOOLS: Dict[str, str] = {
        "generate_image": "image_generation_enabled",
        "edit_image": "image_generation_enabled",
    }

    # Instantiate complex tools once
    _jira_search = JiraSearchTool()
    _jira_create = JiraCreateIssueTool()
    _jira_get_projects = JiraGetProjectsTool()
    _dingtalk_tool = send_dingtalk_message()
    _email_tool = send_email()
    _wechat_work_tool = send_wechat_work_message()
    _feishu_tool = send_feishu_message()
    _portal_notification_tool = send_portal_notification()
    _list_notification_channels_tool = list_notification_channels()

    _registry: Dict[str, Any] = {
        "get_dataset_schema": get_dataset_schema,
        "execute_sql_query": execute_sql_query,
        "update_dashboard_context": update_dashboard_context,
        "system_http_request": system_http_request,
        "get_current_model": get_current_model,
        "session_status": session_status,
        "get_runtime_capabilities": get_runtime_capabilities,
        "search_knowledge_base": search_knowledge_base,
        # 知识库写操作：建库（仅个人私有）与上传文档
        "create_knowledge_base": create_knowledge_base,
        "upload_document_to_knowledge_base": upload_document_to_knowledge_base,
        "search_qa_examples": search_qa_examples,
        # Register Task Manager Tools
        "create_recurring_task": create_recurring_task,
        "get_my_tasks": get_my_tasks,
        "cancel_task": cancel_task,
        "start_task": start_task,
        "pause_task": pause_task,
        "run_task_manually": run_task_manually,
        "send_dingtalk_message": _dingtalk_tool,
        "send_email": _email_tool,
        "send_wechat_work_message": _wechat_work_tool,
        "send_feishu_message": _feishu_tool,
        "send_portal_notification": _portal_notification_tool,
        # 消息通道清单：让模型在指定群之前能查到自己有哪些群（含群 ID）
        "list_notification_channels": _list_notification_channels_tool,
        # Register Jira Tools
        "jira_search": _jira_search,
        "jira_create_issue": _jira_create,
        "jira_get_projects": _jira_get_projects,
        # Register System Executive Tools
        "read_file": read_file,
        "read_image": read_image,
        "recognize_invoice": recognize_invoice,
        "get_weaver_workflow_detail": get_weaver_workflow_detail,
        "get_ecology10_expense_detail": get_ecology10_expense_detail,
        "run_named_sql_query": run_named_sql_query,
        # 出图 / 改图：受 image_generation_enabled 总开关门禁（见 CONFIG_GATED_TOOLS）
        "generate_image": generate_image,
        "edit_image": edit_image,
        "write_file": write_file,
        "search_text": search_text,
        "exec_command": exec_command,
        "manage_process": manage_process,
        "list_process": list_process,
        "create_skills": create_skills,
        "write_skill_file": write_skill_file,
        "import_skill_from_sandbox": import_skill_from_sandbox,
        "list_available_skills": list_available_skills,
        "read_skill_instruction": read_skill_instruction,
        # Register Advanced Auxiliary Tools
        "sqlite_scratchpad": sqlite_scratchpad,
        "directory_tree_navigator": directory_tree_navigator,
        "web_renderer_and_snapshot": web_renderer_and_snapshot,
        "code_syntax_linter": code_syntax_linter,
        "fetch_static_web_url": fetch_static_web_url,
        "web_search_baidu": web_search_baidu,
        "web_search_baidu_http": web_search_baidu_http,
        "web_search_bing_http": web_search_bing_http,
        # Register Memory LTM Tools
        "update_user_preference": update_user_preference,
        "fetch_user_long_term_memory": fetch_user_long_term_memory,
        "delete_user_preference": delete_user_preference,
        "memory_search": memory_search,
        "list_accessible_datasets": list_accessible_datasets,
        "list_accessible_directories": list_accessible_directories,
        "list_accessible_knowledge_bases": list_accessible_knowledge_bases,
        "list_available_agents": list_available_agents,
        "list_my_credentials": list_my_credentials,
        "get_myinfo": get_myinfo,
        "request_user_confirmation": request_user_confirmation,
        "ask_user_question": ask_user_question,
        "sub_agent_call": sub_agent_call,
        "sub_agent_batch_call": sub_agent_batch_call,
        "todo_write": todo_write,
        "browser_open": browser_open,
        "browser_snapshot": browser_snapshot,
        "browser_click": browser_click,
        "browser_fill": browser_fill,
        "browser_scroll": browser_scroll,
        "browser_press": browser_press,
        "browser_wait_for": browser_wait_for,
        "browser_select_option": browser_select_option,
        "browser_read_visible": browser_read_visible,
        "browser_hover": browser_hover,
        "browser_drag": browser_drag,
        "browser_slider_drag": browser_slider_drag,
        "browser_back": browser_back,
        "browser_forward": browser_forward,
        "browser_reload": browser_reload,
        "browser_tabs": browser_tabs,
        "browser_switch_tab": browser_switch_tab,
        "browser_close_tab": browser_close_tab,
        "browser_upload": browser_upload,
        "browser_download": browser_download,
        "browser_export_pdf": browser_export_pdf,
        "browser_extract_table": browser_extract_table,
        "browser_handle_dialog": browser_handle_dialog,
        "browser_execute_js": browser_execute_js,
        "browser_check_auth": browser_check_auth,
        "browser_get_network_logs": browser_get_network_logs,
        "browser_get_cookies": browser_get_cookies,
        "browser_set_cookies": browser_set_cookies,
        "excel_document_read": excel_document_read,
        "excel_document_write": excel_document_write,
        "word_document_read": word_document_read,
        "word_document_write": word_document_write,
        "copy_to_team_space": copy_to_team_space,
        "publish_generated_file": publish_generated_file,
        # Platform Lab 专用诊断（挂到 platform-lab-diagnoser 版本 tools）
        "lab_call_logs_search": lab_call_logs_search,
        "platform_audit_search": platform_audit_search,
        "app_executions_lookup": app_executions_lookup,
        "lab_contract_lookup": lab_contract_lookup,
    }

    # Cache for DB Tools
    _db_tool_cache: Dict[tuple[str, str], Any] = {}
    _db_tool_source_cache: Dict[tuple[str, str], str] = {}
    _db_tool_cache_ttl = 60.0 # 60 seconds
    _db_tool_ids_fetched_at: Dict[tuple[str, str], float] = {}

    @classmethod
    def clear_db_tool_cache(cls) -> None:
        """Invalidate database-backed tools after MCP configuration changes."""
        cls._db_tool_cache.clear()
        cls._db_tool_source_cache.clear()
        cls._db_tool_ids_fetched_at.clear()

    @staticmethod
    def _db_tool_cache_key(name: str) -> tuple[str, str]:
        """Keep personal and public tool resolutions isolated in-process."""
        from app.core.context import get_current_agent_context

        context = get_current_agent_context()
        user_id = getattr(context, "user_id", None) if context else None
        return name, str(user_id) if user_id is not None else "global-only"

    @staticmethod
    def _mcp_visible_scope_condition():
        """Return the same public/personal visibility rule as the portal API."""
        from app.core.context import get_current_agent_context

        context = get_current_agent_context()
        enabled_condition = McpServer.enabled_status == 1
        global_condition = and_(
            enabled_condition,
            or_(McpServer.scope == "global", McpServer.scope.is_(None)),
        )
        if not context or context.user_id is None:
            return global_condition
        personal_condition = and_(
            enabled_condition,
            McpServer.scope == "personal",
            McpServer.user_id == context.user_id,
        )
        return or_(global_condition, personal_condition)

    @classmethod
    def known_static_tool_names(cls) -> set[str]:
        """运行时必定能解析的静态工具名（内置实现 + AgentScope 内置别名）。

        供「配置里哪些工具已经失效」的诊断使用：这些名字不依赖数据库配置，
        因此永远不该被判定成失效引用。
        """
        return set(cls._registry) | set(AGENTSCOPE_BUILTIN_TOOL_ALIASES)

    @classmethod
    async def _config_gate_open(cls, name: str) -> bool:
        """总开关是否允许下发这个工具。未受控的工具恒为 True。"""
        config_key = cls.CONFIG_GATED_TOOLS.get(name)
        if not config_key:
            return True
        try:
            from app.services.config_service import ConfigService

            raw = await ConfigService.get(config_key, "0")
        except Exception as exc:  # noqa: BLE001 - 读不到配置时按关闭处理
            logger.warning("[tool_registry] 读取工具开关 %s 失败: %s", config_key, exc)
            return False
        return str(raw or "").strip().lower() in {"1", "true", "yes", "on"}

    @classmethod
    async def _augment_image_tool_spec(cls, spec: Any, *, allow_multi: bool = True) -> Any:
        """把当前平台的可用尺寸写进工具描述。

        白名单只存在配置里，模型是看不到的——不在描述里说清楚，它就会自己编一个
        ``1920x1080``，然后被工具拦下、再重试一次，白烧一轮。这里把「能选哪些、
        默认是哪个、怎么按意图挑」直接写进说明。
        """
        from dataclasses import replace

        try:
            from app.services.ai.tools.image_generation_tool import (
                load_image_generation_config,
            )

            config = await load_image_generation_config()
        except Exception as exc:  # noqa: BLE001 - 描述补不上不该让工具消失
            logger.warning("[tool_registry] 读取图像生成配置失败: %s", exc)
            return spec

        allowed = "、".join(config["allowed_sizes"]) or "（管理员尚未配置可用尺寸）"
        if allow_multi:
            extra = (
                "\n\nThis platform only accepts these sizes (format 宽x高): "
                f"{allowed}. Default: {config['default_size']}. "
                f"Max images per single call: {config['max_images_per_call']} "
                "(pass it as the `n` argument only when the user explicitly asks for "
                "several options of the same picture — each image is billed separately). "
                "Pick the size whose aspect ratio matches the user's intent "
                "(横版/大屏/主视觉 → landscape, 竖版/手机推文 → portrait, 方形/头像 → square). "
                "If the user does not specify, just use the default — do not ask back."
            )
        else:
            # 改图一次只出一张：用户心里已有目标画面，多给只是多花钱。
            extra = (
                "\n\nThis platform only accepts these sizes (format 宽x高): "
                f"{allowed}. Default: {config['default_size']}. "
                "Omit `size` to keep the source image's shape — that is usually what "
                "the user wants when they only ask to change the content. "
                "Pass a size from the list above only when they explicitly want a "
                "different output dimension. Never invent a size. "
                "At most two pictures per call: the main one as `image`, plus one "
                "optional `reference` that only informs the result's palette/style/"
                "composition. Never put more than one path in either argument."
            )
        current = str(getattr(spec, "description", "") or "")
        # 工具级超时要跟着实际可能耗时走，否则会被全局 wait_for 提前掐断——用户看到的
        # 是「工具超时」这种含糊说法，而不是「这张图没出成功」。
        # 单张的最坏路径：主请求（httpx 的连接/写/读各自计时，再叠加一次重试）之后，
        # 还可能有一次外链下载。原公式只算了「超时 × 张数」，默认 120s 时预算 150s，
        # 比真实最坏路径（数分钟）小一个量级，慢网关下必然被腰斩并白烧一次计费调用。
        rounds = int(config["max_images_per_call"]) if allow_multi else 1
        per_round = float(config["timeout"]) * 2 + 30.0
        budget = min(per_round * rounds + 30.0, 1800.0)
        return replace(spec, description=current + extra, timeout_seconds=budget)

    @classmethod
    async def get_tool(cls, name: str) -> Optional[Any]:
        """Retrieve a tool by its name (Async)."""
        if not await cls._config_gate_open(name):
            return None

        # 1. Check static registry
        if name in cls._registry:
            return cls._registry[name]

        # 2. Check Memory Cache
        now = time.time()
        cache_key = cls._db_tool_cache_key(name)
        if cache_key in cls._db_tool_cache:
            last_fetched = cls._db_tool_ids_fetched_at.get(cache_key, 0)
            if now - last_fetched < cls._db_tool_cache_ttl:
                return cls._db_tool_cache[cache_key]

        # 3. Check DB for Generic or MCP Tools
        loaded = await cls._load_db_tool_with_source(name)
        return loaded[0] if loaded else None

    @classmethod
    async def _load_script_tool(cls, session: Any, name: str) -> Optional[Any]:
        """解析脚本工具：库里停用的行优先（管理员意图），否则用内置定义兜底。

        内置定义兜底的意义：迁移漏跑时工具仍然可用，不会出现「代码上线了但
        页面和智能体都看不到内置工具」的空窗。
        """
        stmt = select(SysScriptTool).where(SysScriptTool.name == name)
        try:
            row = (await session.execute(stmt)).scalar_one_or_none()
        except Exception as exc:  # noqa: BLE001 - 迁移漏跑时不能让内置脚本一起消失
            logger.warning("[registry] 查询 sys_script_tools 失败，回退内置定义：%s", exc)
            try:
                await session.rollback()
            except Exception:  # noqa: BLE001
                pass
            row = None
        builtin = get_builtin_script_tool(name)

        if row is not None:
            if not row.is_active:
                return None
            try:
                return ScriptToolFactory.create_tool_from_row(row)
            except Exception as exc:  # 源码缺失等情况不应拖垮整轮工具加载
                logger.warning("[registry] 脚本工具 %s 无法加载：%s", name, exc)
                return None
        if builtin is not None:
            return ScriptToolFactory.create_tool_from_builtin(builtin)
        return None

    @classmethod
    async def _load_db_tool_with_source(cls, name: str) -> Optional[tuple[Any, str]]:
        now = time.time()
        cache_key = cls._db_tool_cache_key(name)
        if cache_key in cls._db_tool_cache:
            last_fetched = cls._db_tool_ids_fetched_at.get(cache_key, 0)
            if now - last_fetched < cls._db_tool_cache_ttl:
                return cls._db_tool_cache[cache_key], cls._db_tool_source_cache.get(cache_key, "static")

        try:
            async with AsyncSessionLocal() as session:
                # A. Check MCP Tools first
                mcp_stmt = select(McpToolCache).where(
                    McpToolCache.tool_name == name, 
                    McpToolCache.is_published == True,
                    McpToolCache.is_available == True,
                ).join(
                    McpServer,
                    McpServer.id == McpToolCache.server_id,
                ).where(cls._mcp_visible_scope_condition())
                mcp_res = await session.execute(mcp_stmt)
                mcp_config = mcp_res.scalar_one_or_none()
                
                if mcp_config:
                    tool_instance = McpToolFactory.create_tool(mcp_config)
                    cls._db_tool_cache[cache_key] = tool_instance
                    cls._db_tool_source_cache[cache_key] = "mcp"
                    cls._db_tool_ids_fetched_at[cache_key] = time.time()
                    return tool_instance, "mcp"

                # B. Check Generic API Tools
                stmt = select(SysApiTool).where(SysApiTool.name == name, SysApiTool.is_active == True)
                gen_res = await session.execute(stmt)
                tool_config = gen_res.scalar_one_or_none()
                
                if tool_config:
                    tool_instance = GenericApiToolFactory.create_tool(tool_config)
                    cls._db_tool_cache[cache_key] = tool_instance
                    cls._db_tool_source_cache[cache_key] = "generic_api"
                    cls._db_tool_ids_fetched_at[cache_key] = time.time()
                    return tool_instance, "generic_api"

                # C. Check Script Tools（内置 + 自定义）
                script_instance = await cls._load_script_tool(session, name)
                if script_instance is not None:
                    cls._db_tool_cache[cache_key] = script_instance
                    cls._db_tool_source_cache[cache_key] = "script_tool"
                    cls._db_tool_ids_fetched_at[cache_key] = time.time()
                    return script_instance, "script_tool"
        except Exception as e:
            logger.error(f"Error loading tool {name} from DB: {e}")
            pass

        return None

    @classmethod
    async def get_runtime_tool(cls, name: str):
        """按名字取运行时工具 spec，并统一补上「内部是否自调 LLM」的能力标记。

        标记必须在这里统一补：只有配了高级参数的工具才会走
        ``_configure_runtime_tool_spec()``，没配的工具若不在入口标记，
        前端与运行时都会误判成「不需要温度」，能力信息就随配置有无而漂移。
        """
        from dataclasses import replace

        from app.services.ai.runtime.agentscope.tool_timeout import PLATFORM_TOOL_NAME_KEY

        spec = await cls._resolve_runtime_tool(name)
        if spec is None:
            return None
        # 记下「配置里用的名字」：智能体版本的工具配置按平台名存（如 exec_command），
        # 而 spec.name 可能是 AgentScope 原生名（Bash）或 MCP 的 model 化名。
        # 不记这一笔，工具级超时按 spec.name 查表就永远查不到，界面配了 10s、
        # 实际仍按版本级 300s 跑。
        metadata = dict(spec.metadata or {})
        metadata[PLATFORM_TOOL_NAME_KEY] = name
        return replace(
            spec,
            supports_internal_llm=spec.name in cls.TOOLS_WITH_INTERNAL_LLM,
            metadata=metadata,
        )

    @classmethod
    async def _resolve_runtime_tool(cls, name: str):
        """
        Retrieve a platform-neutral runtime tool spec by name.

        This is the AgentScope migration entrypoint. The legacy get_tool()
        method remains available until all executors stop consuming legacy tool
        tool objects.
        """
        from app.services.ai.runtime.agentscope.tools import (
            runtime_tool_spec_from_legacy_tool,
            runtime_tool_spec_from_native_agentscope_tool,
        )

        # 总开关关闭的工具在这里也要挡住：运行链走 get_runtime_tools()，
        # 只拦 get_tool() 等于没拦。
        if not await cls._config_gate_open(name):
            return None

        native_tool = cls._create_agentscope_builtin_tool(name)
        if native_tool is not None:
            spec = runtime_tool_spec_from_native_agentscope_tool(native_tool, source_type="system")
            return cls._attach_evidence_metadata(name, spec)

        data_tool_spec = cls._create_chatbi_runtime_tool_spec(name)
        if data_tool_spec is not None:
            return cls._attach_evidence_metadata(name, data_tool_spec)

        if name in cls._registry:
            tool = cls._registry[name]
            perm_scope = TOOL_PERMISSION_SCOPE_OVERRIDES.get(name)
            spec = runtime_tool_spec_from_legacy_tool(
                tool,
                source_type="static",
                permission_scope=perm_scope,
            )
            if name in {"generate_image", "edit_image"}:
                spec = await cls._augment_image_tool_spec(
                    spec, allow_multi=(name == "generate_image")
                )
            return cls._attach_evidence_metadata(name, spec)

        db_tool = await cls._load_db_tool_with_source(name)
        if db_tool:
            tool, source_type = db_tool
            spec = runtime_tool_spec_from_legacy_tool(tool, source_type=source_type)
            script_config = getattr(tool, "config", None)
            if source_type == "script_tool" and script_config is not None:
                timeout = getattr(script_config, "timeout_seconds", None)
                if timeout:
                    spec = replace(spec, timeout_seconds=float(timeout))
            return cls._attach_evidence_metadata(name, spec)

        tool = await cls.get_tool(name)
        if not tool:
            return None
        spec = runtime_tool_spec_from_legacy_tool(tool, source_type="static")
        return cls._attach_evidence_metadata(name, spec)

    @staticmethod
    def _attach_evidence_metadata(name: str, spec: Any) -> Any:
        spec_name = str(getattr(spec, "name", "") or "")
        existing = frozenset(getattr(spec, "evidence_types", None) or ())
        existing_policy = getattr(spec, "evidence_policy", "non_empty") or "non_empty"

        # 从静态表中查询 policy（name 优先，其次 spec.name）
        policy = resolve_tool_evidence_policy(name, spec_name)
        has_configured_policy = any(
            candidate in TOOL_EVIDENCE_POLICY
            for candidate in (name, spec_name)
            if candidate
        )

        if existing:
            # evidence_types 已由工具自身声明；若 policy 需升级则单独注入
            if has_configured_policy and policy != existing_policy:
                return replace(spec, evidence_policy=policy)
            return spec

        evidence_types = resolve_tool_evidence_types(name, spec_name)
        if (
            not evidence_types
            and getattr(spec, "source_type", None) == "mcp"
            and not bool(getattr(spec, "evidence_inference_disabled", False))
            and _is_read_only_mcp_tool(
                # MCP 的模型别名可能已移除动作前缀；取证推断必须使用配置中的原始名称。
                name=name or spec_name,
                description=str(getattr(spec, "description", "") or ""),
            )
        ):
            evidence_types = frozenset({EvidenceType.EXTERNAL_TOOL})
            policy = "allow_empty_success"
        if not evidence_types:
            return spec
        return replace(
            spec,
            evidence_types=evidence_types,
            evidence_policy=policy,
        )

    @classmethod
    async def get_tools(cls, tool_configs: List[Any]) -> list[Any]:
        """
        Retrieve a list of tools, filtering out unknown ones (Async).
        Supports tool_configs as List[str] (legacy) or List[ToolConfigItem] (runtime config).

        委派工具按对补齐：历史版本可能只勾了 ``sub_agent_call``，缺 batch 就调不了
        并行委派；页面也只有一个开关，不该逼用户勾两次。
        """
        import copy

        from app.services.ai.tools.agent_delegate_tool import ensure_delegation_tool_pair

        tools = []
        for item in ensure_delegation_tool_pair(tool_configs):
            name = tool_config_name(item)
            if not name:
                continue

            tool = await cls.get_tool(name)
            if not tool:
                continue

            # 不注入 `_runtime_config`：AgentScope 运行链走 get_runtime_tools()，
            # 配置（描述/温度/超时）在那里按 spec 应用；挂在实例上的隐藏属性
            # 没有任何消费者，历史上只被时间线卡片读到过。
            #
            # 仍然浅拷贝：`get_tool()` 返回的是注册表里的**共享实例**，调用方一旦
            # 改动（补 description、挂工作区）会污染全局。历史实现用 copy.copy
            # 隔离，这条保护不能随配置注入一起删掉。
            tools.append(copy.copy(tool))
        return tools

    @classmethod
    async def get_runtime_tools(cls, tool_configs: List[Any]) -> list[Any]:
        """
        Retrieve runtime tool specs, filtering unknown tools.
        Supports the same config item shapes as get_tools().

        与 get_tools() 一样按对补齐委派工具，否则「serial 能调、batch 不可见」
        这种半残状态只会在运行时暴露。
        """
        from app.services.ai.tools.agent_delegate_tool import ensure_delegation_tool_pair

        runtime_tools = []
        seen_tool_names = set()
        for item in ensure_delegation_tool_pair(tool_configs):
            config_item = None
            name = tool_config_name(item)
            if isinstance(item, dict):
                config_item = _parse_tool_config_dict(
                    item, context="runtime", logger=logger
                )
            elif not isinstance(item, str) and name:
                config_item = item

            if not name:
                continue

            spec = await cls.get_runtime_tool(name)
            if spec and config_item:
                spec = cls._configure_runtime_tool_spec(spec, config_item)
            if spec and spec.name not in seen_tool_names:
                runtime_tools.append(spec)
                seen_tool_names.add(spec.name)
        return runtime_tools

    #: 内部会自己发起 LLM 调用的工具：只有它们的「温度」覆盖才有意义。
    #: 与前端 frontend/src/constants/toolCapabilities.ts 同源维护；纯函数工具执行时不采样，
    #: 给它们配温度属于空承诺，前端会把控件置灰。
    TOOLS_WITH_INTERNAL_LLM: frozenset[str] = frozenset({"read_image", "recognize_invoice"})

    @classmethod
    def _wrap_with_tool_temperature(
        cls, callable_obj: Any, *, tool_name: str, temperature: Any
    ) -> Any:
        """把工具级温度挂到当前调用上下文，供工具内部起 LLM 时读取。

        只有 ``TOOLS_WITH_INTERNAL_LLM`` 里的工具会被包装；其它工具原样返回，
        避免为纯函数工具多套一层协程。
        """
        import inspect

        from app.core.context import reset_tool_runtime_override, set_tool_runtime_override

        override = {"tool_name": tool_name, "temperature": temperature}

        async def invoke_with_tool_temperature(**kwargs: Any) -> Any:
            token = set_tool_runtime_override(override)
            try:
                result = callable_obj(**kwargs)
                if inspect.isawaitable(result):
                    return await result
                return result
            finally:
                reset_tool_runtime_override(token)

        return invoke_with_tool_temperature

    @classmethod
    def _configure_runtime_tool_spec(cls, spec: Any, config: Any):
        from dataclasses import replace

        description = getattr(config, "description_override", None) or spec.description
        supports_internal_llm = spec.name in cls.TOOLS_WITH_INTERNAL_LLM
        temperature = getattr(config, "temperature", None)
        if supports_internal_llm and temperature is not None:
            spec = replace(
                spec,
                callable=cls._wrap_with_tool_temperature(
                    spec.callable, tool_name=spec.name, temperature=temperature
                ),
            )
        spec = replace(
            spec,
            description=description,
            supports_internal_llm=supports_internal_llm,
        )
        if spec.name != "get_dataset_schema":
            return spec

        metadata_dataset_ids = list(getattr(config, "metadata_dataset_ids", None) or [])
        original_callable = spec.callable

        async def invoke_schema_with_config(**kwargs: Any) -> Any:
            # 生效范围：智能体绑定优先；没绑定时回退到「本轮用户手选」。
            # 手选原来只拼进 prompt 文案，属于软约束——模型照样能检索到范围外、
            # 但用户有权限的其它数据集（同一张物理表可能注册在多个数据集里），
            # 于是「限定在这个数据集里查」变成一句空话。
            effective_ids = metadata_dataset_ids
            if not effective_ids:
                try:
                    from app.services.ai.metadata_dataset_scope import (
                        resolve_mounted_dataset_scope_ids,
                    )

                    effective_ids = resolve_mounted_dataset_scope_ids()
                except Exception:  # noqa: BLE001 - 取不到上下文就退回原行为
                    effective_ids = []

            if effective_ids:
                # 智能体绑定会覆盖本轮挂载：自动路由到「绑定了数据集」的专家时，用户在手选
                # 数据集后看不到任何提示，属于静默失效。这里只留痕不改行为——真正要提示
                # 用户时再基于这条日志判断触发频次。
                incoming = kwargs.get("metadata_dataset_ids")
                if incoming and {str(item) for item in incoming} != {
                    str(item) for item in effective_ids
                }:
                    logger.warning(
                        "[get_dataset_schema] 数据集范围被覆盖，用户所选不会生效: "
                        "mounted=%s effective=%s bound=%s",
                        incoming,
                        effective_ids,
                        metadata_dataset_ids,
                    )
                kwargs["metadata_dataset_ids"] = effective_ids
            result = original_callable(**kwargs)
            import inspect
            if inspect.isawaitable(result):
                return await result
            return result

        return replace(spec, description=description, callable=invoke_schema_with_config)

    @classmethod
    def _create_agentscope_builtin_tool(cls, configured_name: str) -> Optional[Any]:
        builtin_name = AGENTSCOPE_BUILTIN_TOOL_ALIASES.get(configured_name)
        if not builtin_name:
            return None
        from agentscope.tool import Bash, Edit, Glob, Grep, Read, Write

        if builtin_name == "Bash":
            try:
                from app.services.ai.runtime.conversation_run_subprocess import (
                    CancellableLocalBackend,
                )

                return Bash(backend=CancellableLocalBackend())
            except Exception:
                return Bash()

        builtin_classes = {
            "Read": Read,
            "Write": Write,
            "Edit": Edit,
            "Glob": Glob,
            "Grep": Grep,
        }
        factory = builtin_classes.get(builtin_name)
        return factory() if factory else None

    @staticmethod
    async def _invoke_registry_entry(tool: Any, payload: Dict[str, Any]) -> Any:
        if hasattr(tool, "ainvoke"):
            return await tool.ainvoke(payload)
        if hasattr(tool, "arun"):
            return await tool.arun(**payload)
        if callable(tool):
            call_member = getattr(tool, "__call__", tool)
            if inspect.iscoroutinefunction(tool) or inspect.iscoroutinefunction(call_member):
                result = tool(**payload)
            else:
                result = await asyncio.to_thread(tool, **payload)
            if inspect.isawaitable(result):
                return await result
            return result
        raise TypeError(f"Registry tool {tool!r} is not callable")

    @classmethod
    def _create_chatbi_runtime_tool_spec(cls, name: str):
        if name not in {"get_dataset_schema", "execute_sql_query", "update_dashboard_context"}:
            return None

        from app.services.ai.runtime.agentscope.tools import RuntimeToolSpec

        tool = cls._registry.get(name)
        if tool is None:
            return None

        if name == "get_dataset_schema":
            async def invoke_schema(**kwargs):
                return await cls._invoke_registry_entry(
                    tool,
                    {
                        "keywords": kwargs.get("keywords"),
                        "metadata_dataset_ids": kwargs.get("metadata_dataset_ids"),
                    },
                )

            return RuntimeToolSpec(
                name="get_dataset_schema",
                description=(
                    "Retrieve authorized dataset schemas, tables, columns, metric definitions, "
                    "relationships, and synonyms for ChatBI SQL planning."
                ),
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "keywords": {
                            "anyOf": [{"type": "string"}, {"type": "null"}],
                            "default": None,
                            "description": "Business keywords for metadata/schema retrieval.",
                        },
                    },
                },
                source_type="static",
                callable=invoke_schema,
                permission_scope="read",
            )

        if name == "execute_sql_query":
            async def invoke_sql(**kwargs):
                sql = kwargs.get("sql")
                if sql is None:
                    sql = kwargs.get("query")
                if isinstance(sql, str):
                    sql = sql.strip()
                return await cls._invoke_registry_entry(
                    tool,
                    {
                        "sql": sql,
                        "data_source": kwargs.get("data_source"),
                        "dataset_name": kwargs.get("dataset_name"),
                    },
                )

            return RuntimeToolSpec(
                name="execute_sql_query",
                description=(
                    "Execute a read-only SQL SELECT query against a permitted dataset. "
                    "The platform validates dataset permissions and SQL safety before execution."
                ),
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "sql": {
                            "type": "string",
                            "description": "Read-only SQL SELECT query to execute.",
                        },
                        "data_source": {
                            "type": "string",
                            "description": "Data source identifier, for example mysql_oa.",
                        },
                        "dataset_name": {
                            "type": "string",
                            "description": "Authorized dataset name used for permission validation.",
                        },
                    },
                    "required": ["sql", "data_source", "dataset_name"],
                },
                source_type="static",
                callable=invoke_sql,
                permission_scope="read",
            )

        async def invoke_dashboard_context(**kwargs):
            return await cls._invoke_registry_entry(
                tool,
                {
                    "room_name": kwargs.get("room_name"),
                    "metric_name": kwargs.get("metric_name"),
                    "time_range": kwargs.get("time_range"),
                },
            )

        return RuntimeToolSpec(
            name="update_dashboard_context",
            description=(
                "Update the UI dashboard context for entities mentioned in the ChatBI conversation."
            ),
            parameters_schema={
                "type": "object",
                "properties": {
                    "room_name": {
                        "anyOf": [{"type": "string"}, {"type": "null"}],
                        "default": None,
                        "description": "Room or location name mentioned by the user.",
                    },
                    "metric_name": {
                        "anyOf": [{"type": "string"}, {"type": "null"}],
                        "default": None,
                        "description": "Metric name mentioned by the user.",
                    },
                    "time_range": {
                        "anyOf": [{"type": "string"}, {"type": "null"}],
                        "default": None,
                        "description": "Time range mentioned by the user.",
                    },
                },
            },
            source_type="static",
            callable=invoke_dashboard_context,
            permission_scope="read",
        )

    @classmethod
    def register(cls, name: str, tool: Any):
        """Dynamically register a new tool (In-Memory)."""
        cls._registry[name] = tool

    @classmethod
    def get_system_implicit_tools(cls) -> List[Any]:
        """
        Get the list of system implicit tools that should be available to all agents
        but not necessarily visible in the configuration.
        """
        return SYSTEM_IMPLICIT_TOOLS + [
            update_user_preference,
            fetch_user_long_term_memory,
            delete_user_preference,
            memory_search,
            list_accessible_datasets,
            list_accessible_directories,
            cls._list_notification_channels_tool,
            list_accessible_knowledge_bases,
            list_available_agents,
            list_my_credentials,
            get_myinfo,
            request_user_confirmation,
            ask_user_question,
            session_status,
            get_runtime_capabilities,
            publish_generated_file,
            create_skills,
            write_skill_file,
            import_skill_from_sandbox,
            list_available_skills,
            read_skill_instruction,
            cls._portal_notification_tool,
        ]
