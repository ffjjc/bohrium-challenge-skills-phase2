# 时间账与页数预算

## 基本量

```
qa_s        = qa_minutes × 60             # case.json 或 task.md 给了才算，否则 0
speaking_s  = duration_min × 60 − qa_s
fixed_s     = 封面 + 结束页（+ 议程，仅在明确计入时）
content_s   = speaking_s − fixed_s
transitions = 2 s × 正文页数             # 每页翻页与停顿计入内容预算
```

时长单位换算统一走 `parse_minutes`：`8`、`8 min`、`90 s`（→1.5）、`1.5 h`（→90）、`12分钟`、`1 小时 30 分钟`（→90）、`1:30`（→90）都接受；换算结果写入 `input-normalized.json` 的 `duration_min` / `qa_minutes`。

固定页的判定不靠猜：`cover_counted`、`agenda_counted`、`closing_counted`、`qa_minutes`、`backup_counted`、`allow_backup`、`backup_hidden` 从 `case.json` 与 `task.md` 读（`allow_backup` 默认 `false`），缺失时按"计入封面与结束页、不计议程、问答 0 分钟、备用页不计入、允许备用页且隐藏"处理，并在 `slide-plan.json` 的 `flags` 里写明实际取值。

## 单页时间

按语言取语速基准：英文 140 词/分，中文 220 字/分。每条主张的预估时长由标题 + 要点文本长度决定，含图的页加权 1.2，`problem` 与 `conclusion` 加权 1.1。

分配后检查两条下限：

- **单页下限**：低于 25 s 无法讲清一页，报 `time_compression`，处理方式是减少内容密度或重新协商时长，**不是**把总量按比例缩小。
- **总量上限**：每页分配向下取整到 0.1 s，余量补到最长页，因此 `sum(内容页) + 2 s × 页数 ≤ content_s` 恒成立；`planned_s` 超出 `speaking_s` 超过 0.05 s 才报 `budget_overrun`（0.05 s 只是浮点舍入容差）。

`slide-plan.json` 的每页记录 `speech_s`（预估讲稿长度）、`transition_s = 2.0`、`allocated_s = speech_s + transition_s`，`time_basis` 写明 `estimated_speech_length+transition`。

## 页数预算

```
slot_count = slide_count − fixed_s − reserved_backup − kept   # backup_counted 为真时减去备用页；kept 为起始文稿保留页数（保留页已有封面时不再另算封面）
```

`slide_count` 是**固定页数**，不是上限。正文条目多于插槽时报 `slide_overflow` 并降级：先降被标记 `backup` 的，再按综合分从低到高降非强制项；`problem`、`aim`、`conclusion` 不降。

三种页数同时记录，互不混用：

| 字段 | 含义 |
| --- | --- |
| `planned_slide_count` | 声明的主线页数，必须等于 `slide_count` |
| `visible_slide_count` | 投影时会出现的页数（隐藏备用页不计） |
| `physical_slide_count` | 文件里的实际页数（含隐藏备用页） |

## 备用材料的三种去向

由 `allow_backup` 与 `backup_hidden` 决定，写入 `slide-plan.json` 的 `backup_mode`：

- `in_deck_hidden`：任务声明允许备用页时才出现；备用页放进文件但设 `show="0"`，PowerPoint 投影时跳过，讲稿仍写好。
- `separate_document`（默认）：文件里没有备用页，备用材料写入 `backup-material.md`，同时保留问答准备。
- `in_deck_visible`：明确要求可见附录页时才用。
- `separate_document`：任务不许加页时，备用主张不生成幻灯片，改写进 `backup-material.md`，Q&A 时单独查阅。

## 降级而非删除

被降级的主张进入 `content-selection-log.json` 的 `backup` 或 `dropped`，每条带 `reason`。未通过证据核查的主张只能进 `dropped`，即使标了 `mandatory`。

## 冲突的表达

冲突写进 `slide-plan.json` 的 `conflicts`，每项含 `type`、`detail`、`resolution`。核查阶段把任何冲突视为 `warning`，不隐藏；若冲突导致页数或时长达不到声明值，则升级为 error。

## 决策顺序

1. 先满足时长：超时优先砍冗余证据，不砍边界。
2. 再满足页数：页数紧张时先降方法细节，再降次要结果。
3. 最后调顺序：按听众档案的 `ordering` 排列阶段；同一阶段内按分数排序，但结果页的先后可人工指定 `depends_on` 强制调整。


## V2.0 script feedback

- 每页讲稿由 `m6_notes.py` 根据已支持 message 与限定条件生成，封面与结尾为真实开场/收束句，不再是操作提示。
- 讲稿与来源备注分离：PPTX 备注中讲稿在前，`[Source note: not read aloud]` 在后。
- 估计时长按语言语速计算；超过本页分配时从尾部删句，保留核心断言与限定条件，并记录 `trimmed_to_fit`。
- 所有页 `fits_allocation` 必须为真；时间口径为 `estimate_from_script_not_recording`，未录音不得称为实测。
