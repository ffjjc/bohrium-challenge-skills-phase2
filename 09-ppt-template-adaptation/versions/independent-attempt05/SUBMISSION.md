# 提交说明

## 作品名称

AcadTemplate V2.1（Independent Attempt 05）—— 学术 PPT 模板与格式适配 Skill

## 一句话简介

以真实模板为基座生成或迁移学术幻灯片：继承母版与版式、保留原生图表/表格/备注、图片不变形，
并通过真实渲染与结构化校验证明结果，而不是声称结果。

## 版本与状态

- 版本：V2.1（Independent Attempt 05）。核心脚本与同日 V2.0 候选逐字节一致；本轮新增独立冻结、公开仓库目录、真实会话轨迹与正式提交记录，并更新说明文档版本标识。
- 状态：可在本地四例（生成 / 迁移 / 高密度压力 / 陌生 4:3 模板）端到端运行；V2.0 回归 58 项通过（22 + 16 + 11 + 9），本轮完成脚本语法检查与候选完整性复核
- 未包含：第 6 次及以后提交；对其他赛题的修改
- 来源披露：核心实现由本机同一工作区 2026-12-15 早些时候的开发会话完成（V1.0 → V1.1 → V1.2-RC2 → V2.0），本轮依据用户授权复用并按独立第 5 次提交重新冻结、公开与提交；未使用外部官方基线或隐藏评测材料

## 运行方式

```bash
python scripts/run.py --case /input/case.json --input-dir /input \
    --out /app/output --work /app/work --budget 900
```

生成模式追加 `--plan page-plan.json --mode generate`；有事实表时追加 `--facts facts.json`。

## 输入输出

- 输入：`/input/case.json`、`/input/task.md`，以及模板（`.pptx`/`.potx`）与材料（旧 PPT、图片、PDF）。
- 输出：`/app/output/result.json`、`adapted.pptx`、`render/attempt<N>/rendered.pdf` 与
  `render/attempt<N>/previews/*.png`，以及 `template_profile.json`、`content_manifest.json`、
  `layout_plan.json`、`task_constraints.json`、`migration_manifest.json`、`fidelity_report.json`、
  `render_report.json`、`change_log.json`、`evidence_map.json`、`discovery.json`、`contract_mapping.json`。
- `result.json` 的字段完全由 `case.json` 中 `output_contract` 决定；合同缺失时输出内部结构并把
  `_contract.source` 标注为 `absent`。

## 依赖

Python 3.10+ 标准库；渲染后端为 `office-renderer` / LibreOffice / Windows PowerPoint 之一；
`pdftoppm`、`pdftotext` 用于预览与逐页文本检查（缺失时预览标记 BLOCKED，不伪造图片）。

## 已知限制

- 多母版模板可解析，但 PowerShell 手工拼接的第二母版曾被 PowerPoint 判定文件损坏，故默认只在主母版内选版式。
- 仅支持 OOXML；`.ppt` 需先转换。
- 无渲染后端的环境不出预览图。
- 内容密度超过版式承载能力 2.5 倍时保留原文并报告，交由作者删改，不自动删句。

## 数据处理说明

本地测试使用的模板、旧 PPT、图片与数值全部为合成材料（文件内已标注 SYNTHETIC），
不代表真实实验数据；对外提交前应替换为实测数据。
