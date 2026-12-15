---
name: sci-graph-abstract
description: 从科研材料生成或修改单页图形摘要（研究问题—方法—核心结果—结论），交付可编辑分层 SVG 与 PNG/PDF 导出件、元素级来源映射和运行记录。适用于给定论文/实验记录/数据表要求出图、指定元素局部修改已有插图、或需要可复核来源定位的机制图与结果图；不适用于纯文字写作、统计建模、实验方案设计或以美化截图替代源文件的场合。
---

# SciGraphAbstract

把一段科研材料压成一张单页图，并让图上每个实体、箭头和数字都能回到原文位置。交付的是可继续编辑的 SVG 源文件，不是截图。

本 Skill 只对图面负责：科学内容表达、版式、可编辑性、导出质量。它不写论文正文、不做统计分析、不设计实验。

## 1. 何时用、何时不用

用：

- 输入含论文正文、实验记录、数据表、已有插图，任务是"出一张主图/图形摘要"。
- 任务是"只改这几个元素"：改标题、换数值、调颜色、替换某个实体标注，而其余图面必须保持不变。
- 需要交付来源映射：评审要问"这个 98.5% 从哪来"。

不用：

- 只有一句主题、没有任何材料——此时无证据可绑，出图等于编造。改为先要材料。
- 要的是数据可视化分析（统计检验、拟合、误差带）而非摘要图。
- 只想要一张漂亮的信息图，且不要求可编辑与可追溯。

## 2. 交付物

| 文件 | 内容 |
|-|-|
| `graphical_abstract.svg` | 分层可编辑源文件，`id` 稳定，文本为真文本 |
| `graphical_abstract.png` | 预览/投稿用位图，2× 缩放 |
| `graphical_abstract.pdf` | 打印用矢量，字体已转曲或已嵌入 |
| `result.json` | 结构化结果：案例标识、状态、主结果、来源、不确定性、修改记录 |
| `scientific_narrative.json` | 图面语义中间件：问题/方法/结果/结论、实体、关系、压缩决策 |
| `evidence_map.json` | 元素级来源映射：图上每个科学元素 → claim → 文件:定位 |
| `change_records.json` | 编辑模式下逐条修改记录（生成模式不产出） |

**例程与产物分离**：`/app/work` 放中间件与日志，`/app/output` 放交付件。中间件不是结果，不要把 `scene.json` 当作交付物。

## 3. 目录

```
SKILL.md                 本文件：判断规则与流程
scripts/                 全部可执行步骤，纯 Python 标准库 + 系统字体
  preflight.py           M1 输入识别、契约解析、能力探测
  materials.py           M2 材料读取（PDF/表格/JSON/SVG/图片/文本）
  neg.py                 M3 叙事图构建与逐条证据校验
  ecc.py                 M4 证据容量压缩
  layout_engine.py       M5 版式与绘制
  render_svg.py          M7 SVG 序列化与工程审计
  edit_svg.py            M6 局部编辑与像素比对
  export_artifacts.py    M8 导出 PNG/PDF 与真实 PDF 校验
  validate_artifacts.py  M8 校验 V01–V18
  validate_evidence.py   M9 来源映射完整性
  finalize_result.py     M9 输出契约适配（嵌套结构与子路径）
  run_pipeline.py        端到端驱动（推荐入口，含全局时间预算）
  sgab_core.py           公共几何/字体/场景库
resources/               稳定配置：版式档位、样式档位、实体词表
references/              方法说明：语义、压缩、视觉、编辑、降级
schemas/                 中间件与 spec 的 JSON Schema
examples/minimal/        最小调用示例（示例，不是正式案例结果）
```

## 4. 依赖与运行

- Python 3.10+；仅标准库。可选：`pdftotext`（PDF 取文）、`numpy`（无则用纯 Python 分位数）。
- 渲染后端按序探测：cairosvg → rsvg-convert → inkscape → chromium 家族（Chrome/Edge headless）。都没有时只出 SVG，并在 `result.json` 标 `partial`，写明缺哪个后端。
- 字体：优先 Arial / Helvetica；中文回退 SimHei / Microsoft YaHei / Noto Sans CJK。字体缺失时 `validate` 的 V11 报错，不静默替换。
- 路径：脚本一律用相对自身目录的绝对路径解析资源，不依赖当前工作目录。

## 5. 调用方式

### 5.1 端到端（生成）

```bash
python scripts/run_pipeline.py \
  --case /input/case.json --task-md /input/task.md \
  --work /app/work --out /app/output \
  --spec /app/work/narrative_spec.json
```

### 5.2 端到端（编辑已有插图）

```bash
python scripts/edit_svg.py --source /input/figure.svg \
  --spec /app/work/edit_spec.json --out /app/output
python scripts/export_artifacts.py --svg /app/output/figure_edited.svg --out /app/output
python scripts/validate_artifacts.py --work /app/work --out /app/output
```

### 5.3 分步

```bash
python scripts/preflight.py --case /input/case.json --task-md /input/task.md --work /app/work
python scripts/materials.py --run-inputs /app/work/run_inputs.json --work /app/work
python scripts/neg.py --run-inputs /app/work/run_inputs.json \
       --materials /app/work/materials.json --spec /app/work/narrative_spec.json --work /app/work
python scripts/ecc.py --graph /app/work/narrative_graph.json --work /app/work
python scripts/layout_engine.py --graph /app/work/narrative_graph.json \
       --ecc /app/work/compression.json --out /app/work
python scripts/render_svg.py --scene /app/work/scene.json --svg /app/output/graphical_abstract.svg
python scripts/export_artifacts.py --svg /app/output/graphical_abstract.svg --out /app/output
python scripts/validate_artifacts.py --work /app/work --out /app/output
python scripts/finalize_result.py --work /app/work --out /app/output
```

每个脚本接受显式输入输出路径，失败时非零退出并写 `*_report.json`。链条中任一步失败，后续步骤降级而不是假装成功。

## 6. 九模块与每步的失败处置

| 模块 | 做什么 | 失败时 |
|-|-|-|
| M1 预检 | 读 `case.json` + `task.md`；键名归一化（大小写、连字符、常见别名）；识别生成/编辑；探测字体与渲染后端；记录画布与输出契约；材料路径规范化为绝对路径并限制在输入根内 | 契约字段缺失 → 记 `contract_unresolved`，用默认 1200×750；材料文件不存在 → 记 `missing_material`，写明缺哪个文件；路径越出输入根（`../`、根外绝对路径、越界符号链接）→ 记 `path_refused`，不读取 |
| M2 材料 | PDF 逐页取文并给定位；CSV/TSV 取表；JSON 取指针；SVG 取文本与结构；图片记元数据 | PDF 文本 <40 字符/页 → 标 `ocr_required`，不猜内容；图片无 OCR 能力 → 标 `image_not_readable`，只用文件名与题面；缺失/被拒材料不计入可读材料 |
| M3 叙事图 | 校验引文是否在定位处逐字出现；claim 与原文的**数值、单位、对象、极性、方向**逐项比对，不一致即拒绝绑定；测量值按**声明的行/列/表头单位**核验（文件中别处存在同值不算通过）；关系必须有定位到的证据，缺证据即不上图；因果表述缺失时仅有相关措辞才降级为虚线相关 | 引文找不到 → `excerpt_not_found`；数值/单位/对象不一致 → `claim_source_mismatch` 且不上图；测量值不在声明行/列 → `value_not_in_declared_row` / `unit_mismatch_in_column_header` / `column_mismatch`，不画成柱子；关系无证据 → `dropped` |
| M4 压缩 | **按面板**分配容量：每个面板保留第一条受支持 claim 上图，其余受支持 claim 进图注行，条件进脚注行；未放入任何面板的受支持 claim 进图注行，结论进标题下方 takeaway；无证据的 claim 不进图 | 超容量 → 记 `over_capacity`，强制转入图注而不是缩字号；压缩决策与图面一致性由 V18 复核（判为 drop 的 claim 不得出现在图上，判为 keep 的必须出现） |
| M5 版式 | 由角色构成选版式档位，计算面板框、节点、箭头、图表几何；id 由语义 id 派生，确定可复现；会穿越无关节点的关系箭头自动改为绕行曲线，标签跟随曲线顶点；脚注高度随条件/图注行数增长，不截断条件 | 字体缺失 → 用回退字体并在报告记 `fallback_font`；单面板过窄 → 缩短标签而不是溢出；条件行数多 → 增高脚注并压缩面板高度，不删条件 |
| M6 编辑 | 对已有 SVG 做 `replace_text/set_text/set_attr/replace_value/set_style`；`replace_value` 改柱值标签时按该柱的 `data-baseline` 与 `data-px-per-unit` 重算柱高与 y 并同步 `data-bar-value`，无法重算时 `ok=false` 并说明原因；记录 before/after；像素比对确认未改动区域 | 目标元素找不到/不唯一 → 不写文件，返回候选 id 列表；lxml 缺失 → 返回 `lxml_missing`，不改文件 |
| M7 序列化 | 输出分层 SVG；审计重复 id、悬空 marker 引用、脚本或外链 | 引用断裂 → 非零退出；lxml 缺失时用标准库 XML 解析器完成同一审计 |
| M8 导出 | 探测后端渲染 PNG（2×）与 PDF，校验尺寸与像素非空；PDF 用 pypdf 解析（`pages`、页面尺寸、可抽取文本），无 pypdf 时退到 `pdftoppm` 渲染 + `pdftotext`，都没有时 `verified=false` 而不是判有效 | 后端缺失 → 只交 SVG 并标 `partial`；导出失败 → 保留 SVG，写明错误；无 PDF 解析/渲染工具 → 明确报告未验证 |
| M8 校验 | V01–V18：SVG 可解析、id/引用、越界、碰撞、文字适配、图表↔测量、证据闭合、位图/PDF 有效、字体解析、画布一致、约束保留、对比度、关系证据、箭头不穿越节点、几何与数据一致、压缩决策落地 | 任一 P0 失败 → `status=partial` 并列出失败项；不隐藏 |
| M9 收口 | 适配 `output_contract`：按契约原嵌套结构生成 `outputs`（字典/列表/标量层级保留）、按说明文字做类型转换、按契约给出的合法子路径复制产物；同时保留扁平 `contract_values` 便于对照 | 契约字段无法机械填充 → 写 null + `contract_unresolved`，状态降为 `partial`；非法子路径（`..`、绝对路径、越界）→ 拒绝并记原因；绝不把契约里的说明文字当值填回 |

## 7. 科学判断规则（必须遵守）

1. **证据先于图面**：只有能在材料中定位到原文、且与原文**数值/单位/对象/极性/方向**一致的 claim 才上图。测量值必须落在声明的行、列与表头单位上，文件中别处出现同值不算核验通过。图上任何数字要么逐字出现在材料里，要么由材料表格经声明的最小计算得出，并把算式记入 `evidence_map`。
2. **不补造**：材料缺关键数值、缺条件、缺单位时，图上留空或写"未报告"，并在 `uncertainty` 单列。绝不用"典型值""合理估计"填坑。
3. **因果与相关分开**：句子含因果线索（导致/使/因此/通过/attributed to/enables/oxidises…）才可用实线箭头 + 箭头端；句子只有相关措辞（associated with/correlated/伴随…）时用虚线 + 圆点端；两者都没有的因果声明不上图（记 `relation_dropped_no_causal_wording`），不把"没有因果证据"写成"有相关证据"。未验证的推测用灰色虚线并在标签写"hypothesis"。
4. **方向与层级**：箭头方向按材料句子主语→宾语；包含关系（膜内、细胞内）用嵌套图形而非箭头；跨尺度（分子/细胞/器件）不画在同一层级。
5. **条件随结果走**：数值必须带单位与条件（光照、温度、浓度、循环次数）。条件缺失时标注"条件未报告"，不要从其他段落借条件。
6. **容量有限**：单面板正文 ≤2 条 claim；超出转图注。字号不得靠缩小解决溢出，必须先删信息。
7. **不确定性可见**：claim 自带的 `uncertainty` 进入 `result.json`；材料说"untested/未验证"的内容不得画成已证实的机制。

## 8. 图面规则

- 阅读顺序：问题 → 方法 → 机制 → 结果 → 结论，面板 `order` 即阅读顺序，`id` 与 `order` 一起写进 SVG `data-*` 以便复核。
- 字号下限：标题 20、面板标题 11.5、节点标签 9、注释 8.2；低于 8 的文本一律不合格（V05 拦截）。
- 颜色不单独承载语义：分组同时用位置或形状区分；正文与背景对比度 ≥ 4.5:1（V14 按 WCAG AA 计算，P1 级）；分组色不依赖色相区分。
- 图表只画材料里有的量：柱高与数值成比例（容差 8%），轴刻度等距，单位写在轴上；不画误差棒除非材料给了误差。
- 每张图留 footer：条件行（constraint claim）+ 来源行（excerpt 数 + evidence_map 指针）。

- **柱状图与趋势图**：柱状图以零基线为基准，正值向上、负值向下，全零数据画零高度柱（不画满高柱），不同量纲的单位（如 kg 与 s）不得共用一条轴——校验阶段按单位量纲/指数判定，绘图阶段遇到仍抛出并记 `chart_warnings`；面板写 `"chart": "line"` 时画连续趋势图（点 + 同组相邻连线，不插值、不拟合、不加误差棒，不同组不连成一条线）。
- **关系语义图例**：图面实际出现关系箭头时，footer 自动绘制关系图例，用形状与线型共同编码：箭头=因果/方向性，平头=抑制，虚线+圆点=相关/假设，实线圆点=邻接。图例不依赖颜色区分，且只在对应关系确实被绘制时出现。

## 9. `narrative_spec.json`（Agent 的语义产物）

M3 之前必须由 Agent 写出这份 spec。它是唯一需要"读懂材料"的环节，其余步骤确定可复现。

```json
{
  "title": "单行标题",
  "takeaway": "一句话结论",
  "entities": [{"id": "e1", "name": "实体名", "category": "device|material|particle|molecule|cell|step|entity"}],
  "sources": [{"id": "s1", "file": "study.md", "locator": "L24", "excerpt": "逐字引文"}],
  "claims": [{"id": "c1", "role": "question|method|result|conclusion|constraint|mechanism",
              "text": "图上要写的句子", "source_ids": ["s1"],
              "evidence_strength": "strong|moderate|weak", "uncertainty": ""}],
  "relations": [{"id": "r1", "from": "e1", "to": "e2", "type": "causal|association|activation|inhibition|transport|containment|sequence|comparison|adjacency|hypothesis",
                 "label": "≤2 词", "claim_id": "c2", "source_ids": ["s2"]}],
  "measurements": [{"id": "m1", "label": "cycle 1", "value": "1180", "unit": "L m-2 h-1",
                    "condition": "one-sun", "group": "coated", "source_file": "flux.csv", "source_locator": "row 1"}],
  "panels": [{"id": "p1", "key": "question", "role": "question", "title": "Question", "order": 1,
              "entities": ["e1"], "points": ["c1"], "measurements": []}]
}
```

约束：

- `excerpt` 必须与材料逐字一致（含标点与空格），`locator` 用 `L<n>`（文本行）、`p<n>`（PDF 页）或 `row <n>`（表行）。
- 一个 claim 至少 1 个 `source_ids`；一个 relation 至少 1 个 `source_ids`。
- 数值 claim 的 `text` 中出现的每个数字都要在材料中出现，否则 M3 拒绝上图。
- `relations.label` 控制在 2 个词以内，否则箭头标签会挤占相邻节点。

## 10. 输出契约适配

`result.json` 必须带 `case_id` 与案例原始 `output_contract` 覆盖的字段。适配规则：

- 契约顶层字段写在**根层级**（如 `figure_svg: "figure.svg"` 要求 `result.json` 根部的 `figure_svg`），嵌套契约写在**嵌套路径**；`result.outputs` 保留按契约结构复刻的完整副本，`contract_values` 保留扁平 `路径 → 值` 便于对照。根层级写入时，与流水线自身字段同名同义的（`case_id/status/summary/sources/uncertainty/change_records/title`）保留流水线计算的更完整值；语义不同的流水线元数据（`artifacts/validation/compression/outputs/limits/key_results/...`）不被覆盖，冲突记 `contract_conflicts`。
- 契约说明里写明类型（`integer`/`number`/`boolean`/`list of`/`object`）时按该类型转换，转换不了记 `type_mismatch`，不硬塞。
- 契约值是**文件名**（`*.svg/*.png/*.pdf`）时，把产物复制成该文件名；带合法子目录（如 `figures/ga.svg`）时在输出目录内建子目录复制，`contract_mapping.action = copied artifact to the contract subpath`；子路径含 `..`、绝对路径或越界时拒绝并记 `contract_unresolved`。
- 契约值是**字段说明**（"one of: completed, partial, failed"、"one sentence summary"）时，不复制说明文字，改用实际值，并记录 `action = filled from the produced result`。
- 无法机械推导的字段写 `null`，并在 `contract_unresolved` 与 `uncertainty` 中列出；有未解决字段时 `status` 不得为 `completed`。
- 最终状态只有一个：M9 之后若 M9b（证据映射校验）失败或墙钟预算耗尽，`result.json` 顶层 `status`、`report` 与 `outputs`/`contract_values` 中的总体状态字段一起降为 `partial`，并在 `uncertainty` 写明原因（`evidence_check_failed` / `budget_exhausted`）。顶层与契约字段不得互相矛盾。**作用域**：只改“本次任务总体状态”字段；`sources[].status`（`verified_in_source`）、`artifacts.*.status`（`valid`）、`validation.status`/`checks[]`、`edit.status`、`change_records` 等描述对象事实的状态保持原值，不随任务降级被改写。只接受本次运行真实生成并登记的产物：输出目录里预先存在的同名旧文件不会被当作本次产物，缺产物时写 `null` 并进 `contract_unresolved`。

状态词表只用：`completed` / `partial` / `failed`。`partial` 必须同时给出失败项（`validation.failed_checks`、`missing_artifacts`、`contract_unresolved` 之一）。不使用平台内部枚举（success/stuck 等），也不用"完成"掩盖缺件。

## 11. 编辑模式

1. `edit_svg.inventory()` 列出所有可编辑 id、文本、几何。
2. 写 `edit_spec.json`：

```json
{"edits": [
  {"op": "replace_text", "id": "value-label-3", "find": "1180", "replace": "1200"},
  {"op": "set_style", "id": "bar-3", "style": {"fill": "#B91C1C"}}
]}
```

3. `apply_edits()` 只改目标节点，其余字节尽量不变；`diff()` 给出结构差异；`pixel_compare()` 报告改动区域外的像素差比例（默认阈值 0.004，超过即失败）。
4. **定量编辑**：`replace_value`/`replace_numbers` 的两种写法（`value` 直接赋值，或 `old`/`new` 文本替换）在命中柱值标签（`text-barval-*`）并得到完整数值时走同一条几何联动：按该柱的 `data-baseline`、`data-px-per-unit` 重算 `y`/`height`，同步 `data-bar-value` 与 `data-value`，`change_records.records[].geometry_sync` 记录新旧高度；柱找不到或缺少比例数据时返回 `geometry_sync.status != synced` 且 `ok=false`。非定量文本的替换不产生几何同步。
5. 找不到或不唯一的 id → 不写文件，返回候选列表。宁可失败，不要改错元素。
6. 编辑路径的校验与生成路径不同：只做 `change_records` 一致性、定量几何同步、受保护对象指纹、全图柱几何一致性与逐像素改动范围审计，**不运行生成路径的 V01–V18 十八项校验**；`change_records.protected_scope` 记录排除请求目标与联动柱之后的对象数及编辑前后 SHA-256，`bar_geometry_consistency` 复核图内每一根柱（不只被改的一根）的 `data-bar-value`、柱高、基线与数值标签是否一致；`result.json.validation` 说明实际跑了哪些检查，不得把编辑说成"18/18 通过"。
7. lxml 只在编辑分支必需；生成路径没有 lxml 也能完整产出（见 §12）。

## 12. 异常与降级矩阵

| 情形 | 表现 | 处置 |
|-|-|-|
| 材料文件缺失 | M1/M2 报 `missing_material` | 只用现有材料出图，缺的部分写进 `uncertainty`；全部缺失 → `failed` |
| PDF 无文本层 | `ocr_required` | 不猜内容；若同时给了图片且环境无 OCR，明确报"需要 OCR/文本版" |
| 关键数值缺失 | claim 无数字支撑 | 图面用定性表述，`uncertainty` 记"数值未报告"；不填估计值 |
| 实体歧义（同名不同物） | NEG 报 `entity_ambiguous` | 用材料中的限定语区分（浓度/品系/材料牌号），无法区分则合并为上位词 |
| 文字溢出 | V05 失败 | 先删/移信息入图注，其次换版式档位，最后才降字号（不低于 8.2） |
| 字体缺失 | V10 失败 | 按回退链换字体并记 `fallback_font`；PDF 转曲失败则标注并保持 PNG 可用 |
| 画布超限 | V11 失败 | 以契约为准重排；契约未规定时按内容选档位，不缩放整图 |
| 导出后端缺失 | `export_report.ok=false` | 交 SVG，`status=partial`，写明缺失后端 |
| 重复 id / 悬空引用 | M7 审计失败 | 非零退出，不产出半成品 SVG |
| lxml 缺失 | 生成路径仍完成；**只有编辑分支**需要 lxml，缺了返回 `lxml_missing` | 生成用标准库 XML 解析器审计（`svg_audit.json.parser = stdlib`）；编辑模式不写文件并说明需要 lxml |
| 全局时间预算耗尽 | `run_log.budget.exhausted=true`，阶段状态 `skipped_budget_exhausted` | 跳过剩余阶段，`result.json` 顶层与契约内每个 `status` 一起降为 `partial`，加 `budget_exhausted` 不确定项；已写出的产物保留 |
| 证据映射校验失败 | M9b `evidence_check.ok=false` | 记 `evidence_check_failed` 与问题清单，状态降为 `partial`（顶层与 `outputs`/`contract_values` 内的 `status` 同步） |
| 材料路径越界 | M1/M2 记 `path_refused` | 不打开根外文件（`../`、绝对路径、越出根的符号链接），在 `run_inputs.json` 记 `within_root=false` |
| 旧输出残留 | 启动时清理已知产物名 | 记录 `removed_stale_outputs`，避免旧 SVG/result 被当作本次输出 |

## 13. 自检清单（交付前逐条过）

1. `result.json` 有 `case_id`、`status`，且 `status=partial` 时列明缺什么。
2. 图上每个数字都能在 `evidence_map.json` 里追到 `file:locator`。
3. 每个 `claim` 的 `excerpt` 在材料中逐字存在（NEG 报告 `verification_status=verified`）。
4. 箭头类型与句子语义一致（因果实线、相关虚线、推测灰虚线）。
5. 单位、条件、循环次数写在图面上，不只在 caption。
6. SVG 里正文是真文本（可选中），不是路径轮廓。
7. 重复运行两次，`scene.json` 的坐标与 id 完全一致（确定性）。
8. `validate_artifacts.py` 的 V01–V18 全过，或失败项都被写进 `result.json`（V15 关系证据、V16 箭头不穿越、V17 几何与数据一致、V18 压缩决策落地）；M9b 的 `validate_evidence.check` 为 `ok=true`。编辑任务不跑这 18 项，改看 `change_records` 与几何同步记录。
9. PNG/PDF 能打开且尺寸与画布一致（V08/V09/V12）。
10. 没有把契约里的说明文字当作结果值填回。

## 14. 预算与超时

平台预算：64 次模型请求、900 秒、单次响应 16384 token（含推理）。

- 语义步骤（写 spec）控制在 1–2 次模型调用；其余全部本地脚本，秒级完成。
- 900 秒内按 M1→M2→M3→M4→M5→M7→M8 顺序推进，任一步超预算先出 SVG 与 `result.json`（`partial`），再补导出。
- 时间紧张时优先保证：证据闭合 > 图面完整 > 导出精美。

## 15. 版本与维护

- 版本：`sgab_core.VERSION`，同时记录在 `result.json` 的 `skill.version` 与 `run_log.json` 的 `skill.version`。当前 `3.0.0`。
- `1.0.0 → 1.1.0-rc` 变更：claim↔原文数值/单位/对象/极性/方向一致性校验；表格测量按声明行/列/表头单位核验；无证据关系不上图、降级需相关措辞；圆形半径取自元素本身；定量标签编辑同步重算柱几何；契约按嵌套结构/类型/合法子路径落位并产出 `outputs`；证据映射按语义绑定（柱→测量、箭头→关系、实体→实体编号）；PDF 用 pypdf/pdftoppm 真实校验；材料路径限制在输入根并清理旧输出；lxml 缺失时生成路径降级；全局墙钟预算被执行；V15–V18 四项校验。理由见 `references/usage.md` 的版本说明。
- `1.1.0-rc → 1.1.1` 变更：契约字段按契约原路径落位（扁平契约写根层级、嵌套契约写嵌套路径，`outputs` 仅作副本）；同一 claim 多个来源的 `number_outside_cited_passage` 改为按全部绑定来源的摘录联合判断，不再按单个来源重复告警；M9b 证据映射校验纳入最终状态（失败即 `partial` 并写 `evidence_check_failed`）；降级时顶层与契约内所有 `status` 字段同步，`apply_update` 统一改写入磁盘；`hypothesis_drawn_as_fact` 只在 spec 显式把假设关系声明为 `drawn_as=established` 时触发（`hypothesis` 关系一律虚线绘制）。
- 改版式或改判定规则必须同步升版本，并在 `references/` 记一条变更理由。
- `resources/` 的档位配置是唯一调参入口；改阈值请改配置，不要改脚本常量。
- 当前版本 `3.0.0`（`sgab_core.VERSION`）。
- `2.1.0 → 3.0.0` 变更：线性面板按内容权重分配宽度（含图表或较多实体的面板更宽，问题面板较窄，保留最小可读宽度并精确填满画布）；每个面板增加与 `order` 一致的编号阅读标记；细胞图元改为椭圆膜+偏位核+细胞器，囊泡/颗粒改为膜腔+腔内 cargo 圆点，与材料片层/颗粒区分；配色经对比度校验。`2.1.0` 的关系语义图例与编辑保护继续保留。
- `1.1.1 → 2.1.0` 变更：柱状图统一数据坐标变换（含零基线、全零零高度、负值向下、混合量纲拒绝并记 `chart_warnings`）；单位校验改为量纲+指数比较（`L m-2 h-1` 与 `L m-2 s-1` 不等价，列名中无负号的 `flux_L_m2_h` 与 `L m-2 h-1` 视为同量纲）；文本/PDF 行定位越界或不存在返回 `locator_out_of_range`/`locator_invalid`，`pN:LM` 只认该行数值；JSON Pointer 严格解析（`pointer_not_found`，不回退父级或全文）；`sync_status_fields` 只同步总体状态字段（保留来源验证、产物有效、校验项与编辑状态）；契约适配只引用本次运行真实产出的文件（旧同名文件不算）；`replace_value`/`replace_numbers` 的 `old`/`new` 写法也联动柱几何与 `data-value`；新增 `draw_line_chart`（`"chart": "line"`）与形状+线型关系图例。文档与 tests 以实际实现为准。

## 16. 参考文件

| 文件 | 何时读 |
|-|-|
| `references/scientific_semantics.md` | 判断实体层级、关系类型、因果与相关的边界 |
| `references/narrative_compression.md` | 决定什么上图、什么进图注、面板容量如何分配 |
| `references/visual_guidelines.md` | 版式档位、字号层级、颜色与灰度、图表编码 |
| `references/editing_protocol.md` | 局部编辑、diff 与像素比对的操作细节 |
| `references/usage.md` | 依赖安装、导出参数、限制、维护与给评审的复现步骤 |
| `references/runtime_fallbacks.md` | 后端缺失、字体缺失、PDF 无文本层时的具体退路 |
| `schemas/narrative_spec.schema.json` | spec 字段的机器可校验定义 |
| `schemas/internal_scene.schema.json` | `scene.json` 结构（供二次开发/其他渲染器） |
