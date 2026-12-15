# 最小示例

本示例使用自撰材料（4 句、5 个实体），用来展示调用方式与产物结构。**它不是任何比赛案例，也不是官方样例**；下列数值来自本机 V1.1 实际运行（2026-12-14）。

## 输入

材料 `minimal-materials.md`：

```
DNA damage activates ATM in the nucleus.
ATM phosphorylates TP53.
TP53 protein activates CDKN1A.
CDKN1A inhibits CDK2-CyclinE.
```

案例 `minimal-input.json`（节选）：

```json
{
  "case_id": "example-minimal",
  "materials": [{"path": "minimal-materials.md"}],
  "entity_hints": [
    {"id": "ATM", "name": "ATM", "type": "protein", "compartment": "nucleus"},
    {"id": "TP53", "name": "TP53 protein", "type": "protein",
     "compartment": "nucleus", "aliases": ["TP53"]},
    {"id": "CDKN1A", "name": "CDKN1A", "type": "protein", "compartment": "nucleus"},
    {"id": "CDK2_CyclinE", "name": "CDK2-CyclinE", "type": "complex", "compartment": "nucleus"},
    {"id": "DNA_damage", "name": "DNA damage", "type": "process"}
  ],
  "output_contract": {"fields": [
    {"name": "case_id", "type": "string", "required": true},
    {"name": "figure_svg", "type": "path", "required": true},
    {"name": "entities", "type": "array", "required": true},
    {"name": "relations", "type": "array", "required": true},
    {"name": "sources", "type": "array", "required": true}
  ]}
}
```

`aliases` 让材料里的短名 `TP53` 归一到提示中的规范名 `TP53 protein`；没有这层归一，同名不同分子的场景会出现重复实体。

## 运行

```bash
python scripts/biopath.py run --case examples/minimal-input.json --out out/example-minimal
```

若改用 Agent 语义模式，先 `scaffold` 出草稿，再由运行时 Agent 写 `model.json`，最后 `run --bioir model.json`；此时 `run_status.semantic_mode` 为 `agent_model`，证据 `reviewed` 为 `agent_reviewed`。

## 实测结果（本机，2026-12-14）

| 项目 | 值 |
|-|-|
| 状态 | `success` |
| P0 / P1 | 0 / 0 |
| 合同 | `contract_valid` |
| 实体 / 关系 | 5 / 4 |
| 产物 | `figure.svg` 15,295 B；`figure.png` 81,780 B；`figure.pdf` 14,605 B |
| 用时 | 0.64 s（含解释器启动） |
| 语义来源 | `deterministic_fallback`（回退解析器，证据标为 `structure_only`） |

抽取到的四条关系：

| 源 | 关系 | 目标 | 极性 | 说明 |
|-|-|-|-|-|
| DNA damage | activation | ATM | positive | 过程→蛋白，箭头 |
| ATM | phosphorylation | TP53 protein | unknown | 修饰事件，不带极性 |
| TP53 protein | activation | CDKN1A | positive | 箭头 |
| CDKN1A | inhibition | CDK2-CyclinE | negative | 横杠 |

## 该示例验证了什么

1. `materials` 只写相对路径、不写 `type` 时按后缀识别（此处 `.md`）。
2. 合同把 `entities`/`relations` 声明为字段数组时，adapter 从 BioIR 正确填充；`sources` 按 `items.type=string` 输出 `file#locator`。
3. 修饰关系不自动变成激活/抑制：`ATM —phosphorylation→ TP53 protein` 与 `TP53 protein —activation→ CDKN1A` 是两条独立关系。
4. 区室只在句子仅提及一个实体时才由句内短语推定；`DNA damage activates ATM in the nucleus` 只把 `nucleus` 归给 ATM，`DNA damage` 保持未指定。
5. 回退解析器的结果被显式标记为 `structure_only`，不能当作 Agent 语义复核结果。
