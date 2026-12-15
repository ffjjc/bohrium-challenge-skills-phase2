# 听众档案（由 m3_audience.py 生成，脚本为权威来源）

四个内置档案用于把 `case.json` 中自由文本的听众描述映射为可执行的取舍参数。字段含义：`background_ratio` 决定背景占比，`method_depth` 1–4 决定方法细节深度，`jargon_policy` 取 `assume` / `define_key` / `define_all`，`evidence_preference` 决定优先展示的论据类型，`ordering` 是主链路阶段顺序。

## group_meeting

- 标签：课题组组会
- 先验知识：high
- background_ratio：0.08
- method_depth：4
- jargon_policy：assume
- evidence_preference：mechanism
- ordering：problem → aim → method → result → boundary → conclusion
- interest_weights：`{"method": 0.3, "progress": 0.25, "result": 0.25, "limitation": 0.15, "background": 0.05}`
- qa_focus：method_choice, controls, next_steps, failure_modes

## thesis_defense

- 标签：学位答辩
- 先验知识：medium
- background_ratio：0.18
- method_depth：3
- jargon_policy：define_key
- evidence_preference：effect_size
- ordering：problem → gap → aim → method → result → boundary → conclusion
- interest_weights：`{"novelty": 0.3, "result": 0.25, "boundary": 0.25, "method": 0.15, "background": 0.05}`
- qa_focus：novelty, statistics, limitations, generalisability

## grant_review

- 标签：项目或同行评审
- 先验知识：high
- background_ratio：0.12
- method_depth：4
- jargon_policy：define_key
- evidence_preference：statistics
- ordering：problem → aim → result → method → boundary → conclusion
- interest_weights：`{"result": 0.3, "rigour": 0.25, "boundary": 0.2, "method": 0.15, "background": 0.1}`
- qa_focus：effect_size, statistics, confounders, reproducibility

## interdisciplinary

- 标签：跨学科科研交流
- 先验知识：low
- background_ratio：0.3
- method_depth：2
- jargon_policy：define_all
- evidence_preference：effect_size
- ordering：problem → background → aim → method → result → boundary → conclusion
- interest_weights：`{"background": 0.3, "result": 0.25, "significance": 0.2, "method": 0.1, "boundary": 0.15}`
- qa_focus：plain_language, significance, generalisability

## 选择规则

- 描述含组会/例会/课题组时取 `group_meeting`；含答辩/学位/评审委员会时取 `thesis_defense`；含项目评审/基金/申报时取 `grant_review`；含跨学科/科普/非本领域时取 `interdisciplinary`。
- 单一描述同时命中多个档案时，按 `thesis_defense` > `grant_review` > `group_meeting` > `interdisciplinary` 优先，因为前两者的约束更强。
- 无法判定时取 `thesis_defense` 作为保守默认：它对边界与证据强度的要求最高。
