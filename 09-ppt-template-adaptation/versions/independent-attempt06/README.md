# AcadTemplate V2.2 (Independent Attempt 06)

把一份真实 PPT 模板与一份学术材料变成可继续编辑的幻灯片：版式继承模板、图表连着数据、图片不变形、
备注页保留，并且每一页都经过真实渲染检查。

## 本轮发布说明

- 发布标识：Independent Attempt 06 / V2.2（2026-12-15）。
- 相对 V2.1 的新增：组合形状（group）内部文本/表格/图表/图片递归纳入内容保真校验；每页计划数值逐页核对（`planned_number_check`）；
  `evidence_map.json` 增补 `claim`、`layout_name`、`source_title`、`source_excerpt`、group 子对象与 `numbers_checked`。
- 核心实现来源：本工作区 2026-12-15 的 V2.0/V2.1 成果（含 V1.0 → V1.1 → V1.2-RC2 → V2.0 迭代）；V2.2 在其上增量修改并重新回归、冻结、公开与提交。
- 验证基线：V2.0 回归 58 PASS / 0 FAIL（生成 22、迁移 16、高密度 11、V2.0 反例 9）；V2.2 另执行三例端到端复跑与递归负例测试。
- 公开位置：`bohrium-challenge-skills-phase2/09-ppt-template-adaptation/versions/independent-attempt06/`。

## 它做什么

| 输入 | 处理 | 输出 |
| --- | --- | --- |
| `.pptx` / `.potx` 模板 | 解析母版、版式、主题、占位符几何与固定装饰 | `template_profile.json` |
| 旧 PPT 或图片/PDF 材料 | 逐页抽取文字、表格、图表（含内嵌 xlsx）、图片、备注 | `content_manifest.json` |
| 页数与顺序约束 | 先硬约束，再按可复核的分数选版式 | `layout_plan.json` |
| 选定版式 | 以模板为基座生成 slide，占位符省略 `a:xfrm` 以继承样式 | `adapted.pptx` |
| 成品 | 结构校验 + 内容保真校验 + 事实校验 + 真实渲染 | `fidelity_report.json`、`render_report.json`、`previews/` |
| 逐对象迁移记录 | 每个源形状的去向与原因 | `migration_manifest.json` |

## 快速开始

```bash
python scripts/run.py --case /input/case.json --input-dir /input \
    --out /app/output --work /app/work --budget 900
```

只有材料、没有旧 PPT 时：

```bash
python scripts/run.py --case /input/case.json --input-dir /input --plan plan.json \
    --mode generate --facts facts.json --out /app/output --work /app/work
```

结果写入 `/app/output/result.json`，字段由 `case.json` 的 `output_contract` 决定；
合同中不存在的字段不会被编造，缺失的必填项记入 `contract_mapping.json`。

## 依赖

- Python 3.10+ 标准库（`zipfile`、`xml.etree.ElementTree`）；不依赖 python-pptx 生成成品。
- 渲染后端任选其一：`office-renderer`、LibreOffice（`soffice`）、Windows PowerPoint（COM）。
- `pdftoppm` / `pdftotext`（poppler）用于栅格化与逐页文本抽取；缺失时预览降级但不伪造。

## 设计要点

1. **继承而非模拟**：成品 slide 指向模板真实版式，页脚、标识、配色、字体由 PowerPoint 继承。
2. **原生对象迁移**：表格保持 `a:tbl`，图表保持 `c:chart` 与其内嵌工作簿，图片按原纵横比放置。
3. **可审计的选择**：每个候选版式的分数与分项写入 `layout_plan.json`，权重在 `rules/layout_policy.json`。
4. **诚实的降级**：缺图、缺字体、密度过高、角色无法判定都写进 `unsupported` / `uncertainty` / `migration_manifest.json`，不静默删除、不谎报完成。

## 目录

```
SKILL.md              运行契约与工作流
SUBMISSION.md         本次提交说明
scripts/              ooxml、模板解析、内容抽取、版式匹配、生成、校验、渲染、合同适配、入口
rules/layout_policy.json
references/method.md  评分模型、几何映射、降级策略
references/runtime_and_limits.md  路径契约、预算、依赖与已知边界
references/example.md 三个本地案例的输入与结果
```
