---
name: sciworkflow
description: Build evidence-bound apparatus, experimental-workflow and technical-roadmap figures from source materials, with an explicit semantic model, two-round relation review, precise output-contract validation, source-preserving SVG edits, and verified SVG/PNG/PDF export. Use when a case provides materials (paper text, PDF, instrument list, process description, existing SVG) and asks for a scientific apparatus diagram, a numbered procedure flowchart, a research-route diagram, or an edit of an existing vector figure.
---

# SciWorkflow

把输入材料转成可追溯的科研图稿：Agent 阅读真实材料并建立"实体—接口—关系—步骤—阶段"语义模型，程序负责校验、确定性布局、渲染与契约交付；对已有 SVG 做对象级保源编辑。科学语义判断由 Agent 完成，程序不会替你判断"这条连接在科学上是否成立"。

## 运行时流程（按顺序执行）

1. **读真实材料与合同**：读 `case.json`、`task.md` 及案例提供的材料（文本/PDF/JSON/SVG）。运行：

```bash
python scripts/case_adapter.py --case-dir <CASE_DIR> --out work/case_adapter.json
python scripts/environment_probe.py --output-dir <OUT> --out work/environment_report.json
```

`case_adapter.json` 保留原始 `output_contract`（不替换成简化字段表），给出来源/形态：JSON Schema、字段清单、属性映射、自然语言。若存在 `environment/resources.yaml` 再传 `--resources-yaml`，不要猜测不存在的文件。

2. **抽取语义**：逐句读材料，写 `work/semantic_spec.json`（实体、端口、关系、步骤、分组、证据、不确定性）。规则：
   - `category` 参考 `resources/symbol_library.json`；材料未说明的结构用 `generic`，不补内部结构。
   - 关系类型见 `resources/semantic_rules.json`；装配/邻接不得写成 `material_flow`；方向无据时用 `undirected_connection` 或 `unknown` 并登记不确定性。
   - 证据引用 `文件名#L行号`、PDF `#p页码`、SVG `#s:元素id`、具体句子 `#q:引文片段`。
   - 只有确实判断证据支持时才写 `"support": "supported"` 与 `support_basis`；否则留空。判为 `supported` 要求引文独立点明该关系两端（对象 id、名称或名称中心词）及声明的条件（如有）；并行任务不写成先后依赖，条件关系保留 `condition`，不把条件分支写成无条件连接，方向不得反转。原文冲突用 `"support": "conflict"` 并登记到 `uncertainties`。
   - 缺失、歧义、不确定必须显式记录，不能靠留空或猜测补齐。
   - 实体和步骤的 `params` 逐项标在对应对象的 `evidence` 引文中；数值与单位必须能在引文内成对找到（如 `50 °C`、`1.0 MPa`）。`parameter_audit` 对缺证据、数值缺失或单位未绑定采用 fail-closed，TC-11/TC-16 判 `fail` 并使结果降级；全部参数行进入图稿，节点随内容扩展而非截断。该审计是文本溯源检查，不替代科学判断。

3. **两轮科学关系复核（Agent 责任）**：第一轮抽候选关系；第二轮逐条对照原文原句检查 主体/谓词/客体/方向/条件/数值单位 是否真被引文支持，再写入 `support`/`support_basis`。程序在 `relation_review.json` 输出每条关系的结构化复核记录（subject/predicate/object/from/to/direction/condition/quotes/verdict/rationale），并把科学关系复核与拓扑检查分开保存。程序侧只能检查两端/条件关键词覆盖与否定句冲突，不能替代你的语义判断；不确定的关系如实留作 `ambiguous`/`uncertain`。

4. **调用确定性流水线**：

```bash
python scripts/run_workflow.py --case-dir <CASE_DIR> --out <OUT> \
  --spec work/semantic_spec.json [--edit-ops work/edit_ops.json] \
  [--field-map work/field_map.json] [--contract-fields work/contract_fields.json] \
  [--budget 900] [--agent-elapsed-seconds N]
```

`--budget` 是任务总预算（秒）；脚本可用时间 = `--budget` 减去 `--agent-elapsed-seconds`。预算耗尽记 `timeout` 并保留真实部分产物。重新使用输出目录时，脚本会按上一次 `run_manifest.json` 清理旧产物、拒绝把旧文件当作本次结果，并写出当前运行的 `run_manifest.json`（仅列出本次真实产出的文件）。

5. **查看真实产物并填写合同**：程序按原始合同生成 `result.json` 与 `output_validation.json`。合同适配规则（V1.2.0）：
   - 完整保留 JSON Schema 原始结构；有 `jsonschema` 时使用并同时做受支持的子集校验，否则只用标准库子集，并在 `unsupported_constraints` / `validator_engine` 中显式报告未支持关键字，**不声称完整 schema 验证**。
   - 支持 object/array/scalar、`required`、`type`（含联合类型）、`enum`、`const`、`properties`、`items`、`additionalProperties`（false/schema）、`minItems`/`maxItems`、长度/数值范围与 `pattern`/`uniqueItems`；递归嵌套校验且**不强制类型转换**（布尔不等于整数，数字字符串不等于数字）。
   - 空数组 `[]`、空对象 `{}` 是合法存在值，不等于缺失；`null` 仅在 schema 允许时接受；缺失的必填字段单独报告。
   - 合同状态字段（如 `run_status`/`result_status`）按语义映射内部状态（`success|partial|blocked|timeout|error`）：语义等价词（如 `complete`/`done`）可映射，失败不得映射成成功；合同词表无法表达真实状态时记 `status_conflicts` 并降级，不静默改写。内部执行状态保留在 `runtime_log.json` 的 `status`，交付合同状态写入 `result.json` 对应字段。
   - 自然语言或非标准合同：Agent 先整理精确的字段路径、语义、类型、来源/文件引用，写 `work/field_map.json`（`{"mapping": {"字段路径或角色": "语义角色或 run.事实路径"}}`）；对结构化自定义结果用真实字段映射逐项核对，不编造值。无映射时自然语言合同只能是 `partial`。
   - 文件引用必须是规范路径且位于真实输出根内；拒绝绝对路径、`..`、符号链接、越界路径、陈旧/非本次运行产物；实际检查 SVG/PNG/PDF/JSON 格式；普通描述文字不误判为文件路径。最终结果在写出前按原始合同再次校验。

6. **有限修复与最终交付**：先修 P0 问题（错误关系、缺失字段、伪造产物、越界路径、合同违反、渲染失败），不要为消除告警而补造材料没有的结构。确认 `runtime_log.json` 的 `status`、`result.json`、`output_validation.json`、`render_report.json`、`figure.svg/png/pdf` 一致；报告实际状态与不确定性。

## 产出（`<OUT>`）

| 文件 | 内容 |
|---|---|
| `figure.svg` / `figure.png` / `figure.pdf` | 可编辑矢量源与真实渲染件（对象稳定 id，文字为真实 `<text>`） |
| `result.json` | 按真实合同生成的交付 JSON |
| `output_validation.json` | 契约校验报告（字段、缺失、类型/枚举/常量/schema 违反、额外属性、文件引用、状态冲突、不支持关键字） |
| `semantic_model.json`、`evidence_map.json` | 实际模型、证据索引（路径/哈希/引文） |
| `topology_validation.json`、`relation_review.json` | 16 项拓扑/证据检查与逐参数 fail-closed 审计、逐关系两轮复核记录（分开保存） |
| `layout.json`、`render_report.json`、`change_log.json`、`edit_report.json` | 布局问题、渲染验证、编辑与保源核对 |
| `case_adapter.json`、`field_map.json`、`run_manifest.json`、`runtime_log.json` | 合同适配、字段映射、本次运行产出清单、阶段耗时与预算/状态 |

退出码：`0` 成功，`6` 部分完成，`7` 受限/超时，`8` 异常。编辑案例编辑后的源文件为 `figure_edited.svg`，重绘图另存 `figure_generated.*`，`figure.png/pdf` 从编辑后源文件重新渲染。

## 编辑已有图稿（保源）

```json
[
  {"op": "set_text", "id": "lbl-feed", "text": "进料 2 L/min"},
  {"op": "set_fill", "id": "body-P01", "color": "#cfe3ff"},
  {"op": "translate", "id": "grp-valve", "dx": 12, "dy": 0}
]
```

- 只改点名对象；`edit_report.json` 核对未涉及对象逐字未变。含 `<script>`、外部 `href`、DTD 实体的 SVG 拒绝；编辑前/后及渲染前均做安全扫描，编辑后复查失败写 `refused` 且不写输出。
- `translate` 支持嵌套组内未带变换的部件，并按 id 规则（`body-X` 与 `lbl-X`/`label-X`/`text-X`/`name-X` 或 `data-for`/`data-owner`）联动文字；支持 `line`、`polyline` 与简单绝对 `M/L` 路径端点随动；对象位于带 `transform` 的祖先组、或连接线为曲线/相对路径时，不猜坐标，返回 `partial` 并在 `limitations[]` 说明。
- `set_fill` 同时写 presentation 属性与内联 style（覆盖 CSS class）；颜色修改在真实前后渲染的目标区域内确认（`render_effect.target_region`、`inside_changed`，并核对区域外变化比例），不是只看全局像素差。
- 光栅图或无法解析的复杂 SVG 只能如实说明局限，不能声称源对象级编辑。

## 硬约束

- Skill 资源 ≤50 个 UTF-8 文本文件、单文件 ≤500KB、总量 ≤2MB，禁止符号链接和二进制字体。
- 不联网、不调用外部 LLM API；可选依赖（`cairosvg`、PIL、`fontTools`、Chrome/Chromium）仅在探测可用时启用并记录降级。
- 不把自评/测试通过当作官方评分；不写死案例 ID、字段名或路径。

## 目录

```
scripts/   case_adapter, environment_probe, source_reader, semantic_model,
           topology_validator, layout_engine, svg_renderer, source_editor,
           export_manager, output_validator, run_workflow
resources/ semantic_rules.json, symbol_library.json, visual_style.json, evidence_policy.md
examples/  minimal_input.json, example_usage.md
```
