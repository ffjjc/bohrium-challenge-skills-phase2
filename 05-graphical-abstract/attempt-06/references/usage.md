# 使用与方法说明

面向"拿到这个目录、想独立跑通并复核"的读者（人或 Agent）。

## 1. 依赖与安装

| 项 | 要求 | 缺失时 |
|-|-|-|
| Python | 3.10+ | 无法运行 |
| 第三方包 | 无必需项；`numpy` 可选（统计辅助） | 用纯 Python 路径 |
| `pdftotext` | 可选，PDF 取文 | PDF 材料标 `ocr_required` |
| 渲染后端 | cairosvg / rsvg-convert / inkscape / chromium 任一 | 只交 SVG，`status=partial` |
| 字体 | Arial/Helvetica 或 SimHei/雅黑/Noto CJK | V11 失败并记录回退字体 |

安装：

```bash
# 无第三方依赖；把整个目录放到任意位置即可
python -c "import sys; sys.path.insert(0,'scripts'); import sgab_core; print(sgab_core.VERSION)"
```

平台部署（Harbor 约定）：Skill 目录被安装到 `/skills/weekly-skill`，运行时读 `/input/case.json` 与 `/input/task.md`，写 `/app/work` 与 `/app/output`。脚本里的 `/app/...` 默认值只影响命令行省略参数的情况，路径全部可显式指定。

## 2. 输入

`case.json`：平台给定，本 Skill 不假设其字段名。`preflight.py` 做键名归一化后抽取：

| 概念 | 可识别键（示例） |
|-|-|
| 案例标识 | `case_id` / `caseId` / `id` / `case_no` |
| 材料 | `materials` / `inputs` / `files` / `sources`（字符串或对象数组） |
| 输出契约 | `output_contract` / `contract` / `outputs` / `deliverables` / `required_outputs` |
| 题面 | `task` / `instructions` / `prompt`（缺失时读 `task.md`） |
| 画布 | `canvas` / `size` / `figure_size` / `width`+`height` |
| 编辑目标 | `edit_target` / `source_figure` / `existing_figure` / `figure_svg` |

`task.md`：自然语言任务说明。与 `case.json` 冲突时，以更具体的输出契约为准，并在 `run_inputs.json` 记录冲突。

补充输入（Agent 产出，放在 `/app/work`）：

- `narrative_spec.json`：语义中间件，schema 见 `schemas/narrative_spec.schema.json`。
- `edit_spec.json`：编辑模式的修改清单，见 `references/editing_protocol.md`。

## 3. 输出

| 文件 | 位置 | 说明 |
|-|-|-|
| `graphical_abstract.svg` | `/app/output` | 分层可编辑源文件 |
| `graphical_abstract.png` | `/app/output` | 2× 预览 |
| `graphical_abstract.pdf` | `/app/output` | 单页打印 |
| `result.json` | `/app/output` | 含 `case_id` 与契约字段 |
| `scientific_narrative.json` | `/app/output` | 图面语义（问题/方法/结果/结论、实体、关系） |
| `evidence_map.json` | `/app/output` | 元素 → claim → 文件:定位 |
| `change_records.json` | `/app/output` | 仅编辑模式 |
| `run_log.json` / `validation_report.json` / `compression.json` / `export_report.json` | `/app/work` | 过程记录，供复核 |

`result.json` 关键字段：

```json
{
  "case_id": "…",
  "status": "completed | partial | failed",
  "summary": "一句话结论",
  "key_results": [{"claim_id": "…", "text": "…", "evidence": ["s1"], "status": "supported"}],
  "sources": [{"id": "s1", "file": "study.md", "locator": "L29", "verification_status": "verified"}],
  "uncertainty": [{"item": "claim_uncertainty", "claim_id": "c6", "detail": "…"}],
  "artifacts": [{"role": "svg", "name": "graphical_abstract.svg", "bytes": 12345, "sha256": "…"}],
  "validation": {"passed": 14, "failed": 0, "p0_failed": 0, "failed_checks": []},
  "contract_values": {"figure_svg": "figure.svg"},
  "contract_mapping": [{"field": "figure_svg", "action": "copied artifact to the contract filename"}],
  "contract_unresolved": []
}
```

`status` 判定：无 SVG → `failed`；有 SVG 但校验失败 / 缺产物 / 校验未运行 / 契约字段未解析 → `partial`；全过 → `completed`。`partial` 必须在 `validation`、`uncertainty` 或 `contract_unresolved` 中说明缺什么。

## 4. 参数

`run_pipeline.py`：

| 参数 | 默认 | 说明 |
|-|-|-|
| `--case` | `/input/case.json` | 案例输入 |
| `--task-md` | `/input/task.md` | 题面 |
| `--work` | `/app/work` | 中间件目录（会被写入，旧报告先清理） |
| `--out` | `/app/output` | 交付目录 |
| `--spec` | `/app/work/narrative_spec.json` | 语义 spec |
| `--edit-spec` | — | 编辑模式 |
| `--scale` | `2.0` | 导出倍率（仅影响栅格分辨率） |
| `--skip-export` | 关 | 只出 SVG（调试用） |

`export_artifacts.py`：`--svg --out --scale --png-name --pdf-name`，环境变量 `SGAB_RENDERERS` 限定后端顺序。

`validate_artifacts.py`：`--work --out --scale`，输出 V01–V18 与 `summary`（生成路径；编辑路径不调用）。

## 5. 方法与实现要点

1. **证据先行**：M3 逐条核对 excerpt 是否在材料定位处逐字出现、数字是否存在、因果是否有因果线索；不满足的 claim 不上图（详见 `references/scientific_semantics.md`）。
2. **容量约束**：M4 按角色分配 essential / caption / drop，并给出每面板字符容量告警（`references/narrative_compression.md`）。
3. **确定性版式**：M5 由内容选档位、算几何，id 由语义 id 派生；同输入两次运行 `scene.json` 完全一致。
4. **可编辑输出**：M7 直接序列化文本节点，不做轮廓化；`data-*` 属性携带 claim/measurement/relation 绑定。
5. **可核验导出**：M8 探测真实后端渲染，校验尺寸、页数与像素非空。
6. **自动校验**：V01–V18 覆盖解析、引用、越界、碰撞、字号、图表映射、证据闭合、导出有效性、字体、画布、条件保留、对比度、关系证据、箭头不穿越节点、几何与数据一致、压缩决策落地；M9b 的 `validate_evidence.check` 结果并入最终状态。编辑任务不跑这 18 项，只记录 `change_records`、几何同步与像素改动范围。
7. **契约适配**：M9 依据案例契约映射字段；契约里是文件名的复制产物，是字段说明的写入真实值；契约顶层字段落在根层级（扁平契约）或嵌套路径，`outputs` 为副本（见 `SKILL.md` §10）。

## 6. 限制

- 不生成照片级插图；图标是类别示意，不表达化学结构、比例或数量。
- 不做 OCR；扫描版 PDF 只能标注缺文本层。
- 单页单图；不支持多图拼版、动画、交互。
- 不做统计推断；不画误差棒与拟合线（材料未给时）。
- 图表类型限于柱状（分组/单组）与标签；折线、散点、热图需扩展 `layout_engine.draw_bar_chart`。
- 中文字体度量依赖本机字体；换机器可能触发回退并改变换行位置（`scene.json` 会不同，但结构一致）。
- 版式档位是四选一，不是自由布局；特殊构图需改 `resources/layout_profiles.json` 或新增档位。

## 7. 失败处理

见 `references/runtime_fallbacks.md` 的失败信号表。原则：**缺什么就报什么，能交什么就交什么**；不允许把"没跑"写成"通过"，不允许用旧报告冒充本次结果（`run_pipeline` 启动时删除旧报告，`finalize_result` 在无校验报告时强制 `partial`）。

## 8. 自查与复现

```bash
# 1) 端到端
python scripts/run_pipeline.py --case case.json --task-md task.md \
  --work work --out out --spec spec.json
# 2) 看校验
python -c "import json;d=json.load(open('work/validation_report.json'));print(d['summary'])"
# 3) 看证据闭合
python scripts/validate_evidence.py --evidence-map out/evidence_map.json \
  --scene work/scene.json --svg out/graphical_abstract.svg
# 4) 复现性：再跑一次，比较 scene.json 的 sha256
```

复现判据：两次运行的 `scene.json`、`graphical_abstract.svg` 字节一致（字体相同的机器上）；`validation_report.json` 的 `summary.failed` 相同。

## 9. 维护

- 版本号在 `scripts/sgab_core.py: VERSION`，改判定或版式必须同步升版本，并在提交说明里写变更理由。
- 调参入口：`resources/style_profiles.json`（颜色、字号、下限）、`resources/layout_profiles.json`（几何、档位阈值）、`resources/entity_lexicon.json`（类别兜底词表）。
- 新增校验项：在 `validate_artifacts.validate()` 追加 `_check("V15", …)`，同步更新 `SKILL.md` 与 `references/usage.md` 的编号表。
- 已知待办：折线/散点图、多页输出、OCR 接入。

## 10. 本版本的状态与边界

本版本在本地以合成材料完成开发与自测（见 `examples/`，其中标注了 synthetic），用于验证流水线、校验与导出链路；**未在组织方固定案例上运行过**，因此不作为正式提交成绩的依据。示例输出是示例，不是案例结果。R2 版官方资源刷新（2026-12-15）确认组织方未发布 `interface-example` 数据与 `execution-contract`，运行时仍以 `case.json`/`task.md` 实际内容为准。

## 11. 1.1.0-rc 变更记录

| 编号 | 变更 | 行为差别 |
|-|-|-|
| AUD-01 | claim↔原文一致性校验 | 数值、单位、数字所系对象、否定极性、升降方向任一不一致即拒绝绑定（`claim_source_mismatch`），不再只看关键词重合 |
| AUD-02 | 表格单元级核验 | 测量值必须落在 `source_locator` 声明的行与 `column`/表头单位上；值在文件中别处出现记 `value_not_in_declared_row`，不画柱 |
| AUD-03 | 关系证据 | 无定位证据的关系直接 `dropped`；因果声明无因果措辞时，仅当原文有相关措辞才降级为虚线相关，否则也 `dropped` |
| AUD-04 | 圆形半径 | 半径取自元素 `r`，不再读空 box 的 `w/2`；V17 拒绝 `r<=0.5` 的圆 |
| AUD-05 | 定量编辑同步几何 | `replace_value` 命中柱值标签时按 `data-baseline`/`data-px-per-unit` 重算 `y`/`height` 并同步 `data-bar-value`；不能重算时 `ok=false` |
| AUD-06/07 | 契约落位 | 新增 `result.outputs`：按契约嵌套结构复刻，按说明做类型转换，支持合法子路径复制，拒绝 `..`/绝对路径；有未解决字段时状态降为 `partial` |
| AUD-08 | 证据绑定 | 柱→测量（用测量自己的 `source_file`/`source_locator`）；箭头→关系+定位证据；实体→`entity_id`；不再让柱/箭头继承面板首条 claim 的来源 |
| AUD-09 | PDF 校验 | pypdf 解析页数/页面尺寸/文本；无 pypdf 时 `pdftoppm`+`pdftotext`；都没有则 `verified=false`，不判有效 |
| AUD-10 | 路径与旧产物 | 材料与编辑目标路径经 `safe_path` 限制在输入根内，`../`、根外绝对路径、越界链接一律 `path_refused`；启动时清理已知旧产物名并记 `removed_stale_outputs` |
| 加固 | lxml 缺失 / 全局预算 / 箭头避让 | 生成路径用标准库 XML 解析器审计，编辑路径返回 `lxml_missing`；`total_seconds` 预算到点跳过后续阶段并写 `budget_exhausted`；会穿越无关节点的关系箭头改为绕行曲线，V16 复核 |
| ECC | 按面板压缩 | 每面板保留首条受支持 claim，其余进图注行，条件进脚注且脚注高度自适应；V18 复核压缩决策与图面一致 |

最小示例见 `examples/minimal/`：一份输入、一条命令、一份示意输出（PNG/SVG）与预期 `result.json` 摘要。

## 12. 1.1.1 变更记录（最终提交候选）

| 编号 | 变更 | 行为差别 |
|-|-|-|
| FIN-01 | 契约字段原路径落位 | 扁平契约（顶层 `figure_svg` 等）现在写入 `result.json` 根层级；嵌套契约写入对应嵌套路径；`outputs`/`contract_values` 仅作副本。同名同义的流水线字段（`case_id/status/summary/sources/uncertainty/change_records/title`）保留流水线值；语义不同的元数据字段不覆盖，冲突列在 `contract_conflicts` |
| FIN-02 | 最终状态统一 | M9b 证据校验失败 → `result.json` 降为 `partial` 并写 `evidence_check_failed`（含问题清单）；预算耗尽同样经 `finalize_result.apply_update` 改写；顶层 `status`、`outputs`/`contract_values` 中每个 `status` 字段同步，不再出现顶层与契约字段互相矛盾 |
| FIN-03 | 多来源摘录联合判定 | 同一 claim 引用多个 passage（如结果段与摘要）时，`number_outside_cited_passage` 只在**所有**已绑定来源的摘录都没有该数字时才告警，且只告警一次；数字必须出现在至少一条已绑定摘录中 |
| FIN-04 | 文档更正 | 明确编辑路径不运行 V01–V18，`validation.note` 写明只跑了 change_records/几何同步/像素比对；lxml 仅为编辑分支依赖；V01–V14 表述统一为 V01–V18 |

## 13. 3.0.0 变更记录

- 版本号 `3.0.0`：内容自适应面板宽度（权重写入 `layout_report.panel_weights/panel_widths`）、编号阅读标记、细胞椭圆膜/核/细胞器与囊泡膜腔/cargo 图元、材料与颗粒图元分离；未改变证据门槛与状态词表。
- `2.1.0` 关系语义图例与编辑保护：
- 关系语义图例：仅为实际绘制且证据支持的关系生成，形状与线型同时编码语义，不依赖颜色；无关系时不占位。
- 编辑保护：`change_records.protected_scope` 给出排除请求目标与联动柱后的对象数和前后 SHA-256；`bar_geometry_consistency` 复核图内所有柱的 scale、基线与标签，不只复核被改对象。

## 14. 2.0.0 变更记录

- V2-01/02/03 柱状图统一数据坐标变换：零基线始终参与坐标范围；全零数据画零高度柱；负值柱从基线向下；kg 与 s 等不同量纲不得共用一条轴（NEG 阶段按单位量纲拒绝，绘图阶段抛出并记 `layout_report.chart_warnings`）。
- V2-04 单位校验比较完整量纲与指数：`L m-2 h-1` ≠ `L m-2 s-1`；列名写成 `flux_L_m2_h` 时允许无负号写法，但符号与绝对指数必须一致。
- V2-05/06/07 定位严格化：文本 `L<n>`/PDF `p<n>:L<m>` 越界或不存在返回 `locator_out_of_range`/`locator_invalid`；PDF 指定行时只核对该行；JSON Pointer 严格解析，路径不存在返回 `pointer_not_found`，不回退父节点或全文。
- V2-08 `sync_status_fields` 只同步总体状态（根 `status`、`report.status`、`outputs`/`contract_values` 中的总体状态），`sources[].status`、`artifacts.*.status`、`validation`、`edit`、`change_records` 保持各自事实。
- V2-09 契约字段只引用本次运行真实产出并复制的文件；输出目录中预先存在的旧同名文件视为未产出（`contract_unresolved`）。
- V2-10 `replace_value`/`replace_numbers` 的 `old`/`new` 写法在命中数值标签后同样联动柱几何、`data-bar-value` 与 `data-value`。
- 新增 `"chart": "line"` 面板（连续趋势图，同组相邻点连线，不插值、不拟合）。
- 版本号 `2.0.0`；`graphical_abstract_edited.svg` 的编辑路径仍不运行 V01–V18。
