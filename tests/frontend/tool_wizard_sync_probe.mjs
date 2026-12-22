import assert from 'node:assert/strict'

import { parseRequestInput } from '../../frontend/src/utils/toolImport.ts'
import {
  hydrateWizardFromForm,
  parseOverwriteWarning,
} from '../../frontend/src/utils/toolDraft.ts'

const sourceForm = {
  method: 'POST',
  url_template: 'https://api.example.com/v1/orders',
  headers_str: JSON.stringify(
    {
      'PRIVATE-TOKEN': '${CREDENTIAL:private-token}',
      'X-Trace': 'keep-me',
    },
    null,
    2,
  ),
  parameter_schema_str: JSON.stringify(
    {
      type: 'object',
      properties: {
        tenant: { type: 'string', description: '租户' },
        note: { type: 'string', description: '备注' },
      },
      'x-nanzi-system-params': [
        { name: '111', type: 'string', source: 'credential' },
      ],
    },
    null,
    2,
  ),
}

const original = JSON.stringify(sourceForm)
const hydrated = hydrateWizardFromForm(sourceForm)
assert.ok(hydrated, '已有 URL 的表单必须能生成向导回填状态')
assert.equal(JSON.stringify(sourceForm), original, '回填不能改动 toolForm')
assert.equal(hydrated.parsed.method, 'POST')
assert.equal(hydrated.parsed.urlTemplate, sourceForm.url_template)
assert.equal(hydrated.parsed.headers['PRIVATE-TOKEN'], '${CREDENTIAL:private-token}')
assert.equal(hydrated.parsed.headers['X-Trace'], 'keep-me')
assert.deepEqual(hydrated.draftParams.map((p) => p.name), ['tenant', 'note'])
assert.deepEqual(hydrated.parsed.bodyParams.map((p) => p.name), ['tenant', 'note'])
assert.equal(hydrated.draftParams[0].location, 'body')
assert.equal(hydrated.draftParams[0].description, '租户')
assert.equal(hydrated.draftParams[0].type, 'string')

assert.equal(hydrateWizardFromForm({ ...sourceForm, url_template: '   ' }), null)

const stripped = parseRequestInput(sourceForm.url_template)
const warning = parseOverwriteWarning(sourceForm, stripped)
assert.ok(warning.includes('请求方法'), '解析会改变请求方法时也必须有确认')
assert.ok(warning.includes('请求头'), '解析会覆盖已有请求头时必须有提示')
assert.ok(warning.includes('普通参数'), '解析会覆盖已有普通参数时必须有提示')

const onlySystemParams = {
  method: 'GET',
  url_template: sourceForm.url_template,
  headers_str: '{}',
  parameter_schema_str: JSON.stringify({
    'x-nanzi-system-params': [{ name: '111', type: 'string', source: 'credential' }],
  }),
}
assert.equal(
  parseOverwriteWarning(onlySystemParams, stripped),
  '',
  '没有已有请求头/普通参数时不应多弹确认',
)

const methodOnly = {
  method: 'POST',
  url_template: 'https://api.example.com/v1/orders',
  headers_str: '{}',
  parameter_schema_str: '{}',
}
const methodOnlyWarning = parseOverwriteWarning(
  methodOnly,
  parseRequestInput(methodOnly.url_template),
)
assert.ok(
  methodOnlyWarning.includes('请求方法') && methodOnlyWarning.includes('POST') && methodOnlyWarning.includes('GET'),
  '即使没有 Header/普通参数，静默把 POST 改成 GET 也必须先确认',
)

const extensionForm = {
  method: 'GET',
  url_template: 'https://api.example.com/x?city={city}',
  headers_str: '{}',
  parameter_schema_str: JSON.stringify({
    type: 'object',
    properties: { city: { type: 'string' } },
    required: ['city'],
    'x-nanzi-evidence-types': ['text'],
  }),
}
const extensionWarning = parseOverwriteWarning(
  extensionForm,
  parseRequestInput(extensionForm.url_template),
)
assert.ok(
  extensionWarning.includes('参数结构或扩展定义'),
  '解析会抹掉 schema 顶层扩展时必须先确认',
)

console.log('工具向导回填与覆盖提示探针通过')
