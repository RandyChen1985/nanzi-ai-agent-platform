---
name: invoice-recognition
description: 国内增值税发票与海外 Invoice 结构化识别。用户提到发票、invoice、报销识票、票据字段、价税合计、税号时应使用；必须调用 recognize_invoice，再根据 needs_user_confirm 追问。失败时禁止用文本层或历史票据顶替。
enabled: true
group: 财务
---

# 发票 / Invoice 识别

## 何时使用

用户上传或提到发票、Invoice、报销识票、抽取票面字段时启用本技能。

## 强制流程

1. **先调用** `recognize_invoice(path, region?, verify_mode?)`，path 用本轮附件托管绝对路径。
2. 只采信返回 JSON。`ok=true` 才进入摘要与追问；展示时标明本轮文件名。
3. `ok=false`（如 `pdf_render_failed`）：只报告错误，请用户改传图片；**禁止** Read PDF 文本层 / 记忆 / 上一张票冒充本轮结果；**禁止**发起「确认采用」。
4. 对 `needs_user_confirm` **逐项**追问；确认前禁止「已识别无误」「可入账」。
5. 同会话多张票：每张新附件都必须重新识别，输出不得混用旧票字段。

## verify_mode

- 默认不传（auto）
- 「再严一点」→ `always`
- 「快点」→ `off` 并说明风险

## region

国内 `cn`；海外 `overseas`；不确定 `auto`。

## 参考

- `references/cn-fields.md`
- `references/overseas-fields.md`

