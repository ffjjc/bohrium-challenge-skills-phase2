# 证据规则

图稿里的每一句话、每一个箭头都要能指回材料的一处位置。本文件规定定位格式、覆盖要求、Agent 模型的核对方式与失败处置。

## 1. 定位格式（locator）

| 材料类型 | locator 形态 | 示例 |
|-|-|-|
| 纯文本 / Markdown | `sentence <n>` | `sentence 12` |
| PDF | `p.<page> sentence <n>` | `p.3 sentence 12` |
| 结构化 JSON | `<file>#<pointer>` | `materials/spec.json#/interactions/2` |

`sentence` 编号为该文件内按换行与句末标点切分后的序号，从 1 开始；页码来自 `pdftotext -layout` 输出的 `[p.N]` 标记。同一句跨页时以起始页为准。

## 2. 覆盖要求

1. 每个实体至少一条证据（`S201` P0 若缺失）。
2. 每条关系至少一条证据，且证据 `quote` 必须非空（`S207` P1 若为空）。
3. 每条数据映射必须有来源字段（`S206` P0 若无）。
4. `run_status.json` 的 `provenance.interaction_coverage` 报告「有关系绑定证据的边 / 全部边」，必须为 1.0 才算证据链完整。

## 3. Agent 模型核对（`model-check` / `run --bioir`）

| 码 | 严重度 | 触发条件 | 处置 |
|-|-|-|-|
| `M001` | P0 | 模型不是对象，或 entities/interactions 不是数组 | 拒绝渲染 |
| `M002` | P0 | 实体/关系没有证据，或证据缺 file/locator/quote | 状态降为 partial |
| `M003` | P0 | 实体无 id/name、id 重复、关系端点未声明 | 状态降为 partial |
| `M004` | P0 | 证据指向的文件不是 case 声明的材料 | 视为伪造来源 |
| `M005` | P1 | `p.N sentence M` 无法解析，或引文不在该句内 | 需 Agent 重读 |
| `M006` | P0 | 引文在材料中逐字找不到（忽略空白差异） | 视为编造引文，不允许 success |
| `M007` | P0 | 实体类型或关系类型不在白名单 | 拒绝该条 |
| `M008` | P0 | 否定关系同时带正/负极性；或 negated 与 not_required 混用；或 not_required 带正/负极性 | 语义冲突 |
| `M009` | P1 | 复合物 `members` 列出未声明实体；未知 `membrane_association` | 需补声明 |
| `M010` | P1 | 模型未声明 `semantic_review.status`；未知 modality | 记为待复核 |
| `M011` | P1 | 关系标为 `unsupported`：不画，转写为 `unsupported_claim` 未决项 | 记录，不渲染 |
| `M012` | P1 | 转运关系的源实体已画在目的区室，又画到同一区室：起点区室可能未声明 | 需按原文改 `compartment` |
| `M013` | P0 | 关系引文以主动/被动语态表明端点顺序与模型方向相反 | 拒绝方向反转，按原文改正 |
| `M014` | P1 | 关系引文未提到一个或两个端点，可能为无关引文 | 必须由原生 Agent 重读材料复核，不得自动视为支持 |
| `M015` | P0 | 模型 `case_id` 与 `case.json` 权威值不一致 | 以 `case.json` 为准；模型不得覆盖 |
| `M016` | P0 | 数据映射来源缺失、文件不存在或数值在来源定位中找不到 | 不将未验证数值画成确认事实 |
| `M018` | P1 | 数据映射标为 missing 却带数值 | 缺失值不得当 0 或数值 |
| `M019` | P2 | 缺少 `semantic_review.relation_reviews` 逐条原生复核记录 | 补全原生 Agent 复核记录 |
| `M020` | P1 | 引文含明确条件（under/when/after/in the absence of/in this strain 等）但关系未携带 | 按原文补条件或明确降级 |
| `S216` | P0 | 数据映射来源未通过真实数据文件校验 | 修复来源或移除数值声明 |
| `S217` | P1 | 缺失值同时携带数值 | 缺失值只作缺失标识 |

`model-check` 输出 `stats.quotes_found` / `quotes_missing` / `locators_checked`，`run_status.gates["2_evidence_location"]` 复用同一统计。引文核对只证明"这句话在材料里"，不证明"这条关系是材料想说的"；后者由 `semantic_review` 与 `gates["3_agent_semantic_review"]` 明确标出来源（`agent_reviewed` 或 `structure_only`）。

## 4. 证据强度分级

| 级别 | 材料表述 | 图上处理 |
|-|-|-|
| 明确 | "A activates B"、"A 抑制 B" | 实线 + 极性图元 |
| 修饰 | "A phosphorylates B" | 修饰徽标，不画极性 |
| 结合 | "A binds B"、"A 与 B 结合" | 圆点端点的无向线 |
| 条件 | "under hypoxia"、"in the absence of X"、"in this strain" | 正常图元 + `conditions` 记录 + 图注逐条列出 |
| 否定事件 | "A does not activate B"、"A 不激活 B" | 灰色虚线 + 红色叉号；`effect="negated"`，不带极性 |
| 非必需 | "B is not required for C"、"dispensable" | 点线 + 空心圆 + `not required`；`type="requirement"`、`effect/modality="not_required"`，不带极性、不画叉号 |
| 含糊 | "may activate"、"可能促进" | 点线 + `?` + `uncertain` + 图例说明 |
| 未确定 | 方向、区室或结合成员未写明 | 记入 `unresolved`；关系保留时 `modality="unknown"` 点线 + `?`，不补造 |
| 无依据 | 模型标 `unsupported` | 不画，写 `unsupported_claim` 与 `exceptions` |
| 相关 | "correlates with"、"与……相关" | 关联线 + 明确不称因果 |

## 5. 不得做的事

- 不得用「领域常识」补 locator。
- 不得把摘要或二手描述当作原始证据位置；若只有二手来源，`material_report.json` 必须记 `source_type: secondary`。
- 不得为了让覆盖率达到 1.0 而给关系编造引文。
- 不得把回退解析器产出的 `structure_only` 证据改标为 `agent_reviewed`。

## 6. 证据与产物的一致性

- `bioir.json` 是证据的权威副本；`figure.svg` 中 `data-src` 属性（编辑用例）与 `rel:`/`entity:` 的 `id` 必须能对回 `bioir.json` 的条目。
- 编辑已有 SVG 时，原图若没有 `data-src`，`edit_report.json` 记录 `provenance: "inherited-from-input-svg"`，不得新增伪证据。

## 7. 审计路径

复核者按以下顺序即可独立验证：

1. 打开 `run_status.json` 看 `p0/p1`、`gates`（结构 / 证据定位 / Agent 复核 / 待处理）与 `provenance`。
2. 打开 `bioir.json` 的 `evidence` 数组，逐条对照材料原文；`reviewed` 字段说明该条是否经过 Agent 复核。
3. 打开 `figure.svg`，按 `id` 找到对应图元。
4. 打开 `result.json` 与 `contract_report.json`，核对字段、磁盘状态与合同违规码。
