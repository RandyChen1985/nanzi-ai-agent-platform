import axios from '@/utils/axios'

export type ReasoningEffort = 'none' | 'minimal' | 'low' | 'medium' | 'high' | 'xhigh'
export type ModelApiProtocol = 'chat_completions' | 'responses'

export interface AIModelCustomHeader {
  name: string
  value?: string | null
  credential_id?: string | null
}

export interface AIModel {
  id: string
  name: string
  model_id: string
  provider: string
  type: string
  /** OpenAI API protocol. 旧接口/旧数据缺省时按 chat_completions。 */
  api_protocol?: ModelApiProtocol
  api_base_url?: string
  context_size?: number | null
  max_output_tokens?: number | null
  temperature?: number | null
  thinking_enable: boolean
  thinking_only: boolean
  allow_disable_thinking: boolean
  reasoning_effort: ReasoningEffort | null
  supported_reasoning_efforts: ReasoningEffort[]
  has_api_key?: boolean
  /** 不含敏感信息的凭据引用标记，供无配置管理权限的只读视图区分「引用凭据」与「未配置」。 */
  has_credential_ref?: boolean
  /** API Key 来自凭据中心时的引用 id；与手填 api_key 二选一。 */
  api_key_credential_id?: string | null
  api_key_credential_name?: string | null
  /** 有引用时为 active / unavailable；无引用为 null。 */
  api_key_credential_status?: 'active' | 'unavailable' | null
  api_key_credential_reason?: string | null
  /** 模型自定义请求头；仅模型管理接口返回内容，普通聊天候选不会下发。 */
  custom_headers?: AIModelCustomHeader[]
  /** 管理端读取密文失败时的提示；有值时原配置仍保留，不能静默按空配置覆盖。 */
  custom_headers_error?: string | null
  /** 使用关系总数：仅模型管理列表请求 include_reference_counts=true 时返回。 */
  reference_count?: number | null
  is_active: boolean
  created_at: string
  updated_at: string
}

export interface AIModelCreate {
  name: string
  model_id: string
  provider: string
  type: string
  api_protocol?: ModelApiProtocol
  api_base_url?: string
  context_size?: number | null
  max_output_tokens?: number | null
  temperature?: number | null
  thinking_enable?: boolean
  thinking_only?: boolean
  allow_disable_thinking?: boolean
  reasoning_effort?: ReasoningEffort | null
  supported_reasoning_efforts?: ReasoningEffort[]
  api_key?: string
  api_key_credential_id?: string | null
  custom_headers?: AIModelCustomHeader[]
  is_active?: boolean
}

export interface AIModelUpdate {
  name?: string
  model_id?: string
  provider?: string
  type?: string
  api_protocol?: ModelApiProtocol
  api_base_url?: string
  context_size?: number | null
  max_output_tokens?: number | null
  temperature?: number | null
  thinking_enable?: boolean
  thinking_only?: boolean
  allow_disable_thinking?: boolean
  reasoning_effort?: ReasoningEffort | null
  supported_reasoning_efforts?: ReasoningEffort[]
  api_key?: string
  api_key_credential_id?: string | null
  custom_headers?: AIModelCustomHeader[]
  is_active?: boolean
}

export interface AIModelDiscoverRequest {
  provider: string
  type?: string
  api_base_url?: string
  api_key?: string
  api_key_credential_id?: string
  model_config_id?: string
  custom_headers?: AIModelCustomHeader[]
}

export interface AIModelOption {
  model_id: string
  name: string
}

/** 一次供应商调用的单步耗时，用于在配置弹窗里渲染「测试过程」。 */
export interface ModelDiagnosticStep {
  name: string
  status: string
  detail?: string | null
  elapsed_ms?: number | null
}

export interface AIModelDiscoverResponse {
  models: AIModelOption[]
  steps: ModelDiagnosticStep[]
}

export interface AIModelTestResponse {
  status: string
  message: string
  response?: string
  /** 失败时上游返回的 HTTP 状态，用于协议检测区分 404/405/501 与鉴权/网络类错误。 */
  http_status?: number | null
  steps?: ModelDiagnosticStep[]
}

export interface AIModelReference {
  kind: string
  key: string
  label: string
  detail: string
  config_key?: string
  agent_id?: string
  agent_name?: string
  version_id?: string
  version_number?: number
  version_status?: string
  agent_enabled?: boolean
  role_id?: string
  role_name?: string
  role_code?: string
  member_count?: number
  whitelist_model_count?: number
  user_id?: string
  username?: string
  display_name?: string
  dept_name?: string
}

export interface AIModelTestRequest {
  provider: string
  type: string
  model_id: string
  api_protocol?: ModelApiProtocol
  thinking_enable?: boolean
  thinking_only?: boolean
  allow_disable_thinking?: boolean
  reasoning_effort?: ReasoningEffort | null
  supported_reasoning_efforts?: ReasoningEffort[]
  api_base_url?: string | null
  api_key?: string | null
  api_key_credential_id?: string | null
  context_size?: number | null
  max_output_tokens?: number | null
  temperature?: number | null
  model_config_id?: string
  custom_headers?: AIModelCustomHeader[]
}

export const modelApi = {
  list: (type?: string, includeInactive = false, includeReferenceCounts = false) => {
    return axios.get<AIModel[]>('/api/portal/models', {
      params: {
        type,
        include_inactive: includeInactive,
        ...(includeReferenceCounts ? { include_reference_counts: true } : {}),
      },
    })
  },

  /** 聊天输入框专用：后端按当前用户的模型白名单收窄（未配置白名单 = 全量）。 */
  listAvailableForChat: () => {
    return axios.get<AIModel[]>('/api/portal/models', { params: { scope: 'chat' } })
  },
  
  create: (data: AIModelCreate) => {
    return axios.post<AIModel>('/api/portal/models', data)
  },
  
  update: (id: string, data: AIModelUpdate) => {
    return axios.put<AIModel>(`/api/portal/models/${id}`, data)
  },
  
  delete: (id: string) => {
    return axios.delete(`/api/portal/models/${id}`)
  },

  references: (id: string) => {
    return axios.get<AIModelReference[]>(`/api/portal/models/${id}/references`)
  },

  testConnection: (id: string) => {
    return axios.post<AIModelTestResponse>(`/api/portal/models/${id}/test`)
  },

  testConfig: (data: AIModelTestRequest) => {
    return axios.post<AIModelTestResponse>('/api/portal/models/test-config', data)
  },

  discover: (data: AIModelDiscoverRequest) => {
    return axios.post<AIModelDiscoverResponse>('/api/portal/models/discover', data)
  }
}
