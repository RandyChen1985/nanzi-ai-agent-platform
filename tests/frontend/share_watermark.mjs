// 用 Node 真跑分享页水印纯函数：验证时间格式、账号拼接、兜底、截断、动态几何防裁切与 SVG 转义。
import assert from 'node:assert/strict'

import {
  WATERMARK_OWNER_MAX_LENGTH,
  buildWatermarkSvgDataUrl,
  buildWatermarkSvgTile,
  buildWatermarkText,
  escapeSvgText,
  estimateWatermarkTextWidth,
  formatWatermarkTimestamp,
} from '../../frontend/src/utils/shareWatermark.ts'

const FIXED_TIME = new Date(2026, 10, 29, 9, 5, 0) // 2026-11-29 09:05

// 时间格式化：月、日、时、分均需两位补零
assert.equal(formatWatermarkTimestamp(FIXED_TIME), '2026-11-29 09:05')

// 标准形态：时间 + 分享人账号名
assert.equal(buildWatermarkText('admin', FIXED_TIME), '2026-11-29 09:05  admin')

// 空白归一：首尾空白与多行空白压成单空格
assert.equal(buildWatermarkText('  张三\n研发部  ', FIXED_TIME), '2026-11-29 09:05  张三 研发部')

// 账号名缺失：只保留时间，不留悬空分隔符
assert.equal(buildWatermarkText('', FIXED_TIME), '2026-11-29 09:05')
assert.equal(buildWatermarkText('   ', FIXED_TIME), '2026-11-29 09:05')
assert.equal(buildWatermarkText(null, FIXED_TIME), '2026-11-29 09:05')

// 超长账号名：按上限截断并补省略号，防止撑出平铺单元
const longOwner = 'a'.repeat(WATERMARK_OWNER_MAX_LENGTH + 10)
const builtLong = buildWatermarkText(longOwner, FIXED_TIME)
assert.equal(
  builtLong,
  `2026-11-29 09:05  ${'a'.repeat(WATERMARK_OWNER_MAX_LENGTH)}…`,
)

// XML 转义：特殊字符不得破坏 SVG 或造成标签注入
assert.equal(escapeSvgText('<script>&"a\'</script>'), '&lt;script&gt;&amp;&quot;a&#39;&lt;/script&gt;')
const dataUrl = buildWatermarkSvgDataUrl('2026-11-29 09:05  <admin>&"1"')
assert.ok(dataUrl.startsWith('data:image/svg+xml;charset=utf-8,'))
const decodedSvg = decodeURIComponent(dataUrl.slice('data:image/svg+xml;charset=utf-8,'.length))
assert.ok(decodedSvg.includes('&lt;admin&gt;&amp;&quot;1&quot;'))
assert.ok(!decodedSvg.includes('<admin>'))
assert.ok(decodedSvg.includes('rotate(-24'))
// 使用标准 SVG fill + fill-opacity，而不是兼容性较弱的 rgba(...)
assert.ok(decodedSvg.includes('fill="#0f172a"'))
assert.ok(decodedSvg.includes('fill-opacity="0.04"'))
assert.ok(decodedSvg.includes('font-weight="500"'))
assert.ok(!decodedSvg.includes('rgba('))

// 几何零裁切：长中文名必须自动撑大 SVG 单元尺寸，确保旋转投影不越界、两行不重叠
const shortTile = buildWatermarkSvgTile(buildWatermarkText('admin', FIXED_TIME))
const longCnText = buildWatermarkText('数据平台高级研发工程师陈晓龙测试超长账号名显示效果', FIXED_TIME)
const longCnTile = buildWatermarkSvgTile(longCnText)
assert.ok(longCnTile.width > shortTile.width, '长中文名应自动撑宽平铺单元')
assert.ok(longCnTile.height > shortTile.height, '长中文名旋转后更高，应自动撑高平铺单元')

const cos24 = Math.cos((24 * Math.PI) / 180)
const sin24 = Math.sin((24 * Math.PI) / 180)
const estW = estimateWatermarkTextWidth(longCnText)
const projW = estW * cos24 + 18 * sin24
const projH = estW * sin24 + 18 * cos24
assert.ok(longCnTile.width >= projW + 64, '水平方向必须留足净距防止左右裁切')
assert.ok(longCnTile.height / 2 >= projH + 44, '单行垂直方向必须留足净距防止上下裁切和行间重叠')

// 空文案不产出坏 URL
assert.equal(buildWatermarkSvgDataUrl('   '), '')
assert.deepEqual(buildWatermarkSvgTile('   '), { dataUrl: '', width: 0, height: 0 })

console.log('分享页水印纯函数测试全部通过')
