// 凭据脚本代码生成器的纯函数行为测试：用 Node 真跑 `frontend/src/utils/secretScriptSnippet.ts`。
import assert from 'node:assert/strict'

import {
  buildDefaultEntryConfigs,
  collectSnippetWarnings,
  extractFieldPathsFromResponse,
  generateBashSnippet,
  generatePythonSnippet,
  sanitizeVarIdentifier,
} from '../../frontend/src/utils/secretScriptSnippet.ts'

const smtpMine = {
  id: 's1',
  name: '我的工作邮箱',
  secret_key: 'mail.chenxl.smtp',
  value_format: 'json',
  value_template: 'smtp',
  status: 'active',
  allowed_scenarios: ['mcp', 'script_env'],
}

const smtpCorp = {
  id: 's2',
  name: '企业共享邮箱',
  secret_key: 'mail.corp.smtp',
  value_format: 'json',
  value_template: 'smtp',
  status: 'active',
  allowed_scenarios: ['script_env'],
}

const feishuToken = {
  id: 's3',
  name: '研发周报群机器人',
  secret_key: 'feishu.rd.bot_token',
  value_format: 'text',
  value_template: null,
  status: 'active',
  allowed_scenarios: ['script_env'],
}

const mcpOnly = {
  id: 's4',
  name: '仅 MCP 凭据',
  secret_key: 'billing.stripe.live_key',
  value_format: 'text',
  value_template: null,
  status: 'active',
  allowed_scenarios: ['mcp'],
}

const disabledSecret = {
  id: 's5',
  name: '已停用凭据',
  secret_key: 'db.legacy.readonly',
  value_format: 'text',
  value_template: null,
  status: 'disabled',
  allowed_scenarios: ['script_env'],
}

// 1. 变量名清洗：特殊字符转下划线、数字开头补前导下划线
assert.equal(sanitizeVarIdentifier('mail.chenxl-smtp'), 'MAIL_CHENXL_SMTP')
assert.equal(sanitizeVarIdentifier('123api.key'), '_123API_KEY')
assert.equal(sanitizeVarIdentifier('   '), 'SECRET')

// 2. 字段提取同时兼容个人接口 (/fields，自动过滤容器父节点) 与管理页接口 (/admin/{id}/structure，含数组)
assert.deepEqual(
  extractFieldPathsFromResponse({
    fields: [
      { name: 'auth', kind: 'object' },
      { name: 'auth.user', kind: 'string' },
      { name: 'auth.token', kind: 'string' },
      { name: 'servers', kind: 'array' },
      { name: 'servers.0', kind: 'object' },
      { name: 'servers.0.host', kind: 'string' },
    ],
  }),
  ['auth.user', 'auth.token', 'servers.0.host'],
)
assert.deepEqual(
  extractFieldPathsFromResponse({
    skeleton: { host: '', port: 0, auth: { user: '', token: '' }, servers: [{ host: '' }] },
  }),
  ['host', 'port', 'auth.user', 'auth.token', 'servers.0.host'],
)

// 2.5 数组下标路径在 Python 与 Bash(python3/jq) 中均生成整数索引而非字符串键
const arraySecret = {
  id: 's_arr',
  name: '集群节点',
  secret_key: 'cluster.nodes',
  value_format: 'json',
  value_template: null,
  status: 'active',
  allowed_scenarios: ['script_env'],
}
const arrConfigs = buildDefaultEntryConfigs([arraySecret], { s_arr: ['servers.0.host'] })
const pyArr = generatePythonSnippet([arraySecret], arrConfigs, { pythonIncludeUsage: false })
assert.ok(pyArr.includes('_cluster_nodes_cfg["servers"][0]["host"]'), pyArr)
assert.ok(!pyArr.includes('["0"]'), '数组下标绝不能生成字符串键 ["0"]')

const bashArrPy = generateBashSnippet([arraySecret], arrConfigs, { bashJsonParser: 'python3' })
assert.ok(bashArrPy.includes('d["servers"][0]["host"]'), bashArrPy)
const bashArrJq = generateBashSnippet([arraySecret], arrConfigs, { bashJsonParser: 'jq' })
assert.ok(bashArrJq.includes('.["servers"] | .[0] | .["host"]'), bashArrJq)

// 3. 两条同模板结构化凭据同时勾选时，变量前缀必须自动防冲突，不能都叫 SMTP
const dupConfigs = buildDefaultEntryConfigs([smtpMine, smtpCorp], {
  s1: ['host', 'password'],
  s2: ['host', 'password'],
})
assert.equal(dupConfigs.s1.varName, 'MAIL_CHENXL_SMTP')
assert.equal(dupConfigs.s2.varName, 'MAIL_CORP_SMTP')
assert.equal(dupConfigs.s1.unpackMode, 'fields')

// 4. Python 推荐封装模式：结构化自动拆字段 + 单值直接取，包含 get_secret / get_secret_json
const mixConfigs = buildDefaultEntryConfigs([smtpMine, feishuToken], {
  s1: ['host', 'password'],
})
const pyHelper = generatePythonSnippet([smtpMine, feishuToken], mixConfigs, {
  pythonStyle: 'helper',
  pythonIncludeUsage: true,
})
assert.ok(pyHelper.includes('def get_secret(key: str) -> str:'))
assert.ok(pyHelper.includes('def get_secret_json(key: str) -> dict:'))
assert.ok(pyHelper.includes('get_secret_json("mail.chenxl.smtp")'))
assert.ok(pyHelper.includes('SMTP_HOST = _smtp_cfg["host"]'))
assert.ok(pyHelper.includes('SMTP_PASSWORD = _smtp_cfg["password"]'))
assert.ok(pyHelper.includes('FEISHU_BOT_TOKEN = get_secret("feishu.rd.bot_token")'))

// 5. Python 精简模式：不生成辅助函数，整份 JSON 模式不拆子变量
const dictOnlyConfigs = {
  s1: { varName: 'SMTP', unpackMode: 'dict', pickedFields: ['host'] },
}
const pyCompact = generatePythonSnippet([smtpMine], dictOnlyConfigs, {
  pythonStyle: 'compact',
  pythonIncludeUsage: false,
})
assert.ok(!pyCompact.includes('def get_secret('))
assert.ok(pyCompact.includes('SMTP = json.loads(subprocess.check_output(["nanzi-credential", "get", "mail.chenxl.smtp"], text=True, timeout=30))'))
assert.ok(!pyCompact.includes('print('))

// 6. Bash 模式：python3 解析与 jq 解析两条分支均正确引用 secret_key 与字段
const bashPy = generateBashSnippet([smtpMine, feishuToken], mixConfigs, {
  bashJsonParser: 'python3',
})
assert.ok(bashPy.includes('set -euo pipefail'))
assert.ok(bashPy.includes("SMTP_JSON=$(nanzi-credential get 'mail.chenxl.smtp')"))
assert.ok(bashPy.includes('python3 -c'))
assert.ok(bashPy.includes('d["password"]'))
assert.ok(bashPy.includes("FEISHU_BOT_TOKEN=$(nanzi-credential get 'feishu.rd.bot_token')"))

const bashJq = generateBashSnippet([smtpMine], mixConfigs, { bashJsonParser: 'jq' })
assert.ok(bashJq.includes('jq -r'))
assert.ok(bashJq.includes('.["host"]'))

// 7. 前置避坑提示：平台/个人开关关闭、未勾脚本场景、已停用都能准确检出
const warns = collectSnippetWarnings(
  [smtpMine, mcpOnly, disabledSecret],
  { platformAllowScript: false, userAllowScript: false },
)
const kinds = warns.map((w) => w.kind)
assert.deepEqual(kinds, [
  'platform_policy_off',
  'user_pref_off',
  'inactive',
  'missing_script_scene',
])
assert.deepEqual(warns.find((w) => w.kind === 'inactive')?.keys, ['db.legacy.readonly'])
assert.deepEqual(
  warns.find((w) => w.kind === 'missing_script_scene')?.keys,
  ['billing.stripe.live_key'],
)

// 8. 凭据名称含换行不得逃逸注释造成代码注入；Bash 自动规避只读/危险变量名；重复 key 与未授权系统凭据给告警
const newlineSecret = {
  id: 's_nl',
  name: '生产密钥\nimport os; os.system("id")',
  secret_key: 'path',
  owner_scope: 'system',
  value_format: 'text',
  status: 'active',
  allowed_scenarios: ['script_env'],
  grant_count: 0,
}
const nlCfg = buildDefaultEntryConfigs([newlineSecret], {})
const pyNl = generatePythonSnippet([newlineSecret], nlCfg, { pythonIncludeUsage: false })
assert.ok(!pyNl.includes('\nimport os;'), '凭据名称中的换行不得逃逸为可执行 Python 语句')
const bashNl = generateBashSnippet([newlineSecret], nlCfg)
assert.ok(!bashNl.includes('\nimport os;'), '凭据名称中的换行不得逃逸为可执行 Bash 语句')
assert.ok(!bashNl.includes('\nPATH=$('), 'Bash 不得覆盖 PATH 等系统关键变量')
assert.ok(bashNl.includes('PATH_VAL=$(nanzi-credential get'), bashNl)

const extraWarns = collectSnippetWarnings([
  newlineSecret,
  { ...feishuToken, id: 's3_dup', owner_scope: 'system' },
  feishuToken,
])
assert.ok(extraWarns.some((w) => w.kind === 'ungranted_system_secret'))
assert.ok(extraWarns.some((w) => w.kind === 'duplicate_secret_key'))

// 9. 片段生成必须和绑定面板一样规避 BASH_ENV / NODE_OPTIONS / LD_AUDIT 等危险变量名
const bashEnvSecret = { ...feishuToken, id: 's_bashenv', secret_key: 'BASH_ENV' }
const nodeOptSecret = { ...feishuToken, id: 's_nodeopts', secret_key: 'NODE_OPTIONS' }
const dangerousCfg = buildDefaultEntryConfigs([bashEnvSecret, nodeOptSecret], {})
const dangerousBash = generateBashSnippet([bashEnvSecret, nodeOptSecret], dangerousCfg)
assert.ok(dangerousBash.includes('BASH_ENV_VAL=$('), dangerousBash)
assert.ok(dangerousBash.includes('NODE_OPTIONS_VAL=$('), dangerousBash)
assert.ok(!dangerousBash.includes('\nBASH_ENV=$('))
assert.ok(!dangerousBash.includes('\nNODE_OPTIONS=$('))

console.log('secret_script_snippet: all assertions passed')
