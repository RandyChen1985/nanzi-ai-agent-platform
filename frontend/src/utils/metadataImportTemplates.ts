/**
 * 智能元数据导入：导入要求说明与 SQL / YAML 模板。
 * 供 SmartImportWizard「下载导入要求 / 模板」使用。
 */

export const METADATA_IMPORT_REQUIREMENTS_MD = `# 智能元数据导入 — 文件要求说明

本说明对应门户「元数据管理 → 智能元数据导入向导 → 导入文件」。

## 支持的文件类型

| 扩展名 | 用途 |
| --- | --- |
| \`.sql\` | CREATE TABLE 等 DDL（**推荐**，识别最稳） |
| \`.yaml\` / \`.yml\` | 表/字段结构描述（可用平台导出的 Schema YAML） |
| \`.md\` / \`.markdown\` | Markdown 表格或带说明的结构文档 |
| \`.txt\` / \`.json\` | 纯文本 / JSON 结构说明 |

一次只导入一个文件；内容会填入向导文本框。标准 YAML（本模板或平台导出 Schema）点「解析导入」即可，不经 AI；DDL / 自由文本仍点「智能分析」。

## 强烈建议

1. **优先提供真实 DDL**：含字段类型、主键/索引、\`COMMENT\` 注释。
2. **多表可一次导入**：平台会按表自动分批并发分析；超大清单仍可能较慢，但不必手工拆文件。
3. **表名、库名写清楚**：若跨库，用 \`库名.表名\` 或在注释里标明所属库。
4. **中文业务名写在注释里**：表 COMMENT、字段 COMMENT 会被优先保留到元数据描述。
5. **仅有「表清单 + 中文名」、没有字段**时也能分析，但结果只有表级信息，字段需后续从库同步。

## 不推荐 / 容易失败

- 只有「库.表 中文名」多行清单、没有字段定义（模型可能返回空 \`tables\`）
- 把整库几百张表一次粘贴（可导入，但耗时会随批次数增长）
- 二进制文件、Excel、截图（不支持）
- 与目标数据源方言严重不符且无字段类型的模糊描述

## 导入后还要做什么

1. 核对预览中的表名、中文名、字段、关系
2. 选择目标数据集并保存
3. 如需完整字段，可对已绑定数据源的表做物理库同步 / 字段语义推荐

## 附：最小示例

见同目录下载的：

- \`metadata-import-template.sql\` — DDL 模板
- \`metadata-import-template.yaml\` — YAML 模板
`

export const METADATA_IMPORT_TEMPLATE_SQL = `-- 智能元数据导入 · SQL 模板
-- 用法：替换为真实表结构后，在导入向导中选择本文件或粘贴内容，再点「智能分析」。
-- 建议：表/字段 COMMENT 写中文业务含义；一次导入不宜过多张表。

CREATE TABLE demo_orders (
  id           BIGINT       NOT NULL COMMENT '订单主键',
  user_id      BIGINT       NOT NULL COMMENT '下单用户 ID',
  order_no     VARCHAR(64)  NOT NULL COMMENT '业务订单号',
  amount       DECIMAL(18,2) NOT NULL COMMENT '订单金额',
  status       VARCHAR(32)  NOT NULL COMMENT '订单状态：pending/paid/closed',
  created_at   DATETIME     NOT NULL COMMENT '创建时间',
  PRIMARY KEY (id),
  KEY idx_orders_user_id (user_id),
  UNIQUE KEY uk_orders_order_no (order_no)
) COMMENT='演示订单表';

CREATE TABLE demo_users (
  id           BIGINT       NOT NULL COMMENT '用户主键',
  name         VARCHAR(64)  NOT NULL COMMENT '用户姓名',
  dept_code    VARCHAR(32)           COMMENT '所属部门编码',
  status       TINYINT      NOT NULL COMMENT '状态：1 在职 0 离职',
  PRIMARY KEY (id)
) COMMENT='演示用户表';

-- 关系说明（可选，自然语言亦可）：
-- demo_users 与 demo_orders 为一对多：demo_orders.user_id = demo_users.id
`

export const METADATA_IMPORT_TEMPLATE_YAML = `# 智能元数据导入 · YAML 模板
# 用法：按此结构描述表与字段后导入；也可先从平台「查看 YAML」导出再改。
# physical_name 必须是物理表名；term / description 为中文业务语义。

tables:
  - physical_name: demo_orders
    term: 演示订单表
    description: 存储演示业务的订单主数据
    synonyms: [订单, 销售单]
    partition_fields: []
    index_fields: [id, user_id, order_no]
    columns:
      - physical_name: id
        term: 订单主键
        type: BIGINT
        description: 订单主键
        is_primary: true
      - physical_name: user_id
        term: 下单用户
        type: BIGINT
        description: 关联 demo_users.id
        foreign_key: demo_users.id
      - physical_name: order_no
        term: 业务订单号
        type: VARCHAR(64)
        description: 对外业务单号，唯一
      - physical_name: amount
        term: 订单金额
        type: DECIMAL(18,2)
        description: 订单应付金额
      - physical_name: status
        term: 订单状态
        type: VARCHAR(32)
        description: pending/paid/closed
        enums: [pending, paid, closed]
      - physical_name: created_at
        term: 创建时间
        type: DATETIME
        description: 下单时间

  - physical_name: demo_users
    term: 演示用户表
    description: 演示业务用户主数据
    columns:
      - physical_name: id
        term: 用户主键
        type: BIGINT
        description: 用户主键
        is_primary: true
      - physical_name: name
        term: 用户姓名
        type: VARCHAR(64)
        description: 显示姓名
      - physical_name: dept_code
        term: 部门编码
        type: VARCHAR(32)
        description: 所属部门编码
      - physical_name: status
        term: 在职状态
        type: TINYINT
        description: 1 在职 0 离职
        enums: ["1", "0"]

relationships:
  - source_table: demo_orders
    target_table: demo_users
    condition: demo_orders.user_id = demo_users.id
    relation_type: many_to_one
    description: 订单归属用户

metrics: []
`

function downloadTextFile(filename: string, content: string, mime = 'text/plain;charset=utf-8') {
  const blob = new Blob([content], { type: mime })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.rel = 'noopener'
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
}

export function downloadMetadataImportRequirements() {
  downloadTextFile(
    '元数据导入要求说明.md',
    METADATA_IMPORT_REQUIREMENTS_MD,
    'text/markdown;charset=utf-8',
  )
}

export function downloadMetadataImportSqlTemplate() {
  downloadTextFile('metadata-import-template.sql', METADATA_IMPORT_TEMPLATE_SQL, 'text/sql;charset=utf-8')
}

export function downloadMetadataImportYamlTemplate() {
  downloadTextFile(
    'metadata-import-template.yaml',
    METADATA_IMPORT_TEMPLATE_YAML,
    'text/yaml;charset=utf-8',
  )
}

/** 一次下载说明 + 两个模板（依次触发三次下载）。 */
export function downloadMetadataImportPack() {
  downloadMetadataImportRequirements()
  downloadMetadataImportSqlTemplate()
  downloadMetadataImportYamlTemplate()
}
