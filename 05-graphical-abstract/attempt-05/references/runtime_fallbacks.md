# 运行退路：渲染后端、字体、PDF、画布

这份文件回答一个问题：某个依赖不存在时，怎样仍然交出可复核的产物，并且不把缺失说成成功。

## 1. 渲染后端探测

`export_artifacts.probe()` 依次尝试，只采用**真的产出非空文件**的后端：

| 顺序 | 后端 | 触发条件 | 能力 |
|-|-|-|-|
| 1 | cairosvg | `import cairosvg` 可用 | PNG + PDF，字体走系统 |
| 2 | rsvg-convert | PATH 中存在 | PNG + PDF |
| 3 | inkscape | PATH 中存在 | PNG + PDF |
| 4 | chromium 家族 | Chrome / Edge / Chromium 可执行 | PNG（headless screenshot）+ PDF（print-to-pdf） |

可用 `SGAB_RENDERERS` 环境变量限定顺序，例如 `SGAB_RENDERERS=chromium` 只用浏览器后端——这既是排障手段，也是测试手段（验证退路真的能出图，而不是只有代码分支）。

Chromium 后端要点：

- PNG：`--headless=new --screenshot --window-size=W,H --force-device-scale-factor=<scale> --hide-scrollbars`，外加一段把 SVG 内联进 HTML、去掉滚动条的包装页。
- PDF：`--print-to-pdf`，页面尺寸必须与画布一致，否则 V12 会报画布不一致。
- 中文：页面需声明 `font-family`，否则 SimHei/YaHei 可能不参与回退。

全部后端缺失时的行为：

1. 保留 SVG。
2. `export_report.ok=false`，`reason` 写明"no renderer available"。
3. `result.json.status = partial`，`uncertainty` 增加 `missing_export_backend`。
4. 不伪造 PNG/PDF，不放占位文件。

## 2. 字体

- 度量来源：`FontBook.metrics_source` 记录实际用的是 TrueType 度量还是经验回退（`pillow-truetype` / `approx`）。
- 回退链：`Arial → Helvetica → DejaVu Sans → SimHei → Microsoft YaHei → Noto Sans CJK`；中文缺字时按字符回退，而不是整体换字体。
- PDF 字体：优先嵌入；无法嵌入时转曲（文字变路径），并在 `result.json` 记 `pdf_text_outlined=true`——此时 SVG 仍是文本源文件，可编辑性不受损。
- V11 检查"字体度量是否来自真实字体文件"；`approx` 会被判失败，因为按经验宽度排版会在真实渲染时溢出。

## 3. PDF 无文本层

- `materials.read_pdf()` 用 `pdftotext -layout` 逐页取文。某页字符数 < 40 → 该页标 `ocr_required`。
- 处置顺序：
  1. 若同目录有同名 `.txt`/`.md`/`.docx` 文本版 → 用它，并记录用了哪个文件。
  2. 若环境有 OCR（tesseract）→ OCR 后把结果写进 `materials.json` 并标注 `extraction=ocr`。
  3. 都没有 → 明确报 `ocr_required`，只用题面与文件名做图，缺内容进 `uncertainty`。**不根据领域常识补造论文内容。**
- 图片材料同理：`read_image` 只记录尺寸与格式；无 OCR 能力时不"看图说话"。

## 4. 画布与尺寸

- 契约给了 `width/height` → 用它；没有 → 1200×750。
- 内容放不下时：换档位 → 删面板 → 减节点，最后才增大画布（且必须回写 `result.json.canvas`）。
- 契约要求固定尺寸（如 1800×1200 或 300 dpi 打印）时，缩放通过 `scale` 参数影响导出分辨率，不改逻辑坐标。
- V12 校验 SVG 的 `width/height/viewBox` 与 scene 画布一致；不一致说明有人手工改过文件。

## 5. 超时与部分交付

平台单案例 900 秒。脚本层面：

- 每个阶段 `_stage()` 记录耗时；`run_log.json` 里超过预算的阶段标 `over_budget`。
- Chromium 首次启动可能 3–8 秒；批量重复渲染时复用同一进程不在本 Skill 范围内，直接顺序执行即可。
- 时间不足时的最小可交付组合：`graphical_abstract.svg` + `result.json(status=partial)` + `validation_report.json`。**先保存，再优化。**

## 6. 失败信号一览

| 代码/字段 | 含义 | 处置 |
|-|-|-|
| `export_report.ok=false` | 无可用后端 | 交 SVG，标 partial |
| `verify_png.ok=false` | 尺寸不符或文件打不开 | 检查 `scale` 与画布；不要改阈值 |
| `verify_pdf.pages!=1` | 多页 | 说明 SVG 高度被放大；回查画布 |
| `FontBook.metrics_source=approx` | 字体未解析 | 安装字体或改字体名，不要接受近似度量 |
| `materials[].ocr_required` | 无文本层 | 见第 3 节 |
| `M8b error` | 校验脚本异常 | 视为校验未运行：`status=partial`，不得沿用旧报告 |
