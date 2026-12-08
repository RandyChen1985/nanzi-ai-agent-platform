from fastapi import APIRouter, Depends
from app.core.dependencies import require_admin, require_api_key
from app.api.portal.endpoints import auth, audit, management, user_import, keys, dashboard, system, chat, metadata, agents, prompts, slash_commands, health, models, tools, script_tools, tool_bundles, ragflow, roles, menus, departments, mcp, mcp_changes, mcp_service, plugins, changelog, chat_feedback, examples, chatbi_briefs, chatbi_monitors, chatbi_export, skills, personal_skills, skill_gallery, memory, saved_reports, portal_prefs, quota, notifications, inbox, broadcast, data_portal, scenario_templates, workbench, langfuse, web_preview, access_requests, resource_square, chat_shares, file_shares, secrets, instances, event_ingress, app_center, smart_approval, integration_ecology10

portal_router = APIRouter()

# 1. 认证 (Auth)
portal_router.include_router(auth.router, prefix="/auth", tags=["认证"])

# 2. 仪表盘 (Dashboard)
portal_router.include_router(dashboard.router, prefix="/dashboard", tags=["仪表盘"], dependencies=[Depends(require_api_key)])

# 3. 智能体管理 (Agents)
portal_router.include_router(agents.router, prefix="/agents", tags=["智能体管理"], dependencies=[Depends(require_api_key)])
portal_router.include_router(scenario_templates.router, prefix="/scenario-templates", tags=["场景模板"], dependencies=[Depends(require_api_key)])

# 4. 智能体对话 (Chat)
portal_router.include_router(chat.router, prefix="/chat", tags=["智能体对话"], dependencies=[Depends(require_api_key)])
portal_router.include_router(chat_feedback.router, prefix="/chat", tags=["反馈收集"], dependencies=[Depends(require_api_key)])

# 4.2 会话在线分享（所有者视角：创建 / 我分享的 / 作废）
# 访客读取走免鉴权的 /api/v1/share/*，不在这里。
portal_router.include_router(chat_shares.router, prefix="/chat-shares", tags=["会话分享"], dependencies=[Depends(require_api_key)])

# 4.3 工作区文件在线分享（所有者视角：创建 / 我分享的 / 作废）
# 访客下载走免鉴权的 /api/v1/share/file/*，不在这里。
portal_router.include_router(file_shares.router, prefix="/file-shares", tags=["文件分享"], dependencies=[Depends(require_api_key)])

# 4.1 问答经验库 (Examples)
portal_router.include_router(examples.router, prefix="/examples", tags=["问答经验库"], dependencies=[Depends(require_api_key)])
portal_router.include_router(chatbi_briefs.router, prefix="/chatbi-briefs", tags=["ChatBI业务简报"], dependencies=[Depends(require_api_key)])
portal_router.include_router(chatbi_monitors.router, prefix="/chatbi-monitors", tags=["ChatBI指标监控"], dependencies=[Depends(require_api_key)])
portal_router.include_router(chatbi_export.router, prefix="/chatbi-export", tags=["ChatBI明细导出"], dependencies=[Depends(require_api_key)])

# 5. 审计日志 (Audit)
portal_router.include_router(audit.router, prefix="/audit", tags=["审计日志"], dependencies=[Depends(require_api_key)])

# 6. 元数据管理 (Metadata)
portal_router.include_router(metadata.router, prefix="/metadata", tags=["元数据管理"], dependencies=[Depends(require_api_key)])

# 7. 系统配置 (System)
portal_router.include_router(system.router, prefix="/system", tags=["系统配置"], dependencies=[Depends(require_api_key)])

# 7.1 LLM 链路追踪配置 (Langfuse) —— 独立表与独立 Tab，权限单独控制
portal_router.include_router(langfuse.router, prefix="/system/langfuse", tags=["Langfuse串联追踪"], dependencies=[Depends(require_api_key)])

# 7.2 多实例心跳（系统诊断 → 实例）：只读运维信息 + 别名编辑，端点内部要求管理员
portal_router.include_router(instances.router, prefix="/system/instances", tags=["实例监控"], dependencies=[Depends(require_api_key)])

# 8. API 密钥 (Keys)
portal_router.include_router(keys.router, prefix="/keys", tags=["API密钥"], dependencies=[Depends(require_api_key)])

# 8.1 用户管理 (Management)
# 导入路由先注册：静态路径 /users/import/* 必须排在 /users/{user_id} 类路由之前，
# 否则一条宽松的动态路由会把 template / preview 当成 user_id。
portal_router.include_router(user_import.router, prefix="/management", tags=["用户导入"], dependencies=[Depends(require_api_key)])
portal_router.include_router(management.router, prefix="/management", tags=["用户管理"], dependencies=[Depends(require_api_key)])

# 8.2 角色管理 (Roles)
portal_router.include_router(roles.router, prefix="/roles", tags=["角色管理"], dependencies=[Depends(require_api_key)])

# 8.1 菜单与权限树（侧栏导航、角色管理勾选树、菜单管理页）
portal_router.include_router(menus.router, prefix="/menus", tags=["菜单管理"], dependencies=[Depends(require_api_key)])

# 8.3 部门管理（组织树 + 用户多部门归属）
portal_router.include_router(departments.router, prefix="/departments", tags=["部门管理"], dependencies=[Depends(require_api_key)])

# 9. 提示词工程 (需要登录)
portal_router.include_router(prompts.router, prefix="/prompts", tags=["提示词管理"], dependencies=[Depends(require_api_key)])

# 10. 快捷指令 (需要登录)
portal_router.include_router(slash_commands.router, prefix="/slash-commands", tags=["快捷指令"], dependencies=[Depends(require_api_key)])

# 11. 健康检查 (需要登录)
portal_router.include_router(health.router, prefix="/health", tags=["健康检查"], dependencies=[Depends(require_api_key)])

# 12. 模型管理 (Model Management)
portal_router.include_router(models.router, prefix="/models", tags=["模型管理"], dependencies=[Depends(require_api_key)])

# 13. 工具管理 (Tool Management)
portal_router.include_router(tools.router, prefix="/tools", tags=["工具管理"], dependencies=[Depends(require_api_key)])
portal_router.include_router(script_tools.router, prefix="/tools", tags=["脚本工具"], dependencies=[Depends(require_api_key)])
# 工具包导出/导入：一次操作同时涉及 API 工具与脚本工具，单独成模块
portal_router.include_router(tool_bundles.router, prefix="/tools", tags=["工具导入导出"], dependencies=[Depends(require_api_key)])

# 14. RAGFlow 代理 (RAGFlow Proxy)
portal_router.include_router(ragflow.router, prefix="/ragflow", tags=["RAGFlow代理"], dependencies=[Depends(require_api_key)])

# 15. MCP 管理 (MCP Management)
portal_router.include_router(mcp.router, prefix="/mcp", tags=["MCP管理"], dependencies=[Depends(require_api_key)])
# 定义变更（探测 / 待办 / 应用 / 忽略）单独成模块，路由仍挂在 /mcp 下，前端路径不变。
portal_router.include_router(mcp_changes.router, prefix="/mcp", tags=["MCP管理"], dependencies=[Depends(require_api_key)])
portal_router.include_router(mcp_service.router, prefix="/mcp-service", tags=["MCP服务台"], dependencies=[Depends(require_api_key)])

# 15.05 插件管理（内置 ecology10 等）
portal_router.include_router(plugins.router, prefix="/plugins", tags=["插件管理"], dependencies=[Depends(require_api_key)])

# 15.06 picc Ecology10 集成访问门（只认 PICC_INTEGRATION_API_KEY，不挂 require_api_key）
portal_router.include_router(
    integration_ecology10.router,
    prefix="/integration/ecology10",
    tags=["Ecology10集成访问门"],
)

# 15.1 凭据中心 (Credential Center)
#      用户侧 `/secrets`（个人凭据 + 被授权的系统级），管理员侧 `/secrets/admin`。
#      任何一条路径都不返回凭据明文：credential 类型建完即不可读，
#      唯一的值出口 `/secrets/{id}/value` 只对 variable（租户号/接口地址）开放。
portal_router.include_router(secrets.router, prefix="/secrets", tags=["凭据中心"], dependencies=[Depends(require_api_key)])

# 16. 变更日志 (Changelog)
portal_router.include_router(changelog.router, prefix="/changelog", tags=["变更日志"], dependencies=[Depends(require_api_key)])

# 17. 个人技能管理 (Personal Skills) — 必须先于 /skills/{skill_id} 注册，避免 GET /skills/personal 被平台路由误匹配
portal_router.include_router(personal_skills.router, prefix="/skills/personal", tags=["个人技能"], dependencies=[Depends(require_api_key)])

# 17.05 技能广场 (Skill Gallery) — 必须排在 /skills/{skill_id} 之前，
#       否则 GET /skills/gallery 会被平台技能详情路由当成 skill_id="gallery" 吞掉
portal_router.include_router(skill_gallery.router, prefix="/skills/gallery", tags=["技能广场"], dependencies=[Depends(require_api_key)])

# 17.1 智能体技能管理 (Skills Management)
portal_router.include_router(skills.router, prefix="/skills", tags=["技能管理"], dependencies=[Depends(require_api_key)])

# 18. 记忆管理中心 (Memory Management)
portal_router.include_router(memory.router, prefix="/memory", tags=["记忆管理"], dependencies=[Depends(require_api_key)])

# 19. 黄金 SQL 暂存报表 (Saved Reports)
portal_router.include_router(saved_reports.router, prefix="/saved-reports", tags=["暂存报表"], dependencies=[Depends(require_api_key)])
portal_router.include_router(data_portal.router, prefix="/data-portal", tags=["数据门户"], dependencies=[Depends(require_api_key)])
portal_router.include_router(workbench.router, prefix="/workbench", tags=["个人业务工作台"], dependencies=[Depends(require_api_key)])

# 19.1 资源访问申请（知识库 + 数据集统一审批）
#     放在这里而不是挂在 ragflow 下面：数据集申请与知识库共用同一条链路，
#     挂在任一资源模块下都会让另一类看起来像"顺带支持"。
portal_router.include_router(access_requests.router, prefix="/access-requests", tags=["资源访问申请"], dependencies=[Depends(require_api_key)])

# 19.2 资源广场（知识库 + 数据集目录与只读概览）
portal_router.include_router(resource_square.router, prefix="/resource-square", tags=["资源广场"], dependencies=[Depends(require_api_key)])

# 20. 数据门户个人偏好 (Portal Preferences)
portal_router.include_router(portal_prefs.router, prefix="/portal-prefs", tags=["门户偏好"], dependencies=[Depends(require_api_key)])

# 21. Token 额度 (Quota)
portal_router.include_router(quota.router, prefix="/quota", tags=["Token额度"], dependencies=[Depends(require_api_key)])

# 22. 个人中心消息通知 (Notifications)
portal_router.include_router(notifications.router, prefix="/notifications", tags=["消息通知"], dependencies=[Depends(require_api_key)])

# 23. 站内消息中心
portal_router.include_router(inbox.router, prefix="/inbox", tags=["站内消息"], dependencies=[Depends(require_api_key)])

# 23.1 管理员群发（站内信 + 邮件，仅 admin，见 broadcast.py 顶部说明为何不并入 inbox）
portal_router.include_router(broadcast.router, prefix="/broadcast", tags=["管理员群发"], dependencies=[Depends(require_api_key)])

# 24. 网页预览内嵌实测 (Web Preview Embed Check)
# 由服务端读取目标站点响应头判定「能否内嵌」，替代前端按域名名单猜测（曾误拦 baidu.com）。
portal_router.include_router(web_preview.router, prefix="/web-preview", tags=["网页预览"], dependencies=[Depends(require_api_key)])

# 25. 企业事件入站管理（来源 / 路由 / 试投 / 事件重放；端点内 require_admin）
portal_router.include_router(
    event_ingress.router,
    tags=["企业事件管理"],
    dependencies=[Depends(require_api_key)],
)

# 26. 应用中心（场景 App 登记 / 运行门禁；P0-0b）
portal_router.include_router(
    app_center.router,
    prefix="/app-center",
    tags=["应用中心"],
    dependencies=[Depends(require_api_key)],
)
# gate / invoke / 目录读 / 外链票：会话在端点内鉴权；已配置开放安全的机器调用使用
# X-App-Id + X-App-Secret，不能再被路由组上的用户 API Key 挡在外面。
portal_router.include_router(
    app_center.open_call_router,
    prefix="/app-center",
    tags=["应用中心"],
)
# 外链 ticket→token：必须免鉴权，否则外链 App 无法完成 SSO 换票
portal_router.include_router(
    app_center.public_router,
    prefix="/app-center",
    tags=["应用中心"],
)

# 27. 智能审批中心领域 API（picc；fixture stub，weaver 可后续切换）
portal_router.include_router(
    smart_approval.router,
    prefix="/apps/approval",
    tags=["智能审批"],
    dependencies=[Depends(require_api_key)],
)
