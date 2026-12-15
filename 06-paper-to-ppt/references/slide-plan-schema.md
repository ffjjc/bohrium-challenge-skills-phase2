# 规划文件结构

`build_deck.py` 只读两个 JSON：`plan.json`（幻灯片结构）与 `claims.json`（论点与证据）。两者用 `claim_id` 关联，避免同一句话在多个文件里各写一份。

## plan.json

```json
{
  "case_id": "case-a",
  "template": "input/template.pptx",
  "mode": "new",
  "slides": [
    {"slide_no": 1, "role": "title", "title": "...", "subtitle": "...", "notes": "..."},
    {"slide_no": 2, "role": "content", "title": "...", "bullets": ["...", "..."],
     "body_size": 18, "notes": "对应 C2、C3；先讲条件再讲数值。不延伸到 200 °C 以上。"},
    {"slide_no": 3, "role": "figure", "title": "...", "bullets": ["..."],
     "image": "work/source-1/figures/fig_p1_Figure1.png", "notes": "..."},
    {"slide_no": 4, "role": "table", "title": "...",
     "table": {"rows": [["样品", "孔隙率", "k (W/mK)"], ["S0", "0 vol%", "1.85"]],
               "font_size": 12},
     "notes": "..."}
  ],
  "edit_existing": [{"slide": 3, "title": "...", "body": ["..."]}]
}
```

字段说明：

- `role`：`title` / `content` / `figure` / `table`。`figure` 需要 `image`，`table` 需要 `table.rows`。
- `bullets`：一级要点，单页不超过 5 条；二级要点写成 `["主句", "  - 子句"]` 或省略。
- `notes`：演讲备注，必须含 claim_id 与边界提示。
- `mode`：`new` 在模板上新建；`edit` 先按 `edit_existing` 改写既有幻灯片，再追加 `slides`。
- `image`：只接受由 `extract_paper.py` 裁出的图，或用户提供的原始图；不接受网络图片。

## claims.json

```json
{
  "claims": [
    {"claim_id": "C2", "text": "孔隙率从 0 增至 60 vol% 时，k 由 1.85 降到 0.31 W/mK。",
     "kind": "result", "evidence_ids": ["E-p1-0019", "E-p1-0021"],
     "slides": [2, 4], "limitations": "25 °C、1 atm"},
    {"claim_id": "C7", "text": "本文未测量 200 °C 以上的导热率。",
     "kind": "limitation", "evidence_ids": ["E-p1-0047"], "slides": [6]}
  ]
}
```

- `kind`：`result` / `method` / `limitation` / `background`。`background` 也必须给 evidence_id，除非它是公认教科书内容并在备注中说明。
- `evidence_ids`：至少一个；数值、单位与限定条件必须能在对应摘录中找到。
- `slides`：该论点出现在哪些页，用于生成逐页证据映射。
- `limitations`：口头限定，需与原文一致。

## 生成物

`build_deck.py` 输出 `build_manifest.json`，包含每页实际使用的版式、形状清单与文本预览；`validate_evidence.py` 输出逐条论点的校验结果。两者共同构成逐页证据映射，不需要另写一份人工表格。
