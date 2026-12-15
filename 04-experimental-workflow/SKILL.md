---
name: sciworkflow
description: Build evidence-bound apparatus, experimental-workflow and technical-roadmap figures from source materials, with an explicit semantic model, topology and support checks, source-preserving SVG edits, and verified SVG/PNG/PDF export. Use when a case provides materials (paper text, PDF, instrument list, process description, existing SVG) and asks for a scientific apparatus diagram, a numbered procedure flowchart, a research-route diagram, or an edit of an existing vector figure.
---

# SciWorkflow

证据约束的科研图稿技能：把输入材料转成"实体—接口—关系—步骤—阶段"的显式语义模型，再由模型布图、渲染、导出并自检；对已有 SVG 做对象级保源编辑。

程序负责**稳定的数据处理与几何计算**；科学语义判断由 Agent 完成并写入模型字段。程序不会替你判断"这条连接在科学上是否成立"。

## 何时使用

- 输入包含实验方法段落、仪器/部件清单、装配说明、工艺流程、研究计划，或一张需要修改的既有图稿（SVG/PDF/PNG）。
- 任务要求交付可编辑源文件与导出件，并希望图面元素能追溯到材料原文。
- 不适用于：数值拟合、CAD 精确制图、流体仿真、论文排版。

## 一、先读真实输入

1. 读 `/input/case.json`（或工作目录内的 `case.json`）与随案例提供的 `task.md`。字段名以实际文件为准，不要假设。
2. 运行环境与材料适配：

```bash
python scripts/case_adapter.py --case-dir <CASE_DIR> --out work/case_adapter.json
python scripts/environment_probe.py --output-dir /app/output --out work/environment_report.json
```

`case_adapter.json` 给出：`case_id` 的实际位置、材料清单、`output_contract` 的形态（JSON Schema / 字段清单 / 属性映射 / 自然语言）、以及与合同字段的匹配情况。若合同是自然语言且 `output_contract.machine_readable` 为 `false`，Agent 应先从真实合同文本整理出结构化字段映射（字段名、类型、是否必填、枚举、嵌套结构）写入 `work/contract_fields.json`，运行时用 `--contract-fields` 传入再校验；没有映射时本次结果只能是 partial，不要伪造字段。

3. 若存在 `environment/resources.yaml`，给 `environment_probe.py` 传 `--resources-yaml`；不存在就不要创建同名文件，也不要按猜测的字段名读取。

## 二、抽取科学语义（Agent 的职责）

按材料逐条建立模型，写入 `work/semantic_spec.json`：

```json
{
  "case_id": "<从输入读取>",
  "diagram_type": "apparatus | workflow | roadmap | edit",
  "title": "图题",
  "entities": [{"id": "E1", "name": "储液罐 T-01", "category": "vessel", "params": {"容积": "2 L"}, "evidence": ["method.md#L3"], "group": "G1"}],
  "ports": [{"id": "P1", "entity": "E1", "name": "出口", "role": "out", "evidence": ["method.md#L3"]}],
  "relations": [{"id": "R1", "type": "material_flow", "from": "P1", "to": "P2", "direction": "forward", "label": "料液", "evidence": ["method.md#L4"], "support": "supported", "support_basis": "原文写明由 T-01 经 P-01 向 R-01 供料"}],
  "steps": [{"id": "S1", "index": 1, "name": "进料", "next": ["S2"], "evidence": ["method.md#L6"]}],
  "groups": [{"id": "G1", "name": "进料单元", "kind": "apparatus"}],
  "constraints": {"expected": {"split_nodes": 1, "merge_nodes": 1, "terminal_steps": 1}},
  "uncertainties": [{"id": "U1", "subject": "R4", "note": "原文未说明 V-02 出口去向"}]
}
```

规则：

- `category` 参考 `resources/symbol_library.json`；材料没写明的部件用 `generic`，不要补充内部结构。
- 关系类型见 `resources/semantic_rules.json`。装配与空间邻接**不得**写成 `material_flow`。
- 方向必须有据；材料未说明方向时用 `undirected_connection` 或保留 `unknown`，并登记不确定性。
- 证据引用用 `文件名#L行号`（PDF 用 `#p页码`，SVG 用 `#s:元素id`，需要定位到具体句子时用 `#q:引文片段`），程序会解析为规范 ID。
- 只有当你确实判断证据支持该关系时，才写 `"support": "supported"` 并写明 `support_basis`；否则留空，由校验器标为 `ambiguous`。判为 `supported` 还要求引文同时点明该连接的两端（对象 id、名称或名称中心词），只点到一端会被降为 `ambiguous` 并指出缺哪一端。
- 原文冲突用 `"support": "conflict"` 并在 `uncertainties` 中登记。
- 不确定、缺失、无法判断必须显式记录，不要靠留空表达。

若材料本身含有结构化的 `ENTITY/PORT/REL/STEP/GROUP/UNC` 声明块，也可以直接交给 `--declaration` 解析（见 `examples/example_usage.md`）。

## 三、运行流水线

```bash
python scripts/run_workflow.py --case-dir <CASE_DIR> --out /app/output \
  --spec work/semantic_spec.json [--edit-ops work/edit_ops.json] [--budget 900] [--agent-elapsed-seconds N] [--contract-fields work/contract_fields.json]
```

`--budget` 是任务总时间预算（秒），默认 280；正式运行时按官方 900 s 上限传 900。预算扣除 Agent 已经用于理解材料、抽取语义等步骤的时间：用 `--agent-elapsed-seconds` 传入已用秒数，脚本实际可用时间为 `--budget` 减去该值（下限 1 s），`runtime_log.json` 记录 `budget_seconds_original`、`agent_elapsed_seconds` 与 `budget_seconds`。预算耗尽记 `timeout` 并保留已完成阶段的产物。

产出（均在 `--out`）：

| 文件 | 内容 |
|---|---|
| `figure.svg` | 可编辑矢量图（对象带稳定 id，文字为真实 `<text>`） |
| `figure.png` / `figure.pdf` | 真实渲染的预览与导出件（渲染器实测，非改名） |
| `result.json` | 按案例 `output_contract` 生成，含 `case_id` |
| `semantic_model.json` | 实际使用的模型与结构检查 |
| `evidence_map.json` | 证据索引（路径、哈希、定位、引文） |
| `topology_validation.json` | 15 项拓扑与证据校验 |
| `render_report.json` | 渲染后端、尺寸、墨迹率、PDF 文本可提取性、跨后端一致性 |
| `change_log.json` | 编辑操作与保源核对 |
| `runtime_log.json` | 阶段耗时、预算余量、真实状态 |

退出码：`0` 成功，`6` 部分完成，`7` 受限/超时，`8` 异常。

编辑案例的产物命名：编辑后的源文件 `figure_edited.svg` 成为主交付件（`result.json` 的源文件字段指向它），由模型重绘的图另存为 `figure_generated.*`；`figure.png` / `figure.pdf` 从编辑后的源文件重新渲染，避免用重绘结果冒充保源编辑。

## 四、必须自查的三件事

1. **关系是否成立**：读 `topology_validation.json` 的 `relation_support`。凡 `ambiguous`，回到原文判断；能确认则补 `support`/`support_basis` 重跑，不能确认则保留 `ambiguous` 并写进不确定性。
2. **是否新增了材料没有的东西**：`TC-12` 为 `fail` 时不得交付，先删掉无依据的关系或补证据。
3. **导出是否真实**：`render_report.json` 中 `png`/`pdf` 必须存在且 `status = ok`；只有 SVG 而 PNG/PDF 失败时，在结果中如实说明，不要改名冒充。

若 `runtime_log.json` 的 `status` 是 `blocked`，说明材料里没有可建立的结构，此时**没有** `figure.svg`，也不应补一张空图。补齐结构（语义规格或声明块）后重跑。

## 五、编辑已有图稿（保源）

编辑计划（`work/edit_ops.json`）示例：

```json
[
  {"op": "set_text", "id": "lbl-feed", "text": "进料 2 L/min"},
  {"op": "set_fill", "id": "body-P01", "color": "#cfe3ff"},
  {"op": "translate", "id": "grp-valve", "dx": 12, "dy": 0}
]
```

- 只改计划点名的对象；`edit_report.json` 会核对未涉及对象是否逐字未变。
- 含 `<script>`、外部 `href`、DTD 实体的 SVG 会被拒绝，不执行。
- 光栅图或不可解析的复杂 SVG：如实说明只能做覆盖标注或重建，不能声称源对象级编辑。

## 六、硬约束

- Skill 资源：≤50 个 UTF-8 文本文件，单文件 ≤500KB，总量 ≤2MB，禁止符号链接；不携带二进制字体。
- 不联网下载字体、图片或数据；不调用外部 LLM API。
- 可选依赖（`cairosvg`、PIL、`fontTools`、Chrome/Chromium）只在探测成功时启用；失败自动降级并在 `render_report.json` 记录。
- 不写死案例 ID、材料路径、输出字段名或字段层级。

## 七、目录

```
scripts/   case_adapter, environment_probe, source_reader, semantic_model,
           topology_validator, layout_engine, svg_renderer, source_editor,
           export_manager, output_validator, run_workflow
resources/ semantic_rules.json, symbol_library.json, visual_style.json, evidence_policy.md
examples/  minimal_input.json, example_usage.md
```

## 八、V1.1 / V1.1.1 行为说明

- 输出契约：`status` 只接受 `success|partial|blocked|timeout|error`；契约给出的枚举与嵌套必填字段逐项校验，违反时 `output_validation.json` 记为 `partial` 并在 `type_errors` / `enum_errors` / `nested_missing` 中列出。
- 关系支持：材料原句明确否定或禁止某连接时，状态记为 `conflict`（模型声称 supported）或 `unsupported`，不回退为 supported。
- 对象编辑：部分操作失败时报告 `partial`，不返回整体成功；移动对象时按几何或 `data-from`/`data-to` 修正相连线段端点，并单独列出未能判定的冲突；颜色/样式修改需在前后两次真实渲染的像素差中确认生效。
- 图面完整性：实体 `params` 以参数行绘制在节点内并随文字块排版；布局自检覆盖标签重复、图例与关系类型不一致、未知符号、连线压标签、参数行截断。
- 导出验证：每次渲染受单次超时与本次运行剩余预算约束；仅有一个可用后端时 `cross_backend.available=false` 属于正常状态；验收由 PNG 尺寸/墨迹比例/颜色数、SVG 文本标签、PDF 页数与文本层标签共同判定，文件存在与墨迹比例单独不构成通过。
- 异常状态：`blocked` / `timeout` 时同样写出 `result.json`（含已生成工件路径）与 `output_validation.json`；最终状态确定后再做一次契约校验，状态与校验结果保持一致。
- 输出契约（V1.1.1）：合同自己声明的 `status` 枚举优先于技能内部词表；交付状态必须落在合同枚举内，合同枚举本身非法时记枚举错误并降级为 partial。自然语言合同在 Agent 提供结构化字段映射（`--contract-fields`）后可按映射校验并判定完成；没有映射仍为 partial。
- 编辑后安全复查（V1.1.1）：`source_editor` 逐项校验编辑参数（拒绝 `on*` 事件属性、`javascript:`/`vbscript:`/`data:text/html` 或外部引用值、外部 CSS/表达式、危险颜色与文本标记），在内存中重新序列化编辑后的 SVG 并做安全扫描，只有复查通过才原子写出目标文件；安全失败返回 `refused`，不返回 `ok`，不遗留输出文件。渲染后端在调用前再次扫描 SVG，含活动内容或外部引用的图稿拒绝栅格化/打印。
- 步骤参数（V1.1.1）：流程图的 `steps[].params` 与 `condition` 以参数行/条件行绘制在步骤框内，步骤框高度随文字块增长，端口与行间距随高度重算；单位与数值保留在原文证据中。
- 关系证据（V1.1.1）：引用已有 SVG 对象作为关系证据时，对象存在本身不再视为两端都成立；只有当对象就是端点本体（id 或名称匹配）、带显式连接属性，或引用的连接线几何确实搭到两端对象的图元上时，才认定对应端点被证据覆盖；否则降为 `ambiguous` 待复核。
- 语义规范（V1.1.1）：并列表述的任务不转为顺序依赖；阶段级顺序只按原文声明的阶段依赖（经阶段里程碑）连接，不推导阶段内任意节点依赖；材料只说明仪表显示某系统参数而未说明取压位置时，不补造具体接口连接，改记不确定性。
