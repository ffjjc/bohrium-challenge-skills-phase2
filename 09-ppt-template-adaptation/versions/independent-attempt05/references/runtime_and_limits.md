# 运行契约与边界

## 路径

| 用途 | 路径 |
| --- | --- |
| Skill 入口 | `/app/submission/SKILL.md` |
| 扫描根 | `/skills/weekly-skill` |
| 用例 | `/input/case.json`、`/input/task.md` |
| 工作目录 | `/app/work` |
| 输出 | `/app/output/result.json` 及同目录产物 |

## 预算与计时

- 单例 900 s、64 次模型请求、单次 16384 tokens（含推理）。
- 阶段耗时写入 `result.metrics.stage_seconds`，总耗时写入 `wall_seconds`。
- 渲染放在最后；剩余时间不足 150 s 时跳过渲染并把 `status` 降为 `partial`。
- 本 Skill 是确定性脚本，模型请求数为 0（`metrics.model_requests` 记为 `UNKNOWN`，不虚报省下的配额）。

## 未取得、因此不假设的接口

| 接口 | 状态 | 处理 |
| --- | --- | --- |
| `environment/resources.yaml` | 未取得 | 不读、不编造字段 |
| 官方 `output_contract` | 运行时才知道 | 运行时深度查找并适配三种形态 |
| `office-renderer` 调用参数 | 未取得 | 仅探测存在性，不猜命令行；有则记录 `interface_unknown` |
| `font-discovery` | 未取得 | 直接查询系统字体清单与 PDF 字体 |

## 已知边界

1. **多母版拼接**：解析可行；PowerPoint 对脚本拼接的第二母版结构报 0x80070570（文件损坏），
   故默认只在主母版内选版式。该项在本地标记为 PARTIAL，不作为已解决能力宣称。
2. **模板缺 notesMaster**：合成最小母版后 PowerPoint 可正常打开并保留备注；旧版模板的复杂备注样式不再继承。
3. **竖排文字版式**：识别并排除，不写入横排正文。
4. **源文本不改写**：空间不足时缩小字号或报告溢出，不删句、不改数。
5. **渲染后端差异**：PowerPoint COM 与 LibreOffice 的字体回落不同，预览以本机后端为准。
6. **COM 稳定性**：连续调用偶发 `0x80080005`，已实现两次重试；仍失败则标记渲染 BLOCKED。

## 退出码

| 码 | 含义 |
| --- | --- |
| 0 | 产出完成（`complete` 或 `partial`） |
| 1 | 无产物或构建失败 |
| 2 | 缺少模板/源文件/页计划，或在生成模式下缺输入 |
