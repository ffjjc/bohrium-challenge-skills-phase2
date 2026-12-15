# 叙事压缩：什么上图，什么进图注

单页图的失败方式几乎都不是"信息太少"，而是"什么都想放"。压缩不是删信息，是按可核验性分层。

## 1. 容量从哪来

面板数与画布尺寸决定容量，而不是反过来。

- 画布 1200×750、四边 26、面板间距 16：4 面板时每面板约 270×560；3 面板约 372×560。
- 面板正文（不含标题）按 10–11 px 正文估算：3 面板每面板可容纳 2 条 claim；4 面板每面板 1–2 条。
- `ecc._approx_capacity()` 给出每面板字符容量，仅用于告警 `panel_text_over_capacity`，不自动删句子——删什么由 Agent 决定。

溢出的正确处置顺序：

1. 把 supporting 类信息移进图注（caption），图面只留 essential。
2. 合并同义 claim（"1200 L m⁻² h⁻¹" 与 "sustains high flux" 只留前者）。
3. 换版式档位（4 面板 → 3 面板 + 图表；`layout_profiles.json`）。
4. 最后才是减字号，且不低于 `style_profiles.json` 的 `min_text_size`（8.0）。

## 2. claim 角色与去向

| role | 默认去向 | 说明 |
|-|-|-|
| `question` | 图面（问题面板/标题下方） | 一张图只能有一个问题；多于一个说明主题没聚焦 |
| `method` | 图面 | 只保留能解释结果的那一步，工艺参数进图注 |
| `result` | 图面（第一条）+ 图表 | 数值型结果优先用图表承载，正文只写结论句 |
| `conclusion` | 图面（takeaway 行） | 必须与 question 对应；不对应说明结论越界 |
| `constraint` | 图面 footer | 条件缺失即结论越界，不能省 |
| `mechanism` | 机制面板 | 用箭头表达，不用长句 |

`ecc.compress()` 的实际规则（逐条写入 `compression.json.decisions`，每条带 reason）：

1. `question / method / mechanism / result / conclusion` 各取**第一条**为 `essential`，`decision=keep`。
2. 该条 essential 没有绑定证据时仍保留，但标 `keep_with_flag` + `essential_without_evidence` 告警；V07 会拦下图面。
3. 同 role 的后续 `result`、全部 `constraint`、`supporting` → `caption`（进图注）。
4. 其余（如重复陈述、非核心角色）→ `drop`，但若某条 `constraint` 落入 `drop`，记 `dropped_required_constraint` 错误——条件永远不许被丢。
5. 不按相似度自动去重：是否合并同义句由 Agent 在写 spec 时决定。ECC 不替你判断"这两句是一个意思"。

因此"每条 role 最多一条上图"是硬规则。若确有两条结果都必须在图上，正确做法是把它们放进不同面板的 `points`，或把第二条改成图表测量（`measurements`）而不是 claim。

## 3. 图注（caption）不是垃圾桶

进图注的内容必须仍然可追溯。`compression.json` 的 `caption_claims` 列表就是图注素材，写图注时逐条落成句子，并保留 `source_id`。

图注顺序建议：方法细节 → 额外结果 → 统计与重复次数 → 局限。

## 4. 数值的压缩

- 一个面板只画一组同单位数值。混单位（% 与 L m⁻² h⁻¹）必须拆图或拆面板。
- 柱状图条目上限 8（`style_profiles.json: max_bars_per_chart`）；超过时选代表点（首、末、极值）并说明"selected cycles"。
- 百分比与绝对值不要同时画在同一根柱上；用标签而不是第二根柱。
- 没有误差数据就不画误差棒。图上不出现"±0"这种伪误差。

## 5. 常见压缩错误

1. 为了填满面板而加一句"背景介绍"——图形摘要不放背景。
2. 把 3 个结果压成一句带分号的长句，读者无法定位哪个数字对应哪根柱。
3. 把 constraint 塞进小字角落，等于没说。
4. 同一信息既在图上又在图注里重复，浪费容量。
5. 用"显著提升"替代数值；同行要的是数。
