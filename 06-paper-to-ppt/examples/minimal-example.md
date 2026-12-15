# 最小示例

以下命令在包含 `case.json`、`paper.pdf`、`template.pptx` 的目录下执行；`SKILL_DIR` 指本技能目录。

## 1. 准备

```
python "$SKILL_DIR/scripts/discover_case.py" --case case.json --out work
python "$SKILL_DIR/scripts/discover_runtime.py" --out work
python "$SKILL_DIR/scripts/extract_paper.py" --pdf paper.pdf --out work/source-1
python "$SKILL_DIR/scripts/inspect_template.py" --pptx template.pptx --out work
```

产物：`work/case_contract.json`、`work/capabilities.json`、`work/source-1/evidence_index.json`、`work/template_analysis.json`。

## 2. 写规划

按 `references/slide-plan-schema.md` 写 `work/plan.json` 与 `work/claims.json`。论点必须引用 `evidence_index.json` 中真实存在的 ID。

## 3. 生成与渲染

```
python "$SKILL_DIR/scripts/build_deck.py" --plan work/plan.json --out work/deck.pptx --manifest work/build_manifest.json
python "$SKILL_DIR/scripts/render_deck.py" --pptx work/deck.pptx --out work/render
```

`work/render/` 应包含 `deck.pdf`、`slide-01.png`…、`contact-sheet.png`、`render_manifest.json`，且 `page_count_match` 为 true。

## 4. 双重校验

```
python "$SKILL_DIR/scripts/validate_deck.py" --pptx work/deck.pptx --template template.pptx --out work/layout_validation.json
python "$SKILL_DIR/scripts/validate_evidence.py" --evidence work/source-1/evidence_index.json --claims work/claims.json --out work/science_validation.json
```

两者 P0 为 0 才算通过。

## 5. 收尾

```
python "$SKILL_DIR/scripts/finalize_result.py" --case-contract work/case_contract.json --artifacts work --data work/result_data.json --out work/result.json
```

`result_data.json` 提供 `slides`（逐页 claim_id 与 evidence_id）、`uncertainty`、`changes`、`status`。

## 预期产物

```
work/
  case_contract.json  capabilities.json  template_analysis.json
  source-1/evidence_index.json  source-1/figures/*.png
  plan.json  claims.json  deck.pptx  build_manifest.json
  render/deck.pdf  render/slide-*.png  render/contact-sheet.png  render/render_manifest.json
  layout_validation.json  science_validation.json  result.json
```

## 常见偏差

- PDF 无文本层：`evidence_index.json` 的 `evidence` 为空，需先 OCR；不要手写 evidence。
- 模板无备注母版：`deckio` 会自动补 `assets/notesMaster.xml`，备注在 PowerPoint 中可见。
- 无 LibreOffice：Windows 上回退 PowerPoint COM，`render_manifest.json` 的 `renderer` 会写明，不能当作官方容器行为。
