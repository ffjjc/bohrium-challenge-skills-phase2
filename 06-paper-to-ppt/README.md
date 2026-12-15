# paper2deck

论文 PDF → 可编辑学术 PPTX。入口 `SKILL.md`；本文件只给最短上手路径与文件地图。

## 最短路径

1. `python scripts/discover_case.py --case case.json --out work`
2. `python scripts/extract_paper.py --pdf paper.pdf --out work/source-1`
3. 参照 `references/slide-plan-schema.md` 写 `work/plan.json` 与 `work/claims.json`
4. `python scripts/paper2deck.py run --work work`
5. 查看 `work/result.json` 与 `work/render/contact-sheet.png`

## 文件

```
SKILL.md                     技能说明与执行顺序
SUBMISSION.md                提交说明（范围、输入输出、限制）
scripts/deckio.py            OOXML 读写核心（标准库）
scripts/paper2deck.py        流水线入口
scripts/discover_case.py     契约与输入发现
scripts/discover_runtime.py  能力四分类记录
scripts/extract_paper.py     证据抽取与图表裁剪
scripts/inspect_template.py  模板分析
scripts/build_deck.py        按规划生成 PPTX
scripts/render_deck.py       PDF/PNG 渲染（LibreOffice 或 COM）
scripts/validate_deck.py     结构与版式校验
scripts/validate_evidence.py 数值/单位/归属/因果/图表校验
scripts/validate_pptx_content.py 成品文本/表格/图表/备注反向核验
scripts/validate_integrity.py 最终页数字绑定、条件保留与跨页一致性
scripts/validate_figure_integrity.py 嵌入图片与原图号/证据来源一致性
scripts/compose_result_data.py 页级溯源与 evidence_map
scripts/finalize_result.py   按契约组装 result.json
scripts/win_com_render.ps1   Windows 渲染兜底
references/                  规划、schema、修复循环
examples/minimal-example.md  完整示例
assets/notesMaster.xml       模板缺备注母版时的兜底部件
```

版本 V3.0.0（2026-12-15，基于 V2.0.0 深化的独立候选）。运行环境与限制见 `SUBMISSION.md`。
