# 生物学语义规则

本文件规定 BioIR 中实体、关系与修饰的语义边界。规则的目标是：**图上看到的东西必须能由材料里的句子支撑，且不能被图元夸大**。

## 1. 实体类型（八类）

| 类型 | 判据 | 图元 |
|-|-|-|
| `gene` | 材料写基因名、启动子、位点、等位基因 | 蓝色矩形 |
| `protein` | 材料写蛋白、激酶、受体、转录因子 | 绿色矩形 |
| `complex` | 材料写「复合物」「heterodimer」「complex」或两个以上亚基并列 | 圆角矩形 |
| `family` | 材料写「家族」「family」，指多个旁系同源成员 | 带双边框矩形 |
| `process` | 材料写「损伤」「应答」「凋亡」等过程名词，非分子 | 菱形 |
| `compartment` | 细胞外、膜、胞质、核、细胞器 | 区室带（不作为节点） |
| `small_molecule` | 代谢物、药物、离子、第二信使 | 六边形 |
| `phenotype` | 增殖、存活、衰老等表型输出 | 椭圆 |

判据冲突时的优先顺序：材料明确写出 > 命名形态（全大写且无 "protein" 后缀仍可能是 gene，需看上下文）> `entity_hints` 显式声明。**同名基因与蛋白必须分成两个实体**（如 `TP53 gene` 与 `TP53 protein`），不得合并。

## 2. 关系类型与极性

| 关系 | 语义 | 是否带极性 |
|-|-|-|
| `activation` | 促进、上调、诱导、驱动 | 正 |
| `inhibition` | 抑制、阻遏、降解 | 负 |
| `expression_regulation` | 调控转录/表达，方向由材料给出 | 正/负 |
| `binding` | 物理结合，无方向 | 无 |
| `phosphorylation` / `dephosphorylation` | 修饰事件 | 无 |
| `ubiquitination` | 泛素化修饰 | 无 |
| `transport` | 位置转移（含入核/出核） | 无 |
| `recruitment` | 招募到某位置/复合物 | 无 |
| `association` | 仅相关、共变、共定位 | 无 |

**硬规则**：修饰类与结合类关系不得携带 `positive`/`negative`。材料若写「磷酸化激活 X」，应拆成两条：`A —phosphorylation→ X`（修饰）+ `A —activation→ X`（仅当材料同时明确说激活）。仅写「磷酸化」时只画修饰。

## 3. 方向判定

- 主动语态：`A activates B` → A→B。
- 被动语态：`B is activated by A` → A→B（脚本按 `by` 反转）。
- `B is induced by A`、`B is repressed by A` → 同样反转。
- 无方向线索的句子只建实体，不建关系，并记入 `material_report.json` 的未连接陈述。
- 同一对实体上出现相反极性的两条关系（矛盾陈述）时，两条都保留、都画，交由 `S208`/人工复核标记，不得自行选一条。

## 4. 区室与膜

- 区室来自材料明示（"in the nucleus"、"分泌到胞外"）或 `entity_hints[].compartment`。
- 未写区室的实体进入 `Unspecified` 带，不得猜。
- 只有材料明确写跨膜/受体/膜蛋白时，实体才放入 `plasma_membrane` 带；否则 `S205` 报警。
- 膜带以双线表示，跨膜事件画成穿过膜带的连线。

## 5. 条件、否定与不确定性

- **条件**（"under hypoxia"、"in the absence of X"、"当……时"）：关系本身保留，条件写入 `conditions`，图元不变；条件的适用范围以所在分句为准，不向整段外推。原文有没有条件，图上就带不带条件，不得由 Agent 自行补全。
- **否定**（"A does not activate B"、"A 不能抑制 B"、"A 不激活 B"）：关系保留但 `effect="negated"`、`negated=true`，图元为灰色虚线 + 红色叉号，同时记 `negated_statement` 不确定性。否定关系不得携带正/负极性（`S209` P0）。
- **双重否定**（"does not fail to activate"、"不无可能"）：不推断最终极性，记入 `unresolved` 交由复核；不默认按肯定处理。
- **含糊词**（may / might / could / 可能 / 提示 / 似乎）：`uncertain=true`，图元改虚线并加 `?`，原文极性保留，`S202` 提示复核。
- **矛盾陈述**（同一对实体上相反极性）：两条都保留、都画，`S210`（P2）列出，不自行选一条。
- **未决项**：端点不唯一、指代不明、双否定等写入 `unresolved`，`S211`（P2）逐条列出，并计入 `run_status.gates["4_pending"]`。

## 6. 证据的复核状态

| `reviewed` | 含义 | 允许出现在 |
|-|-|-|
| `agent_reviewed` | 由运行时 Agent 阅读材料后写入，且引文通过逐字核对 | Agent 语义模式的证据 |
| `structure_only` | 由回退解析器生成，只保证结构合法，不保证语义判断 | `run --bioir` 之外的运行 |
| `pending` / 空 | 尚未复核 | 会被 `gates["4_pending"]` 计入，不得声称已复核 |

## 7. 什么不该画

- 材料没有的中间分子（"A 激活 C" 不因常见通路而补 B）。
- 由命名相似推断的家族归属。
- 由「相关」推断的因果。
- 由「表达变化」推断的蛋白活性变化。
- 把原文否定改写成肯定，或把条件性陈述画成无条件成立。

