# SciWorkflow

Evidence-Constrained Scientific Apparatus and Workflow Diagram Skill

版本：见 `VERSION`（当前 **1.1.1**，在 V1.1.0 基础上做安全与语义修复，行为说明见 `SKILL.md` 第八节）。

## 它做什么

把科研材料转成一张可追溯的图：

1. 读真实输入（`case.json`、`task.md`、PDF/文本/JSON/SVG 材料），不按文件名猜内容；
2. 由 Agent 建立显式语义模型（实体、接口、关系、步骤、阶段、证据、不确定性）；
3. 程序做拓扑与证据校验（15 项检查，证据存在性与支持性分层）；
4. 确定性布局 → 可编辑 SVG（稳定 id、真实文字、图例由实际类型生成）；
5. 真实渲染 PNG/PDF，并实测尺寸、墨迹率、PDF 文本可提取性、跨后端一致性；
6. 按案例 `output_contract` 组装 `result.json`，无法映射的字段如实报告而不是编造；
7. 支持对已有 SVG 的对象级保源编辑，并核对未涉及对象未变。

## 快速开始

```bash
python scripts/environment_probe.py --output-dir ./out --out out/env.json
python scripts/run_workflow.py --case-dir ./my_case --out ./out --spec ./my_case/spec.json
```

最小输入见 `examples/minimal_input.json`，完整用法见 `examples/example_usage.md`。

## 依赖

必需：Python 3.10+ 标准库。
可选（探测成功才启用）：`cairosvg`（首选 SVG→PNG/PDF）、Chrome/Chromium 或 Edge（备选渲染与交叉验证）、`PIL`（图像测量）、`fontTools`（字体覆盖检查）、`pdftotext`（PDF 文本抽取）。

任一可选依赖缺失时自动降级，并在 `render_report.json` / `environment_report.json` 中记录实际状态。

## 边界

- 不判断实验方案本身的科学合理性，不做数值拟合、CAD、仿真、排版。
- 不联网、不调用外部 LLM API、不携带二进制字体。
- 符号是示意图元，不是工程图；材料未说明的结构不补。

## 状态

`NON_COMPETITION_PROTOTYPE`：本版在未取得主办方关于外部模型/多模型协作/材料使用的明确许可前，仅作为公开题面基础上的通用技术验证原型，不作为正式参赛候选，未提交、未推送。

## 许可

未附许可证文件。作品权属与公开授权由作者决定，本仓库不预设。
