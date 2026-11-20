# 元数据「可视化」Tab · Vue Flow 关系画布设计

| 项 | 内容 |
| --- | --- |
| 状态 | 已确认，进入实现 |
| 日期 | 2026-11-19 |
| 范围 | 仅 `/dashboard/metadata/:id` 的 **可视化** Tab |
| 对标 | UnifiedModel Explorer（React Flow 节点卡 + 渐变边） |
| 非范围 | 「实体关系」列表/卡片/增删改 UI；后端 API；ChatBI |

## 1. 目标

把现有 `SchemaGraph.vue`（ECharts 力导向圆点图）替换为 **Vue Flow** 画布，使表间关系连线可读、可点选，并与 UnifiedModel 观感对齐。

## 2. 交互

- 只读探索：缩放、拖节点、适应画布、重置自动布局。
- 点选节点/边 → 右侧详情抽屉。
- 抽屉提供「去实体关系编辑」：切换到 `relationships` Tab（不在图上拖线建关系）。
- 搜索表名/术语可高亮并 fit 到节点。

## 3. 视觉

### 节点（中等卡）

- 色条：`fact_*` indigo；`dim_*` emerald；其它 slate/violet。
- 主标题：业务术语；副标题：物理表名。
- 字段摘要：PK（`is_primary`）+ 出现在本表 Join 条件中的字段（作 FK 摘要），最多 6 行，超出 `+N`。

### 边

- Bezier；源→目标渐变；箭头指向目标。
- 标签：Join 类型短文案；选中/悬停显示 ON 条件摘要。
- 宽 hitarea；选中加粗。

### 布局

- 初次 / 重置：dagre LR 自动排。
- MiniMap + Controls；点状背景。

## 4. 数据

- Props：`datasetId`、`tables`（现有）。
- 关系：继续 `metadataApi.getRelationships(datasetId)`。
- 不改后端契约。

## 5. 组件边界

| 文件 | 职责 |
| --- | --- |
| `SchemaGraph.vue` | 画布壳、工具条、侧栏、选中态、布局触发 |
| `schemaGraphModel.ts` | 节点/边构建、颜色、PK/FK 摘要、dagre 布局 |
| `SchemaGraphTableNode.vue` | 自定义节点卡 |
| `SchemaGraphRelationEdge.vue` | 自定义渐变边 |
| `MetadataTables.vue` | 监听 `go-relationships`，切 Tab |

## 6. 验收

1. 可视化 Tab 用 Vue Flow 展示当前数据集表与关系。
2. 点表/点边出现侧栏详情。
3. 「去编辑」切到实体关系 Tab。
4. 实体关系 Tab 行为与改前一致。
5. 空表/无关系有空态；加载中有指示。
