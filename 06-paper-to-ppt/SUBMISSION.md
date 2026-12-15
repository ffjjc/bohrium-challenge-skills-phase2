# Paper2Deck V3.0.0 提交说明

本目录是 Q06「论文转学术 PPT」的参赛 Skill 本体：`paper2deck` V3.0.0（基于第五次提交 V2.0.0 深化的独立候选）。入口为 `SKILL.md`，脚本在 `scripts/`，规则在 `references/`，示例在 `examples/`。运行只依赖 Python 标准库及已安装的 PDF/渲染工具；生成 PPTX 不依赖 python-pptx，python-pptx 只在本地测试造夹具时使用。`GITHUB_URL.txt` 指向本作品公开版本目录。

## 好任务

论文按连续叙述展开，学术汇报按页级主张组织。把段落切成行很容易，难的是让每页结论回到原文的图、表、句子和适用条件，同时在给定模板里排得下、打开能放映、换人还能复跑。本作品处理的是“论文 → 可核验、可编辑、可讲解演示稿”的转换，不负责论文精读结论生成、科研绘图美化或写作润色。

## 好作品

V3.0.0 延续 V2.0.0 的三层绑定与最终页完整性审计，并新增图片溯源与汇报时间硬门禁：

- 发现真实契约与运行能力 → 抽取带页码/章节/原文/数值单位及原图裁剪的证据 → 按证据与模板联合规划 → 在真实模板上构建并渲染 → 五道校验后按真实合同组装 `result.json`。
- V2 新增的 `scripts/validate_integrity.py` 直接读取最终 PPTX 文本与原生表格：每个数字+单位必须由**同一页映射**的 claim（text、binding、table_rows 或 derived）支撑；claim 的 `scope_terms`（温度、气氛、样本等）必须留在页面可见文本里；幻灯片不得出现已复核 claim 中没有的因果或他人工作措辞；同一 `(metric_key, unit, condition_key)` 数值跨页必须一致。
- V3 新增 `scripts/validate_figure_integrity.py`：对证据索引中的原图裁剪计算 SHA-256，再读取最终 PPTX 的 slide rels 与媒体部件；带图证据的页面中，嵌入图片必须匹配来源原图且属于该页 claim 关联的图号；页面写 Figure N 时图片也必须是 Figure N。Figure 1/2 互换、插入无关图片均判 P0。
- 五道校验各管一段：`validate_evidence.py` 查语义复核与证据绑定；`validate_deck.py` 查模板继承、越界、重叠与备注关系；`validate_pptx_content.py` 查数值归属、原生表格逐格归属与 chart XML；`validate_integrity.py` 查最终页数字绑定、条件保留、未复核措辞与跨页一致性；`validate_figure_integrity.py` 查图片哈希与原图号一致。任一 P0，或 `timing_ok=false`，都会使 `compose_result_data.py` 把 status 降为 `partial`。
- 模板与合同：保留起始稿未映射页，不把旧稿内容当作本次新写内容；按 `case.json` 真实字段、嵌套、数组元素类型与枚举组装 result；未知类型、`oneOf` 等不支持结构不返回 success；路径逃逸、符号链接/重解析点指向目录外、契约缺失均以非零退出。
- 可靠降级：无文本层 PDF 明确返回 `no_text_layer`，加密/损坏 PDF 返回 `extraction_failed`；渲染器不可用时不声称已渲染；超时保留已产出文件并返回非零；每次渲染使用独立临时目录并绑定源 PPTX 与导出 PDF 的 SHA-256。

## 好效果

没有与官方基础 Agent 的同条件对照成绩，不能报告模型增益或效率提升比例；官方固定案例由平台控制，本地合成案例只验证流程与检查器行为。可核验的本地事实：

- V2.0 完整性审计在五套既有合成案例上先发现 3 处真实缺口：case-a 第 10 页的 `30 vol%` 未进入该页 claim，case-b 第 3 页的 `0.01 s` 未绑定该页 claim，case-c 第 3 页“已有文献报道”未进入对应 claim 文本。两处数值均确认存在于各自引用证据后补充绑定；case-c 将原稿已有的他人工作措辞显式写入对应 claim，再重新跑完整流水线。
- 修正后 A–E 五套案例（10/11/10/7/6 页）均由 V2.0 代码重新生成 PPTX、PowerPoint COM 真实渲染 PDF/PNG、校验并 finalize，result 状态均为 success，完整性审计均为 pass；数值绑定覆盖率 46/46、14/14、21/21、7/7、18/18，`scope_terms` 3 项全部保留。
- 新增 8 项完整性正反测试全部通过：未绑定数字、隐藏限定条件、页面新增因果措辞、页面新增他人工作措辞、跨页同指标冲突均返回非零并命中对应代码；绑定完整、指标一致、未映射保留页三种正向情况通过。
- V1.2.0 的 N01–N10 回归在 V2.0 脚本上复跑 10/10 通过（语义复核失效、表格组别互换、chart 系列互换、合同字段与同标题页等）。
- V3.0 图片溯源测试 3/3 通过：原图通过；把 Figure 2 字节替换进 Figure 1 页面报 `embedded_figure_not_linked`；插入无关图片报 `embedded_image_not_source_figure`。A–E 五套案例重新运行后，图片溯源全部 pass，实际扫描 9 张嵌入图片、9 张匹配来源原图。
- V3.0 合同门禁测试 2/2 通过：图片溯源 failure 与 `timing_ok=false` 均使 compose 结果降为 partial。
- 复用与演进说明：V3.0.0 基于 V2.0.0 继续开发；V2.0.0 又基于 V1.2.0。未将任一轮继承描述为从零编写；V2.0.0 与更早版本均保留原冻结目录未被覆盖。

## 适用与限制

适用于有文本层的研究论文、有真实母版与版式的 PPTX 模板、新建或编辑既有演示稿。不适用于扫描版 PDF（当前不接 OCR）、需要编造数据的场合、仅做排版美化的任务。

已知限制：文本溢出是几何估计；科学语义复核依赖执行 Agent 在阅读原文后填写绑定指纹，校验器能证明复核针对当前主张文本、证据集合与限定条件，不能代替完整的语义证明；完整性审计覆盖最终页文本与原生表格，图表缓存值由 `validate_pptx_content.py` 覆盖；图片溯源只审计带图证据的页面，并要求嵌入图片保持原图字节，若模板或生成器重新编码图片会报来源不匹配（这是预期的保守行为，应保留原图或显式调整证据）；`scope_terms` 与 `metric_key` 为声明式字段，未声明时对应加强检查不生效；PowerPoint COM 渲染仅在当前 Windows 开发机验证，官方容器需 LibreOffice 路径；合成论文数据只用于本地验证。
