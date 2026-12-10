/**
 * MCP「其他 Header」→ `auth_headers` / `auth_headers_patch` 的序列化规则。
 *
 * 抽成纯函数是为了能直接测这段判定。它以前内联在组件里，要求「值非空」才
 * 写进配置，于是「只绑凭据、不填值」的 Header 被整条丢掉——运行时
 * `apply_mcp_bindings` 只遍历服务配置里已存在的 Header 名，名字不在配置里
 * 绑定就永远查不到，而界面上显示的是「来自凭据 xxx」。
 */

export interface McpHeaderPair {
  key: string
  value: string
  existing?: boolean
  removed?: boolean
  changed?: boolean
  /**
   * 用户**显式**点了「清空值」。只有这种意图才允许把已保存的 Header 删掉。
   *
   * 光靠「值为空 + changed」判删除不够：解绑凭据、解锁后没输入、把输入框全选删掉
   * 都会得到「空值 + changed」，把它们当成删除意图会静默删掉用户还在用的 Header。
   */
  cleared?: boolean
}

export interface McpAuthHeaderPlan {
  /** 新建态的完整配置。 */
  headers: Record<string, string>
  /** 编辑态的差量：`null` = 删除，空串 = 保留一个由凭据中心填值的槽位。 */
  patch: Record<string, string | null>
}

/** Authorization 走独立开关，不能混进「其他 Header」（后端会 400）。 */
export const isAuthorizationHeader = (key: string): boolean =>
  String(key || '').trim().toLowerCase() === 'authorization'

/** 值里是否带上下文属性表达式（`{user.email}`、`nanzi:{user.id}` 都算）。 */
const CONTEXT_EXPR_RE = /\{user\.[A-Za-z_][A-Za-z0-9_]*\}/

export function planMcpAuthHeaders(
  pairs: readonly McpHeaderPair[],
  isBound: (name: string) => boolean,
): McpAuthHeaderPlan {
  const headers: Record<string, string> = {}
  const patch: Record<string, string | null> = {}

  for (const pair of pairs) {
    const key = String(pair?.key ?? '').trim()
    if (!key || isAuthorizationHeader(key)) continue

    // 删除优先：这一行已经被用户删掉了，不能因为还留着绑定就把空串写回去。
    if (pair.existing && pair.removed && pair.changed) {
      patch[key] = null
      continue
    }

    const bound = isBound(key)
    const value = String(pair?.value ?? '').trim()

    // **一个 Header 只能有一个值来源**：绑了凭据就以凭据为准。
    // 用户可能先写了 `{user.dept_code}` 再点「绑定凭据」，界面上值框已经被
    // 「来自凭据」替换掉了；这里必须把这行改写成空串，否则表达式会跟着配置存下去，
    // 运行时又被 apply_mcp_bindings 覆盖——配置里留下一条永远不生效的脏值。
    if (bound && CONTEXT_EXPR_RE.test(value)) {
      headers[key] = ''
      if (!pair.existing || pair.changed) patch[key] = ''
      continue
    }

    // **核心规则**：值空但绑了凭据时仍然保留这个 Header 名。
    // 运行时注入只遍历配置里已存在的 Header 名，名字不在配置里绑定就永远查不到。
    if (!value && !bound) {
      // 只有「点过清空值」才算删除意图：必须显式告诉后端删掉这个头，
      // 否则后端会保留上一次存的值——界面上是空的、出站却还带着旧值。
      // 其它得到空值的路径（解绑凭据、解锁没输入）一律跳过，不动库里的值。
      if (pair.existing && pair.changed && pair.cleared) patch[key] = null
      continue
    }

    headers[key] = value
    // 未落库的行两处都写：新建态读 headers，编辑态新增一行读 patch。
    if (!pair.existing || pair.changed) patch[key] = value
  }

  return { headers, patch }
}
