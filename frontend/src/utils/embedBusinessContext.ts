/**
 * 宿主通过 postMessage 下发的业务上下文（INIT_CONFIG / UPDATE_CONTEXT / SYNC_STATE）。
 *
 * 安全边界：身份、权限、令牌类字段一律视为不可由宿主注入——真正的身份只认 Ticket/Token
 * 认证结果。这里在合并前递归剔除这些字段，并留下被忽略的字段路径，供组件回执给宿主
 * 排查（回执只带路径，不带被剔除的值）。
 */

/** 宿主不能通过业务上下文覆盖的身份/权限/凭证字段（大小写与首尾空白不敏感）。 */
export const EMBED_BUSINESS_CONTEXT_RESERVED_KEYS = new Set([
  "user_id",
  "user_name",
  "username",
  "real_name",
  "user_role",
  "role",
  "role_name",
  "is_admin",
  "account_id",
  "department",
  "dept_name",
  "dept_code",
  "org_path",
  "user_dimensions",
  "user_info",
  "user",
  "current_user",
  "authenticated_user",
  "auth_user",
  "permissions",
  "permission",
  "permission_ids",
  "tenant_id",
  "tenant",
  "tenant_name",
  "org_id",
  "organization_id",
  "organization",
  "is_superuser",
  "is_staff",
  "auth_id",
  "auth_user_id",
  "api_key",
  "token",
  "access_token",
  "authorization",
]);

/** 组件自己写入 injectedContext 顶层的运行时字段，不混入 business_context。 */
export const EMBED_BUSINESS_CONTEXT_RUNTIME_KEYS = new Set(["device_type", "display_hint"]);

export interface EmbedBusinessContextUpdate {
  context: Record<string, any>;
  /** 生效的字段路径（如 `business_context.ticket_id`、`device_type`）。 */
  appliedKeys: string[];
  /** 因身份/权限/凭证过滤而被忽略的字段路径。 */
  ignoredKeys: string[];
}

const isContextRecord = (value: unknown): value is Record<string, any> =>
  Boolean(value) && typeof value === "object" && !Array.isArray(value);

const isReservedBusinessKey = (key: string): boolean =>
  EMBED_BUSINESS_CONTEXT_RESERVED_KEYS.has(key.trim().toLowerCase());

/** 递归剔除保留字段；数组逐项处理，保证嵌套对象里的身份字段同样不会进入提示词。 */
export const sanitizeBusinessValue = (value: any): any => {
  if (Array.isArray(value)) return value.map(sanitizeBusinessValue);
  if (!isContextRecord(value)) return value;
  return Object.fromEntries(
    Object.entries(value)
      .filter(([key]) => !isReservedBusinessKey(key))
      .map(([key, item]) => [key, sanitizeBusinessValue(item)]),
  );
};

const collectIgnoredReservedPaths = (value: any, path: string, out: string[]): void => {
  if (Array.isArray(value)) {
    value.forEach((item, index) =>
      collectIgnoredReservedPaths(item, `${path}[${index}]`, out),
    );
    return;
  }
  if (!isContextRecord(value)) return;
  for (const [key, item] of Object.entries(value)) {
    const childPath = `${path}.${key}`;
    if (isReservedBusinessKey(key)) {
      out.push(childPath);
      continue;
    }
    collectIgnoredReservedPaths(item, childPath, out);
  }
};

/**
 * 把宿主下发的上下文浅合并进当前注入上下文，并返回回执摘要。
 * 语义与旧实现保持一致：`business_context` 与其余业务字段浅合并、旧 key 保留；
 * `device_type` / `display_hint` 只写顶层。
 */
export function mergeEmbedBusinessContext(
  previousContext: Record<string, any>,
  rawContext: unknown,
): EmbedBusinessContextUpdate {
  if (!isContextRecord(rawContext)) {
    return { context: previousContext, appliedKeys: [], ignoredKeys: [] };
  }

  const nestedContext = isContextRecord(rawContext.business_context)
    ? rawContext.business_context
    : {};
  const directContext = Object.fromEntries(
    Object.entries(rawContext).filter(
      ([key]) => key !== "business_context" && !EMBED_BUSINESS_CONTEXT_RUNTIME_KEYS.has(key),
    ),
  );
  const requestedBusinessContext = { ...nestedContext, ...directContext };
  const nextBusinessContext = {
    ...(isContextRecord(previousContext.business_context)
      ? previousContext.business_context
      : {}),
    ...requestedBusinessContext,
  };
  const sanitizedBusinessContext = sanitizeBusinessValue(nextBusinessContext) as Record<
    string,
    any
  >;

  const appliedKeys = Object.keys(requestedBusinessContext)
    .filter(
      (key) =>
        !isReservedBusinessKey(key) &&
        Object.prototype.hasOwnProperty.call(sanitizedBusinessContext, key),
    )
    .map((key) => `business_context.${key}`);

  const ignoredKeys: string[] = [];
  if (
    Object.prototype.hasOwnProperty.call(rawContext, "business_context") &&
    !isContextRecord(rawContext.business_context)
  ) {
    // 传来的 business_context 不是对象：按旧语义忽略，但要明确告诉宿主原因。
    ignoredKeys.push("business_context");
  }
  collectIgnoredReservedPaths(requestedBusinessContext, "business_context", ignoredKeys);

  const nextContext = Object.fromEntries(
    Object.entries(previousContext).filter(
      ([key]) => key !== "business_context" && !isReservedBusinessKey(key),
    ),
  );
  for (const key of EMBED_BUSINESS_CONTEXT_RUNTIME_KEYS) {
    if (Object.prototype.hasOwnProperty.call(rawContext, key)) {
      nextContext[key] = rawContext[key];
      appliedKeys.push(key);
    }
  }
  nextContext.business_context = sanitizedBusinessContext;

  return {
    context: nextContext,
    appliedKeys,
    ignoredKeys,
  };
}

export interface ContextUpdateAckOutcome {
  appliedKeys?: string[];
  ignoredKeys?: string[];
}

/**
 * `CONTEXT_UPDATED` 回执载荷：`ok=false` 时带 `reason`（目前为 `invalid_payload` /
 * `merge_failed`），不包含任何上下文的值。
 */
export function buildContextUpdatedAck(
  via: "UPDATE_CONTEXT" | "SYNC_STATE",
  outcome: ContextUpdateAckOutcome | null,
  invalidReason?: string,
): Record<string, any> {
  return {
    type: "CONTEXT_UPDATED",
    via,
    ok: !invalidReason,
    ...(invalidReason ? { reason: invalidReason } : {}),
    applied_keys: Array.isArray(outcome?.appliedKeys) ? [...outcome.appliedKeys] : [],
    ignored_keys: Array.isArray(outcome?.ignoredKeys) ? [...outcome.ignoredKeys] : [],
  };
}
