# 差旅报销检查目录（对齐 Mozi `kingcloud-travel-review` · 脚本优先）

## 财务展示 vs 明细

- **结论卡 / 财务清单**：只用脚本 `display_checks`（由 `summary.items` 生成），按审核依据归类。
- **`rule_checks`**：全量明细（含 N1 取数自检、逐笔 B05/B07），禁止改写，默认不进财务平铺卡。
- **固定清单**：每张单据都返回取数完整、行程日期、住宿费、飞机、火车票、金额与发票、境外餐标、其他类型、出差事由。没有可核数据时判断为通过，依据写「默认通过」，不省略。收款信息不单独成行。

| 审核依据 | 对应 rule |
| :--- | :--- |
| 取数完整 | N1（始终返回；收款行不进入本项） |
| 行程日期 | B02 |
| 住宿费 | B05 |
| 飞机 / 火车票 | B04 |
| 金额与发票 | B07（含 `invoice_amount_align`、`B07_cover_*`，多笔合并） |
| 境外餐标 / 其他类型 | B06 |
| 出差事由 | `purpose_quality`（模型只改写已有行，不另起一行） |

## Rule（脚本确定性 · 禁止模型改写）

| id / rule_id | 说明 |
| :--- | :--- |
| `flow_id_valid` / N1 | flow_id 字符串合法（费控请求 ID / KSCCL） |
| `main_present` / N1 | 费控主表唯一命中 |
| `has_expenses` / N1 | 存在费用明细 |
| `has_itinerary` / N1 | 存在行程行（可 skip） |
| `payment_present` / N1 | 收款信息（可 warn；不进财务清单） |
| `B02_no_application` / B02 | 无出差申请时对照高管白名单 |
| `B02_*` / B02 | 实际行程 vs 申请日期：0 天 pass；1–2 天 warn；>2 天 fail |
| `B04_airfare_whitelist` / B04 | 机票仅核白名单资格 |
| `B04_ctrip_train_dup` / B04-CTRIP-TRAIN | 商旅火车同日重复；缺 ecology 凭据或无申请单号 → skip；出发日≥cutoff 不查重 |
| `B05_*` / B05 | 住宿品目/单晚粗标/申请 vs 票面 |
| `B06_overseas_daily_cap` / B06 | 境外其他类型餐标提示 |
| `B07_cover_*` / B07 | 金额与发票：申报 ≤ 票面通过；申报高于票面不通过，不另设百分比容差 |

规则正文见同目录 `business-rules.md` / `whole-claim-pass.md` 等（自 Mozi 包同步）。

## LLM（仅脚本 `llm_check_ids` 列出时）

| id | 说明 |
| :--- | :--- |
| `purpose_quality` | 事由是否说清；追加到 `display_checks` 之后 |

发票品目 vs 费用类别由 B05 脚本判定，**不要**再发明 `invoice_title_semantic` 覆盖脚本结论。
