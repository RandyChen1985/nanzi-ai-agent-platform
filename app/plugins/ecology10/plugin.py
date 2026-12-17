"""ecology10 自注册到 runtime（非 Java SDK 表面）。"""

from __future__ import annotations

from types import SimpleNamespace

from app.plugins.ecology10.service.AuthService import AuthService
from app.plugins.ecology10.service.DeptService import DeptService
from app.plugins.ecology10.service.FileService import FileService
from app.plugins.ecology10.service.FlowService import FlowService
from app.plugins.ecology10.service.UserService import UserService
from app.plugins.runtime.metadata import PluginCapability, PluginMeta
from app.plugins.runtime.registry import register_plugin

PLUGIN_KEY = "ecology10"

ECOLOGY10_META = PluginMeta(
    key=PLUGIN_KEY,
    display_name="泛微 Ecology10 OpenAPI",
    summary="对接泛微 E10 开放接口：认证、流程、文件、部门、人员。",
    capabilities=[
        PluginCapability("认证", "获取 code", "GET", "/oauth2/authorize"),
        PluginCapability("认证", "获取 accessToken", "POST", "/oauth2/access_token"),
        PluginCapability("认证", "刷新 accessToken", "POST", "/oauth2/refresh_token"),
        PluginCapability(
            "工作流程",
            "待办流程列表",
            "POST",
            "/api/workflow/list/paService/v1/getToDoWorkflowRequestList",
        ),
        PluginCapability(
            "工作流程",
            "待办流程数量",
            "POST",
            "/api/workflow/list/paService/v1/getToDoWorkflowRequestCount",
        ),
        PluginCapability(
            "工作流程",
            "已办流程列表（含未归档）",
            "POST",
            "/api/workflow/list/paService/v1/getHandledWorkflowRequestList",
        ),
        PluginCapability(
            "工作流程",
            "已办流程数量（含未归档）",
            "POST",
            "/api/workflow/list/paService/v1/getHandledWorkflowRequestCount",
        ),
        PluginCapability(
            "工作流程",
            "已归档已办列表",
            "POST",
            "/api/workflow/list/paService/v1/getProcessedWorkflowRequestList",
        ),
        PluginCapability(
            "工作流程",
            "已归档已办数量",
            "POST",
            "/api/workflow/list/paService/v1/getProcessedWorkflowRequestCount",
        ),
        PluginCapability(
            "工作流程",
            "获取全部工作流类型",
            "GET",
            "/workflow/v2/classify",
        ),
        PluginCapability(
            "工作流程",
            "查询工作流信息",
            "POST",
            "/api/workflow/pathdef/openapi/getBaseInfoByCondition",
        ),
        PluginCapability(
            "工作流程",
            "查询工作流节点信息",
            "POST",
            "/api/workflow/pathdef/openapi/getNodeInfoByCondition",
        ),
        PluginCapability(
            "工作流程",
            "获取流程信息",
            "GET",
            "/api/workflow/core/paService/v1/getWorkflowRequest",
        ),
        PluginCapability(
            "工作流程",
            "获取流程签字意见",
            "GET",
            "/api/workflow/core/paService/v1/getRequestLog",
        ),
        PluginCapability(
            "工作流程",
            "获取可退回节点",
            "GET",
            "/api/workflow/core/paService/v1/getRejectNodes",
        ),
        PluginCapability(
            "工作流程",
            "同意流程",
            "POST",
            "/api/workflow/core/paService/v1/submitRequest",
        ),
        PluginCapability(
            "工作流程",
            "退回流程",
            "POST",
            "/api/workflow/core/paService/v1/rejectRequest",
        ),
        PluginCapability(
            "文件",
            "下载文件",
            "GET",
            "/api/file/v2/common/download/{文件ID}",
        ),
        PluginCapability("部门", "查询部门列表", "GET", "/department/v2/list"),
        PluginCapability("人员", "查询人员", "GET", "/user/v3/findUser"),
        PluginCapability("人员", "获取成员信息", "GET", "/user/v3/get"),
        PluginCapability(
            "人员",
            "查询人员-高级搜索",
            "POST",
            "/api/hrm/restful/queryEmployee",
        ),
    ],
    # 开放权限路径按 Ecology 开放平台登记口径（站点根相对，含 /papi/openapi 前缀）
    open_permissions=[
        PluginCapability(
            "认证", "获取code信息", "GET", "/papi/openapi/oauth2/authorize"
        ),
        PluginCapability(
            "认证",
            "获取accessToken信息",
            "POST",
            "/papi/openapi/oauth2/access_token",
        ),
        PluginCapability(
            "认证",
            "刷新accessToken信息",
            "POST",
            "/papi/openapi/oauth2/refresh_token",
        ),
        PluginCapability(
            "工作流程",
            "待办流程列表",
            "POST",
            "/papi/openapi/api/workflow/list/paService/v1/getToDoWorkflowRequestList",
        ),
        PluginCapability(
            "工作流程",
            "待办流程数量",
            "POST",
            "/papi/openapi/api/workflow/list/paService/v1/getToDoWorkflowRequestCount",
        ),
        PluginCapability(
            "工作流程",
            "已办流程列表（含未归档）",
            "POST",
            "/papi/openapi/api/workflow/list/paService/v1/getHandledWorkflowRequestList",
        ),
        PluginCapability(
            "工作流程",
            "已办流程数量（含未归档）",
            "POST",
            "/papi/openapi/api/workflow/list/paService/v1/getHandledWorkflowRequestCount",
        ),
        PluginCapability(
            "工作流程",
            "已归档已办列表",
            "POST",
            "/papi/openapi/api/workflow/list/paService/v1/getProcessedWorkflowRequestList",
        ),
        PluginCapability(
            "工作流程",
            "已归档已办数量",
            "POST",
            "/papi/openapi/api/workflow/list/paService/v1/getProcessedWorkflowRequestCount",
        ),
        PluginCapability(
            "工作流程",
            "获取全部工作流类型",
            "GET",
            "/papi/openapi/workflow/v2/classify",
        ),
        PluginCapability(
            "工作流程",
            "查询工作流信息",
            "POST",
            "/papi/openapi/api/workflow/pathdef/openapi/getBaseInfoByCondition",
        ),
        PluginCapability(
            "工作流程",
            "查询工作流节点信息",
            "POST",
            "/papi/openapi/api/workflow/pathdef/openapi/getNodeInfoByCondition",
        ),
        PluginCapability(
            "工作流程",
            "获取流程信息",
            "GET",
            "/papi/openapi/api/workflow/core/paService/v1/getWorkflowRequest",
        ),
        PluginCapability(
            "工作流程",
            "获取流程签字意见",
            "GET",
            "/papi/openapi/api/workflow/core/paService/v1/getRequestLog",
        ),
        PluginCapability(
            "工作流程",
            "获取可退回节点",
            "GET",
            "/papi/openapi/api/workflow/core/paService/v1/getRejectNodes",
        ),
        PluginCapability(
            "工作流程",
            "同意流程",
            "POST",
            "/papi/openapi/api/workflow/core/paService/v1/submitRequest",
        ),
        PluginCapability(
            "工作流程",
            "退回流程",
            "POST",
            "/papi/openapi/api/workflow/core/paService/v1/rejectRequest",
        ),
        PluginCapability(
            "文件",
            "下载文件",
            "GET",
            "/papi/openapi/api/file/v2/common/download/{文件ID}",
        ),
        PluginCapability(
            "部门", "查询部门列表", "GET", "/papi/openapi/department/v2/list"
        ),
        PluginCapability(
            "人员", "查询人员", "GET", "/papi/openapi/user/v3/findUser"
        ),
        PluginCapability(
            "人员", "获取成员信息", "GET", "/papi/openapi/user/v3/get"
        ),
        PluginCapability(
            "人员",
            "查询人员-高级搜索",
            "POST",
            "/papi/openapi/api/hrm/restful/queryEmployee",
        ),
    ],
)


def build_plugin() -> SimpleNamespace:
    return SimpleNamespace(
        key=PLUGIN_KEY,
        AuthService=AuthService,
        FlowService=FlowService,
        FileService=FileService,
        UserService=UserService,
        DeptService=DeptService,
    )


def ensure_registered() -> None:
    register_plugin(PLUGIN_KEY, build_plugin, meta=ECOLOGY10_META)


ensure_registered()
