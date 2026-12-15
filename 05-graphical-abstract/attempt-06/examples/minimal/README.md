# 最小调用示例（示意，非正式案例结果）

本目录说明接口与完整流程，**不是组织方案例的运行结果**。输入材料是为测试自撰的合成材料（`case.json` 中 `case_id` 为 `SYN-A-001`，`study.md` 首行声明 synthetic）。

## 运行

```bash
python ../../scripts/run_pipeline.py \
  --case input/case.json --task-md input/task.md \
  --work ./work --out ./out --spec input/narrative_spec.json
```

本机（chromium 渲染后端）约 4 秒完成。

## 输入

| 文件 | 作用 |
|-|-|
| `input/case.json` | 案例标识、材料清单、画布 1200×750、输出契约（`figure.svg`/`figure.png`/`figure_print.pdf`） |
| `input/task.md` | 任务说明 |
| `input/study.md` | 合成研究正文，含接触角、通量、降解率等数值 |
| `input/flux.csv` | 10 圈循环通量表 |
| `input/narrative_spec.json` | Agent 语义层：8 条来源、7 条 claim、2 条因果关系、4 个面板、6 个测量 |

## 示意输出

为符合"资源只交 UTF-8 文本"的平台约定，本目录只放文本产物：

| 文件 | 内容 | 预期 |
|-|-|-|
| `output/graphical_abstract.svg` | 分层源文件，文本可编辑，元素带 `data-claim-id` 等绑定 | 可解析，id 唯一 |
| `output/result.json` | `status=completed`；契约顶层字段 `figure_svg`/`figure_png`/`print_pdf` 位于根层级（扁平契约），同时保留 `outputs` 副本与 `contract_values` | 无 `contract_unresolved` |
| `output/evidence_map.json` | 26 个科学元素（7 条 claim 文本、5 根柱、2 条关系箭头、12 个实体图元）→ 各自绑定 | 无未绑定元素 |

PNG/PDF 预览不放进 Skill 资源（二进制），运行上面的命令即可在本机重建；审评证据包中存有实际渲染的 `graphical_abstract.png`（2400×1500）与单页 PDF（见 `17-Attempt06-V3-Optimization/09-Final-Evidence/`，历史 V2.0 快照在 `05-Review-Evidence/V2.0/example-outputs/`）。

契约中有三个"字段说明"型条目（`status` 写 "one of: completed, partial, failed"、`summary` 写 "one sentence summary…"、`uncertainty` 写 "list of unresolved…"）。`output/result.json` 里这三个字段填的是真实值，不是说明文字。

## 复现

同一台机器重复运行，`work/scene.json` 与 `output/graphical_abstract.svg` 字节一致；换机器时若字体不同，换行位置可能变化，结构保持一致。
