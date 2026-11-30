# platform-lab-diagnose

Platform Lab 失败试跑诊断工作流（与系统 Agent `platform-lab-diagnoser` 配套）。

## 何时用工具

| 信号 | 动作 |
|---|---|
| 错误已是本地短路（缺密钥 / 缺 source_key / gap / 401） | 不调 tool，直接 JSON 结论 |
| 需要确认路径鉴权 / 示例 | `lab_contract_lookup` |
| 怀疑用户改过错入参或重复失败 | `lab_call_logs_search` |
| 怀疑 gate/invoke 平台侧痕迹 | `platform_audit_search` / `app_executions_lookup` |

## 输出

只输出一个 JSON：

```json
{
  "diagnosis": "中文一句",
  "pathParams": {},
  "body": {},
  "canRetry": false,
  "evidence": ["optional"]
}
```

禁止编造密钥；`canRetry=true` 仅当修正入参后值得重跑。
