/**
 * 参数配置页的呈现层元数据（分组 / 分区 / 中文名 / 默认值 / 影响面 / 门控）。
 *
 * 定位：**只描述「怎么展示、怎么分组」，不参与读取与保存**。
 * - 键名与显隐规则仍以 `SystemConfig.vue` 的 `getVisibleItems()` 与后端为准；
 *   这里的 `gate` 只用来在参数被折叠时解释「谁在拦它」，不参与显隐判定。
 * - `default` 来自 `db-prod/*.sql` 的种子值，**仅用于界面提示「默认 X」**；
 *   不提供「恢复默认值」的写入能力（避免后续迁移改过默认值后把旧值写回线上）。
 * - `impact: 'reindex'` 只标真正需要重建向量的键（与智能体分组顶部那条既有提示同源）。
 *
 * 新增参数时：在对应分区的 `items` 里加键名，并在 `CONFIG_ITEM_META` 里补中文名。
 *
 * ⚠️ login 分组的例外：它整组由 `LoginOptionsPanel.vue` 手写渲染，这里的 login 分区
 * **只用来列出「该面板渲染哪些键」**（页面据此把散落在其它分组里的登录键归位过去）。
 * 新增登录项必须同时：① 加进面板的 `LOGIN_PARAM_PAGE_KEYS`（页面侧白名单）并在面板里渲染；
 * 否则只加在这个文件里，页面不会渲染它，还会把它从原来的分组里摘走。
 * 漏登记不会让参数消失——未登记的键会落进「未归类参数」分区照常渲染。
 */

export type ConfigImpact = 'reindex'

/** 门控：`[键, 期望值]` 或 `[键1, 值1, 键2, 值2]`；数组表示「其中之一即满足」。 */
export type ConfigGate = [string, string | string[]] | [string, string, string, string]

export interface ConfigItemMeta {
  /** 中文标题：用户扫列表时最先看到的那一行 */
  title: string
  /** 出厂默认值（仅展示） */
  default?: string
  /** 改动的影响面 */
  impact?: ConfigImpact
  /** 依赖的其它参数；不满足时该行不渲染，分区里给出原因与一键开启入口 */
  gate?: ConfigGate
}

export interface ConfigSectionDef {
  id: string
  title: string
  sub?: string
  gate?: ConfigGate
  /** 分区级常驻提示：放在标题下方，用来说明这一组参数的先后关系或使用注意 */
  hint?: string
  /** 该分区包含的参数键（含当前被门控隐藏的键） */
  items: string[]
}

export interface ConfigDomain {
  name: string
  cats: string[]
}

/** 左栏领域分层：12 个分组按「先开门、再配能力、最后管安全」归到 4 个领域 */
export const CONFIG_DOMAINS: ConfigDomain[] = [
  { name: '平台基础', cats: ['general', 'login', 'email'] },
  { name: 'AI 能力', cats: ['agent', 'agent_context', 'image'] },
  { name: '数据与知识', cats: ['metadata', 'data_api', 'knowledge'] },
  { name: '安全与运行', cats: ['sandbox', 'security', 'other'] },
]

/** 分组 → 分区。分区顺序即页面渲染顺序。 */
export const CONFIG_SECTIONS: Record<string, ConfigSectionDef[]> = {
  'general': [
    { id: '平台访问', title: '平台访问', sub: '下载链接、重置邮件、MCP 深链都由它拼出', items: ['app_public_url', 'platform_timezone'] },
    { id: '运行时注入', title: '运行时注入', sub: '注入什么、多久注入一次', items: ['agentscope_inject_runtime_state', 'agentscope_inject_time_interval_hours'] },
    { id: '资源广场', title: '资源广场', sub: '普通用户能看到什么', items: ['resource_square_show_datasets'] },
  ],
  'login': [
    { id: '登录方式', title: '登录方式', sub: '登录页提供哪些入口', items: ['hide_login_apikey', 'yovole_sso_enabled', 'ldap_enabled', 'oauth2_enabled', 'miniprogram_enabled'] },
    { id: '目录连接', title: '目录连接', sub: '「连得上目录」所需的参数', gate: ['ldap_enabled', 'true'], items: ['ldap_server_url', 'ldap_base_dn', 'ldap_bind_dn', 'ldap_bind_password', 'ldap_tls_verify', 'ldap_timeout'] },
    { id: '用户过滤器', title: '用户过滤器', sub: '连上之后按什么条件认人', gate: ['ldap_enabled', 'true'], items: ['ldap_user_filter'] },
    { id: 'OAuth2 登录', title: 'OAuth2 登录', sub: '标准授权码 + PKCE，单个身份提供方', gate: ['oauth2_enabled', 'true'], items: ['oauth2_authorization_endpoint', 'oauth2_token_endpoint', 'oauth2_userinfo_endpoint', 'oauth2_client_id', 'oauth2_client_secret', 'oauth2_scopes', 'oauth2_identity_claim', 'oauth2_login_claim', 'oauth2_name_claim', 'oauth2_email_claim', 'oauth2_email_verified_claim', 'oauth2_auto_provision'] },
    { id: 'OAuth2 自动建号', title: 'OAuth2 自动建号', sub: '首次登录自动创建平台账号时的默认权限与初始状态', gate: ['oauth2_enabled', 'true', 'oauth2_auto_provision', 'true'], items: ['oauth2_default_business_roles', 'oauth2_initial_status'] },
    { id: '注册与密码', title: '注册与密码', sub: '只影响本地账号，目录账号不受此段影响', items: ['user_registration_enabled', 'password_expire_days'] },
    { id: '登录日志', title: '登录日志', sub: '查询入口在「用户管理 › 登录日志」', items: ['login_log_retention_days'] },
  ],
  'agent_context': [
    { id: '上下文预算', title: '上下文预算', sub: '超出后从最早的历史开始截断', items: ['agent_context_max_tokens', 'agent_max_context_messages'] },
    { id: '历史压缩', title: '历史压缩', sub: '对话变长后怎么留住关键信息', items: ['agent_context_compaction_enabled', 'agent_context_compaction_max_chars', 'agent_context_llm_summary_enabled'] },
    { id: '技能目录', title: '技能目录', sub: '每轮 system prompt 的技能目录：模型能看到哪些技能、看多细', hint: '每轮把可用技能目录拼进 system prompt；整个目录文本含标题、条目与末尾提示。预算不足时先保证「名称 + skill_id」，再用剩余字符回填 description；仍放不下的条目会提示模型用 list_available_skills(keyword=...) 搜索。', items: ['skill_catalog_max_chars', 'skill_catalog_desc_chars', 'skill_catalog_max_entries'] },
    { id: '工具结果配额', title: '工具结果配额', sub: '工具结果保留长度（展示 / 带进下一轮 / token 上限 / 平台字符兜底），不是模型能力上限', hint: '当前轮的两道上限按以下顺序生效：①「平台侧工具结果字符兜底上限」先按字符截断（超出即丢弃、不写文件）；② 未超限的结果再按「AgentScope 单条工具结果 token 上限」判断是否把尾部写入工作区文件。两者单位不同、独立判断。', items: ['tool_log_display_max_chars', 'tool_run_text_plain_max_chars', 'tool_run_text_catalog_max_chars', 'tool_run_text_total_max_chars', 'agentscope_tool_result_limit', 'tool_result_hard_max_chars'] },
  ],
  'agent': [
    { id: '默认模型', title: '默认模型', sub: '平台默认对话、识图兜底与语音转文字模型', items: ['llm_model_name', 'multimodal_model_name', 'stt_model_name', 'llm_temperature', 'llm_request_read_timeout'] },
    { id: '执行行为', title: '执行行为', sub: '轮数、超时与委派配额', items: ['agent_max_iterations', 'agent_graceful_finish_enabled', 'agent_tool_loop_global_limit', 'agent_max_toolcall_timeout', 'agent_chat_producer_hard_timeout_seconds', 'delegation_max_batch_calls', 'delegation_max_calls_per_agent'] },
    { id: 'Embedding 向量', title: 'Embedding 向量', sub: '会话记忆与本地元数据检索共用', items: ['embed_api_url', 'embed_api_key', 'embed_model_name', 'embed_dimensions'] },
    { id: '提示词缓存', title: '提示词缓存', sub: '稳定层前置以提高供应商缓存命中', items: ['agent_prompt_layout_mode', 'agent_prompt_cache_rollout_percent'] },
  ],
  'metadata': [
    { id: '元数据来源', title: '元数据来源', sub: '表/字段描述从哪来、怎么检索', items: ['metadata_provider'] },
    { id: 'RAGFlow 连接', title: 'RAGFlow 连接配置', sub: '仅「RAGFlow 语义检索」模式需要', gate: ['metadata_provider', 'ragflow'], items: ['ragflow_api_url', 'ragflow_api_key'] },
    { id: '检索参数', title: '检索参数', sub: '混合检索的门槛与配额', items: ['ragflow_similarity_threshold', 'ragflow_vector_weight', 'ragflow_metadata_top_k'] },
  ],
  'data_api': [
    { id: '经验案例库', title: '经验案例库', sub: '用户点赞沉淀的优质 SQL 作为参考', items: ['chatbi_sample_knowledge_base', 'chatbi_sample_top_k', 'chatbi_sample_similarity_threshold', 'chatbi_sample_vector_similarity_weight'] },
    { id: 'SQL 执行方式', title: 'SQL 执行方式', sub: '查数请求最终在哪执行', items: ['sql_execution_mode'] },
    { id: '远程 SQL 执行配置', title: '远程 SQL 执行配置', sub: '填好 3 项后点「测试连接」，会执行安全的 SELECT 1', gate: ['sql_execution_mode', 'remote'], items: ['external_sql_api_url', 'external_sql_api_key', 'external_sql_data_source'] },
    { id: '超时', title: '超时', sub: '查数与元数据获取的上限', items: ['data_api_timeout_seconds', 'schema_api_timeout_seconds'] },
  ],
  'knowledge': [
    { id: '总开关', title: '总开关', sub: '关闭后知识库管理、检索测试与智能体检索工具一起停用', items: ['knowledge_base_enabled'] },
    { id: 'RAGFlow 连接', title: 'RAGFlow 连接', sub: '知识库问答检索始终使用这一节', gate: ['knowledge_base_enabled', 'true'], items: ['knowledge_ragflow_api_url', 'knowledge_ragflow_api_key', 'knowledge_ragflow_dataset_ids'] },
    { id: '用户额度', title: '用户额度', sub: '填 0 表示不限', gate: ['knowledge_base_enabled', 'true'], items: ['knowledge_quota_max_datasets_per_user', 'knowledge_quota_max_documents_per_dataset'] },
    { id: '检索参数', title: '检索参数', sub: '召回多少、门槛多高', gate: ['knowledge_base_enabled', 'true'], items: ['knowledge_ragflow_similarity_threshold', 'knowledge_ragflow_vector_weight', 'knowledge_ragflow_metadata_top_k'] },
    { id: '检索范围确认', title: '知识库检索范围确认', sub: '可检索库较多时先让用户选定范围，避免上百个库无差别联合检索', gate: ['knowledge_base_enabled', 'true'], items: ['knowledge_scope_gate_enabled', 'knowledge_scope_gate_threshold', 'knowledge_scope_gate_ranked_limit'] },
  ],
  'sandbox': [
    { id: '执行策略', title: '执行策略', sub: '换策略会切换下面显示的参数', items: ['sandbox_policy'] },
    { id: '容器通用', title: '容器通用', sub: 'docker / k8s 都生效', gate: ['sandbox_policy', ['docker', 'k8s']], items: ['sandbox_auto_warm', 'sandbox_idle_time', 'sandbox_orphan_reconcile'] },
    { id: 'Docker 容器', title: 'Docker 容器', sub: '镜像与资源上限', gate: ['sandbox_policy', ['docker']], items: ['sandbox_docker_base_image', 'sandbox_docker_memory_limit_mb', 'sandbox_docker_cpu_limit', 'sandbox_docker_pids_limit'] },
    { id: 'Kubernetes Pod', title: 'Kubernetes Pod', sub: '命名空间、镜像与资源规格', gate: ['sandbox_policy', ['k8s']], items: ['sandbox_k8s_namespace', 'sandbox_k8s_image', 'sandbox_k8s_existing_pvc', 'sandbox_k8s_storage_class', 'sandbox_k8s_storage_size', 'sandbox_k8s_cpu_request', 'sandbox_k8s_cpu_limit', 'sandbox_k8s_memory_request', 'sandbox_k8s_memory_limit', 'sandbox_k8s_delete_pvc_on_close'] },
    { id: 'E2B 云端', title: 'E2B 云端', sub: '第三方云沙箱', gate: ['sandbox_policy', ['e2b']], items: ['sandbox_e2b_api_key', 'sandbox_e2b_template', 'sandbox_e2b_timeout_seconds'] },
    { id: 'SSH 远程主机', title: 'SSH 远程主机', sub: '把执行放到一台远程机', gate: ['sandbox_policy', ['ssh']], items: ['sandbox_ssh_host', 'sandbox_ssh_port', 'sandbox_ssh_user', 'sandbox_ssh_auth_type', 'sandbox_ssh_password', 'sandbox_ssh_private_key', 'sandbox_ssh_remote_workdir'] },
  ],
  'other': [
    { id: '嵌入式对话水印', title: '嵌入式对话水印', sub: '嵌入页面对话区的浮水印', items: ['embedchat_watermark_enabled', 'embedchat_watermark_style', 'embedchat_watermark_text'] },
    { id: '日志保留', title: '日志保留', sub: '系统日志与步骤 Trace', items: ['audit_log_retention_days'] },
    { id: '第三方用户同步', title: '第三方用户同步', sub: '数据源、表、字段映射与定时周期', items: ['third_party_user_sync_config'] },
  ],
  'email': [
    { id: '总开关', title: '总开关', sub: '关闭时不发送任何邮件，也不阻塞审核等主流程', items: ['email_service_enabled'] },
    { id: 'SMTP 服务器', title: 'SMTP 服务器', sub: '「发送测试邮件」使用已保存的配置', gate: ['email_service_enabled', 'true'], items: ['email_smtp_host', 'email_smtp_port', 'email_smtp_security', 'email_smtp_user', 'email_smtp_password', 'email_from_address', 'email_sender_name'] },
    { id: '群发节奏', title: '群发节奏', sub: '匹配 SMTP 服务商的发送频率限制', gate: ['email_service_enabled', 'true'], items: ['email_broadcast_interval_ms', 'email_broadcast_max_retries'] },
  ],
  'security': [
    { id: '注入闸门', title: '注入闸门', sub: '关闭时是「整类拒绝」，不逐条商量', items: ['secret_policy_allow_external_host', 'secret_policy_allow_script_env', 'secret_policy_max_inject_per_call'] },
  ],
  'image': [
    { id: '总开关', title: '总开关', sub: '关闭时 generate_image / edit_image 不下发给任何智能体', items: ['image_generation_enabled'] },
    { id: '接入与出图', title: '接入与出图', sub: '连接参数生图与改图共用；下面按「连接 / 生图 / 改图」分段', gate: ['image_generation_enabled', '1'], items: ['image_api_base_url', 'image_api_key', 'image_timeout_seconds', 'image_api_format', 'image_model', 'image_default_size', 'image_allowed_sizes', 'image_max_images_per_call', 'image_prompt_prefix', 'image_api_format_edit', 'image_model_edit'] },
  ],
}

/** 参数键 → 展示元数据 */
export const CONFIG_ITEM_META: Record<string, ConfigItemMeta> = {
  'app_public_url': { title: '平台对外访问地址' },
  'platform_timezone': { title: '平台业务时区', default: 'Asia/Shanghai' },
  'agentscope_inject_runtime_state': { title: '注入运行时状态', default: 'true' },
  'agentscope_inject_time_interval_hours': { title: '时间重复注入间隔', default: '0.5' },
  'resource_square_show_datasets': { title: '资源广场展示数据集', default: 'true' },
  'hide_login_apikey': { title: 'API Key 登录入口', default: 'false' },
  'yovole_sso_enabled': { title: 'SSO 统一认证', default: 'false' },
  'ldap_enabled': { title: 'LDAP / AD 目录登录', default: 'false' },
  'oauth2_enabled': { title: 'OAuth2 登录', default: 'false' },
  'miniprogram_enabled': { title: '微信小程序微端', default: 'false' },
  'ldap_server_url': { title: '目录服务地址', gate: ['ldap_enabled', 'true'] },
  'ldap_base_dn': { title: '用户与组织根 DN', gate: ['ldap_enabled', 'true'] },
  'ldap_bind_dn': { title: '连接账号 DN', gate: ['ldap_enabled', 'true'] },
  'ldap_bind_password': { title: '连接账号密码', gate: ['ldap_enabled', 'true'] },
  'ldap_tls_verify': { title: '校验服务器证书', default: 'false', gate: ['ldap_enabled', 'true'] },
  'ldap_timeout': { title: '目录连接超时', default: '10', gate: ['ldap_enabled', 'true'] },
  'ldap_user_filter': { title: '用户过滤器', default: '(&(objectClass=user)(objectCategory=person)(sAMAccountName={login}))', gate: ['ldap_enabled', 'true'] },
  'oauth2_authorization_endpoint': { title: 'OAuth2 授权端点', gate: ['oauth2_enabled', 'true'] },
  'oauth2_token_endpoint': { title: 'OAuth2 Token 端点', gate: ['oauth2_enabled', 'true'] },
  'oauth2_userinfo_endpoint': { title: 'OAuth2 UserInfo 端点', gate: ['oauth2_enabled', 'true'] },
  'oauth2_client_id': { title: 'OAuth2 Client ID', gate: ['oauth2_enabled', 'true'] },
  'oauth2_client_secret': { title: 'OAuth2 Client Secret', gate: ['oauth2_enabled', 'true'] },
  'oauth2_scopes': { title: 'OAuth2 Scopes', default: 'profile email', gate: ['oauth2_enabled', 'true'] },
  'oauth2_identity_claim': { title: 'OAuth2 唯一身份字段', default: 'sub', gate: ['oauth2_enabled', 'true'] },
  'oauth2_login_claim': { title: 'OAuth2 登录名字段', default: 'preferred_username', gate: ['oauth2_enabled', 'true'] },
  'oauth2_name_claim': { title: 'OAuth2 显示名字段', default: 'name', gate: ['oauth2_enabled', 'true'] },
  'oauth2_email_claim': { title: 'OAuth2 邮箱字段', default: 'email', gate: ['oauth2_enabled', 'true'] },
  'oauth2_email_verified_claim': { title: 'OAuth2 邮箱验证标志字段', default: '', gate: ['oauth2_enabled', 'true'] },
  'oauth2_auto_provision': { title: 'OAuth2 首次登录自动建号', default: 'false', gate: ['oauth2_enabled', 'true'] },
  'oauth2_default_business_roles': { title: 'OAuth2 默认业务角色', default: '[]', gate: ['oauth2_enabled', 'true', 'oauth2_auto_provision', 'true'] },
  'oauth2_initial_status': { title: 'OAuth2 初始状态', default: 'enabled', gate: ['oauth2_enabled', 'true', 'oauth2_auto_provision', 'true'] },
  'user_registration_enabled': { title: '允许自助申请账号', default: 'false' },
  'password_expire_days': { title: '本地密码修改周期', default: '30' },
  'login_log_retention_days': { title: '登录日志保留天数', default: '180' },
  'agent_context_max_tokens': { title: '上下文 Token 预算', default: '65536' },
  'agent_max_context_messages': { title: '历史消息条数上限', default: '60' },
  'agent_context_compaction_enabled': { title: '超预算时压缩历史', default: 'true' },
  'agent_context_compaction_max_chars': { title: '摘录正文长度上限', default: '4000' },
  'agent_context_llm_summary_enabled': { title: 'LLM 语义摘要', default: 'true' },
  'skill_catalog_max_chars': { title: '技能目录总字符预算', default: '4000' },
  'skill_catalog_desc_chars': { title: '单条描述上限', default: '100' },
  'skill_catalog_max_entries': { title: '最多列出条数', default: '50' },
  'tool_log_display_max_chars': { title: '执行过程展示上限', default: '4000' },
  'tool_run_text_plain_max_chars': { title: '单条工具结果带入上限', default: '8000' },
  'tool_run_text_catalog_max_chars': { title: '清单类结果带入上限', default: '8000' },
  'tool_run_text_total_max_chars': { title: '一轮工具结果合计上限', default: '32000' },
  'agentscope_tool_result_limit': { title: 'AgentScope 单条工具结果 token 上限', default: '65536' },
  'tool_result_hard_max_chars': { title: '平台侧工具结果字符兜底上限', default: '1000000' },
  'llm_model_name': { title: '默认对话模型', default: 'DeepSeek-V3.2' },
  'multimodal_model_name': { title: '识图兜底模型' },
  'stt_model_name': { title: '默认语音模型' },
  'llm_temperature': { title: '默认温度', default: '0.0' },
  'llm_request_read_timeout': { title: '大模型读取超时', default: '180' },
  'agent_max_iterations': { title: '最大思考轮数', default: '20' },
  'agent_graceful_finish_enabled': { title: '步数将尽时优雅收尾', default: 'true' },
  'agent_tool_loop_global_limit': { title: '工具调用总次数上限', default: '50' },
  'agent_max_toolcall_timeout': { title: '单次工具调用超时', default: '180' },
  'agent_chat_producer_hard_timeout_seconds': { title: '整轮对话硬超时', default: '600' },
  'delegation_max_batch_calls': { title: '批量委派任务上限', default: '4' },
  'delegation_max_calls_per_agent': { title: '同一子智能体调用上限', default: '2' },
  'embed_source': { title: 'Embedding 配置来源' },
  'embed_api_url': { title: 'Embedding 服务地址', default: 'https://ds-api.yovole.com/v1' },
  'embed_api_key': { title: 'Embedding API Key' },
  'embed_model_name': { title: 'Embedding 模型', default: 'bge-m3', impact: 'reindex' },
  'embed_dimensions': { title: '向量维度', default: '1024', impact: 'reindex' },
  'agent_prompt_layout_mode': { title: '缓存布局策略' },
  'agent_prompt_cache_rollout_percent': { title: '灰度比例', default: '0', gate: ['agent_prompt_layout_mode', 'enabled'] },
  'metadata_provider': { title: '元数据来源', default: 'local' },
  'ragflow_api_url': { title: 'RAGFlow 地址', gate: ['metadata_provider', 'ragflow'] },
  'ragflow_api_key': { title: 'RAGFlow API Key', gate: ['metadata_provider', 'ragflow'] },
  'ragflow_similarity_threshold': { title: '相关度门槛', default: '0.4' },
  'ragflow_vector_weight': { title: '向量权重', default: '0.85' },
  'ragflow_metadata_top_k': { title: '最多召回表数', default: '8' },
  'chatbi_sample_knowledge_base': { title: '经验案例库' },
  'chatbi_sample_top_k': { title: '案例召回条数', default: '5' },
  'chatbi_sample_similarity_threshold': { title: '案例相似度门槛', default: '0.4' },
  'chatbi_sample_vector_similarity_weight': { title: '案例向量权重', default: '0.85' },
  'sql_execution_mode': { title: 'SQL 执行模式', default: 'local' },
  'external_sql_api_url': { title: '远程服务地址', gate: ['sql_execution_mode', 'remote'] },
  'external_sql_api_key': { title: '远程服务 API Key', gate: ['sql_execution_mode', 'remote'] },
  'external_sql_data_source': { title: '默认数据源 ID', gate: ['sql_execution_mode', 'remote'] },
  'data_api_timeout_seconds': { title: '查数执行超时' },
  'schema_api_timeout_seconds': { title: '元数据获取超时' },
  'knowledge_base_enabled': { title: '启用知识库', default: 'true' },
  'knowledge_ragflow_api_url': { title: 'RAGFlow 地址', gate: ['knowledge_base_enabled', 'true'] },
  'knowledge_ragflow_api_key': { title: 'RAGFlow API Key', gate: ['knowledge_base_enabled', 'true'] },
  'knowledge_ragflow_dataset_ids': { title: '默认知识库', gate: ['knowledge_base_enabled', 'true'] },
  'knowledge_quota_max_datasets_per_user': { title: '每人知识库额度', default: '50', gate: ['knowledge_base_enabled', 'true'] },
  'knowledge_quota_max_documents_per_dataset': { title: '单库文档额度', default: '2000', gate: ['knowledge_base_enabled', 'true'] },
  'knowledge_ragflow_similarity_threshold': { title: '相关度门槛', default: '0.2', gate: ['knowledge_base_enabled', 'true'] },
  'knowledge_ragflow_vector_weight': { title: '向量权重', default: '0.3', gate: ['knowledge_base_enabled', 'true'] },
  'knowledge_ragflow_metadata_top_k': { title: '召回片段数', default: '5', gate: ['knowledge_base_enabled', 'true'] },
  'knowledge_scope_gate_enabled': { title: '启用范围确认', default: 'true', gate: ['knowledge_base_enabled', 'true'] },
  'knowledge_scope_gate_threshold': { title: '触发阈值', default: '5', gate: ['knowledge_scope_gate_enabled', 'true'] },
  'knowledge_scope_gate_ranked_limit': { title: '推荐候选库数', default: '3', gate: ['knowledge_scope_gate_enabled', 'true'] },
  'sandbox_policy': { title: '沙箱执行策略', default: 'local' },
  'sandbox_auto_warm': { title: '自动预热', default: 'true', gate: ['sandbox_policy', ['docker', 'k8s']] },
  'sandbox_idle_time': { title: '空闲回收时长', default: '30', gate: ['sandbox_policy', ['docker', 'k8s']] },
  'sandbox_orphan_reconcile': { title: '孤儿沙箱对账', default: 'true', gate: ['sandbox_policy', ['docker', 'k8s']] },
  'sandbox_docker_base_image': { title: '基础镜像', gate: ['sandbox_policy', ['docker']] },
  'sandbox_docker_memory_limit_mb': { title: '内存上限', default: '2048', gate: ['sandbox_policy', ['docker']] },
  'sandbox_docker_cpu_limit': { title: 'CPU 上限', default: '2', gate: ['sandbox_policy', ['docker']] },
  'sandbox_docker_pids_limit': { title: '进程数上限', default: '512', gate: ['sandbox_policy', ['docker']] },
  'sandbox_k8s_namespace': { title: '命名空间', default: 'nanzi-ai-agent', gate: ['sandbox_policy', ['k8s']] },
  'sandbox_k8s_image': { title: 'Pod 基础镜像', default: 'python:3.11-slim', gate: ['sandbox_policy', ['k8s']] },
  'sandbox_k8s_existing_pvc': { title: '共享数据卷（PVC）', gate: ['sandbox_policy', ['k8s']] },
  'sandbox_k8s_storage_class': { title: '存储类', gate: ['sandbox_policy', ['k8s']] },
  'sandbox_k8s_storage_size': { title: '存储申请容量', default: '1Gi', gate: ['sandbox_policy', ['k8s']] },
  'sandbox_k8s_cpu_request': { title: 'CPU 请求保障', default: '100m', gate: ['sandbox_policy', ['k8s']] },
  'sandbox_k8s_cpu_limit': { title: 'CPU 上限', default: '1000m', gate: ['sandbox_policy', ['k8s']] },
  'sandbox_k8s_memory_request': { title: '内存请求保障', default: '128Mi', gate: ['sandbox_policy', ['k8s']] },
  'sandbox_k8s_memory_limit': { title: '内存上限', default: '1Gi', gate: ['sandbox_policy', ['k8s']] },
  'sandbox_k8s_delete_pvc_on_close': { title: '关闭时删除独立卷', default: 'true', gate: ['sandbox_policy', ['k8s']] },
  'sandbox_e2b_api_key': { title: 'E2B API Key', gate: ['sandbox_policy', ['e2b']] },
  'sandbox_e2b_template': { title: 'E2B 模板', gate: ['sandbox_policy', ['e2b']] },
  'sandbox_e2b_timeout_seconds': { title: 'E2B 超时', default: '300', gate: ['sandbox_policy', ['e2b']] },
  'sandbox_ssh_host': { title: 'SSH 主机', gate: ['sandbox_policy', ['ssh']] },
  'sandbox_ssh_port': { title: '端口', default: '22', gate: ['sandbox_policy', ['ssh']] },
  'sandbox_ssh_user': { title: '登录用户', gate: ['sandbox_policy', ['ssh']] },
  'sandbox_ssh_auth_type': { title: '认证方式', default: 'password', gate: ['sandbox_policy', ['ssh']] },
  'sandbox_ssh_password': { title: '登录密码', gate: ['sandbox_ssh_auth_type', 'password'] },
  'sandbox_ssh_private_key': { title: 'SSH 私钥内容', gate: ['sandbox_ssh_auth_type', 'key'] },
  'sandbox_ssh_remote_workdir': { title: '远程工作目录', gate: ['sandbox_policy', ['ssh']] },
  'embedchat_watermark_enabled': { title: '启用对话水印', default: 'false' },
  'embedchat_watermark_style': { title: '水印样式', default: 'user_time', gate: ['embedchat_watermark_enabled', 'true'] },
  'embedchat_watermark_text': { title: '水印自定义文字', default: '南孜系统', gate: ['embedchat_watermark_enabled', 'true', 'embedchat_watermark_style', 'custom'] },
  'audit_log_retention_days': { title: '系统日志保留天数', default: '90' },
  'third_party_user_sync_config': { title: '第三方用户同步' },
  'email_service_enabled': { title: '启用邮件服务', default: 'false' },
  'email_smtp_host': { title: 'SMTP 主机', gate: ['email_service_enabled', 'true'] },
  'email_smtp_port': { title: '端口', default: '465', gate: ['email_service_enabled', 'true'] },
  'email_smtp_security': { title: '加密方式', default: 'ssl', gate: ['email_service_enabled', 'true'] },
  'email_smtp_user': { title: '登录账号', gate: ['email_service_enabled', 'true'] },
  'email_smtp_password': { title: '登录密码 / 授权码', gate: ['email_service_enabled', 'true'] },
  'email_from_address': { title: '发件人地址', gate: ['email_service_enabled', 'true'] },
  'email_sender_name': { title: '发件人显示名称', default: 'NanZi AI Agent', gate: ['email_service_enabled', 'true'] },
  'email_broadcast_interval_ms': { title: '每封间隔', default: '300', gate: ['email_service_enabled', 'true'] },
  'email_broadcast_max_retries': { title: '单封失败重试次数', default: '2', gate: ['email_service_enabled', 'true'] },
  'secret_policy_allow_external_host': { title: '允许注入到外部主机', default: '1' },
  'secret_policy_allow_script_env': { title: '允许脚本读取凭据', default: '0' },
  'secret_policy_max_inject_per_call': { title: '单次注入凭据上限', default: '3' },
  'image_generation_enabled': { title: '启用图像生成', default: '0' },
  'image_api_base_url': { title: '图像 API 地址', gate: ['image_generation_enabled', '1'] },
  'image_api_key': { title: '图像 API Key', gate: ['image_generation_enabled', '1'] },
  'image_timeout_seconds': { title: '生成超时', default: '120', gate: ['image_generation_enabled', '1'] },
  'image_api_format': { title: '生图接口格式', default: 'openai_images', gate: ['image_generation_enabled', '1'] },
  'image_model': { title: '生图模型', gate: ['image_generation_enabled', '1'] },
  'image_default_size': { title: '默认分辨率', default: '1024x1024', gate: ['image_generation_enabled', '1'] },
  'image_allowed_sizes': { title: '分辨率白名单', default: '1024x1024,1328x1328,1664x928,928x1664,1328x1008', gate: ['image_generation_enabled', '1'] },
  'image_max_images_per_call': { title: '单次最多张数', default: '1', gate: ['image_generation_enabled', '1'] },
  'image_prompt_prefix': { title: '风格前缀', gate: ['image_generation_enabled', '1'] },
  'image_api_format_edit': { title: '改图接口格式', default: 'openai_chat', gate: ['image_generation_enabled', '1'] },
  'image_model_edit': { title: '改图模型', gate: ['image_generation_enabled', '1'] },
}

/** 影响面标签文案 */
export const CONFIG_IMPACT_LABEL: Record<ConfigImpact, string> = {
  reindex: '改后需重建向量',
}

/** 库里存在、但参数页故意不渲染的键：不要出现在分区里，也不要落进「未归类参数」 */
export const CONFIG_HIDDEN_KEYS: ReadonlySet<string> = new Set([
  // sandbox 内部状态键：预构建标记、运行环境 / 可用性探测、宿主工作目录、离线镜像地址
  'sandbox_docker_prebuild_done', 'sandbox_runtime_env', 'sandbox_runtime_in_k8s',
  'sandbox_docker_available', 'sandbox_ssh_has_sshpass', 'sandbox_ssh_has_ssh_cli',
  'sandbox_docker_host_workdir', 'sandbox_docker_manual_image_url',
  // agent：Embedding 来源二选一由「Embedding 向量」分区头部分段器控制，不单独占行
  'embed_source',
  // login：协议拆在 ldap_server_url 那一行里；其余 6 项的编辑入口在「同步 LDAP 用户」抽屉
  'ldap_server_protocol', 'ldap_attr_map', 'ldap_initial_status',
  'ldap_default_business_roles', 'ldap_sync_schedule', 'ldap_sync_scope', 'ldap_sync_enabled',
])

/** 门控原因：键 → 一句人话，供被折叠时的占位条使用 */
export const CONFIG_GATE_REASON: Record<string, string> = {
  knowledge_base_enabled: '知识库总开关已关闭',
  email_service_enabled: '邮件服务未开启',
  image_generation_enabled: '图像生成总开关未开启',
  metadata_provider: '元数据来源是本地模式，没有用 RAGFlow',
  sql_execution_mode: 'SQL 执行模式是平台直连',
  agent_prompt_layout_mode: '提示词缓存布局不是「启用优化」',
  knowledge_scope_gate_enabled: '检索范围确认已关闭',
  embedchat_watermark_enabled: '对话水印已关闭',
  embedchat_watermark_style: '水印样式不是「自定义文字」',
  sandbox_policy: '当前沙箱策略用不到',
  sandbox_ssh_auth_type: '认证方式选的是另一种',
  ldap_enabled: 'LDAP 目录登录未开启',
  oauth2_enabled: 'OAuth2 登录未开启',
  oauth2_auto_provision: 'OAuth2 自动建号未开启',
}

/** 取某个参数的中文标题；未登记时退回键名，保证新参数也有标题 */
export const configItemTitle = (key: string): string => CONFIG_ITEM_META[key]?.title || key

/** 门控期望值拆成 `[{key, value}]`，用于「一键切到可用状态」 */
export const configGateWanted = (gate?: ConfigGate): { key: string; value: string }[] => {
  if (!gate) return []
  const pairs: { key: string; value: string }[] = []
  const raw = gate as unknown as string[]
  for (let i = 0; i + 1 < raw.length; i += 2) {
    const v = raw[i + 1]
    pairs.push({ key: raw[i] as string, value: Array.isArray(v) ? String(v[0]) : String(v) })
  }
  return pairs
}
