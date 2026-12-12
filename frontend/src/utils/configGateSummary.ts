/**
 * 「整组被同一个开关挡住」的汇总判定。
 *
 * 为什么需要：参数页的分组门控是「总开关 / 策略 + 若干从属分区」的结构。
 * 新装环境里沙箱默认宿主机、知识库 / 邮件 / 图像默认关闭，如果按分区逐个铺占位条，
 * 打开某一组会看到 2~5 个黄框、几十个参数名和多个语义互斥的「开启并配置」按钮。
 *
 * 判定放在这里而不是写在组件里，是为了能真跑一遍（`tests/frontend/config_gate_summary.mjs`）——
 * 「看起来在工作、其实条件永远不成立」这类问题，只断言字符串存在是抓不到的。
 */

export interface GateSummaryRow {
  id: string
  title: string
  /** 门控参数键；无门控的分区为空串 */
  gateKey: string
  gateTitle: string
  /** 门控参数的当前值文案（如「关闭」「宿主机本地工作区」） */
  gateValueText: string
  /** 切到可用状态要写的值；多个分区期望值不一致时为空串 */
  gateWanted: string
  reason: string
  /** 分区里当前可见（可编辑）的参数数 */
  visibleItemCount: number
  /** 分区里当前可见参数的键，用来判断「门控开关本身是否还在页面上」 */
  itemKeys: string[]
  /** 被门控挡掉的参数数 */
  hiddenCount: number
}

export interface GateSummary {
  gateKey: string
  gateTitle: string
  gateValueText: string
  reason: string
  /** 被挡掉的参数总数 */
  total: number
  /** 逐个被挡分区的名字与项数，用于汇总条里的小徽章 */
  sections: { id: string; title: string; count: number }[]
  /** 期望值唯一时才有：一键切到可用状态要写的值 */
  wanted: string
  /** 门控开关本身是否还渲染在页面上（是则不给按钮，用户直接点那个开关） */
  gateSwitchVisible: boolean
}

/**
 * 判定是否该收成一行汇总。返回 null 表示「按分区逐个显示占位条」。
 *
 * 成立条件（缺一不可）：
 * 1. 至少两个分区；
 * 2. 被挡的分区共用同一个门控参数；
 * 3. 除了门控开关本身，本组没有别的可编辑项（否则收成一行会把那些项藏起来）；
 * 4. 至少两个分区被整段挡掉（只有一个时逐个显示更清楚）。
 */
export function buildGateSummary(rows: GateSummaryRow[]): GateSummary | null {
  if (rows.length < 2) return null

  const gateKeys = new Set(rows.map((row) => row.gateKey).filter(Boolean))
  if (gateKeys.size !== 1) return null
  const gateKey = [...gateKeys][0]
  if (!gateKey) return null

  // 除了门控开关本身，不能还有可编辑项
  const editableBeyondGate = rows
    .flatMap((row) => row.itemKeys)
    .filter((key) => key !== gateKey)
  if (editableBeyondGate.length > 0) return null

  const gatedRows = rows.filter((row) => row.visibleItemCount === 0)
  if (gatedRows.length < 2) return null

  const wantedValues = new Set(rows.map((row) => row.gateWanted).filter(Boolean))
  // 「谁在拦、当前是什么值」必须取自**被挡的**那几行：
  // rows[0] 恰好是「总开关 / 执行策略」这张自己没有门控的卡（gateKey/gateTitle/gateValueText 都是空、
  // reason 是兜底句），拿它当代表会把这条改版最想给的信息换成「这批参数依赖其它设置…」。
  const first = (gatedRows[0] ?? rows[0]) as GateSummaryRow

  return {
    gateKey,
    gateTitle: first.gateTitle,
    gateValueText: first.gateValueText,
    reason: first.reason,
    total: gatedRows.reduce((sum, row) => sum + row.hiddenCount, 0),
    sections: gatedRows.map((row) => ({ id: row.id, title: row.title, count: row.hiddenCount })),
    wanted: wantedValues.size === 1 ? [...wantedValues][0] as string : '',
    gateSwitchVisible: rows.some((row) => row.itemKeys.includes(gateKey)),
  }
}

/**
 * 汇总生效时要渲染哪些分区。
 *
 * 关键：**保留有可见项的分区**（也就是装门控开关的那张），否则汇总条会说
 * 「请在上方选择需要的策略」，而上方那个策略选择器被一起藏了。
 */
export function sectionsToRender<T extends GateSummaryRow>(rows: T[], summary: GateSummary | null): T[] {
  if (!summary) return rows
  return rows.filter((row) => row.visibleItemCount > 0)
}
