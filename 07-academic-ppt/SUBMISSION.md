# 提交说明 — SciSlideGuard V1.0

作品名称：SciSlideGuard — Evidence-Grounded Academic Presentation Generation and Editing
中文名称：面向科学证据与模板约束的可验证学术 PPT 生成及保真编辑 Skill
赛题：Q07 / ppt-6ad93034 / ARMI:2611.000074v3

## 本目录是什么

`submission/` 是提交给平台的 Skill 本体，仅含 UTF-8 文本文件。评测方将该目录安装为
`/skills/weekly-skill`，对每个固定样例执行一次：

```bash
python scripts/run.py --case /input/case.json [--task-md /input/task.md] \
                      --work /app/work --out /app/output
```

输入为 `case.json`（材料路径、要求、编辑指令、输出契约）、可选 `task.md`、论文 PDF、数据表或
图表数据、图片、模板或待编辑演示稿。输出为 `result.json` 与 `presentation.pptx`、导出的 PDF、
逐页 PNG，以及供复核的 `slide-plan.json`、`evidence-map.json`、`validation-report.json`、
`change-log.json`、`version-record.json`。

## 它凭什么可信

三条性质由代码强制，而不是靠写作时的谨慎：

1. **文字有出处。** 幻灯片上的每句结论都是源文句子，规划器只做选择与截断，不改写；每页记录
   所用证据编号。过度换行的句子在子句边界截断，公式整体保留不截断。
2. **数字有对账。** 成品每页正文与备注中的数字都被重新解析，要求在证据台账中找到同值同单位的
   记录（单位换算表见 `config/defaults.json`）；样例自带演示稿中的原数字视为该演示稿自身来源，
   其余一律 P0。
3. **改动有边界。** 编辑只写目标对象，写完回读校验；与其它页共享的图片媒体部件会被隔离，
   对象级 diff 区分"授权改动"与"未授权改动"，母版与主题变化单独报告。

## 文件构成

| 路径 | 内容 |
|---|---|
| `SKILL.md` | Skill 说明：用途、适用条件、调用方式、输入输出、异常处理 |
| `scripts/` | 流水线 12 个模块（探针、契约、证据、模板检查、规划、生成、编辑、diff、渲染、校验、版本、入口） |
| `config/defaults.json` | 预算与阈值：最大修复轮次、溢出容差、遮挡阈值、单位换算、版式选择规则 |
| `reference/` | 契约处理、证据台账、版式与生成、编辑与作用域、校验与修复五份细则 |
| `examples/minimal-example.md` | 一个完整请求的走查 |
| `requirements.txt` | 依赖与版本 |
| `LICENSE` | MIT |

## 资源约束自查

仅文本文件；无符号链接；文件数与体积见随包的 `manifests/package-manifest.json` 与校验报告，
均满足"≤50 个 UTF-8 文本文件、单文件 ≤500 KB、合计 ≤2 MB"。

## 已验证与未验证

已在本地 Windows 11 + Python 3.12 + PowerPoint 16.0 COM 渲染器上验证：六个合成样例（四个生成、
两个编辑）、24 项测试、B0–B3 基线与消融。复核材料见提交目录之外的
`05-Testing-Reports/V1.0/`。

未验证：官方 Linux 容器、其字体与渲染器；官方运行时未提供 `environment/resources.yaml`，
因此本作品不声称官方环境下的视觉结论。本地计时只代表代码行为，不代表评测耗时。

## 待补事项

- `GITHUB_URL.txt`：按规定应放在提交目录根路径，第一行为公开链接。当前阶段禁止推送 GitHub，
  故未创建该文件；推送完成后再补，不得预先填写占位链接。
- 正式提交（submit）、Attempt 创建与 dry-run 尚未执行。

## 声明

本目录不含账号凭证、API Key 或任何二进制文档。全部测试材料为合成数据，并在其内容中自我标注
"SYNTHETIC TEST MATERIAL"，不得作为真实论文或官方样例引用。
