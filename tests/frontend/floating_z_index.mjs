// Teleport 浮层动态 z-index 计算的行为验证：
// 用 Node 真跑 `frontend/src/utils/floatingZIndex.ts`，覆盖真实弹窗嵌套层级与边界条件。
import assert from 'node:assert/strict'

import {
  DEFAULT_FLOATING_Z_INDEX,
  DEFAULT_FLOATING_Z_OFFSET,
  MAX_FLOATING_Z_INDEX,
  resolveFloatingZIndex,
} from '../../frontend/src/utils/floatingZIndex.ts'

/** 构造一条从外到内的模拟祖先链，返回最内层的触发器节点 */
function chain(...zIndices) {
  let parent = null
  for (const z of zIndices) {
    parent = {
      parentElement: parent,
      style: z === undefined ? {} : { zIndex: z },
    }
  }
  return parent
}

// 1. 触发器为空或普通页面（无任何祖先 z-index）：维持 10100 底线
assert.equal(resolveFloatingZIndex(null), DEFAULT_FLOATING_Z_INDEX)
assert.equal(resolveFloatingZIndex(undefined), DEFAULT_FLOATING_Z_INDEX)
assert.equal(resolveFloatingZIndex(chain('auto', '', undefined)), DEFAULT_FLOATING_Z_INDEX)

// 2. 低层级 / 常规弹窗（60 ~ 10000）：仍保持 10100，不破坏既有层叠关系
assert.equal(resolveFloatingZIndex(chain('60', 'auto')), DEFAULT_FLOATING_Z_INDEX)
assert.equal(resolveFloatingZIndex(chain('100', 'auto')), DEFAULT_FLOATING_Z_INDEX)
assert.equal(resolveFloatingZIndex(chain('110', 'auto')), DEFAULT_FLOATING_Z_INDEX)
assert.equal(resolveFloatingZIndex(chain('9990', 'auto')), DEFAULT_FLOATING_Z_INDEX)
assert.equal(resolveFloatingZIndex(chain('10000', 'auto')), DEFAULT_FLOATING_Z_INDEX)

// 3. 高层级弹窗：如 ScriptToolWizard 主弹窗 12000、绑定环境变量子弹窗 12500
assert.equal(resolveFloatingZIndex(chain('12000', 'auto')), 12000 + DEFAULT_FLOATING_Z_OFFSET)
const scriptEnvZ = resolveFloatingZIndex(chain('12500', 'auto', 'auto'))
assert.equal(scriptEnvZ, 12510, '12500 弹窗内浮层必须抬升到 12510')
assert.ok(scriptEnvZ > 12500, '浮层必须高于绑定环境变量弹窗本身')
assert.ok(scriptEnvZ < 13000, '浮层仍需低于 ConfirmModal（13000）')

// 4. 多层祖先混杂时取最大值，而非最近的非 auto 祖先
assert.equal(resolveFloatingZIndex(chain('12500', '100', '50')), 12510)
assert.equal(resolveFloatingZIndex(chain('100', '12500', '20')), 12510)

// 5. 非法值、小数、单位字符串、负数与 0 均安全忽略
assert.equal(
  resolveFloatingZIndex(chain('auto', 'inherit', '12px', '-50', '0', 'NaN')),
  DEFAULT_FLOATING_Z_INDEX,
)

// 6. 封顶机制：即使祖先层级极高，也必须严格低于 ToastContainer（100000）
assert.equal(resolveFloatingZIndex(chain('99995')), MAX_FLOATING_Z_INDEX)
assert.equal(resolveFloatingZIndex(chain('200000')), MAX_FLOATING_Z_INDEX)
assert.ok(MAX_FLOATING_Z_INDEX < 100000, '封顶层级必须严格低于全局 Toast（100000）')

// 7. 自定义 getZIndex 读取器（模拟 window.getComputedStyle 返回值）
const fakeTrigger = chain(undefined, undefined)
const computedMap = new WeakMap([
  [fakeTrigger, 'auto'],
  [fakeTrigger.parentElement, '13000'],
])
assert.equal(
  resolveFloatingZIndex(fakeTrigger, { getZIndex: (node) => computedMap.get(node) }),
  13010,
)

// 8. 异常循环引用保护：不会死循环
const cyclic = { style: { zIndex: '12500' } }
cyclic.parentElement = cyclic
assert.equal(resolveFloatingZIndex(cyclic), 12510)

console.log('floating_z_index: all assertions passed')
