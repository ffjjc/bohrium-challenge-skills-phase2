# 输入合同的三种形态

运行时并不保证提供统一的输出合同。M1 按三级方式探测，结果写入 `input-normalized.json` 的 `output_contract.status`。

## 三级探测

| 级别 | 命中条件 | 处理 |
| --- | --- | --- |
| `explicit` | 存在 `output_contract.fields`，或等价的对象映射（字段名 → 类型/必填） | 逐字段映射 |
| `equivalent` | 只有 `deliverables` 列表（`name` / `type` / `required`），或字段藏在 `output.contract`、`result_schema` 等嵌套位置 | 先归一成字段表，再映射 |
| `missing` | 两者都没有 | 按语义级交付，并在结果中写 `output_contract_missing: true` |

探测失败时的默认动作是"按语义交付"，不是"猜一个合同"。语义级字段取自任务陈述的最低要求：输入标识、主结果、证据/出处、运行状态、不确定性。

## 字段映射与类型

`m9_emit.py` 按 `output-contract-schema.json`（M1 从声明递归得到的结构）序列化，先看类型再取值：

| 声明字段（常见写法） | 内部来源 |
| --- | --- |
| `case_id` / `input_id` / `task_id` | `input-normalized.json` 的 `case_id` |
| `status` / `run_status` | 本次运行状态（受声明的 `enum` 约束） |
| `presentation` / `deck` / `pptx` | `presentation.pptx` |
| `rendered_preview` / `preview` / `pdf` | `presentation.pdf`（真实渲染） |
| `evidence_map` / `claim_evidence_map` | `claim-evidence-map.json` |
| `speaker_notes` / `notes` | `speaker-notes.json` |
| `slide_plan` / `plan` | `slide-plan.json` |
| `qa_preparation` / `qa` | `qa-preparation.json` |
| `render_report` / `render_report_json` | `render-report.json`（不是 PDF） |
| `quality_report` / `verification` | `quality-report.json` |
| `change_log` / `template_usage` / `content_selection` | 同名 JSON |
| `backup_material` / `appendix` | `backup-material.md` |
| `uncertainty` / `gaps` / `timing` | 由 verdict、冲突与时间账汇总的数组/对象 |

- 对象字段按声明的子字段逐个取值，结果里保持对象；数组字段保持数组（单个文件可升为一元数组）；标量按 `string` / `integer` / `number` / `boolean` 校验后才写入。
- 文件字段写入前必须通过完整性检查（zip 魔数与 `[Content_Types].xml`、PDF 头、PNG 头、JSON 可解析、UTF-8 文本）；零字节或损坏的文件不算产物。
- 类型不符不强行转换：合同要对象而只有路径、或要字符串而只有对象，都记 `gaps` 并把状态降级。

## 三条硬规则

1. **不填充占位**。字段声明了但无对应产物时，留空并写 `gaps`，不要填 `"TBD"`、`"N/A"` 或虚构路径。缺字段会把状态压成 `partial`。
2. **合同是最小集，不是封闭集**。结果里必须始终带 `status`；只要存在 `gaps`（缺字段、渲染失败、超时），就一并写出，即使合同没声明 `gaps` 字段。
3. **状态与事实一致**。`success` 仅在成稿、渲染、核查三件都成立时使用；`partial` 用于有产物但有缺口；`material_missing` 表示材料不可读；`insufficient_evidence` 表示主张未通过证据门槛；`failed` 用于连演示文件都没生成。宁可 `partial`，不要把 `failed` 写成 `success`。

## 常见坑

- 合同字段是数组而非对象（`deliverables: [...]`）：不要当成 `missing`，按 `name` 归一。
- 合同同时给出 `required` 列表和 `fields` 映射：以 `fields` 为准，`required` 只影响是否允许留空。
- 合同里的 `enum` 约束（如 `status` 只能是 `complete/partial/failed`）：内部状态按 `success→complete`、`partial→partial`、`failed→failed` 映射到声明成员；映射不到的取值才记 `gaps`。
- 字段名相近不等于同一产物：`render_report` 是渲染报告 JSON，`rendered_preview` 才是 PDF。
