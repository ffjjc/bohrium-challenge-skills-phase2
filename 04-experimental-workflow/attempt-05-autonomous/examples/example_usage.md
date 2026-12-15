# 用法示例

以下命令均以 Skill 根目录为工作目录。

## 1. 准备案例目录

```
my_case/
├── case.json        随案例提供的输入（字段名以实际为准）
├── task.md          任务说明
└── method.md        科研材料（也可为 PDF/JSON/SVG）
```

## 2. 探测环境与适配合同

```bash
python scripts/case_adapter.py --case-dir my_case --out work/case_adapter.json
python scripts/environment_probe.py --output-dir out --out work/environment_report.json
```

先看 `case_adapter.json` 的三处：`case_id.value`、`materials.resolved`、`output_contract.form`。
若 `form` 为 `natural_language`，说明合同是自由文字，本次只能给部分结果。

## 3. 写语义模型

参照 `examples/minimal_input.json` 的 `semantic_spec` 写 `work/semantic_spec.json`。
证据可用 `文件名#L行号`；程序会把它解析成规范证据 ID。

若材料中直接带有声明块，可跳过手写模型：

```
ENTITY E1 | 储液罐 T-01 | tank | ev=method.md#L2
PORT P1 | E1 | 出口 | out | ev=method.md#L2
PORT P2 | E2 | 入口 | in | ev=method.md#L3
REL R1 | material_flow | P1->P2 | label=料液 | ev=method.md#L3
```

```bash
python scripts/semantic_model.py --declaration work/decl.md --out work/semantic_spec.json
```

## 4. 跑完整流水线

```bash
python scripts/run_workflow.py --case-dir my_case --out out --spec work/semantic_spec.json
```

产物见 `out/`：`figure.svg`、`figure.png`、`figure.pdf`、`result.json`、`evidence_map.json`、
`topology_validation.json`、`render_report.json`、`runtime_log.json`。

## 5. 读校验结果并处理

```bash
python -c "import json;d=json.load(open('out/topology_validation.json'));print(d['summary'])"
```

- `support_states.ambiguous > 0`：回原文确认，能确认就补 `support`/`support_basis` 重跑；不能确认就写进 `uncertainties` 并保留 partial。
- `checks` 中 `TC-12` 为 `fail`：存在无依据关系，先处理再交付。

## 6. 编辑已有 SVG

```json
[
  {"op": "set_text", "id": "lbl-feed", "text": "进料 2 L/min"},
  {"op": "set_fill", "id": "body-P01", "color": "#cfe3ff"}
]
```

```bash
python scripts/source_editor.py --src my_case/figure03.svg --dst out/edited.svg \
  --ops work/edit_ops.json --original-copy out/source_original.svg --report out/edit_report.json
```

或用流水线一次完成：`--spec` 与 `--edit-ops` 同时给出。

## 7. 只看导出是否真实

```bash
python -c "import json;d=json.load(open('out/render_report.json'));print(d['status'], d['png']['backend'], d['pdf']['backend'], d['cross_backend'])"
```

`status` 必须是 `ok`；`cross_backend.consistent` 为 `false` 时说明两个渲染后端结果差异较大，需要人工看图。
