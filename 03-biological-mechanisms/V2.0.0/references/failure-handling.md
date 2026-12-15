# 故障处理

本文件列出可预见的失败输入与对应处置。原则：**能降级就降级并说清，不能降级就停下并说清，绝不用看似完整的产物掩盖缺失**。

## 1. 输入侧

| 情况 | 处置 | 证据位置 |
|-|-|-|
| 必需材料文件不存在 / 读不出，且没有可替代的结构化输入 | 不出图：删除该输出目录中上一次运行留下的 `figure.*`，退出码 3，`status=failed` | `run_status.limitations`、`material_report.required_missing` |
| 部分可选材料缺失但其余材料可读 | 正常出图，`status=partial`，逐条列出缺失文件 | `material_report.optional_missing` |
| 材料可读但抽不出任何实体/关系（生成任务） | 视为失败：不输出空图冒充结果，退出码 3 | `run_status.limitations` |
| 任务明确要求空图 | 允许，需在 `requirements` 中声明 `empty_allowed` | `requirement_report.json` |
| 材料有实体但无任何关系线索 | 只画实体 + `Unspecified` 带；在报告中列为「未连接陈述」 | `material_report.unlinked` |
| 关系缺方向（"A 与 B 相关"） | 画关联虚线，不画箭头；不猜方向 | `interactions[].type=association` |
| 原文否定（"A does not activate B"） | 画灰色虚线 + 红色叉号，`effect=negated`，并记 `negated_statement` 不确定性 | `interactions[].negated` |
| 同一句两个分句（"A activates B and B inhibits C"） | 按分句拆成两条关系，不合并、不丢弃 | `bioir.interactions` |
| 同名基因/蛋白 | 按 hints 或上下文拆成两个实体，标签带 `gene`/`protein` 后缀 | `S201` 覆盖检查 |
| 数据与图示矛盾（文本说激活、数据说下调） | 两者都保留，图面按文本画极性，数据用编码通道，并在 `agent_review_required` 标注 | `run_status.summary.agent_review_required` |
| 材料语言与字体不匹配（中文缺字体） | 标签改用 ASCII 标识符渲染，图题注明 fallback，报 `G110` | `run_status.font_mode` |
| `task.md` 提出的要求 | 写入 `requirement_report.json`；未满足则 `status=partial`，不静默忽略 | `run_status.requirements` |

## 2. 渲染侧

| 情况 | 处置 |
|-|-|
| 无 CJK 字体 | 见上；不得输出方块乱码 |
| 标签超框（`G104`） | 一次受限修复（加宽列距）后重检；仍超框则报告，`bioir.json` 保留全名 |
| 节点/边碰撞（`G101`/`G102`） | 一次受限修复：`COL_GAP += 0.55` 重排；仍不过则 `partial` 并逐条报告 |
| 尺寸映射导致重叠（`G112`） | 报告缩放后重叠的节点对，不静默接受 |
| 图例挤压节点（`G105`） | 图例高度按网格与编码条目分别预留 |
| 渲染器异常 | 捕获异常，记录 `render failed on attempt N: <type>: <msg>`；不生成伪造图件，`status` 降为 `partial`/`failed`，其余报告照常写出 |
| 导出失败（`G108`/`G109`） | 保留已生成的产物，`status=failed`，不补占位文件（`O203` 禁止空文件） |
| SVG 文本被转成路径（`G113`） | 报告不可编辑，不声称可编辑 |

## 3. 编辑侧

| 情况 | 处置 |
|-|-|
| 目标 id 不存在 | 列出可用 id；`editcase` 记为失败并写 `result.json` |
| 仅给出可见文本（来自 task.md） | 先按文本精确定位，再做包含匹配；仍找不到则失败并列出可用 id |
| 改动波及非目标对象 | `diff_svg` 报 `non_target_changes`，`edit_report` 中逐条列出 |
| 关系类型切换 | 按杆件切线重算端点图元（横杠垂直于杆件），必要时移除 `marker-end`；共享 marker 不改写 |
| 无 `id` 元素或共享 marker | 保真审计逐项比对，确认未被改写 |
| 回渲染缺 `svglib`/`pdftoppm` | 仅出 SVG，报告缺件原因，不伪造预览 |
| 编辑未产生任何变化 | `status=failed`，不把"没改"报告成成功 |

## 4. 合同侧

| 情况 | 处置 |
|-|-|
| 无机器可读合同 | `contract_absent` + `O205`，`status=partial` |
| 字段无法从模型解析 | 记入 `unfilled`，不用空值占位；若必填则 `C001` P0 |
| 合同路径指向不存在的产物 | `C003` P0 |
| 合同含不支持的关键字（`oneOf` 等） | 记入 `unsupported_keywords`，状态最高 `contract_partial` |
| 合同枚举无法表达真实状态 | 保留真实状态，记 `contract_incompatible` + `C004`，运行状态降为 `partial` |

## 5. 时间与预算

- 默认预算 600 s，`--time-budget` 可调；使用单调时钟计时，按阶段写入 `run_status.timings_s`。
- 预算耗尽前 5 s 内不再开始绘制：保存语义模型与报告，`status=partial` 并在 `limitations` 中说明，不输出半张图。
- 修复最多一轮；第二轮仍不过直接 `partial`，避免无限重排。
- 密集图（>7 列）自动换行，避免画布无限变宽。
- 600 s / 24 次请求是工程目标，不是已验证的官方限制；本机实测单用例耗时见 `Q03-V1.1-Test-Summary.md`。

## 6. 停止条件

出现以下任一情况时停止并报告，不继续产出：

1. 必需材料缺失且无法用结构化输入替代。
2. 存在 P0 且一轮修复无效（如实体无证据）。
3. 输出目录不可写或产物为空文件。
4. 渲染器连续两次抛异常。
