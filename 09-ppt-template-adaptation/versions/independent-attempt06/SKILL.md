---
name: acadtemplate
description: 把学术材料套用真实 PPT 模板生成可编辑幻灯片，或把已有 PPT 迁移到指定模板。当任务给出一个 .pptx/.potx 模板与一份材料（论文 PDF、图片、旧 PPT、写作提纲），要求产出保持原生图表与表格、保留母版装饰、并通过真实渲染检查的幻灯片时使用。仅需润色文字、设计配色或排版建议时不使用本 Skill。
---

# AcadTemplate V2.2

把「模板」当作基座文件，而不是外观参考图。输出幻灯片直接指向模板自己的版式（layout），
因此母版、版式、主题的继承关系由 PowerPoint 负责，而不是由脚本模拟。

## 何时使用

使用：

- 输入包含一个真实模板文件（`.pptx` / `.potx`），以及要表达的学术材料（PDF、图片、旧 PPT、提纲）。
- 要求产出物可继续编辑：文字能改、表格能改、图表连着数据、图片不变形。
- 要求保留模板的页脚、标识、配色、字体体系。

不使用：

- 只要文字润色、提纲撰写、配色建议（用写作或设计类技能）。
- 只想要一张示意图或封面图片（用图像生成）。
- 输入没有模板文件，也没有明确要求套用某个模板。

## 运行契约

运行时路径（Harbor 环境）：

| 用途 | 路径 |
| --- | --- |
| 本文件 | `/app/submission/SKILL.md` |
| 脚本与规则 | 与本文件同目录的 `scripts/`、`rules/`、`references/` |
| 输入 | `/input/case.json`、`/input/task.md` 及其它材料 |
| 工作目录 | `/app/work` |
| 输出目录 | `/app/output` |
| 结果文件 | `/app/output/result.json` |

`environment/resources.yaml` 与本 Skill 附带的接口清单在多数环境下不可读。**不得编造**其中的字段名、
字段类型或取值；只能依据 `case.json` 实际出现的 `output_contract` 生成结果（见下文「合同适配」）。

## 官方 Agent 执行步骤（必须遵守）

1. **先读任务再动手。** 打开 `/input/task.md` 与 `/input/case.json`：读取页数、顺序、语言、听众、时长、
   必须保留项与 `output_contract`。`task.md` 里对文件角色的文字说明与 `case.json` 的 `template*`/`source*`
   字段同等有效；只要任务文本能唯一确定哪个文件是模板、哪个是源稿，就按它执行，不要因文件名陌生而停下。
2. **盘点材料。** 运行 `scripts/inspect_inputs.py --task /input/task.md`，确认 `roles.template`、`roles.source`
   与 `roles.ambiguities`。只有文本与字段都无法消除歧义时才报告歧义并停止。
3. **需要提纲时先写计划。** 生成模式下由 Agent 依据材料写出 `plan.json`（每页的 `title`、`role`、
   `bullets`、`figures` 相对路径）以及需要的事实表 `facts.json`（每条 claim 的定位与必须出现的数值），
   再调用 `run.py --plan plan.json --facts facts.json`。不要把计划写死在脚本里。
4. **记录来源映射。** 页面上的每条事实、每张图都应能追溯到具体材料文件、章节或数据；`evidence_map.json`
   与 `result.json.evidence` 会记录每页的 `claim`（页标题）、`layout_name`、`materials`、`facts`、`source_part`、
   `source_title`、`source_excerpt`、`objects`（递归包含 group 内的表格/图表/图片）与 `numbers_checked`。
5. **执行并检查产物。** 读取 `result.json` 的 `status`、`contract_mapping.json` 的 `valid`/`violations`
   与 `render_report.json`；`complete` 才表示结构、内容保真、渲染与合同全部通过。`partial` 必须连同
   `uncertainty` 一起汇报；`failed` 表示没有可用成品，不得把 `deck` 字段当成已交付文件。
6. **在预算内工作。** 所有步骤共享 900 s 预算；脚本会把剩余时间传给渲染与转换子进程，并提前保存阶段产物。
   接近上限时保留已通过校验的成品，不为了跑完整流程而丢弃它。

## 三条不可违反的规则

1. **不伪造产物。** 没有渲染出来就不写 `previews`；没有跑通就不写 `status: complete`。
   预览图必须来自本机或运行环境真实执行的渲染命令。
2. **不改写事实。** 源材料的数字、单位、限定语、不利结果原样保留。文字放不下时缩小字号或报告溢出，
   不删句、不改数、不把「约」改写成确定值。
3. **不臆造合同。** `result.json` 的字段由 `case.json` 的 `output_contract` 决定。合同缺失时输出内部结构，
   并在 `_contract.source` 标注 `absent`，不得声称符合官方 schema。

## 工作流

### 1. 识别输入（`scripts/inspect_inputs.py`、`scripts/constraints.py`）

先读 `case.json` 的角色与约束字段：`template` / `template_hint` / `target_template` 指定模板，
`source_deck` / `source` 指定源稿，`slide_count` / `fixed_pages` 指定硬页数，`language`、`audience`、
`duration_minutes`、`must_keep`、`must_not_change` 一并写入 `task_constraints.json`，供后续阶段共用。

页数约束按语义区分 `exact`（固定/恰好 n 页）、`maximum`（不超过/最多 n 页）、`minimum`（至少 n 页）、
`range`（m–n 页）与 `preferred`（建议/约 n 页），统一写入 `task_constraints.json` 的 `page_rule`，
并在整册计划与成品页数上分别检查；只有 `exact` 禁止其他页数，`maximum` 仅在超出上限时报告冲突。

**显式角色优先于文件名与目录顺序。** 没有显式说明时按文件内容判定：zip 内 `[Content_Types].xml`
决定 pptx/potx/ppsx；`%PDF` 判 PDF；魔数判图片格式。`.potx` 恒为模板；唯一一个 `.pptx` 且无源稿时视为模板。
**两个 `.pptx` 且没有角色说明时不做猜测**，写入 `roles.ambiguities` 并以 `status: failed` 返回，等待澄清。

拒绝符号链接与越界路径，检查压缩包成员名是否含 `..` 或绝对路径。

### 2. 读取模板（`scripts/template_profile.py`）

遍历 presentation → master → layout → theme 的关系链，记录每个版式的占位符（类型、角色、idx、几何、
是否竖排文字）、内容区、母版固定装饰（页脚、标识）、主题字体。**不按文件名猜版式**，
版式角色来自占位符类型与版式名。

### 3. 读取内容（`scripts/content_manifest.py`）

逐页记录标题、段落（含层级）、表格（行列与单元格）、图表（系列、分类、数值、内嵌工作簿）、
图片（像素尺寸、纵横比）、组合形状（递归）、备注页。图片关系指向缺失部件时标记，不静默丢弃。

### 4. 选择版式（`scripts/layout_match.py`）

先用硬约束（页数、顺序、必须保留的版式），再对每个候选版式计算可复核的分数：

$$J = w_s S_{\text{role}} + w_c C_{\text{ph}} + w_v V_{\text{space}} + w_t T_{\text{style}} - \lambda_o O_{\text{overflow}} - \lambda_d D_{\text{distort}}$$

- `S_role`：版式角色与页面角色的一致度；
- `C_ph`：所需占位符（标题、正文、图片）的覆盖度；
- `V_space`：内容块与占位符面积比落在 `[0.45, 1.05]` 区间内的程度；多栏版式按列分别计算，
  避免用一个外包框掩盖两栏版式的优势；
- `O_overflow`：正文放进**实际承载文字的占位符**（不是整个内容区）后的溢出比；
- 竖排文字（`vert="eaVert"`）的版式直接降权，不能承载横排正文。

权重与阈值在 `rules/layout_policy.json`，每个候选的分数与各项取值写入 `layout_plan.json`，可重算、可审计。

### 5. 生成（`scripts/build_deck.py`）

以模板为基座，逐页：建 slide 部件、挂到真正的 layout、写占位符（**省略 `a:xfrm`** 以继承位置与样式）、
迁移原生对象（文本、表格、图表连同内嵌 xlsx、图片、备注），重映射关系 ID，按目标内容区映射几何。

源形状按 `cNvPr@id` 定位，仅在没有 id 时才退回按名字匹配，且同名形状按出现顺序依次消费，不会互相覆盖。
所选版式缺少副标题或正文占位符时，改用可编辑文本框承载原文（记入 `migration_manifest.json` 的
`textbox_fallback`），不删文字。每个源形状都在 `migration_manifest.json` 中有一条去向记录：
`title_placeholder` / `subtitle_placeholder` / `body_placeholder` / `textbox_fallback` /
`copied_native` / `copied_caption` / `picture_placeholder` / `dropped:<原因>`。

约束：

- 图片等比缩放，纵横比偏差超过 3% 视为缺陷；
- 图表必须保留 `c:numCache` 数值与内嵌工作簿，否则降级为「报告缺失」而不是画一张假图；
- 源形状指向的媒体字节缺失时，记为 `dropped:source_media_missing` 并写入 `uncertainty`；
- 模板缺 notesMaster 时，从源文件借用；源文件也没有时合成一个最小可用的 notesMaster。

### 6. 校验（`scripts/validate_deck.py`）

三层，分别报告，任一层失败都使整体 `status` 不为 `complete`：

- **结构层**：zip 完整性、重名部件、关系目标存在性、`r:id` 可解析、内容类型覆盖、slide→layout→master→theme 链、
  占位符与版式匹配、图表数值与工作簿、图片纵横比、隐藏对象；
- **内容保真层**：以源稿清单为基准逐页比对成品——按完整句子（不取固定长度前缀）比对正文、标题与备注，
  丢失带否定词、统计显著性或限定语的句子单独记 `qualifier_lost`；表格按稳定索引逐单元格比对行列坐标，
  并核对重复值计数，未经映射的转置记 `table_transposed_unmapped`、坐标错位记 `table_layout_mismatch`、
  重数变化记 `table_value_count_changed`；图表逐系列比对名称、分类与数值，并核对内嵌工作簿哈希
  （`chart_data_changed` / `chart_workbook_lost` / `chart_workbook_changed`）；图片按字节哈希，
  缺失记 `picture_lost`、备注记 `notes_lost` / `notes_tail_lost`。组合形状（group）内部的文本、表格、图表和图片
  递归纳入上述比对（`_iter_shapes`），不再只检查顶层形状。
- **页级数值层**：对每页计划标题与正文中出现的数值/单位记号逐页核对是否仍出现在同一输出页（`planned_number_check`），
  缺失即记入 `uncertainty` 并把状态降为 `partial`。
- **事实层**：给定事实表时，逐条检查数字是否出现在成品中。

事实层通过**不**代表科学结论正确；结构层通过也不算通过，必须同时内容保真通过。

### 7. 渲染（`scripts/render_check.py`）

按顺序探测渲染后端并记录每次尝试：`office-renderer` → `soffice`/`libreoffice` → Windows PowerPoint COM。
全部不可用即 `BLOCKED`，不生成预览图；PPTX 不存在时立即返回 `failed`。成功后导出 PDF、栅格化为 PNG，
并逐页抽取文本、统计字体，用于发现空白页、页数与预览不一致。

每轮构建使用独立目录 `render/attempt<N>/`，`result.json` 的 `pdf` 与 `previews` 只指向最终交付那一轮的
产物；`render_report.json` 记录 `deck_sha256`，与交付 PPTX 的哈希比对，不一致即标记
`binding_mismatch` 并使状态降为 `partial`。

### 8. 修复（最多两轮）

只针对可修复的溢出：把 `normAutofit` 的 `fontScale` 写入超限页的正文占位符，重建后重新校验、重新渲染。
单页需要 2.5 倍以上面积时，不再硬压字号：保留原文并写入 `uncertainty`，交由作者删改。

### 9. 合同适配（`scripts/contract_adapter.py`）

从 `case.json` 中深度优先查找 `output_contract`，判定三种形态并分别映射：

- `json_schema`（含 `properties`/`required`）；
- `instance_template`（样例对象，叶子值为占位）；
- `field_list`（`[{name,type,required}]`）。

映射按**字段语义**（`deck`/`pdf`/`previews`/`evidence`/`status`/`uncertainty`/`change_log`/`case_id`）进行，
不按顺序硬套。未识别的必填字段记入 `contract_mapping.json` 的 `missing`，不编造值。

1. 映射完成后对 `json_schema`、`field_list` 做类型、枚举、必填、嵌套对象、数组元素与
`additionalProperties: false` 校验；对 `instance_template` 校验每个叶子值的 JSON 类型（含 `page_count` 等页数语义）。
违规写入 `contract_mapping.json` 的 `violations`。合同有效性 `valid` 由 `missing`、`unmapped`、`violations`
以及合同引用的实际文件是否存在共同决定；`valid=false` 时状态降为 `partial`。
`case_id` 是本赛题必填字段：即使合同未声明也会写入并在 `injected` 中记录；若严格 schema 禁止额外字段，
该冲突写入 `conflicts`，不会静默忽略。

## 入口

```bash
python scripts/run.py --case /input/case.json --input-dir /input \
    --out /app/output --work /app/work --budget 900
```

生成模式（无源 PPT，按提纲与图片新建）追加 `--plan plan.json --mode generate`；
有事实表时追加 `--facts facts.json`。单步调试可分别调用 `scripts/*.py` 的 CLI。

产出：`result.json`、`adapted.pptx`、`render/attempt<N>/rendered.pdf`、`render/attempt<N>/previews/*.png`，
以及 `template_profile.json`、`content_manifest.json`、`layout_plan.json`、`task_constraints.json`、
`migration_manifest.json`、`fidelity_report.json`、`render_report.json`、`change_log.json`、
`evidence_map.json`、`discovery.json`、`contract_mapping.json`。

完整调用顺序（异常时的处理也在其中）：

1. `inspect_inputs.py --input-dir /input --case /input/case.json --out discovery.json`，读 `roles` 与
   `roles.ambiguities`：有歧义先停下来报告，不要自己指定模板。
2. `template_profile.py` 读模板；`content_manifest.py` 读源稿或材料。
3. `run.py` 完成选版式、构建、校验、渲染、合同映射；退出码 0 表示有可用产物（`complete` 或 `partial`），
   2 表示缺模板/缺计划/角色歧义。
4. 读 `result.json` 的 `status` 与 `uncertainty`：`partial` 时必须把 `uncertainty` 原样告知用户，
   不得改写成「已完成」。需要核对时看 `fidelity_report.json`、`migration_manifest.json`、`render_report.json`。

## 预算

单例 900 s、64 次模型请求、单次 16384 tokens（含推理）。时间按阶段计时写入 `metrics.stage_seconds`；
接近上限时优先保留已完成的构建与校验结果，渲染放最后。

## 已知边界

- 多母版模板：本版本可解析，但 PowerPoint 对拼接出的第二母版结构可能判定文件损坏，故默认只在主母版内选版式。
- 只支持 OOXML；`.ppt` 等二进制格式需先转换。
- 依赖 PowerPoint 或 LibreOffice 才能出预览；纯容器环境无渲染后端时输出 `BLOCKED`。
- 版式评分是启发式，最终排版仍需作者目检一次（`render/attempt<N>/previews/`）。
- 高密度页面若确实超出可用面积，保留原文并报告 `partial`，不通过删减科学内容换取 `complete`。
