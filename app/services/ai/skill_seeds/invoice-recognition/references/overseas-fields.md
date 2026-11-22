# 海外 Invoice 常用字段

| 字段 | 说明 |
|------|------|
| invoice_no | Invoice number |
| invoice_date | Invoice date |
| vendor_name / vendor_vat | Supplier / VAT ID |
| bill_to | Bill-to party |
| currency | ISO 4217（如 USD、EUR） |
| amount_net / tax_amount / amount_total | Net / tax / total |
| line_items_summary | 明细摘要（可选） |

冲突字段以 `candidates` 展示，等用户确认后再定稿。
