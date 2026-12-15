# 编辑协议：改已有插图而不破坏其余部分

编辑场景的风险不是"改不动"，是"改到了不该动的地方"。协议的目标是：每次修改可定位、可回滚、可证明其余部分没变。

## 1. 先盘点，再改

```bash
python scripts/edit_svg.py --source figure.svg --inventory-only
```

`inventory()` 输出每个可编辑对象：

```json
{"id": "bar-3", "kind": "rect", "text": null, "bbox": [x, y, w, h], "panel": "panel-result"}
{"id": "barval-3", "kind": "text", "text": "1180", "bbox": [...], "panel": "panel-result"}
```

选目标的三条规则：

1. 优先用 `id`（本 Skill 生成的 SVG 有稳定 id：`bar-<i>`、`elab-<entity>`、`note-<claim>`、`rellab-<relation>`）。
2. 没有 id 时用文本内容定位，但必须唯一；重复文本要求同时给 `panel`。
3. 仍不唯一 → 停止，输出候选列表。**宁可失败，不改错元素。**

## 2. 支持的编辑操作

`edit_spec.json` 是一个 `edits` 数组，按顺序执行：

| op | 参数 | 语义 |
|-|-|-|
| `replace_text` | `id, find, replace` | 在元素文本内替换子串；`find` 必须在原文中出现一次以上 |
| `set_text` | `id, text` | 整段替换文本 |
| `set_attr` | `id, attr, value` | 改几何/样式属性（`x`、`width`、`fill`…） |
| `replace_value` | `id, value` | 数值标签专用：替换文本并同步 `data-value` |
| `set_style` | `id, style` | 合并样式属性（`fill`、`stroke`、`font-size`…） |

语义约束（脚本会检查）：

- `replace_value` 只允许用在带 `data-value` 的元素上；新值必须是数字。
- `set_attr` 不允许改 `id`（会破坏证据映射）。
- 一次 spec 里对同一 `id` 的多次修改按顺序生效，最终值写进 `change_records.json`。

## 3. 修改记录

`change_records.json` 每条包含：

```json
{"op": "replace_value", "id": "barval-3", "before": "1180", "after": "1200",
 "bbox": [x, y, w, h], "reason": "", "verified": true}
```

`verified` 表示该元素在编辑后仍能被解析且几何有效。缺元素或解析失败 → 该条 `verified=false`，整次编辑判失败。

## 4. 结构 diff 与像素比对

- `diff(before_svg, after_svg)`：按 `id` 比较属性集合，输出 `added / removed / changed`。预期结果是"只出现我指定的 id"。
- `pixel_compare(before_png, after_png, bboxes)`：计算目标区域之外的像素差比例。默认阈值 0.004（0.4%）。超过 → 说明改动扩散了（例如样式继承、字体替换），必须排查，不要调高阈值了事。

像素比对的已知限制：抗锯齿会在文字边缘产生 1–2 px 差异；所以只统计目标 bbox 之外的区域，并且对差异像素做亮度阈值过滤（±8）。

## 5. 编辑后必须重跑

```bash
python scripts/export_artifacts.py --svg output/figure_edited.svg --out output
python scripts/validate_artifacts.py --work work --out output
```

至少要重新检查：文字是否溢出（V05）、图表柱高是否仍与数值成比例（V06）、证据是否仍闭合（`validate_evidence.py`）、导出是否有效（V08/V09）。

## 6. 常见编辑事故

1. 改了 `<text>` 但没改 `data-value`，图表标签与柱高不一致（V06 会抓到比例不符）。
2. 用 `set_text` 把两行文本塞进单行，宽度溢出面板（V05 抓到）。
3. 直接把 `<text>` 换成 `<path>` 轮廓——源文件从此不可编辑，违反交付要求。
4. 批量正则替换"所有 1180"——把轴刻度、注释里的同名数字一起改了。
5. 编辑后只导 PNG，不重生成 PDF，两份产物不同步。
