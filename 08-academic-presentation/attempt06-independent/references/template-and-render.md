# 模板、起始文稿与渲染

## 母版复用

给了 `template.pptx` 就打开它、沿用其母版与版式，只追加页面，不重建主题。版式按占位符类型匹配（`title` / `center_title` / `body` / `object` / `picture`），匹配结果写进 `template-usage.json` 的 `layout_map`。

一条容易忽略的事：把 4:3 母版的幻灯片尺寸改成 16:9，**占位符不会跟着变形**。内置模板在生成时显式重排了各版式占位符的几何；换成外来母版时若发现正文框明显偏窄，先确认这一点，不要靠缩字号硬塞。

## 起始文稿适配

`--starting-deck` 用于用户已有初稿的情形：

- 原有页全部保留，逐页记录 `_spTree` 的 SHA-256。
- 计划里的封面页被跳过（已有封面不重复生成），其余页追加在其后。
- 保存后重新打开成稿，比对前 N 页的哈希，结果写入 `preserved.verified_intact`；不一致时记录 `preserved_slide_drift` 并由核查判错。
- 原有页不补讲稿，也不参与数值核查——它们不是本次生成的。

## 图片

图片**按比例内嵌，不裁切**。PowerPoint 的占位符填充默认按裁切铺满，横图塞进方框会切掉两端的数据——这正是柱状图最后一条柱消失的原因。实现上先比纵横比，差异小于 12% 才用占位符填充，否则按"contain"方式等比放置并居中，并在 `change-log.json` 记 `picture_contained`。

图源小于 600×400 像素时记 `low_resolution_figure`，提示投影或打印会发虚，但不阻断。

## 字体

`--font` 指定字体时，先查 `capabilities.json` 的已装字体表；缺失则替换为 `Calibri` 并把替换范围（受影响 run 数）写进 `change-log.json` 的 `font_missing`。表格类密集页不要用小于 12 pt 的正文字号。

## 渲染后端

顺序是 PowerPoint COM → LibreOffice → 仅 PDF 位图。COM 路径调用本机 PowerPoint 导出 PDF 与 1600×900 PNG，产物是真实渲染，不是代码画的示意图。

两个实操要点：

- PowerPoint 进程偶尔在 `Quit()` 后滞留，锁住下一次打开。渲染脚本记录启动前的进程 ID 快照，只强制结束本次新增的实例，三次尝试之间间隔 3 秒。
- 导出的 PNG 文件名随界面语言变化（`幻灯片1.PNG` / `Slide1.PNG`）。渲染后统一改名为 `slide-NN.png`，便于跨语言复用与比对。

渲染失败时 `render-report.json` 记 `status: unavailable` 与原因，**不生成占位图冒充预览**，结果状态压为 `partial`。

## 渲染后的图像检查

对每页算三个量：非白像素占比 `ink_ratio`、灰度标准差 `gray_std`、底部 3% 条带的墨量 `bottom_strip_ink`。经验阈值：`ink_ratio < 0.005` 视为空白页，`> 0.55` 视为拥挤。这两个阈值只能拦住极端情况，版式是否好看仍需人眼确认。
