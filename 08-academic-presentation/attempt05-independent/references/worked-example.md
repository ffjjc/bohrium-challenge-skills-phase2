# 一份完整主张集与对应产出

示例材料是本项目自建的一份合成论文（电催化，NiFe 羟基氧化物氧析出），**不是主办方题目**，数据均为合成。用它演示的目的只是让字段与判定可对照。

## 输入

`case.json` 要点：听众"课题组组会"、`duration_min: 8`、`slide_count: 8`、英文、提供母版。

## 主张集骨架

八条主张，其中两条标 `backup: true`：

| claim_id | stage | 关键内容 | 出处 |
| --- | --- | --- | --- |
| `A-problem` | problem | 最优 Fe 含量在各研究间分散（5–25 at%） | `S1-P6` |
| `A-method` | method | 1 M KOH、−1.0 V、300 s、标称 0/5/10/20 at% | `S1-P8`、`S1-P9` |
| `A-result-1` | result | 过电位 380 → 295 → 330 mV | `S2-P1`、`F2-Fig.1`、`T2-Table1` |
| `A-result-2` | result | Tafel 斜率随 Fe 含量下降后回升 | `S2-P5`、`F3-Fig.2`、`T2-Table1` |
| `A-result-3` | result | 20 h 保持 88%，表面 Fe 富集到 27 at% | `S3-P2`、`S1-P9` |
| `A-boundary` | boundary | 单一基底与电解质、20 h 短于器件寿命 | `S3-P5`、`S3-P4` |
| `A-backup-ecsa` | result | 电容在 10 at% 达峰，20 at% 回落（备用） | `T2-Table1`、`S3-P3`、`S1-P10` |
| `A-backup-mechanism` | conclusion | 两种解释并存，机制未定（备用） | `S3-P3`、`S3-P4` |

每条都带 `conditions`、`note`、`qa_answer` 与 `agent_review`。`agent_review` 写的是"核对了哪一段、核对了什么"，不是"已核对"。

## 关键写法

**数值与单位照抄原文。** `380 mV` 不写成 `0.38 V`，因为源文用毫伏，换算后无法与出处逐字对上，核查会判不可溯。

**区间共用单位要给全。** 源文写 `0, 5, 10 and 20 at%`，主张里就要让 `0 at%`、`10 at%`、`20 at%` 都能对上；只写 `20 at%` 会让另外两个值失去出处。

**关联不写成因果。** 源文说"过电位随 Fe 含量非单调变化"，就只能写变化，不能写"Fe 掺杂导致活性提升"。

## 产出对照

主张集写入 `$WORK/claims.json`（运行时输入目录保持只读）。

- 计划：8 页正文（封面 + 6 条主线 + 结束页）+ 2 页备用；`planned_s` 480.0 s，预算 480 s；`visible_slide_count` 8，`physical_slide_count` 10，`backup_mode` 为 `in_deck_hidden`，两页备用在文件中设 `show="0"`。
- 判定：8 条全部 `supported`。
- 母版：`organizer_template`，沿用 11 个版式，用到的版式为封面、标题与内容、图片与说明。
- 图片：两张图按比例内嵌，纵横比与占位符差异超过 12% 时记 `picture_contained`，图未被裁切。
- 渲染：PowerPoint 导出 10 页 PNG，无空白页、无拥挤页。
- 结果：`status: success`，合同 8 个字段全部映射。

核查若出现 `numbers_traceable_on_slides` 失败，先回到本表核对数值写法，而不是改判据。实测中一次典型失败是把 `295 mV` 误写成 `265 mV`，核查定位到第 5 页并拒绝放行。
