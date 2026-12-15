# 三个本地案例（合成数据）

三例都在本机用真实 PowerPoint 渲染验证过；文件内数值均为合成值，仅用于检验流程。

## A 生成：材料 → 5 页

- 输入：`aurora-学术汇报模板.pptx`（16:9，1 母版 11 版式）、`notes.md`、三张合成图、
  `plan.json`（5 页提纲）、`facts.json`（5 条数字）。
- 输出：`adapted.pptx` 5 页，`render/rendered.pdf` 5 页，`previews/page-1..5.png`。
- 校验：结构层 `pass`，事实层 5/5（78.4、91.3、3.1、72.8、120/200 均出现在成品文字中）。
- 版式：封面 → 标题版式；两页正文 → `slideLayout8`（右栏正文）；图文页 → `slideLayout8`；
  双图页 → `slideLayout4`（两栏，按列评分选中）。
- 溢出：正文按母版字号估算后对 3 页写入 `fontScale`，实测最大填充率 0.58。

## B 迁移：旧 4:3 六页 → 新模板

- 输入：`aurora-学术汇报模板.pptx` + `legacy-4x3-deck.pptx`（6 页：文字、要点、4×3 表格、原生折线图、
  两图 + 图注、结论；2/3/6 页有备注）。
- 输出：`adapted.pptx` 6 页，PPT 内页数 6，PDF 6 页，预览 6 张。
- 校验：`pass`；`inheritance_rate = 1.0`，全部页面 slide→layout→master→theme 链完整且版式哈希匹配；
  表格为原生 `a:tbl`，图表保留 `numCache` 与内嵌工作簿；图片纵横比最大偏差 0。
- 与基线对比：把同一份旧 PPT 直接改画布尺寸（`baseline`）后，`inheritance_rate = 0`，结构失败 6 项。

## C 压力：高密度 8 页

- 输入：`aurora-学术汇报模板.pptx` + `pressure-dense-8p.pptx`（长标题、双语密排、本机未安装字体
  `LXGW WenKai`、第 1 页图片关系指向已删除媒体）。
- 输出：`adapted.pptx` 8 页，PDF 8 页，预览 8 张；`status = partial`。
- 降级：损坏图片被丢弃并记入 `unsupported.missing_image`；8 页文字密度超过版式承载，保留原文并在
  `uncertainty` 中注明需作者删改；按合同 `field_list` 输出 5 个字段。
- 实测填充率 2.55（已应用 `fontScale` 0.62）；关闭字号修复时为 5.76，说明修复有效但不足以消解内容密度。
