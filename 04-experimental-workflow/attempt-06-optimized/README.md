# SciWorkflow

Evidence-Constrained Scientific Apparatus and Workflow Diagram Skill

版本：见 `VERSION`（当前 **1.4.0**：参数来源/单位审计改为 fail-closed，取消参数行截断并让节点随全部参数扩展；运行流程见 `SKILL.md`）。

## 它做什么

把科研材料转成可追溯、可编辑的图：

1. 读真实输入（`case.json`、`task.md`、PDF/文本/JSON/SVG 材料），不按文件名猜内容；保留原始 `output_contract`。
2. Agent 建立显式语义模型（实体、接口、关系、步骤、阶段、证据、不确定性），并做两轮科学关系复核；程序将结构化复核记录单独保存（`relation_review.json`）。
3. 程序做 16 项拓扑与证据检查（证据存在性、端点/条件覆盖、否定冲突、实体与步骤参数及单位绑定）；`parameter_audit` 逐参数记录数值和单位在引文中的共现结果。缺证据、数值未出现或单位未与数值绑定会使 TC-11/TC-16 判为 `fail`，从而阻止 `complete` 状态；全部参数行进入图稿，节点高度随内容扩展，不截断或省略。
4. 确定性布局 → 可编辑 SVG（稳定 id、真实文字、图例由实际类型生成，条件节点/阶段层级/符号—文字分区有明确视觉编码）。
5. 真实渲染 PNG/PDF，并实测尺寸、墨迹率、PDF 文本可提取性、跨后端一致性。
6. 按案例 `output_contract` 精确组装 `result.json`：支持递归 JSON Schema 子集、空容器与 null 区分、`additionalProperties`、`const`、范围/长度约束、合同状态语义映射和 Agent 字段映射；无法映射或不能表达的字段如实报告而不是编造。
7. 支持已有 SVG 的对象级保源编辑（嵌套组、联动文字、折线/简单路径端点、CSS class 覆盖、目标区域颜色验证）；复杂变换/曲线明确报告限制。
8. 重复使用输出目录时按 `run_manifest.json` 清理旧产物，文件引用必须位于真实输出根内且为本次运行的真实格式产物。

## 快速开始

```bash
python scripts/case_adapter.py --case-dir ./my_case --out ./out/case_adapter.json
python scripts/run_workflow.py --case-dir ./my_case --out ./out --spec ./my_case/spec.json [--field-map ./field_map.json]
```

最小输入见 `examples/minimal_input.json`，用法见 `examples/example_usage.md`。

## 依赖

必需：Python 3.10+ 标准库。可选（探测成功才启用）：`cairosvg`（首选 SVG→PNG/PDF）、Chrome/Chromium 或 Edge（备选渲染与交叉验证）、`PIL`（图像测量）、`fontTools`（字体覆盖检查）、`pdftotext`（PDF 文本抽取）、`jsonschema`（完整 JSON Schema 交叉校验）。

任一可选依赖缺失时自动降级，并在 `render_report.json` / `environment_report.json` / `output_validation.json` 中记录实际状态（`validator_engine`、`unsupported_constraints`）。

## 边界

- 不判断实验方案本身的科学合理性，不做数值拟合、CAD、精确工程制图或仿真。
- 不联网、不调用外部 LLM API、不携带二进制字体。
- 符号是示意图元，不是工程图；材料未说明的结构不补；科学关系复核仍以 Agent 判断为主，程序关键词覆盖检查不是完整语义证明。

## 状态

V1.4.0 正式候选版本：参数审计 fail-closed 与无截断参数布局完成定向测试、端到端回归、公开 GitHub 版本同步与提交前检查后用于再次正式提交。

## 许可

未附许可证文件。作品权属与公开授权由作者决定。
