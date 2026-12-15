# BioPath-Skill — 使用说明、依赖与限制

版本：V3.0.0（2026-12-15）。本文件面向使用者与维护者。V1.0–V1.3.0 冻结副本保存在 `06-Submission-Versions/`，Attempt-05 的 V2.0.0 保存在 `Independent-Attempt-05/04-Final-Skill/`。V3.0.0 在 V2.0.0 基础上新增证据二次核验、交付完整性检查、标签组保真编辑修复与 Skill 包审计。

## 0.0 V3.0.0 深度优化

- **证据二次核验（selfcheck）**：从 `case.json` 目录重读源材料（文本直接读取，PDF 回退 `pdftotext`），逐条检查 `content_map.sources` 引文是否仍在声明文件中，以及实体/关系 `evidence` id 是否闭合（`D039` 悬空、`D042` 引文不存在、`D041` 来源缺失、`D043` 无法读取；`P0/P1` 分级）。
- **交付完整性**：`status=success` 时要求 SVG/PNG/PDF 均实际存在且可读（`D036–D038`）；SVG 检查重复 id（`D033`）、外部 href/use（`D034`）、`<script>`（`D035`）、`data:image`（`D019`）；编辑交付 `success` 时要求非空 `edit_operations`（`D044`）；`editcase` 同样自动生成 `delivery_selfcheck.json`。
- **标签组编辑修复**：`set_text` 可定位 `<g id="label:X"><text>…</text></g>` 内的 `<text>`/`<tspan>`，无可编辑文本目标时抛出明确异常；`find_id_by_text` 支持标签组；差异审计按元素自有文本归因，正确报告 `label:X` 更改且不误伤外层组（`figure_1` 不因任一标签编辑而被视为变化）。
- **Skill 包审计**：`python scripts/biopath.py audit-skill --dir <skill_dir>` 检查 frontmatter、UTF-8、文件数/单文件/总容量、符号链接/缓存、Python 语法（`S001–S010`）。
- **测试**：`03-Testing/run_v3_tests.py` 35 项全部通过（8 正向 + 27 反例）；V1.3 P0 回归 41/41 断言；V2 测试集 13/13。

## 0.0.1 V2.0.0 独立交付自检

- 新增 `scripts/selfcheck.py`：仅用 Python 标准库，从磁盘重新读取 `result.json`、SVG/PNG/PDF 与 `run_status.json`，独立复核交付物。
- 覆盖：官方 7 字段、`case_id` 权威绑定、路径目录内规范化与符号链接拒绝、SVG 可编辑文本与禁止嵌入位图、PNG/PDF 魔数与尺寸、`content_map` 端点闭合、SVG 语义 id 一致性、声明字节数、状态一致性。
- `biopath.py run` 自动写出 `delivery_selfcheck.json`；`biopath.py selfcheck --out <dir> --case <case.json>` 可单独运行，退出码 0 通过 / 2 存在 P0。
- 测试：`03-Testing/run_v2_tests.py` 共 13 项（3 项正向含确定性重复、10 项篡改反例）全部通过；V1.3 P0 回归 41/41 断言通过。

## 0.0.1 V1.3.0 科研正确性与交付修复

- P0-01：关系引文端点/方向/条件支持检查（`M013`、`M014`、`M020`）与原生 Agent 逐条复核记录（`semantic_review.relation_reviews`）。
- P0-02：`case_id` 以 `case.json` 为不可变权威（`M015`）。
- P0-03：任务要求台账含 `status=PASS/FAIL/UNVERIFIED`；未知要求默认 `UNVERIFIED`（非 PASS）。
- P0-04：路径/文件字段与官方产物引用统一做目录内规范化、存在性、非空与普通文件校验（`C007/C003/C008/C009`）。
- P0-05：SVG 全树（含无 id 对象）差异检查，未授权变化进入 `non_target_changes`。
- P0-06：编辑异常统一输出 `result.json`；多步编辑保留已执行步骤并报告 `partial`/`failed`；目标文本多匹配视为歧义。
- P0-07：数据映射来源必须指向真实数据文件（`M016`、`S216`）、缺失值不得当作数值（`S217`）。

## 0.1 V1.2-RC2 语义与图面修复

- **not_required 与 negated 分开**：`type: "requirement"` + `effect/modality: "not_required"` 画成点线 + 空心圆 + “not required”，图例写 “not required (dispensable; no causal claim)”；否证事件仍是虚线 + 红叉，且不再在图面写 “not in source”。
- **复合物 / 募集 / 稳定化**：`complex` 实体带 `members`；`recruitment`（带 `R` 徽标）、`stabilization`（带 `S` 徽标、指向复合物）；不把复合物陈述改写成成员直连。
- **转运与膜关联**：转运目标为区室实体；起点区室未声明时分子留在 Unspecified 带（`M012` 提示）；`membrane_association` 区分 transmembrane（实线框）与 peripheral/associated/recruited（虚线框，`S215` P2），不再一律报 `S205`。
- **图面**：区室带增加 0.42 标签头（`G115`）；跨带边按车道错开（`G116` 提示仍共线的段）；图注逐条列出原文条件。
- **workorder**：运行时 Agent 必须阅读 workorder 全文；`scaffold` 输出其全文与键名。

## 0. 官方运行时约定（已按 2026-12-15 公开资源核对）

- 输入：`/input/case.json`、`task.md`、材料与 `artifacts/figure-workorder.json`；输出：`/app/output/result.json` 与可编辑源文件、PNG/PDF 导出。
- `result.json` 官方字段：`case_id`、`status`、`editable_source`、`export_artifact`、`content_map`、`compliance_checks`、`exceptions`。本 Skill 在 `case.json` 或 workorder 以列表形式声明该合同（`"output_contract": ["case_id", "status", …]`）时按名生成；自描述的 `fields` / `properties` 合同同样支持。
- `workorder_report.json` 记录是否发现 `artifacts/figure-workorder.json`、其路径、键名以及合并到本次任务的字段。
- 时间预算默认 900 秒（官方 64 次模型请求 / 900 秒 / 每响应 16384 tokens，含推理）；剩余不足 5 秒时保存模型与报告并标记 `partial`。
- 无外部模型调用、无预制答案、无联网依赖。

## 1. 安装与依赖

| 依赖 | 用途 | 缺失后果 |
|-|-|-|
| Python ≥3.10 | 运行 | 无法运行 |
| `matplotlib` ≥3.7 | 生成图元与 SVG/PDF/PNG | 无法出图 |
| `numpy` | matplotlib 依赖 | 无法出图 |
| `svglib`、`reportlab` | 已有 SVG → PDF 回渲染 | 编辑用例只出 SVG，不出 PDF/PNG 预览 |
| `pdftotext`、`pdftoppm`（poppler） | 读 PDF 材料、PDF→PNG 预览 | PDF 材料读不了；编辑用例无 PNG 预览 |
| 中文字体（SimHei / 微软雅黑 / 宋体 / Noto Sans CJK 任一） | 中文标签 | 标签改用 ASCII 标识符渲染，并报 `G110`（P1） |

安装示例：

```bash
python -m pip install matplotlib svglib reportlab
```

`pdftotext`/`pdftoppm` 由系统包管理器或 poppler 发行版提供。

## 2. 三种使用方式

### 2.1 Agent 语义模式（首选）

```bash
python scripts/biopath.py scaffold --case input/case.json --out work/draft-model.json
# 运行时 Agent 读材料，写 work/model.json（实体、关系、条件、否定、原文引文与定位）
python scripts/biopath.py model-check --case input/case.json --bioir work/model.json \
    --out work/model-check.json
python scripts/biopath.py run --case input/case.json --bioir work/model.json --out out/
```

`scaffold` 只输出材料清单、`task.md` 路径与空模板，不含任何语义答案。`model-check` 把每条引文与材料原文逐字比对、把 `p.N sentence M` / `sentence M` 定位落到具体句子，并检查端点、类型白名单、否定极性与复核状态；返回值 `p0` 大于 0 时不应声称语义层已通过。

### 2.2 确定性回退

```bash
python scripts/biopath.py run --case input/case.json --out out/
```

不带 `--bioir` 时使用内置从句级解析器（主动/被动/否定/双分句/条件/中英文线索词）。产物中 `semantic_review.mode="deterministic_fallback"`，证据标为 `structure_only`，`run_status.gates` 会显示它们尚未经过 Agent 复核。回退结果可用于回归测试与起草，不得当作 Agent 语义理解结果报告。

### 2.3 编辑已有 SVG

```bash
python scripts/biopath.py edit --input fig.svg --out out_edit/ \
    --op set_relation --target rel:R01 --value inhibition
python scripts/biopath.py editcase --case input/edit_case.json --out out_edit/
python scripts/biopath.py inspect --svg out/figure.svg
```

`editcase` 读取 `case.json` 的 `edit_operations`（以及 `task.md` 中的“把 X 改为 Y”），按可见文本或对象 id 定位目标，输出 `edited_1.svg`、`before/after` 回渲染、`edit_report.json` 与和生成任务同结构的 `result.json`。关系类型变更会依据杆件真实切线重算端点：抑制横杠始终垂直于杆件，路径型杆件（`<path d=...>`）同样支持；已有 `marker-end` 在需要时移除，共享 marker 定义不被改写。

容器式入口：`run` 不带 `--case` 时依次查找 `/input/case.json`、`./case.json`、`./input/case.json`；不带 `--out` 时使用 `/app/output`（存在时）或 `./out`；`scaffold` 的默认输出为 `/app/work/draft-model.json`（存在 `/app/work` 时）或 `./draft-model.json`。若 `artifacts/figure-workorder.json` 存在于 case 目录、`/input`、`/app/work` 或当前目录，脚本读取并合并其 `output_contract`、`requirements`、`edit_operations`、`entity_hints`（不覆盖 case 已有同名字段）。

## 3. 目录与产物
```
SKILL.md            触发条件与工作流
README.md           本文件
scripts/            实现
  bioir.py          语义模型与结构校验（E1xx）
  semantics.py      从句级回退解析器（否定、被动、条件、中英文）
  agent_model.py    Agent 模型载入、引文/定位核对、BioIR 转换
  extract.py        材料读取、task.md 要求抽取、BioIR 构建
  layout.py         拓扑分析、分层布局、边布线、碰撞检测
  render.py         语义图元渲染、自动图例（含数据映射与缺失值）、导出
  validate.py       结构/证据/图面/合同检查与 P0/P1/P2 汇总
  contract_adapter.py  output_contract 发现、填充与校验（C0xx）
  edit.py           SVG 对象级编辑、轴切线端点、保真审计与回渲染
  biopath.py        CLI 编排（scaffold / model-check / run / edit / inspect / editcase）
references/         规则文档
examples/           示例输入
```

## 4. 适用范围

- 通路与机制示意：线性链、分支/汇聚、反馈环、多区室与跨膜事件、修饰与结合事件、条件性陈述、原文明确否定的关系。
- 图元层面区分：gene / protein / complex / family / process / compartment / small_molecule / phenotype。
- 关系层面区分：activation、inhibition、binding、phosphorylation、ubiquitination、transport、association、expression 等（见 `references/biological-semantics.md`）。
- 数据编码：把一列数值映射到节点填充色与尺寸，并在图例中写明通道、单位、取值范围、变换、样本量、缺失值与显著性；同一通道承载多个指标时逐个列出，不以最后写入者覆盖。

## 5. 不适用范围

- 需要 SBGN/SBML 合规交换格式的场合：本 Skill 的图元词汇受 SBGN 启发，但**不是** SBGN 合规实现。
- 需要按通路数据库 ID 自动补全通路的场合：本 Skill 不联网检索，不补写材料中没有的步骤。
- 需要精细亚细胞定位（如线粒体嵴、膜微区）的场合：区室是整带绘制，膜以双线带表示。

## 6. 质量边界（实测）

V1.1 重跑了 V1.0 的 23 个本地用例（167 条断言，全部通过）与独立审计提出的 12 个探针（A01–A12，全部按预期修复），并新增 18 个扩展用例（89 条断言，全部通过），覆盖否定、双分句、无提示实体、被动、部分提示、必需材料缺失、合同状态枚举不兼容、不支持关键词、task.md 独立任务、最终 JSON 复核、渲染器故障、陈旧产物、重复运行、纯 SVG 关系编辑、尺寸映射几何、Agent 模型证据核对、时间预算与中文否定。

仍然成立的边界：结构断言通过不等于图面合格。V1.0 有 3 类缺陷正是目视复核才发现的（锚点算错、重复区室带、碰撞检测纵坐标）；V1.1 的 G102（连线穿过节点）在多区室 PDF 用例中仍会触发，并按 P1 报告，需要 Agent 或人工决定是否接受。

## 7. 维护信息

- 版本：V1.1；变更记录见工作区 `09-Optimization-History/V1.0-to-V1.1-Change-Record.md`。
- 兼容性：Python 3.10–3.12；matplotlib 3.7–3.11 实测可用；Windows 与 Linux 均通过（字体探测路径分别覆盖）。
- 扩展点：`semantics.REL_CUES`/`NEGATION_CUES` 增加领域线索词；`render.TYPE_FILL`/`_shape` 增加实体图形；`validate` 增加新的检查码；`agent_model.verify` 增加新的证据核对规则。
