---
name: paper2deck
description: 把一篇论文（PDF）转成可编辑的学术汇报 PPTX，并在给定模板、页数预算和输出契约下自检交付。当任务要求"论文转 PPT / 学术汇报 / Paper2Deck / 生成 slides 并给出 evidence 与 result.json"时使用；单纯润色已有讲稿、写论文综述、或只做图片排版时不使用。
---

# Paper2Deck

把论文转换成学术汇报，难点不在排版，而在三件事：幻灯片上的每句话能否落到原文位置；在页数与模板约束下取舍哪些证据；成品是否经得起真实渲染检查。本技能用"论点—证据—幻灯片"三层模型、证据与模板联合规划、以及科学性与版式双重校验闭环来处理这三点。

## 适用与不适用

适用：给定一篇或多篇 PDF、可选模板、页数与受众约束，要求产出 PPTX 及 result.json。

不适用：只需阅读论文做摘要（用普通阅读流程）；只需美化已有 PPT（模板已定、内容已定）；需要编造实验数据或未发表结论的场合（本技能明确拒绝）。

## 核心模型

### 三层绑定

- 证据层：从 PDF 抽出的带位置记录（页码、栏、章节、原文摘录、数值与单位、图表标签）。由 `scripts/extract_paper.py` 生成 `evidence_index.json`。
- 论点层：一句可判断真假的陈述，必须引用至少一个 evidence_id，并标注 own / other / limitation。
- 幻灯片层：一张幻灯片承载 1–3 个论点，每个论点在备注中写出对应 evidence_id。

三层缺一层即视为未完成：没有证据的论点不上屏；没有论点承载的幻灯片不建；没有 evidence_id 的备注不算溯源。

### 联合规划

规划不是先写内容再套模板，而是同时对两个约束求解：

- 证据约束：该页论点必须来自已抽取证据，数值与单位逐字一致，限定条件随结论同行。
- 模板约束：可用版式、占位符几何、页数上限、锁定元素决定一张幻灯片能承载多少信息。

当两者冲突时（例如模板只有单栏正文但该页要放图），优先用模板中真实存在的双栏版式；模板没有时用原生文本框+图片，并在 `layout_validation.json` 中记录该退化。

### 多重校验闭环

1. 科学性校验：`scripts/validate_evidence.py` 不再把"evidence_id 存在"当作支持。每条论点必须带 `semantic_review`（supported / partial / not_supported / unverifiable，附原文引句），复核记录必须通过 `reviewed_claim_sha256` 与 `reviewed_evidence_ids` 绑定到当前论点文本、证据 ID 集合和 limitations；论点、证据或限定条件任一变化都会判 `semantic_review_stale` 并重新审核。数值论点必须带 `bindings`（数值、单位、证据、对象/实验组锚点），表格论点用 `table_rows` + `table_columns` 逐格对应，派生指标用 `derived` 复算。单位错误、实验组互换、无关证据绑定、not_supported / unverifiable 都是 P0 失败；partial 单独进入 uncertainty 并使整体 status=partial，不自动算通过。
2. 版式校验：`scripts/validate_deck.py` 检查占位符继承、越界、文本溢出估计、图文重叠、图片纵横比、表格压入页脚条、备注关系完整性以及孤立备注部件。
3. 成品反向核验：`scripts/validate_pptx_content.py` 从最终 PPTX 读回标题、正文、备注，并解析原生表格的真实行列单元格与通过 slide rels 定位到的 chart XML 系列/类别/数值。每个数值+单位必须在**该页关联证据**中（无关联证据直接 P0，不退回全局集合）；表格单元格必须与 `table_rows` 同格值一致（交换实验组、单位或数据行都会报 `table_cell_mismatch`）；图表必须与 `chart_series` 的系列名、类别与数值一致，否则报 `pptx_chart_series_mismatch`。只改 PPTX 不改 claims 会被检出。
4. 最终页完整性审计：`scripts/validate_integrity.py` 直接读取最终 PPTX 与原生表格，检查每个数字+单位是否由同一页映射的 claim（text / binding / table_rows / derived）支撑；`scope_terms` 声明的样本、温度、气氛等条件是否仍显示在页面上；幻灯片新增的因果或他人工作措辞是否出现在已复核 claim 中；同一 `metric_key`、单位与 `condition_key` 的数值是否跨页一致。任一 P0 使 compose 的 status 降为 partial，不返回 success。保留的起始稿未映射页不按新写内容改写。
5. 图片溯源核验：`scripts/validate_figure_integrity.py` 对证据索引中的原图裁剪计算 SHA-256，再读取最终 PPTX 的 slide rels 与媒体部件。带图证据的页面上，每个嵌入图片必须匹配来源原图且属于该页 claim 关联的图号；页面引用 Figure N 时，嵌入图片也必须是 Figure N。换图、把 Figure 2 放上 Figure 1 的页面或插入无关图片都会报 P0，模板装饰图在无图证据页不误报。
6. 真实渲染：`scripts/render_deck.py` 产出 PDF 与逐页 PNG，页数与幻灯片数必须一致；渲染失败即视为未完成，不得用"应该能打开"代替。
7. 演讲规划：`plan.json` 每页可写 `speaking_seconds`、`audience_level`、`core_message`、`explanation`、`transition`、`key_terms`、`uncertainty`；`build_deck.py` 将其写入演讲备注并在 `build_manifest.json` 记录总时长与目标时长是否匹配。`timing_ok=false` 时 compose 强制把结果降为 partial。

修复循环最多两轮。两轮后仍有 P0 问题，交付时把问题写入 result.json 的 uncertainty，而不是隐藏。

## 执行步骤

1. **读取真实契约**。`scripts/discover_case.py` 遍历 case.json，记录每个概念实际所在路径，解析输入文件与 output_contract。名为 `outputs` 的文件列表或嵌套同名对象不会被当作真实契约，只有对象型合同按字段名与位置评分选取；`template` 与 `starting_deck` 分开识别。契约缺失就记录为缺失，不要套用假设的字段名。
2. **记录运行能力**。`scripts/discover_runtime.py` 把官方声明、本机实测、仅开发机可用、未验证四类分开写进 `capabilities.json`。
3. **抽取证据**。对每个 PDF 运行 `scripts/extract_paper.py`，得到文本证据、图表标题、数值与单位、限定语句、图像裁剪。扫描版 PDF 无文本层时明确报告降级，不要假装抽到了。
4. **分析模板**。`scripts/inspect_template.py` 记录尺寸、版式、占位符几何、主题、母版形状、已有幻灯片、锁定元素。
5. **写规划**。以 `references/slide-plan-schema.md` 与 `references/claims-schema.md` 的字段写 `plan.json` 与 `claims.json`；逐条读原文后填写 `bindings`、`semantic_review`，不把 evidence_id 存在当作支持。页数与结构按 `references/planning-rules.md`。
6. **生成 PPTX**。`scripts/build_deck.py` 在真实模板上新建或编辑幻灯片，写入标题、正文、原生表格（表头底纹、单元格垂直居中与安全边距）、图片、演讲备注；表格行高按字号估算并避开模板页脚条；`speaking_seconds` 等结构化讲稿字段写入备注。
7. **渲染**。`scripts/render_deck.py` 优先 LibreOffice，其次 Windows PowerPoint COM，并如实记录用的是哪一个。
8. **五道校验与成品核验**。运行 `scripts/validate_deck.py`、`scripts/validate_evidence.py`、`scripts/validate_pptx_content.py`、`scripts/validate_integrity.py` 与 `scripts/validate_figure_integrity.py`；按 `references/repair-loop.md` 处理问题。需要反复出现的指标时，在 bindings 写 `metric_key` 与可选的 `condition_key`；需要锁定限定条件时，在 claim 写 `scope_terms`，这些条件必须留在页面上而不是只写进备注。
9. **收尾**。`scripts/finalize_result.py` 按真实契约组装 result.json，校验字段与数组元素类型、拒绝路径逃逸；`paper2deck.py finalize --output-dir` 可把最终 deck.pptx/deck.pdf/result.json 复制到合同指定输出目录，中间文件留在 work 目录；契约缺失时输出 `status=partial` 并以非零退出，不谎报成功。审计细节写入独立的 `result.audit.json`，不污染 result.json。

一次完整流程可用 `scripts/paper2deck.py run` 串起，整体 deadline 传给每个长耗时子进程；超时或任一阶段非零都会保留已产出文件并以非零退出。

## 硬性约束

- 不编造数据、图表、引文与实验结果。原文没有的数值绝不上屏。
- 结论必须带限定条件（温度、气氛、样本量、测量方法）；限定条件不是可删的修饰。
- 他人结果与本文结果分开标注；转述文献时写明来源。
- 幻灯片优先使用模板真实占位符，其次原生文本框与原生表格；不用整页位图冒充幻灯片。
- 每页写演讲备注，备注含 evidence_id 与"不要说什么"的边界提示。
- 图表只从原文裁剪，保留原始坐标轴与单位；不重绘、不美化成不存在的数据。图号、图注与页面嵌入图片必须同源；发现错图时回到证据索引重取裁剪图，不要只改文字图号。
- 交付前必须有一次真实渲染与页数一致性检查。

## 失败处理

- PDF 无文本层：报告 `text_layer: absent`，改用渲染+OCR 路径；OCR 不可用时交付图像页并标注证据不可逐字核验。`extract_paper.py` 对无文本层返回退出码 3、`status=no_text_layer`；对加密或损坏 PDF 返回退出码 2、`status=extraction_failed`，两种情况都会写出结构化 evidence_index。
- 模板损坏或被加密：回退到内置空白母版，并在 changes 中记录。
- 渲染器不可用：保留 PPTX，result.json 标记 `render_status: unavailable`，不得声称已渲染。
- 契约字段缺失或类型未知：写入 uncertainty，status 降为 partial；契约整体缺失时 finalize 以非零退出（退出码 1）。
- 契约含未知类型或不支持的 JSON Schema 结构（如 `oneOf`）：finalize 记录 `unknown_declared_type` / `unsupported_contract_structure` 并标记未验证，不返回 success；状态值遵守合同枚举（仅允许 success/failed 时返回 failed）；`additionalProperties: false` 时不强加 `changes` 等工程字段。
- 符号链接/重解析点：产物目录内指向目录外的文件一律拒绝读取。
- 渲染：每次使用独立临时目录与独立 LibreOffice 配置目录，旧 PDF/PNG 不复用；只结束本次启动的 PowerPoint 实例。

## 文件

- `scripts/deckio.py`：OOXML 读写核心，无第三方依赖。
- `scripts/paper2deck.py`：流水线入口（prepare/build/render/validate/compose/finalize）。
- `scripts/validate_pptx_content.py`：从最终 PPTX 反向核验数值、表格/图表值与备注关系。
- `scripts/validate_integrity.py`：最终页级数字绑定覆盖、`scope_terms` 条件保留、未复核因果/他人工作措辞、跨页同指标冲突。
- `scripts/validate_figure_integrity.py`：最终 PPTX 嵌入图片与原文图号/图证据来源的哈希级一致性。
- `scripts/*.py`：各阶段独立脚本，均可单跑，失败返回非零。
- `references/`：规划与校验细则。
- `assets/notesMaster.xml`：模板缺少备注母版时的兜底部件。
- `examples/minimal-example.md`：最小可跑示例与产物清单。
