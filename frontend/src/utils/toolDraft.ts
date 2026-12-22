/**
 * 由「解析出来的请求」生成参数清单：判落位、判必填、推类型。
 *
 * **落位规则必须与运行时 ``GenericApiToolFactory._execute_request`` 同源**，
 * 否则向导会给出「试跑能过、运行时调不通」的假结论：
 *   1. 地址里出现 ``{name}`` → 路径替换（**与方法无关**，运行时最先做这一步）；
 *   2. 剩下的参数：GET 走 query，POST/PUT/PATCH/DELETE 走 JSON body。
 *
 * **必填规则**（对齐运行时的「缺省必填」语义）：
 *   * 值为 ``{city}`` 占位符 → 必填，无默认值（无论它在 path 还是 query 里）；
 *   * 请求里带了**非空且非占位符**的值 → 可选 + 默认值 = 该值（让使用者少填就少错）；
 *   * 其余（``?city=`` 这种空值）→ 必填。
 *
 * 序列化一律复用 ``toolSchema.ts``：新建时用**扁平形态**（与表单 placeholder 同款），
 * 非必填由它落成内联 ``required: false``——标准形态下的 ``required: []`` 表达不了
 * 「全部可选」（空数组是 falsy，运行时掉回默认必填分支）。
 */
import type { ParsedRequest } from './toolImport.ts'
import { parseToolSchema, serializeToolSchema, type SystemParam } from './toolSchema.ts'

export type ParamLocation = 'path' | 'query' | 'body'

export type DraftParam = {
    name: string
    type: string
    required: boolean
    description: string
    defaultValue: string
    location: ParamLocation
    /** 给用户看的「为什么这么判」，第 3 步逐行展示（界面不自己拼文案） */
    reason: string
}

const isPlaceholderValue = (value: string): boolean => /^\{[^{}]+\}$/.test(value)

/** 判定单个参数在请求里的落位（与运行时同源）。 */
export const resolveParamLocation = (
    method: string,
    urlTemplate: string,
    name: string,
): ParamLocation => {
    if (!name) return 'query'
    if (urlTemplate.includes(`{${name}}`)) return 'path'
    return String(method || 'GET').trim().toUpperCase() === 'GET' ? 'query' : 'body'
}

const locationLabel = (location: ParamLocation): string =>
    location === 'path' ? '路径参数' : location === 'query' ? '查询参数' : '请求体'

/** 由解析结果生成参数清单（顺序保持原请求里的出现次序，同名只保留第一次）。 */
export const buildDraftParams = (parsed: ParsedRequest): DraftParam[] => {
    const method = String(parsed.method || 'GET').trim().toUpperCase()
    const urlTemplate = parsed.urlTemplate || ''
    const params: DraftParam[] = []
    const seen = new Set<string>()

    const push = (name: string, rawValue: string, type: string, location: ParamLocation) => {
        const trimmed = String(name || '').trim()
        if (!trimmed || seen.has(trimmed)) return
        seen.add(trimmed)
        const required = rawValue === '' || isPlaceholderValue(rawValue)
        params.push({
            name: trimmed,
            type: type || 'string',
            required,
            description: '',
            defaultValue: required ? '' : rawValue,
            location,
            reason: required
                ? `${locationLabel(location)}${isPlaceholderValue(rawValue)
                    ? '，原始请求里是 { } 占位符，需要填值'
                    : '，原始请求里没有给值'} → 判为必填`
                : `${locationLabel(location)}，原始请求里带了值 ${rawValue} → 已设为可选并作为默认值`,
        })
    }

    // 1. 地址路径里的占位符：运行时对它们做路径替换
    for (const name of parsed.pathParams || []) {
        push(name, `{${name}}`, 'string', 'path')
    }

    // 2. 其余 query 参数。**不要**因为值是 {b} 就跳过——那不是路径替换，
    //    只是一个需要模型填值的查询参数（跳掉会把参数整个丢掉）。
    for (const item of parsed.queryParams || []) {
        push(item.name, item.value, 'string', resolveParamLocation(method, urlTemplate, item.name))
    }

    // 3. 请求体参数
    for (const item of parsed.bodyParams || []) {
        push(item.name, item.value, item.type || 'string', 'body')
    }

    return params
}

/** 参数清单 → ``parameter_schema`` 文本（扁平形态，非必填落成内联 required:false）。 */
export const buildDraftSchema = (
    params: DraftParam[],
    systemParams: SystemParam[] = [],
): string => serializeToolSchema({
    shape: 'flat',
    hadRequiredList: false,
    rest: {},
    params: params.map((param) => ({
        name: param.name,
        type: param.type,
        required: param.required,
        description: param.description,
        defaultValue: param.defaultValue,
        extra: {},
    })),
    systemParams,
})

/** 参数清单 → 落位映射，供 ``ToolParamEditor`` 在向导模式里显示标签。 */
export const buildLocationMap = (params: DraftParam[]): Record<string, ParamLocation> => {
    const map: Record<string, ParamLocation> = {}
    for (const param of params) {
        if (param.name) map[param.name] = param.location
    }
    return map
}

/** 向导回填只看请求相关字段：名字 / 描述等由 toolForm 直接共享，不需要复制。 */
export type WizardRequestForm = {
    method?: string | null
    url_template?: string | null
    headers_str?: string | null
    parameter_schema_str?: string | null
}

export type WizardHydration = {
    parsed: ParsedRequest
    draftParams: DraftParam[]
}

const parseHeaderText = (text?: string | null): Record<string, string> => {
    try {
        const raw = JSON.parse(text || '{}')
        if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return {}
        return Object.fromEntries(
            Object.entries(raw).map(([key, value]) => [
                key,
                typeof value === 'string' ? value : String(value),
            ]),
        )
    } catch {
        return {}
    }
}

/**
 * 从表单里的请求配置生成向导快照，供「编辑已有工具 → 切到向导」使用。
 *
 * 这里只读 ``toolForm``，不重新解析、也不改写它。普通参数保留原有描述与类型；
 * 向导里第 3 步的手工修改仍写回同一个 ``parameter_schema_str``。
 */
export const hydrateWizardFromForm = (form: WizardRequestForm): WizardHydration | null => {
    const urlTemplate = String(form.url_template || '').trim()
    if (!urlTemplate) return null

    const method = String(form.method || 'GET').trim().toUpperCase() || 'GET'
    const schema = parseToolSchema(String(form.parameter_schema_str || '{}'))
    const draftParams: DraftParam[] = (schema?.params || [])
        .filter((param) => param.name.trim())
        .map((param) => {
            const name = param.name.trim()
            return {
                name,
                type: param.type,
                required: param.required,
                description: param.description,
                defaultValue: param.defaultValue,
                location: resolveParamLocation(method, urlTemplate, name),
                reason: '来自当前工具配置，未重新解析',
            }
        })

    const parsed: ParsedRequest = {
        method,
        urlTemplate,
        pathParams: draftParams.filter((param) => param.location === 'path').map((param) => param.name),
        queryParams: draftParams
            .filter((param) => param.location === 'query')
            .map((param) => ({ name: param.name, value: param.defaultValue })),
        bodyParams: draftParams
            .filter((param) => param.location === 'body')
            .map((param) => ({
                name: param.name,
                value: param.defaultValue,
                type: param.type,
            })),
        headers: parseHeaderText(form.headers_str),
        warnings: [],
    }

    return { parsed, draftParams }
}

const normalizedHeaders = (headers: Record<string, string>): string =>
    JSON.stringify(Object.entries(headers).sort(([left], [right]) => left.localeCompare(right)))

const normalizedParams = (schema: ReturnType<typeof parseToolSchema>): string =>
    JSON.stringify((schema?.params || []).map((param) => ({
        name: param.name,
        type: param.type,
        required: param.required,
        description: param.description,
        defaultValue: param.defaultValue,
        extra: param.extra,
    })))

/**
 * 解析前的破坏性提示：只关心「当前已有的内容会不会被覆盖或删掉」。
 *
 * 必须由用户点「解析这条请求」时调用一次；不能因为文本 watcher 变化就自动调用。
 * 返回空串表示不会丢已有配置，不需要弹确认。
 */
export const parseOverwriteWarning = (
    form: WizardRequestForm,
    parsed: ParsedRequest,
): string => {
    const currentMethod = String(form.method || 'GET').trim().toUpperCase() || 'GET'
    const nextMethod = String(parsed.method || 'GET').trim().toUpperCase() || 'GET'
    const currentHeaders = parseHeaderText(form.headers_str)
    const nextHeaders = parsed.headers || {}
    const headersChanged = normalizedHeaders(currentHeaders) !== normalizedHeaders(nextHeaders)

    const currentSchema = parseToolSchema(String(form.parameter_schema_str || '{}'))
    const nextSchema = parseToolSchema(
        buildDraftSchema(buildDraftParams(parsed), currentSchema?.systemParams || []),
    )
    const currentParams = currentSchema?.params || []
    const paramsChanged = normalizedParams(currentSchema) !== normalizedParams(nextSchema)
    // 解析流程请固定用 buildDraftSchema 重建扁平 schema；原定义若是 JSON Schema
    // 或带 x-nanzi-* 这类顶层扩展，重建会把它们抹掉。不能只比普通参数本身。
    const structureChanged = !!currentSchema && (
        currentSchema.shape !== nextSchema?.shape
        || JSON.stringify(currentSchema.rest) !== JSON.stringify(nextSchema?.rest || {})
    )

    const changed: string[] = []
    if (currentMethod !== nextMethod) {
        changed.push(`请求方法（${currentMethod} → ${nextMethod}）`)
    }
    if (headersChanged && Object.keys(currentHeaders).length > 0) {
        changed.push(`${Object.keys(currentHeaders).length} 个请求头`)
    }
    if (paramsChanged && currentParams.length > 0) {
        changed.push(`${currentParams.length} 个普通参数`)
    }
    if (structureChanged) {
        changed.push('参数结构或扩展定义')
    }
    return changed.length > 0 ? `继续解析会覆盖当前的${changed.join('、')}` : ''
}
