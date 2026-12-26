import assert from 'node:assert/strict'
import {
  WORKBENCH_TRACK_GAP_PX,
  WORKBENCH_TRACK_MAX_ROWS,
  WORKBENCH_TRACK_MIN_ROWS,
  WORKBENCH_TRACK_ROW_PX,
  WORKBENCH_TRACK_STEP_PX,
  computeWorkbenchHeightGuide,
  normalizeWorkbenchHeightViews,
  snapWorkbenchHeightToTrack,
  workbenchAutoTrackPadding,
  workbenchAutoTrackRows,
  workbenchTrackBoundaries,
  workbenchTrackHeight,
  workbenchTrackRows,
} from '../../frontend/src/utils/workbenchHeightTrack.ts'
import {
  WORKBENCH_DRAG_SCROLL_EDGE_PX,
  WORKBENCH_DRAG_SCROLL_MAX_STEP_PX,
  workbenchDragScrollSpeed,
} from '../../frontend/src/utils/workbenchDragScroll.ts'

// 12 栏之外，高度也走 36px 节拍：20px 行 + 16px gap。
assert.equal(WORKBENCH_TRACK_ROW_PX, 20)
assert.equal(WORKBENCH_TRACK_GAP_PX, 16)
assert.equal(WORKBENCH_TRACK_STEP_PX, 36)
assert.equal(workbenchTrackHeight(5), 164)
assert.equal(workbenchTrackHeight(8), 272)
assert.equal(workbenchTrackHeight(9) - workbenchTrackHeight(8), 36)
assert.equal(workbenchTrackRows(272), 8)
assert.equal(workbenchTrackRows(308), 9)

// 拖拽值向最近的完整行轨吸附，两端不能越过 160~960 的原有效区间。
assert.equal(snapWorkbenchHeightToTrack(160), 164)
assert.equal(snapWorkbenchHeightToTrack(200), 200)
assert.equal(snapWorkbenchHeightToTrack(217), 200)
assert.equal(snapWorkbenchHeightToTrack(218), 236)
assert.equal(snapWorkbenchHeightToTrack(500), 488)
assert.equal(snapWorkbenchHeightToTrack(5000), 956)
assert.equal(snapWorkbenchHeightToTrack(0), 164)
assert.equal(snapWorkbenchHeightToTrack(Number.NaN), 164)

// 自动高度：内容高 → 向上取整到行轨，多出来的空间用正文底部 padding 补齐；不套 27 行手动上限。
assert.equal(workbenchAutoTrackRows(100), 4)
assert.equal(workbenchAutoTrackPadding(100), 28)
assert.equal(workbenchAutoTrackRows(47), 2)
assert.equal(workbenchAutoTrackPadding(47), 9)
assert.equal(workbenchAutoTrackRows(0), 1)
assert.equal(workbenchAutoTrackPadding(128), 0)
assert.equal(workbenchAutoTrackRows(129), 5)
assert.equal(workbenchAutoTrackPadding(129), 35)
assert.equal(workbenchAutoTrackPadding(272), 0)
assert.equal(workbenchAutoTrackPadding(500), 24)
assert.equal(workbenchAutoTrackRows(1000), 29)
assert.equal(workbenchAutoTrackPadding(1000), 28)
assert.equal(workbenchAutoTrackPadding(0), 0)
assert.equal(workbenchAutoTrackPadding(Number.NaN), 0)
for (let height = 1; height < 2000; height += 13) {
  const padding = workbenchAutoTrackPadding(height)
  assert.ok(padding >= 0 && padding < 36, `auto padding for ${height} is ${padding}`)
}
assert.equal(workbenchTrackRows(0), WORKBENCH_TRACK_MIN_ROWS)
assert.equal(workbenchTrackRows(5000), WORKBENCH_TRACK_MAX_ROWS)
assert.equal(workbenchTrackHeight(WORKBENCH_TRACK_MAX_ROWS), 956)

// 每个合法行数吸附后都不动：行数 → 外框高 → 行数 / 行跨度必须互逆。
for (let rows = WORKBENCH_TRACK_MIN_ROWS; rows <= WORKBENCH_TRACK_MAX_ROWS; rows++) {
  const height = workbenchTrackHeight(rows)
  assert.ok(height >= 160 && height <= 960)
  assert.equal(snapWorkbenchHeightToTrack(height), height)
  assert.equal(workbenchTrackRows(height), rows)
  assert.equal(Math.ceil((height + WORKBENCH_TRACK_GAP_PX) / WORKBENCH_TRACK_STEP_PX), rows)
}

// 行轨边界 = 卡片可能停靠的底边 y（36n - 16）。
assert.deepEqual(workbenchTrackBoundaries(272), [20, 56, 92, 128, 164, 200, 236, 272])
assert.deepEqual(workbenchTrackBoundaries(0), [])
assert.deepEqual(workbenchTrackBoundaries(Number.NaN), [])

// 画布高度不受单卡 27 行上限约束：2000px 的画布要铺满到 2000 的 56 条可停靠行轨。
const tallBoundaries = workbenchTrackBoundaries(2000)
assert.equal(tallBoundaries.length, 56)
assert.equal(tallBoundaries.at(-1), 2000)

// 旧 12px 步进时代存下来的 500 读入即归一为 488，不要只在渲染层漂移、数据还留旧值。
const legacyViews = normalizeWorkbenchHeightViews([
  {
    id: 'legacy',
    name: '旧视图',
    widgets: [
      { id: 'legacy-card', type: 'notes', title: '旧卡', span: 4, height_px: 500, config: {} },
      { id: 'aligned-card', type: 'notes', title: '已对齐', span: 4, height_px: 272, config: {} },
    ],
  },
])
assert.equal(legacyViews[0].widgets[0].height_px, 488)
assert.equal(legacyViews[0].widgets[1].height_px, 272)

const active = { id: 'a', name: '报表趋势概览', left: 0, right: 400, top: 0, bottom: 272 }
const peer = { id: 'b', name: '我的资源', left: 400, right: 800, top: 0, bottom: 272 }

// 底边相等（允许 1.25px 的浏览器亚像素误差）→ 高亮对方并给出带名字的名牌。
let guide = computeWorkbenchHeightGuide(active, [peer])
assert.deepEqual(guide.alignedIds, ['b'])
assert.equal(guide.alignedLabel, '底边对齐 · 我的资源')

guide = computeWorkbenchHeightGuide(active, [
  peer,
  { id: 'c', name: '待我处理', left: 800, right: 1200, top: 0, bottom: 271.1 },
])
assert.deepEqual(guide.alignedIds, ['b', 'c'])
assert.equal(guide.alignedLabel, '底边对齐 · 与 2 张卡片')

// 差 2px 不算对齐，避免把「看上去差不多」误报为已对齐。
guide = computeWorkbenchHeightGuide(active, [{ ...peer, bottom: 274 }])
assert.deepEqual(guide.alignedIds, [])
assert.equal(guide.alignedLabel, '')

// 间距标尺只量「横向有交集、在当前卡下方最近」的卡片。
guide = computeWorkbenchHeightGuide(active, [
  { id: 'left-side', name: '左侧邻卡', left: -500, right: -1, top: 280, bottom: 444 },
  { id: 'below-near', name: '下卡', left: 0, right: 400, top: 288, bottom: 452 },
  { id: 'below-far', name: '更下卡', left: 0, right: 400, top: 324, bottom: 488 },
  { id: 'above', name: '上卡', left: 0, right: 400, top: -100, bottom: 80 },
])
assert.equal(guide.gapPx, 16)
assert.equal(guide.gapTop, 272)
assert.equal(guide.gapLeft, 24)

guide = computeWorkbenchHeightGuide(active, [
  { id: 'not-overlap', name: '斜下方', left: 400, right: 800, top: 288, bottom: 452 },
])
assert.equal(guide.gapPx, null)

// 隔了多张卡的远距离空洞不是 16px 间距，不画可能横跨别的卡片的巨型标尺。
guide = computeWorkbenchHeightGuide(active, [
  { id: 'far-below', name: '下方远卡', left: 0, right: 400, top: 828, bottom: 992 },
])
assert.equal(guide.gapPx, null)

guide = computeWorkbenchHeightGuide(active, [
  { id: 'edge', name: '临界卡', left: 0, right: 400, top: 391, bottom: 555 },
])
assert.equal(guide.gapPx, 119)
guide = computeWorkbenchHeightGuide(active, [
  { id: 'edge', name: '临界卡', left: 0, right: 400, top: 392, bottom: 556 },
])
assert.equal(guide.gapPx, null)

// 底边对齐看的是同一条全宽行轨，不相交列的卡片同样可以对齐。
guide = computeWorkbenchHeightGuide(active, [{ ...peer, id: 'x', left: 900, right: 1200 }])
assert.deepEqual(guide.alignedIds, ['x'])

// 拖高自动滚动：中间不滚，进入视口上下边缘后越靠边越快，最大 18px/帧。
assert.equal(WORKBENCH_DRAG_SCROLL_EDGE_PX, 72)
assert.equal(WORKBENCH_DRAG_SCROLL_MAX_STEP_PX, 18)
assert.equal(workbenchDragScrollSpeed(500, 0, 1000), 0)
assert.equal(workbenchDragScrollSpeed(0, 0, 1000), -18)
assert.equal(workbenchDragScrollSpeed(-100, 0, 1000), -18)
assert.equal(workbenchDragScrollSpeed(1000, 0, 1000), 18)
assert.equal(workbenchDragScrollSpeed(3000, 0, 1000), 18)
assert.equal(workbenchDragScrollSpeed(500, 0, 1000, 80, 10), 0)
assert.equal(workbenchDragScrollSpeed(950, 0, 1000, 80, 10), 4)
assert.equal(workbenchDragScrollSpeed(20, 0, 1000, 80, 10), -8)
assert.equal(workbenchDragScrollSpeed(500, 0, 0), 0)
assert.equal(workbenchDragScrollSpeed(Number.NaN, 0, 1000), 0)

console.log('ok workbench height track helpers')
