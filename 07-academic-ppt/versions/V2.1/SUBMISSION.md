# 提交说明 — SciSlideGuard V2.1

作品名称：SciSlideGuard — Evidence-Grounded Academic Presentation Generation and Editing
中文名称：面向科学证据与模板约束的可验证学术 PPT 生成及保真编辑 Skill
赛题：Q07 / ppt-6ad93034 / ARMI:2611.000074v3

## 本目录是什么

`submission/` 是 Skill 本体，仅含 UTF-8 文本文件。评测方将该目录安装为
`/skills/weekly-skill`，对每个固定样例执行一次：

```bash
python scripts/run.py --case /input/case.json [--task-md /input/task.md] \
                      --work /app/work --out /app/output
```

输入为 `case.json`（材料路径、要求、编辑指令、输出契约）、可选 `task.md`、论文 PDF、数据表或
图表数据、图片、模板或待编辑演示稿。输出为 `result.json` 与 `presentation.pptx`、导出的 PDF、
逐页 PNG，以及供复核的 `slide-plan.json`、`evidence-map.json`、`validation-report.json`、
`change-log.json`、`version-record.json`。

## V2.1 相对 V2.0 的深度优化

1. **公式原生排版（OMML）。** `scripts/omml.py` 将句中的公式片段保守转换为 Office Math
   （`a14:m`），支持关系符、分式、上下标与括号组，随正文段落的字号继承，可在 PowerPoint
   中继续编辑；转换记录写入 `generation-report.json`，校验阶段回查成品中公式的符号与数字
   签名（缺失为 P0 `equation_missing`）。散文与记号（如 `[.]`、`<j> = ...`）保持普通文本。
2. **误差条由数据驱动。** 数据文件给出完整离散度列（`stdev`/`std_dev`/`sd`/`std`/`sem`/
   `stderr`/`error`/`err`/`yerr`/`uncertainty` 或顶层 `yerr`）时，图表绘制原生自定义误差条，
   并与源数据逐点核对；缺画、数值不符、未引用源数据均为 P0，无离散度列却绘制误差条为 P0
   `fabricated_error_bars`。仅有均值时仍不绘制误差条，并在图注中显式说明。
3. **结构部件级保护。** 母版、版式、主题、备注母版与 `presentation.xml` 以规范化 XML 的
   SHA-256 单独比对；任何改动进入 `part_changes`/`master_or_theme_changes` 并判为未授权
   `structural_change`，普通文本编辑保持结构部件完全不变。
4. **多子句编辑与备注编辑。** 一条指令可含多个子句（`;`/`；`/`。`/换行/`and`/特定逗号）；
   每个子句独立按页定位并严格消歧，任一子句模糊或互相冲突则整体拒绝、零操作并记录子句级原因。
   支持 `set_notes` 备注改写，备注改动仅在对应 `set_notes` 授权时视为合规。
5. **测试与文档。** 新增 15 项 V2.1 专项测试与两个 V2.1 样例（L01S 含 stdev 数据、L04M 多子句
   文本+备注编辑）；修正 `SKILL.md` 中重复的异常处理行与 `reference/editing-and-scope.md` 中
   过时的页号偏移描述，同步更新五份细则与配置版本号。

## 它凭什么可信

三条性质由代码强制，而不是靠写作时的谨慎：

1. **文字有出处。** 幻灯片上的每句结论都是源文句子，规划器只做选择与截断，不改写；每页记录
   所用证据编号。过度换行的句子在子句边界截断，公式整体保留不截断。
2. **数字有对账。** 成品每页正文与备注中的数字都被重新解析，要求在证据台账中找到同值同单位的
   记录（单位换算表见 `config/defaults.json`）；样例自带演示稿中的原数字视为该演示稿自身来源，
   其余一律 P0。
3. **改动有边界。** 编辑只写目标对象，写完回读校验；与其它页共享的图片媒体部件会被隔离，
   对象级 diff 区分"授权改动"与"未授权改动"；母版、版式、主题与幻灯片尺寸变化单独报告。

## 文件构成

| 路径 | 内容 |
|---|---|
| `SKILL.md` | Skill 说明：用途、适用条件、调用方式、输入输出、异常处理 |
| `scripts/` | 流水线 14 个模块（探针、契约、证据、模板检查、规划、规划接口、OMML、生成、编辑、diff、渲染、校验、版本、入口） |
| `config/defaults.json` | 预算与阈值：最大修复轮次、溢出容差、遮挡阈值、单位换算、版式选择规则 |
| `reference/` | 契约处理、证据台账、版式与生成、编辑与作用域、校验与修复五份细则 |
| `examples/minimal-example.md` | 一个完整请求的走查 |
| `requirements.txt` | 依赖与版本 |
| `LICENSE` | MIT |
| `GITHUB_URL.txt` | 公开仓库对应版本目录链接 |

## 资源约束自查

仅文本文件；无符号链接；文件数与体积见随包的 `manifests/package-manifest.json` 与校验报告，
均满足"≤50 个 UTF-8 文本文件、单文件 ≤500 KB、合计 ≤2 MB"。

## 已验证与未验证

V2.1 已在本地 Windows 11 + Python 3.12 + PowerPoint 16.0 COM 渲染器上验证：主测试 36 项、
V2.1 专项 15 项、在 V2.1 输出上重跑的 V2.0 回归 12 项、官方接口测试 5 项，覆盖 L01–L09 与
V2.1 新样例 L01S（含 stdev 数据）、L04M（多子句文本+备注编辑）。复核材料见
`05-Testing-Reports/V2.1/`。

未验证：官方 Linux 容器、其字体与渲染器；官方运行时未提供 `environment/resources.yaml`，
因此本作品不声称官方环境下的视觉结论。本地计时只代表代码行为，不代表评测耗时。

## 发布与提交状态

- GitHub 发布目录：https://github.com/ffjjc/bohrium-challenge-skills-phase2/tree/main/07-academic-ppt/versions/V2.1
- 正式提交：第 5 次提交（attempt 165542）使用冻结候选 `Attempt-05`（与 V2.0 相同内容，仅
  `GITHUB_URL.txt` 指向 `versions/Attempt-05`）。Q07 单赛题提交配额 5/5 已用尽，V2.1 未再占用
  提交次数，作为 GitHub 独立版本发布；如配额恢复，V2.1 冻结目录可直接提交。

## 声明

本目录不含账号凭证、API Key 或任何二进制文档。全部测试材料为合成数据，并在其内容中自我标注
"SYNTHETIC TEST MATERIAL"，不得作为真实论文或官方样例引用。
