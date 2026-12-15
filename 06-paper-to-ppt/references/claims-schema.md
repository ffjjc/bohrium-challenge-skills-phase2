# claims.json（v2）字段说明

每条论点除 `claim_id`、`text`、`evidence_ids`、`slides`、`limitations` 外，按下面四类补充证据绑定。缺失会被校验器判 P0，而不是默认通过。

## 1. semantic_review（每条必填）

```json
"semantic_review": {
  "verdict": "supported",
  "quotes": ["原文中逐字的英文/中文片段"],
  "note": "可选，记录保留意见"
}
```

- `verdict` 取值：`supported`、`partial`、`not_supported`、`unverifiable`。
- `quotes` 必须是被引证据里的逐字片段；跨语言主张（中文论点、英文原文）没有 verdict 会直接失败。
- `partial` 与 `unverifiable` 只记入 uncertainty，不自动算通过；`not_supported` 为 P0。
- 由运行 Agent 在读完原文后填写，不允许批量置为 supported。

## 2. bindings（含数值+单位的主张必填）

```json
{"value": "0.42", "unit": "W/mK", "evidence_id": "E-p1-0004", "anchors": ["30 vol%"]}
```

- `value` 必须是引用证据中的独立数字；`unit` 必须紧邻该数字出现（窗口 ±160 字符）。
- `anchors` 是对象、实验组、指标或条件的原文词，必须位于数字前 60 字符或后 40 字符内。整句窗口不算，因此把 30 vol% 的值写成 60 vol% 会被检出。
- 纯定性主张不需要 bindings，但必须有 semantic_review。

## 3. table_rows + table_columns（表格页必填）

```json
"table_rows": [{"catalyst": "composite", "loading": "25 wt%", "rate": "3.2"}],
"table_columns": [
  {"name": "catalyst", "evidence_ids": ["E-p2-0027"]},
  {"name": "loading", "evidence_ids": ["E-p2-0031"]},
  {"name": "rate", "evidence_ids": ["E-p2-0032"]}
]
```

每一列的证据 id 与数据行一一对应，逐格比对原文碎片。行、列互换或张冠李戴为 P0。

## 4. derived（派生指标必填）

```json
"derived": [{"expr": "134/(134+31)*100", "expected": 81.2, "label": "recall"}]
```

表达式只允许四则运算与括号，按实际数字复算；偏差超过 0.06 即 P0。

## 原文自相矛盾

若原文摘要与正文/图表冲突，在 claims.json 顶层写：

```json
"source_conflicts": [{"claim_id": "D4", "source": "abstract vs Figure 2", "conflict": "...", "resolution": "以矩阵重算并采用"}]
```

冲突说明会进入 result 的 uncertainty，原文不改。
