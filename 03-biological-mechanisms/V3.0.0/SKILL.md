---
name: biopath-skill
description: 把生物机制/通路材料（Markdown、JSON 结构化描述、PDF 论文片段、已有 SVG 图稿）转成可编辑、可溯源、可校验的机制图 Skill。运行时 Agent 先读材料并写出带原文引文与定位的语义模型（实体—关系—证据—区室—条件—数据映射—不确定性），脚本逐条核对引文是否真的出现在所声明的文件与位置，再交给确定性分层布局与语义图元渲染，输出 SVG/PDF/PNG，并按运行时可读的 output_contract 生成 result.json；同时支持对已有 SVG 做对象级保真编辑并回渲染预览。适用于通路图/机制图绘制、图稿科学性自查、把实验数据编码到图元、以及修复已有矢量图稿的标签与关系类型。
---

# BioPath-Skill（V3.0.0）

面向生物机制图与通路图的端到端 Skill。核心约束：**图上的每个实体与关系都必须绑定到材料中可定位、可复核的原文证据**；语义判断由运行时 Agent 完成，脚本负责核对证据、计算布局、渲染与验收，检查不过关就不出图或降级出图并显式报告。

## V3.0.0 独立交付自检与标签编辑修复

- **证据二次核验**：`selfcheck.py` 从 `case.json` 所在目录重读材料（Markdown/TXT/JSON 直接读；PDF 用 `pdftotext`），逐条核对 `content_map.sources` 的引文是否真实出现在所声明文件中（空白归一化），并检查实体/关系引用的 evidence id 是否都在 `sources` 中（`D039` 悬空、`D042` 引文不存在、`D041` 来源缺失、`D043` 无法读取）。
- **交付完整性**：`success` 状态必须同时存在 SVG/PNG/PDF（`D036–D038`）；SVG 重复 id（`D033`）、外部 href/use 引用（`D034`）、`<script>`（`D035`）、`data:image` 背景（`D019`）均被检出；编辑交付在 `success` 时必须有非空 `edit_operations`（`D044`），`editcase` 也会自动写 `delivery_selfcheck.json`。
- **标签组保真编辑修复**：渲染器把标签输出为 `<g id="label:X"><text>…</text></g>`；`set_text` 现在能定位 id 组内的 `<text>`/`<tspan>`，对没有可见文本的目标明确报错而不是写入 `<g>`；`target_text` 可解析标签组；差异审计按“自身拥有的文本”归因，正确记录 `label:X` 变化而不误报外层组。
- **Skill 包审计**：`biopath.py audit-skill --dir <skill-dir>` 检查 frontmatter、UTF-8、≤50 文件、≤500 KB/文件、≤2 MB、禁止符号链接/缓存、Python 语法（`S001–S010`）。

## V2.0.0 独立交付自检（新增）

- 新增 `scripts/selfcheck.py` 与 `biopath.py selfcheck --out <dir> [--case case.json]`：只依赖标准库，重新从磁盘读取 `result.json` 与全部产物，独立于写入路径完成复核。
- 检查内容：7 个官方字段是否齐全、`case_id` 与 `case.json` 一致、产物路径不逃逸输出目录且存在/非空/非符号链接、SVG 为合法 XML 且含可编辑 `<text>`、不得嵌入 `<image>` 位图、PNG 签名与 IHDR 尺寸、PDF 头尾、`content_map` 关系端点闭合、SVG 语义 id 与 content_map 一致、声明字节数与实际一致、状态与 `run_status.json` 一致。
- `run` 结束后自动写出 `delivery_selfcheck.json`；存在 P0 时 `passed=false`。可直接用于提交前独立验收，也可作为反例回归测试入口。

## V1.3.0 科研正确性与交付强化（P0 修复）

- **关系证据支持性与方向**：除引文逐字命中与定位外，脚本检查引文是否提到关系两个端点、是否以主动/被动语态支持当前方向（`M013` 方向反转 P0、`M014` 引文未提端点需原生 Agent 复核、`M020` 引文条件未被关系携带）。原生 Agent 必须重读真实材料并在 `semantic_review.relation_reviews` 逐条记录支持命题、定位、方向、条件、明确性与复核结果。
- **case_id 权威绑定**：`case.json` 的 `case_id` 不可被模型覆盖（`M015` P0）；最终 `result.json`、`run_status` 与合同复核都引用原始 case_id。
- **任务要求台账**：`requirement_report.json` 记录 `requirement_id / text / source / locator / required / checked_by / status / verification / detail`；未知要求为 `UNVERIFIED` 并需要原生 Agent 检查产物，绝不默认 PASS。
- **路径与合同**：`type=path`、`format=path|file|filepath` 与官方字段内的 SVG/PNG/PDF 引用统一做输出目录内规范化检查（`C007` 逃逸、`C003` 不存在、`C008` 非普通文件、`C009` 空文件）。
- **匿名对象保真编辑**：XML 全树比较，包含无 id 对象的几何/文本/样式/transform 变化（`anonymous_changes`），未授权变化进入 `non_target_changes` 并使状态降为 `partial`；编辑异常统一写出 `result.json`，多步编辑保留已成功步骤并报告 `partial` 或 `failed`。
- **真实数据溯源**：数据映射必须指向真实存在的 CSV/TSV/JSON 等数据文件与行列/记录定位（`M016` P0、`S216` P0 未验证来源、`S217` 缺失值不得带数值）；缺失值不得当作 0。

## 运行时必须先读全文的输入

- **`artifacts/figure-workorder.json`**：运行时 Agent 必须阅读该 workorder 全文，而不只是脚本已识别的字段（`output_contract`、`requirements`、`edit_operations` 等只是程序合并的已知键；其余命题、编号、条件与措辞同样约束出图与 `result.json`）。若文件不存在，才按 case 材料执行。
- `task.md`：按原文执行格式、图例、实体与编辑要求。
- `materials`：实际文件（PDF 用实际 PDF，不依赖预抽取文本层）。

## 语义类别（必须分开，V1.2-RC2）

| 类别 | 含义 | Agent 模型写法 | 图面表现 |
|-|-|-|-|
| asserted | 原文明确断言 | 默认 | 实线图元 |
| conditional | 原文给出条件（under/in/when…） | `conditions` | 图元 + 条件写入图注“Conditions stated in the source” |
| hedged / uncertain | 原文含糊（may, suggest…） | `uncertain: true` 或 `modality: "hedged"` | 点线 + `?` |
| negated event | 原文明确说某事件不发生/被阻断 | `negated: true`，`effect: "negated"` | 虚线 + 红叉；图例 “stated not to occur (negated event)” |
| not required | 原文说某因子对某过程非必需（dispensable） | `type: "requirement"`, `effect/modality: "not_required"` | 点线 + 空心圆 + “not required”；图例 “not required (dispensable; no causal claim)” |
| unknown | 原文未给出（方向、区室、结合位点等） | `unresolved` 或 `modality: "unknown"` | 不补造；写入 `exceptions`；关系不确定时点线 + `?` |
| unsupported | 原文不支持、只属推测或无依据 | `modality: "unsupported"` | **不画**；作为 `unsupported_claim` 写入未决项 |

**不得把“非必需”画成否定因果或抑制**；“Msn2 is not required for GPD1 induction” 属于 not required，不属于 negated event。`not in source` 这类措辞不再出现在图面：来源明确提出的命题不得标成“来源没有”。

## 复合物、募集与稳定化（V1.2-RC2）

- 复合物建模为 `type: "complex"` 的实体，用 `members` 列出成员 id；图面画复合物框并在框内列出成员。**不得把复合物层面的陈述改写成两个成员之间的直接关系**。
- 募集用 `type: "recruitment"`，方向为“募集者 → 被募集者”，可用 `note` 写明目的地；图元为带 `R` 徽标的箭头。
- 稳定化用 `type: "stabilization"`，方向为“稳定化因子 → 复合物”；图元为带 `S` 徽标的加粗箭头。原文未写明直接结合成员时，只连到复合物，并在 `unresolved` 记录“binding partner not stated”。

## 转运与区室（V1.2-RC2）

- 转运关系（`type: "transport"`）的目标应是**区室实体**（`type: "compartment"`）。
- 实体的 `compartment` 表示“图上画在哪个区室”。若原文只给出转运终点、未给出起点，分子实体不填 `compartment`（画在 “Compartment not specified” 带），只画指向区室的转运箭头；不得同时把分子画进目的区室再画一条到同一区室的箭头（`M012` 会提示）。
- 膜关联用 `membrane_association` 区分：`transmembrane`（实线框）与 `peripheral` / `associated` / `recruited`（虚线框，图例 “membrane-associated (dashed outline)”）。**被募集到质膜不等于跨膜蛋白**；缺少膜定位证据时会报 `S205`，膜关联会以 `S215`（P2）注明。

## 官方运行时约定（2026-12-15 从公开资源核对）

- 输入：`/input/case.json` 与 `task.md`；材料与 `artifacts/figure-workorder.json` 按案例提供，PDF 给实际 PDF（无预抽取答案层）。
- 工作与输出：在 `/app/work` 工作；最终结果与可编辑产物放 `/app/output`，包含 `result.json`。
- `result.json` 的官方 `output_contract` 字段（`interface-example` 原样）：`case_id`、`status`、`editable_source`、`export_artifact`、`content_map`、`compliance_checks`、`exceptions`。本 Skill 在 `case.json` 或 workorder 声明该列表时按名生成；同时兼容自描述的 `fields` / JSON-Schema-lite 合同。
- 预算：64 次模型请求、900 秒、每次响应 16384 tokens（含推理）。本 Skill 的 `--time-budget` 默认 900 秒，剩余不足 5 秒时保存模型与报告并标记 `partial`。
- 限制：Skill 文本资源 ≤50 个、单文件 ≤500 KB、合计 ≤2 MB、无符号链接；不调用外部模型 API，不使用预制答案。

| 官方字段 | 本 Skill 写入的内容 |
|-|-|
| `case_id` | 来自 `case.json` |
| `status` | 真实运行状态（`success` / `partial` / `failed`），与 `run_status.json` 和磁盘复核一致 |
| `editable_source` | SVG 源文件路径、格式、可编辑文本标志与图层名 |
| `export_artifact` | 实际回渲染的 PNG 与 PDF（路径、字节数、PNG dpi） |
| `content_map` | 实体、关系（含否定/条件/证据 id）、图例、数据映射、来源列表、编辑操作、workorder 摘要 |
| `compliance_checks` | 产物存在性、科学闸与图面闸计数、任务要求未满足项、合同最终状态 |
| `exceptions` | 未决项、未确定性记录、限制与 P0/P1 检查发现 |

## 何时使用

- 输入是机制描述（段落、要点、JSON 规格、PDF 片段），需要产出通路图/机制图的源文件与导出件。
- 需要把实验数据（如 log2FC）编码到节点颜色/尺寸，并让图例说明编码规则、单位、变换与缺失值。
- 已有 SVG 图稿需要改文字、改关系类型（激活↔抑制）而不重画整图。
- 需要交付前自查：字段是否齐全、方向是否与原文一致、否定陈述是否被画成肯定、修饰事件是否被误画成调控极性。

## 两种语义来源（必须分清）

| 模式 | 谁做语义判断 | 命令 | 记录方式 |
|-|-|-|-|
| Agent 语义模式（首选） | 运行时 Agent 读材料后写 `model.json` | `run --bioir model.json` | `semantic_review.mode="agent_model"`，每条证据 `reviewed="agent_reviewed"`，`run_status.gates` 记录引文核对结果 |
| 确定性回退 | 脚本内置从句级解析器 | `run`（不带 `--bioir`） | `semantic_review.mode="deterministic_fallback"`，证据 `reviewed="structure_only"` |

回退解析器只覆盖常见句式（主动、被动、否定、双分句、条件、中英文线索词），用于小输入、回归测试和给 Agent 起草。**不得把回退解析结果声称为 Agent 语义理解结果**；声明使用 Agent 模式却没有真实运行，应在报告中记为缺失而不是用回退结果冒充。

## 运行前提

- Python 3.10+；`matplotlib`、`numpy`（渲染）；`svglib` + `reportlab`（SVG→PDF 回渲染）；`pdftotext`/`pdftoppm`（PDF 读取与位图预览，poppler）。
- 中文字体：脚本依次探测 SimHei/微软雅黑/宋体/Noto CJK 等路径。找不到时不静默出乱码，而是用 ASCII 标识符渲染标签并在 `G110` 中报警（见 `references/failure-handling.md`）。
- 生成图不需要联网；Agent 语义模式由调用方（宿主 Agent）完成阅读与建模。

## 用法

```bash
# 1) 给 Agent 的材料清单与骨架（不是答案）
python scripts/biopath.py scaffold --case input/case.json --out work/draft-model.json

# 2) Agent 读完材料、写出 model.json 后，先核对证据
python scripts/biopath.py model-check --case input/case.json \
    --bioir work/model.json --out work/model-check.json

# 3) 用 Agent 的语义模型出图（首选）
python scripts/biopath.py run --case input/case.json --bioir work/model.json --out out/

# 4) 无 Agent 时用回退解析器（记录为 structure_only）
python scripts/biopath.py run --case input/case.json --out out/

# 5) 编辑已有 SVG：单次操作
python scripts/biopath.py edit --input fig.svg --out out_edit/ \
    --op set_relation --target rel:R01 --value inhibition

# 6) 按 case.json / task.md 编辑并产出与生成同样结构的 result.json
python scripts/biopath.py editcase --case input/edit_case.json --out out_edit/

# 7) 查看 SVG 里可编辑的对象（只读，不产出文件）
python scripts/biopath.py inspect --svg out/figure.svg

# 8) 独立交付自检（重读磁盘上的 result.json、产物与真实材料证据）
python scripts/biopath.py selfcheck --out out/ --case input/case.json

# 9) 审计 Skill 包资源约束与可加载性（≤50 文件 / ≤500KB / ≤2MB / 无符号链接）
python scripts/biopath.py audit-skill --dir .
```

容器式入口：`run` 不带 `--case` 时依次查找 `/input/case.json`、`./case.json`、`./input/case.json`；不带 `--out` 时使用 `/app/output`（存在时）或 `./out`。`scaffold` 未指定输出时写到 `/app/work/draft-model.json`（存在 `/app/work` 时）或 `./draft-model.json`。若运行时提供 `artifacts/figure-workorder.json`（相对 case 目录、`/input`、`/app/work`、当前目录），脚本会读取并记录到 `workorder_report.json`，把其中的 `output_contract`、`requirements`、`edit_operations`、`entity_hints` 合并到本次任务（不覆盖 case 已声明的同名字段）。

`case.json` 最小形态（`output_contract` 可以直接是官方字段名列表）：

```json
{
  "case_id": "demo-01",
  "title": "DNA damage response: ATM-TP53 axis",
  "materials": [{"path": "materials/notes.md", "required": true}],
  "entity_hints": [{"id": "ATM", "name": "ATM", "type": "protein"}],
  "output_contract": ["case_id", "status", "editable_source", "export_artifact",
                      "content_map", "compliance_checks", "exceptions"]
}
```

自描述合同仍然支持：`{"fields": {"case_id": {"type": "string"}, "figure_svg": {"type": "path"}}}` 或带 `properties` 的 JSON-Schema-lite（支持 `required`、`items`、`enum`、`pattern`、`additionalProperties:false`、`["string","null"]`，不支持的关键字会被显式列出而不是忽略）。

任务说明可以单独放在与 `case.json` 同目录的 `task.md`（或 case 里的 `task_file`）：脚本只抽取明确写出的要求——输出格式、必须出现在图例中的条目、必须包含的实体、以及“把 X 改为 Y”这类编辑指令，写进 `requirement_report.json` 并在状态中体现。

## Agent 语义模型的最小结构

```json
{
  "case_id": "demo-01",
  "semantic_review": {"by": "runtime agent", "status": "done",
                      "notes": "读了两遍材料；条件按原文保留", "unresolved": []},
  "entities": [{"id": "ATM", "name": "ATM", "type": "protein", "compartment": "nucleus",
                "evidence": [{"file": "materials/notes.md", "locator": "sentence 2",
                              "quote": "ATM is recruited to DNA damage sites."}]}],
  "interactions": [{"id": "R01", "src": "ATM", "tgt": "TP53", "type": "phosphorylation",
                    "conditions": ["after DNA damage"],
                    "evidence": [{"file": "materials/notes.md", "locator": "sentence 4",
                                  "quote": "ATM phosphorylates TP53 after DNA damage.",
                                  "conditions": ["after DNA damage"]}]}],
  "unresolved": []
}
```

核对规则（`model-check` 与 `run --bioir` 共用）：引文必须能在所声明的材料文件中逐字找到（忽略空白差异）；`p.N sentence M` / `sentence M` 定位必须落在对应页与句子上；端点必须是已声明实体；关系类型与实体类型必须在白名单内；否定关系不得同时带正/负极性；模型 `case_id` 必须与 `case.json` 一致；关系引文必须提到两个端点且不得与主动/被动方向相反；模型必须声明 `semantic_review.status`，并在 `semantic_review.relation_reviews` 记录逐条原生复核。数据映射必须引用真实数据文件（`M016`）。失败码：`M001`–`M020`，严重度见 `references/evidence-rules.md`。

## 输出

| 文件 | 含义 |
|-|-|
| `figure.svg` | 主交付矢量源文件，文本保持可编辑（`svg.fonttype=none`），每个图元带语义 `id`（`entity:`、`rel:`、`band:`、`label:`、`legend:`、`title`） |
| `figure.pdf` / `figure.png` | 矢量导出件（Type42 字体）与位图预览（默认 200 dpi） |
| `bioir.json` | 语义模型：实体、关系、证据定位、区室、条件、否定、数据映射、不确定性、未决项 |
| `material_report.json` | 材料读取情况、Agent 模型核对统计、缺失材料 |
| `requirement_report.json` | task.md / case 中明确要求的满足情况（格式、图例条目、实体、编辑） |
| `science_checks.json` | 科学闸问题清单（S2xx） |
| `contract_report.json` | 合同适配结果、**对磁盘上最终 `result.json` 的复核**、违规码、不支持的关键词 |
| `result.json` | 按运行时 `output_contract` 生成的交付结果（官方字段列表或自描述合同） |
| `workorder_report.json` | 是否发现 `artifacts/figure-workorder.json`、路径、键名、合并的字段与原文 |
| `run_status.json` | 总体状态、四类检查记录、计数、拓扑、耗时、预算、限制 |
| `edit_report.json`（编辑任务） | 对象级 diff、保真审计、before/after 回渲染、受限像素差 |

退出码：`0` 成功；`2` 部分成功（有 P0、材料部分缺失、合同不兼容或未满足任务要求）；`3` 失败（无内容可画、必需材料缺失、编辑无变化）；`4` 用法错误。

## 状态语义（V1.1 修正）

- `result.json` 的 `status` 是**实际运行状态**，由科学闸、图面闸、产物与任务要求决定；不会为了迁就合同枚举而改写。
- 合同只表达交付字段是否合规。合同无法表达实际状态（例如只允许 `partial`）时，`contract_report.status="contract_incompatible"` 并记录违规码 `C004`；`run_status.status` 降为 `partial`，`actual_run_status` 保留真实状态，`result_status_on_disk` 与磁盘文件一致。
- `contract_report.recheck.sha256_of_result` 与 `result_status_on_disk` 证明校验对象是最终写入磁盘的那份 JSON，而不是内存中的中间对象。

## 工作流程（六步）

1. **读材料**：`materials[].path` 支持 `.md/.txt/.json/.pdf/.svg`；`required` 缺省为真。PDF 用 `pdftotext -layout` 抽取并保留 `[p.N]` 页码标记。若存在 `task.md` 或 `artifacts/figure-workorder.json`，一并读取其要求、输出合同与编辑指令并写入 `requirement_report.json` / `workorder_report.json`。
2. **建语义模型**：Agent 读材料写 `model.json`（实体、关系、条件、否定、证据、未决项）；脚本核对引文与定位。回退模式下由从句级解析器生成，并明确标为 `structure_only`。
3. **证据绑定**：每条实体、关系、数据映射都带 `locator` 与原文 `quote`（`p.3 sentence 12` 或 `sentence 7`）；无法定位的陈述进入 `unresolved` 而不是变成关系。
4. **布局**：Tarjan 强连通分量 + 加权最长路径定列；区室为横向带（膜为双线带）；同列成员按邻接排序成行；长边走带间走廊分道，跨层长边先侧向出图再回折；列数超过 7 自动换行分面。
5. **渲染**：按实体类型选形状、按关系类型选图元（激活箭头、抑制横杠、结合圆点、修饰徽标 P/Ub/R、转运双线、不确定虚线与问号、否定虚线与红色叉号），图例**由实际画出的图元与数据映射反推生成**，包含颜色/尺寸刻度、单位、变换、样本、缺失值与显著性。
6. **四类检查**：结构（端点/类型/唯一性）、证据定位（引文核对）、Agent 语义复核状态、待人工/Agent 处理的未决项；加上科学闸（S2xx）、图面闸（G1xx）、合同闸（O2xx/C00x）统一汇总为 P0/P1/P2。有 P0 时执行一次受限修复（加宽列距）后重检，仍不过则 `partial` 并列出问题。

## 三条不可让渡的规则

1. **不得补写材料没有的步骤**。缺方向、缺中间分子时，宁可少画一条边并报告，也不连通。
2. **修饰不等于调控**。磷酸化/泛素化/结合只画修饰或结合图元，不自动变成激活或抑制箭头。
3. **否定与不确定必须按原文**。原文说“不发生”就画否定图元（虚线 + 叉号），不能画成激活或抑制；原文含糊才标 uncertain，并保留原句。

## 目录

```
scripts/        可执行实现（bioir / semantics / agent_model / extract / layout / render / validate / contract_adapter / edit / biopath）
references/     语义规则、证据规则、绘图规则、运行时合同、故障处理
examples/       最小输入与最小示例说明（示例数据，非任何官方案例结果）
```

## 已知限制

- 回退解析器基于线索词与从句切分，不做完整句法分析；嵌套从句、跨句指代、否定范围仍可能漏抽或误抽，正式交付应使用 Agent 语义模式并逐条核对。
- 未加提示且不呈标识符形态的实体名（如全小写普通词、未知连字符复合名）可能被回退解析器丢弃；这类材料应提供 `entity_hints` 或改用 Agent 语义模型。
- 布局是确定性启发式：同一强连通分量内仅由结合边相连的节点会竖直堆叠，可能留下横向空白；13 节点以上密集图的跨层连线仍可能拥挤（记为 P1/G102）。
- SVG 保真编辑处理文本、关系类型（端点图元按轴切线重算）与样式；不改变节点几何与层级结构。
- 未实现 SBGN/SBML 合规导出；图元词汇为 SBGN 启发的自定义集合。

维护与版本记录见 `README.md`。
