---
name: scholar-narrative
description: 按听众与时长把论文、预印本或实验材料组织成学术汇报，产出可编辑幻灯片、逐页讲稿、问答预案、证据链与渲染预览。用于组会、学位答辩、项目评审、跨学科报告等需要"讲多久、讲哪些、哪些不能说"的场合，也用于把已有初稿改造成符合时长与听众的版本；不用于纯版式美化、纯翻译、海报制作或与汇报无关的论文写作。
---

# ScholarNarrative

## 这个 Skill 解决什么

学术汇报的失败通常不在排版，而在三件事：讲不完、讲错重点、把关联说成因果。本 Skill 把材料压成一条可在给定时间内讲完的主链路，每条主张都绑定可核查的出处与数值，并把不能被支持的表述降级为备用材料或删除。

判断留给执行者，核查交给脚本。模块各做一件事，任何一步失败都留下记录，不静默通过。


## V2.2 叙事优先级与主结论选择（本轮增量）

- **优先讲述作者指定的主结果。** 主张可填可选字段 `priority: primary | secondary | optional`。它只在证据门槛通过后参与同阶段排序，用于避免简短但次要的结果仅因文字较短而压过主结果；没有 `priority` 的旧 claims 行为不变。
- **结尾回到主结论。** M5 选择收束页时，先看显式顶层字段 `closing_claim`（仍须在主讲序列中），否则在 `conclusion`/`result` 中按 `priority` 再按分数选择。封面开场和结尾因此围绕同一主结果，而不是被次要结果带走。
- 在一条主结果主张上标 `"priority": "primary"`，次要结果标 `"secondary"`；若确需指定某条主张收束，在 claims 顶层填 `"closing_claim": "<claim_id>"`。`content-selection-log.json` 逐条记录 `priority` 与 `priority_bonus`，可复核取舍依据。

## V2.1 段落级成稿核验（上一轮增量）

- **成稿文本按“可见段落”核验，而非跨形状拼接。** `m8_verify.py` 逐个读取形状、表格单元格及其段落/软换行，独立送入 `slide_text_grounded`。标题无句末标点、正文又以同一短语起句时，不再被误拼成一条不存在的句子；但任何新增段落或句子仍逐条核验。该修复由 T57 双向验证（正常页面通过、注入段落仍判失败），并消除了新材料端到端运行中的 `partial` 误报。
- 其余接口、路径、命令与 V2.0 完全兼容；无需改动输入、claims、模板或输出合同。

## V2.0 断言与讲稿升级

- **原子化科学断言核验**：标题、正文、项目符号、图注、条件与术语解释中的每一句都进入核验；带数字句检查数值、单位、方向与比较对象，不带数字句也必须与所引原文同题。对象群（小鼠/人/患者/细胞等）替换与否定翻转会被拒绝；设计说明、出处说明等中性标签不参与同题判定。判定结果 `supported` 才允许进入主讲页，`unsupported` 会写明原因并给出改写要求。
- **成稿后再核验**：M7 生成 PPTX 后，M8 重新提取可见页面的标题、正文、项目符号、图注和表格文字，逐句对照所引证据；生成后新增或夹带的句子会记为 `slide_text_grounded` 失败。封面标题与结尾结论用同一核验器检查，不通过时改用已支持主张的标题或 message。
- **输出合同**：数组元素为对象时按其子字段生成对象数组，缺失子模式时记为 gap 并置为 partial，绝不把文件名字符串充作对象；嵌套必填缺失与 schema 校验（环境提供 `jsonschema` 时执行真实校验，否则用内置校验并注明）都会反映到 `result.json` 的 `status` 与 `gaps`。
- **逐页讲稿与时间**：封面、目录、内容页、结论与过渡都有可直接朗读的讲稿；`[Source note]` 与讲稿分开保存；按语言语速估计时长，超时从尾部删减句子而不是删去限定条件，未录音时只称估计。
- **听众决定措辞**：`define_all/define_key` 听众会在讲稿中加入主张自带的 `jargon` 术语解释（术语解释同样经过证据核验），`assume` 听众不加；同一材料两类听众的页面选择、讲稿与问答不同。

## 何时不要用

- 只要改配色、换字体、套模板：直接编辑演示文件更快。
- 只要把论文翻成另一种语言：翻译任务，不涉及取舍。
- 材料尚未成形（没有结果、没有数据）：先做研究，不生成汇报。

## 输入假设

| 位置 | 内容 | 缺失时 |
| --- | --- | --- |
| `$CASE/case.json` | 听众、目标、时长、页数、语言、模板、材料路径、输出合同 | 缺项按 `references/planning-and-time.md` 的默认值处理并记录 |
| `$CASE/task.md` | 任务陈述，常比 case.json 写得更细（时长、页数、问答时间、语言、听众） | 仅凭 case.json |
| `$CASE/materials/*` | 论文或报告原文，支持 `.pdf`、`.md`、`.txt`，可多份 | 无法建账本，停止并说明 |
| `$CASE/figures/*` | 可用插图 | 无图照常出稿，图位留白并记录 |
| `$CASE/template.pptx` | 主办方母版 | 退回内置母版并在 `template-usage.json` 标注 |

运行时目录：`SKILL_ROOT` 是 **SKILL.md 实际所在目录**（不是固定路径）：先按加载器给出的位置解析，找不到再回落到本文件同级的 `scripts/`；常见安装位置如 `/skills/weekly-skill`、`/app/submission` 或用户目录下的 skills 目录都按同一规则解析。脚本在 `$SKILL_ROOT/scripts/`；工作目录 `$WORK` 存中间产物，输出目录 `$OUT` 存最终交付物；输入目录 `$CASE` 只读，主张集写入 `$WORK/claims.json`。

## 流程

### 1. 认合同与材料（M1）

```bash
python3 "$SKILL_ROOT/scripts/m1_contract.py" --case-dir "$CASE" --work "$WORK" --out "$OUT"
```

输出 `input-normalized.json`（含 `output_contract.status`：`explicit` / `equivalent` / `missing`）、`output-contract-schema.json`（递归字段结构）与 `capabilities.json`。时长接受 `8`、`8 min`、`90 s`、`1.5 h`、`12分钟`、`1 小时 30 分钟`、`1:30`。`task.md` 里写明的时长、页数、问答时间、语言、听众会被读出并标 `source: task_md`，JSON 值优先。

### 2. 建证据账本（M2）

```bash
python3 "$SKILL_ROOT/scripts/m2_evidence.py" --work "$WORK"
```

按页切段，给每个单元编号：`S{页}-P{段}`、`F{页}-{图号}`、`T{页}-{表号}`。多份材料时单元编号加 `M{i}-` 前缀，每个单元记录来源材料。图注跨行会接续到空行为止；`300 and 800 K` 这类共用单位的区间两端都计入。纯图片、无文本层的材料标 `degraded` 并写明原因，不假装已读。

### 3. 写主张集（执行者本人完成）

读取账本，为每条要讲的主张写一个条目，写入 **`$WORK/claims.json`**（输入目录只读，不要往里写）。若 `$CASE/claims.json` 已存在，可作为初稿，但成稿仍在 `$WORK/claims.json`。字段与最小示例见 `$SKILL_ROOT/assets/claims-template.json` 与 `references/worked-example.md`。

硬性要求：

- `evidence` 只填账本里真实存在的编号，不许编造；填错编号会在 M2b 直接判 `unsupported`。
- 为一条主结果写 `"priority": "primary"`、次要结果写 `"secondary"`；可选顶层 `"closing_claim"` 明确收束主张。优先级不能越过证据门槛，`content-selection-log.json` 会记录实际得分与理由。
- 所有数字、单位、统计量必须能在所引单元里找到，算符也必须一致：`p < 0.05` 不能写成 `p > 0.05`。
- 方向必须与原文一致：原文 `reduced mortality from 20% to 10%`，不能写成"升高至"；标题与正文同查，标题写反同样判 `unsupported`。
- 引用的单元要对题：编号真实、数字对得上但讲的是别的内容，仍判 `unsupported`。
- **原文只报告关联时，不得使用因果动词**。`increases`、`causes`、`drives`、`proves` 等会把 verdict 判为 `unsupported`，并在 `required_caveat` 里写明 `REWRITE REQUIRED`：把标题、正文、图注、讲稿、问答一并改写为关联表述（如 `is associated with`），再重新核验；只有 `supported` 才进入任何页面。
- **页数与备用页**：`allow_backup` 默认关闭，未在任务中声明允许备用页时，备用材料写入 `backup-material.md`，PPT 只保留声明页数；声明允许时才加隐藏备用页。起始文稿保留的页数计入实际总页数和讲述时间。
- `backup: true` 的主张是备用材料；`mandatory: true` 的主张也不能越过证据门槛，未通过就不出现，并在 `content-selection-log.json` 的 `mandatory_dropped` 中记录。
- 若你已核对过转述与原文语义一致，写 `agent_review` 一句话说明核对依据；没核对就不要写。

### 4. 听众建模与内容取舍（M2b–M5）

```bash
python3 "$SKILL_ROOT/scripts/m2b_claim_check.py" --work "$WORK" --claims "$WORK/claims.json"
python3 "$SKILL_ROOT/scripts/m3_audience.py" --work "$WORK"
python3 "$SKILL_ROOT/scripts/m4_narrative.py"  --work "$WORK" --claims "$WORK/claims.json"
python3 "$SKILL_ROOT/scripts/m5_plan.py"       --work "$WORK" --claims "$WORK/claims.json"
```

M2b 逐句核查来源存在、定位可解析、数字与统计量可溯、算符一致、方向一致（正文与标题都查）、引文对题、无因果升级、无普适化，再给出 verdict 与必须写出的限定。审计用的 `agent_review` 只有在引用了证据原文或与之有实质重合时才被采信。

M4 的取舍不是按分数截断：只有 `main_allowed` 的主张能进主线，`mandatory` 也不能豁免；`backup` 主张不占正文页数。听众差异通过 `background_ratio`、`method_depth` 与排序改变页集与深度。

M5 负责时间账：`speaking_s = 时长 − 问答`，固定页先扣，每页另计 2 s 过渡，内容预算按预估语速分配到 0.1 s 且向下取整，余量往上补到最长页，因此页面时间之和不会超过预算。单页低于 25 s 报 `time_compression`，总量超支报 `budget_overrun`，页数装不下报 `slide_overflow`。**冲突写进 `slide-plan.json`，不许静默缩放**。备用页由 `allow_backup` / `backup_hidden` 决定：`in_deck_hidden`（真正设 `show="0"`）、`in_deck_visible`、`separate_document`（不占页数，材料另存）。

### 5. 讲稿、问答、成稿、核查、交付（M6–M9）

```bash
python3 "$SKILL_ROOT/scripts/m6_notes.py"  --work "$WORK" --claims "$WORK/claims.json"
python3 "$SKILL_ROOT/scripts/m7_deck.py"   --work "$WORK" --out "$OUT/presentation.pptx" \
        --claims "$WORK/claims.json" --template "$CASE/template.pptx"
python3 "$SKILL_ROOT/scripts/m8_verify.py" --work "$WORK" --pptx "$OUT/presentation.pptx" \
        --claims "$WORK/claims.json"
python3 "$SKILL_ROOT/scripts/m8b_render.py" --work "$WORK" --pptx "$OUT/presentation.pptx" \
        --out-dir "$OUT"
python3 "$SKILL_ROOT/scripts/m9_emit.py"   --work "$WORK" --out "$OUT"
```

一条命令跑完全链（推荐，便于留下统一的 run log）：

```bash
python3 "$SKILL_ROOT/scripts/run_case.py" --case-dir "$CASE" --work "$WORK" --out "$OUT" \
        --template "$CASE/template.pptx"
```

`run_case.py` 默认读取 `$WORK/claims.json`；`--claims` 可指向草稿。阶段失败或 `--deadline-seconds` 到点时停止开启新阶段，已产出的文件保留，仍调用 M9 写出带 `gaps` 的 `result.json`，状态区分 `success` / `partial` / `material_missing` / `insufficient_evidence` / `failed`。每次运行前清理上一轮同名中间产物，避免旧文件被当成新结果。`--starting-deck` 保留用户原有页并追加新页（原页字节级校验）；`--font` 在指定字体缺失时替换并记录。

M6 的问答只在所引证据存在且主张通过核查时标 `answered`，否则标 `insufficient_evidence`；讲稿超时的页会列入 `notes_longer_than_slot`；备用材料同时写入 `backup-material.md`。M9 按运行时声明的合同结构序列化：对象保持对象、数组保持数组、枚举按声明取值（`success` 可映射到 `complete`），文件字段必须指向存在且通过完整性检查的产物，类型不符或无法产出的必填字段记入 `gaps` 并把状态降级，**绝不填占位值**。

## 交付物

`presentation.pptx`（可编辑）、`presentation.pdf` + `png/slide-NN.png`（真实渲染）、`speaker-notes.md`、`qa-preparation.md`、`backup-material.md`、`claim-evidence-map.json`、`slide-plan.json`、`content-selection-log.json`、`evidence-ledger.json`、`template-usage.json`、`quality-report.json`、`render-report.json`、`change-log.json`、`result.json`。

## 判据

交付前自查五件事，任一不成立就不要声称完成：

1. 页数与时长：`visible_slide_count` 等于声明的页数，`physical_slide_count` 明示备用页；`planned_s ≤ speaking_s`。
2. 可编辑：正文是占位符文本，不是整页截图；母版与版式沿用主办方模板。
3. 数值可溯：每页出现的数字都能在所引单元里找到；单位、算符与方向未被改写。
4. 表述有据：因果、普适、超出材料范围的表述要么被降级为限定表述，要么带 caveat 出现；未通过核查的主张不出现在任何页。
5. 结果成形：`result.json` 的字段与声明合同一致，无法产出之处写在 `gaps` 里；渲染失败也要如实写出，不伪造预览。

`m8_verify.py` 退出码非零即表示第 2–4 项有 error 级问题，此时不要提交，先按 `references/evidence-checks.md` 修主张，而不是改检查。

## 参考

- `references/contract-handling.md`：三种输入合同形态与字段映射，禁止填充式占位。
- `references/audience-profiles.md`：四个听众档案的完整参数与选择规则。
- `references/planning-and-time.md`：时间账、页数预算、冲突类型与处理。
- `references/evidence-checks.md`：单位白名单、统计量、verdict 判定与 caveat 规则。
- `references/template-and-render.md`：母版复用、起始文稿适配、字体替换、图片不裁切、渲染后端。
- `references/troubleshooting.md`：常见失败与处理顺序。
- `references/worked-example.md`：一份完整主张集与对应产出。
