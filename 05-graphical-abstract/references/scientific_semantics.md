# 科学语义：实体、关系与证据强度

这份文件只解决一件事：把一句科研表述翻译成图上允许出现的形状。翻译错了，图画得再漂亮也是错的。

## 1. 实体类别与选型

`narrative_spec.entities[].category` 决定节点图标。类别由材料决定，不由观感决定。

| category | 材料中的典型对象 | 图上表现 | 常见错误 |
|-|-|-|-|
| `molecule` | 蛋白、酶、ROS、离子、代谢物、核酸 | 小圆节点 + 键线 | 把"通路""信号"画成分子 |
| `cell` | 细胞系、原代细胞、菌、类器官 | 膜轮廓 + 核 | 把组织画成单细胞 |
| `tissue` | 组织切片、器官、类器官团块 | 多细胞簇 | 与 `cell` 混用于同一层级 |
| `material` | 涂层、薄膜、水凝胶、纳米颗粒、催化剂 | 颗粒/层片 | 把"材料"写成器件 |
| `device` | 电极、传感器、膜组件、反应器、芯片 | 矩形壳体 + 分层 | 把器件内部的材料画成器件本身 |
| `particle` | 液滴、囊泡、胶束、粉尘 | 分散小圆 | 与 `material` 混用 |
| `step` | 浸涂、退火、孵育、纯化 | 步骤徽标 | 把方法步骤画成实体 |
| `sample` | 血清、废水、海水、浆料 | 容器/液面 | 把样本画成处理后的产物 |

同一张图里，跨尺度的对象（分子 1 nm / 细胞 10 µm / 器件 1 cm）不得放在同一视觉层级上并排。要么用嵌套（器件里画材料，材料里画分子），要么分面板。

`entity_lexicon.json` 只在 spec 把 `category` 留成 `entity` 时兜底推断，推断结果会写 `category_source: "lexicon"`。材料与词表冲突时，以材料为准，手工改 spec。

## 2. 关系类型

| type | 含义 | 线型 | 端点 | 用例 |
|-|-|-|-|-|
| `causal` | A 引起/产生 B | 实线 | 箭头 | "N 掺杂使带隙变窄" |
| `activation` | A 激活/上调 B | 实线 | 箭头 | "光照激活 ROS 生成" |
| `inhibition` | A 抑制/阻断 B | 实线 | 平端（bar） | "抑制剂阻断通路" |
| `transport` | A 移动到 B | 实线 | 箭头 | "离子跨膜转运" |
| `containment` | B 位于 A 之内 | 无箭头 | 嵌套 | "涂层包覆颗粒" |
| `sequence` | A 之后是 B | 实线 | 箭头 | 流程步骤 |
| `comparison` | A 与 B 对照 | 无箭头 | 并列 | 处理组 vs 对照组 |
| `association` | 只观察到共变，机制未定 | 虚线 | 圆点 | "接触角随光照变化" |
| `adjacency` | 空间相邻，无方向 | 无箭头 | 无 | 膜与电极贴合 |
| `hypothesis` | 材料提出的推测，未验证 | 灰虚线 | 圆点 | "可能还存在第二条通路" |

`inhibition` 必须用平端而不是箭头：平端表示"阻断"，箭头表示"产生/流向"，两者在同行眼里是不同结论。

## 3. 因果还是相关：判定顺序

M3 对每条 `causal` 关系做三步检查：

1. 该关系的支撑句（`source_ids` 对应 excerpt）里是否出现因果线索词（`cause / induce / lead to / via / enable / attribute / oxidise / 导致 / 使 / 通过 / 因此 …`，完整表见 `neg.py: CAUSAL_CUES`）。
2. 是否出现相关线索词（`correlate / associate / accompany / 相关 / 伴随`）。
3. 两者都没有，或只有相关线索 → 自动降级为 `association`，记 `causal_downgraded`。

语义判断仍然由 Agent 做，脚本只做"文字里到底有没有因果表述"的核对。降级不是惩罚，是如实：材料只给了共现，图就不能给因果。

例子：

- "The visible-light activity **is attributed to** N doping, which narrows the bandgap" → 有 `attribut`、`narrow` → `causal` 成立。
- "The contact angle **drops** under illumination" → 只描述现象，无因果词 → 若标 `causal` 会被降级为 `association`；要保留因果，需要材料里还有"because/attributable to"之类的句子，并把它作为该关系的 excerpt。
- "Flux **correlated with** coating thickness" → 有 `correlat` → 只能是 `association`。

## 4. 证据绑定与强度

每条 claim 绑定 `source_ids`。M3 检查三件事：

1. excerpt 是否在 locator 指定位置附近（文本 `L<n>` ±3 行、PDF `p<n>` 页、表 `row <n>`）逐字出现；不在附近但在文件其它位置出现 → `locator_imprecise`；整篇找不到 → `excerpt_not_found`，该 claim 不上图。
2. claim 文本与该处上下文的相关度（CJK 二元组 + 英文词袋余弦，阈值 0.06）。低于阈值 → `evidence_rejected_as_irrelevant`，该来源被剔除；这个检查的意义是防止"随便贴一条引文"。
3. claim 文本里的数字是否在材料中出现（`_number_appears`，允许 1.2 与 1.20 这类格式差异）。找不到 → `number_not_found`，该 claim 不得上图。

`evidence_strength` 只允许 `strong / moderate / weak`，含义是**材料对该结论的支持程度**，不是图面美观度：

- `strong`：直接测量、有对照、有重复次数。
- `moderate`：单一测量或单一条件，缺对照。
- `weak`：趋势性描述、样本极少、作者自己用了 "may/might/可能"。

图上不显示 strength 字样，但它决定 M4 是否把该 claim 降级进图注（见 `narrative_compression.md`）。

## 5. 不确定性怎么写

`uncertainty` 字段写"材料明确说没做/没测/不知道"的内容，不写泛泛的免责声明。

- 好："biofouling resistance untested"（材料原话有 untested）。
- 好："no replicate count reported for flux"。
- 差："结果可能存在误差"——没有信息量，任何图都能写。

`result.json.uncertainty` 会汇总：spec 顶层 uncertainties + 每条 claim 的非空 uncertainty + M3/M4 的 warnings + 契约未解析项。评审按这个列表核对图上是否夸大了结论。

## 6. 常见语义错误清单

1. 把"方法步骤"画成"机制环节"——步骤是操作，机制是因果。
2. 把对照组的数值画进处理组柱子里（见 `validate_artifacts.py` 的 V06 分组色与 measurement 绑定）。
3. 箭头的 from/to 与句子主宾颠倒。判断方法：把箭头读成句子，主谓宾必须成立。
4. 把"未检测到差异"画成"无差异"。
5. 把材料里两个不同条件下的同一指标合并成一根柱。
6. 用同一个实体 id 指代两个不同材料（例如两种涂层都叫 "coating"）；应拆成 `coating_A`、`coating_B`。
