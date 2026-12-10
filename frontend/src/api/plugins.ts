import axios from '@/utils/axios'

export type PluginCapability = {
  module: string
  name: string
  method: string
  path: string
}

export type PluginItem = {
  key: string
  display_name: string
  summary: string
  enabled: boolean
  base_url?: string | null
  app_key?: string | null
  corpid?: string | null
  secret_configured: boolean
  status: string
  probe_failed: boolean
  env_fallback_hint?: boolean
  last_probe_at?: string | null
  last_probe_ok?: boolean | null
  last_probe_message?: string | null
  updated_by?: string | null
  updated_at?: string | null
  capabilities?: PluginCapability[]
  capabilities_customized?: boolean
  open_permissions?: PluginCapability[]
  open_permissions_customized?: boolean
}

export type PluginCallLog = {
  id: number
  plugin_key: string
  sys_module: string
  request_body?: string | null
  response_body?: string | null
  operator_name: string
  status: string
  created_at?: string | null
}

export async function listPlugins() {
  const { data } = await axios.get('/api/portal/plugins')
  return data?.data ?? data
}

export async function getPlugin(key: string) {
  const { data } = await axios.get(`/api/portal/plugins/${encodeURIComponent(key)}`)
  return data?.data ?? data
}

export async function updatePlugin(
  key: string,
  payload: {
    enabled?: boolean
    base_url?: string
    app_key?: string
    corpid?: string
    app_secret?: string
    capabilities?: PluginCapability[]
    reset_capabilities?: boolean
  },
) {
  const { data } = await axios.put(
    `/api/portal/plugins/${encodeURIComponent(key)}`,
    payload,
  )
  return data?.data ?? data
}

export async function updatePluginCapabilities(
  key: string,
  payload: { capabilities: PluginCapability[]; reset?: boolean },
) {
  const { data } = await axios.put(
    `/api/portal/plugins/${encodeURIComponent(key)}/capabilities`,
    payload,
  )
  return data?.data ?? data
}

export async function updatePluginOpenPermissions(
  key: string,
  payload: { open_permissions: PluginCapability[]; reset?: boolean },
) {
  const { data } = await axios.put(
    `/api/portal/plugins/${encodeURIComponent(key)}/open-permissions`,
    payload,
  )
  return data?.data ?? data
}

export async function probePlugin(key: string) {
  const { data } = await axios.post(
    `/api/portal/plugins/${encodeURIComponent(key)}/probe`,
  )
  return data?.data ?? data
}

export async function listPluginCalls(
  key: string,
  params: {
    page?: number
    page_size?: number
    status?: string
    sys_module?: string
    since?: string
    until?: string
  } = {},
) {
  const { data } = await axios.get(
    `/api/portal/plugins/${encodeURIComponent(key)}/calls`,
    { params },
  )
  return data?.data ?? data
}
