# Paper2Deck 提交说明

本目录是 Q06「论文转学术 PPT」的参赛 Skill 本体：`paper2deck` V1.2.1。入口为 `SKILL.md`，脚本在 `scripts/`，规则在 `references/`，示例在 `examples/`。仅依赖 Python 标准库与 poppler、Pillow、NumPy；生成 PPTX 不依赖 python-pptx。`GITHUB_URL.txt` 指向本作品的公开版本目录。

## 好任务

论文是连续叙述，学术汇报是页级离散表达。把论文贴成幻灯片很容易，难的是让每页结论都能回到原文的图、表、句子与条件，并且在给定模板里排得下、打开能放映。本作品处理的正是这条"论文到可核验演示稿"的转换，而不是润色或美化。

## 好作品

流程五段：发现真实契约与运行能力 → 抽取带位置的证据 → 按证据与模板联合规划 → 在真实模板上构建并渲染 → 科学、版式与成品反向核验后组装 result.json。

- 三层绑定：证据带页码/栏/章节/原文/数值单位；论点必须写 `semantic_review` 与 `bindings`；幻灯片与备注落到 evidence_id。缺一层即 P0。
- 规划同时受证据与模板几何约束：正文、图片、表格使用真实版式占位符；表格行高按字号估算并避开模板页脚条；图片等比缩放。
- 三道闸门：`validate_evidence.py` 查语义复核、数值-单位-实验组锚点、表格逐格归属与派生指标复算；`validate_deck.py` 查占位符继承、越界、重叠、页脚压盖、孤立备注部件；`validate_pptx_content.py` 从最终 PPTX 读回文本/表格/缓存图表值，核对每个数值确有证据、每条绑定值确实上页。
- 契约优先：`finalize_result.py` 按 case.json 真实字段、嵌套、数组元素类型与枚举组装；每个数组元素（标量与对象）逐项校验，嵌套字段 enum 递归校验；未知类型、`oneOf` 等不支持的结构标记 `unsupported_contract_structure` / `unknown_declared_type` 且不返回 success；类型不符、路径逃逸、符号链接/重解析点指向目录外、契约缺失均为 P0 并以非零退出；状态值遵守合同 enum（只有 success/failed 时返回 failed，不强行写 partial）；`additionalProperties: false` 时不强加工程字段；审计写入独立 `result.audit.json`。
- 运行可靠性：`paper2deck.py` 传递各阶段退出码，`run` 汇总失败阶段并非零退出，超时或失败保留部分产物与 `run_log.json`；`render_deck.py` 用独立临时目录与独立 LibreOffice 配置目录，禁止复用旧 PDF/PNG，绑定源 PPTX 与导出 PDF 的 SHA-256，核验真实 PDF 页数、逐页 PNG 与连续页序；PowerPoint COM 只管理本次创建的实例，不结束其他 Office 进程。
- 诚实降级：无文本层 PDF 返回 `no_text_layer`，加密/损坏 PDF 返回 `extraction_failed`，渲染失败直接停止后续阶段并在 uncertainty 说明所用渲染器。

## 好效果

没有与官方基础 Agent 的对照成绩，不能给出质量或效率增益比例；官方固定案例与白板由平台控制，本地合成案例只用于验证流程。可核验的本地事实：

- 四份原合成案例与一份新合成案例（光催化产氢、新模板、改名字段契约）均重新生成真实 PPTX、真实渲染 PDF/PNG 与 result.json，科学校验 `pass`，成品反向核验按每页关联证据 `pass`，版式 `pass`。
- 审计发现 I01–I08 均由当前代码阻止，修复前后用同一输入、同一脚本分别在 V1.0 冻结件与当前代码上复跑；J01–J05 合同缺陷与运行可靠性专项在 `Q06-V1.1.1-Regression.json` 中记录。
- V1.2.0 修复：`semantic_review` 必须绑定当前论点文本、证据 ID 集合与限定条件，旧 supported 复核在主张/证据/条件变化后判 stale 并拒绝；成品核验按页关联证据（无关联即 P0），并解析原生表格逐格归位及经 slide rels 的真实 chart XML 系列/类别/数值；`discover_case.py` 区分对象合同与同名文件列表、区分 `template` 与 `starting_deck`；`paper2deck.py` 支持独立 `--output-dir` 并把整体 deadline 传入所有子进程；演讲备注写入 `speaking_seconds`、解释、过渡、术语与不确定性，表格增加表头底纹与单元格垂直居中。N01–N10 实际测试见 `Q06-V1.2.0-Regression.json`。
- 既有 28 项功能测试、14 项缺陷注入、4 项消融保持通过；另增 8 项鲁棒性测试（扫描/加密/损坏 PDF、路径逃逸、固定页数、页脚压盖、result 纯净性、number 类型）。

## 适用与限制

适用于有文本层的研究论文、有真实母版与版式的 PPTX 模板、新建或编辑既有演示稿。不适用于扫描版 PDF（不接 OCR）、需要编造数据的场合、仅做排版美化的任务。

已知限制：文本溢出为估算；表格单元格为提取碎片，行列归属需在 claims 中显式写出；备注母版只通过包关系绑定；渲染依赖 LibreOffice 或 PowerPoint COM，未在官方容器验证。合成论文中的数值仅为流程验证。

- V1.2.1 修复：官方评测预检指出 `assets/notesMaster.xml` 属于不支持的 Skill 资源类型；已把 notesMaster 兜底 XML 内嵌到 `scripts/deckio.py`，从候选包移除独立 `.xml` 资源（23 个文本文件），功能不变。
