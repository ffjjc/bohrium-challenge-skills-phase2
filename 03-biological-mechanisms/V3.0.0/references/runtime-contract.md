# 运行时合同（output_contract）

2026-12-15 起，官方公开资源（Wenyon 数据集 `paper2arm-task-challenge-83d4f050-8f53d166` 中的 `interface-example` 与 `execution-contract`）给出了 `result.json` 的字段清单。本 Skill 按该清单生成结果，同时保留从案例材料中发现自描述合同的能力。

## 0. 官方公开接口（已取得原始文件）

- `resources/example-input.json`：
  - `case_id`: `SYN-FIGURE`；`kind`: `public-synthetic-interface-only`
  - `output_contract`: `["case_id", "status", "editable_source", "export_artifact", "content_map", "compliance_checks", "exceptions"]`
  - `runtime_files`: `Actual source plus artifacts/figure-workorder.json and data when relevant; hidden fixed papers not exposed to Skill authors.`
- `resources/output-contract.md`（执行契约）：可重用 native-load Skill；读实际 source/workorder；可编辑 SVG 与真实 PNG/PDF 导出；检查像素；保留来源的编辑记录；写 `/app/output/result.json` 且含全部原始字段；**禁止预制答案与把出图委托给模型的 helper**；预算 `64 calls / 16384 output / 900 sec`。
- `public-manifest.json`：镜像 `…/weekly-skills-dsh-science-20261031-r2@sha256:3bfcef5d…`，工作目录 `/app`。

## 1. 字段映射（官方字段）

| 官方字段 | 写入内容 |
|-|-|
| `case_id` | 案例 id |
| `status` | 真实运行状态（`success` / `partial` / `failed`）；写入磁盘后复核，不为迁就枚举改写 |
| `editable_source` | `{path, format:"svg", editable_text:true, bytes, layers:[title,band,entity,relation,label,legend]}`；编辑任务指向 `edited_1.svg` |
| `export_artifact` | `{png:{path,bytes,dpi}, pdf:{path,bytes}}`，均来自真实回渲染 |
| `content_map` | `{entities[], relations[], legend[], data_mappings[], sources[], edit_operations?, workorder?}`；每条关系含 `source/target/type/directed/effect/negated/modality/conditions/evidence` |
| `compliance_checks` | `{artifacts{svg,png,pdf}, science{p0,p1,p2,issues}, visual{…}, requirements{declared,unsatisfied}, task_file, contract{status,violations,unsupported_keywords,checked_fields}}` |
| `exceptions` | `[{kind:"unresolved"|"uncertainty"|"limitation"|"check", detail, ref}]` |

当 `case.json` 或 `artifacts/figure-workorder.json` 把 `output_contract` 写成上述名称列表时，`result.json` 恰好包含这 7 个键；写成对象或 JSON-Schema-lite 时按声明的字段生成。

## 2. 发现顺序

```
case.json: output_contract → output_contract_ref → result_contract → contract → outputs_contract
artifacts/figure-workorder.json（在 case 目录、/input、/app/work、cwd 查找；case 未声明合同或要求时合并）
```

- 名字列表（list of strings）：视为必填字段集合，类型不作约束。
- `{"fields": [...]}` / `{"fields": {...}}`：支持字段级 `type/required/enum/pattern/items/format`。
- `{"properties": {...}, "required": [...]}`：JSON-Schema-lite。
- 都找不到 → `contract_absent`：输出内部结果对象并附 `_note`，`status` 最高 `partial`。
- 合同来自文件时记录 `contract_ref`；workorder 的路径、键名与合并字段写入 `workorder_report.json`。

## 3. 字段解析（name-based，自描述合同）

按字段名推断取值，**只填能填的**，填不上就报告，不用占位符凑数：

| 字段名包含 | 取值 |
|-|-|
| `case_id` | 案例 id |
| `status` | 实际运行状态 |
| `editable_source` | SVG 源文件对象（同官方字段） |
| `export_artifact` / `export` | PNG/PDF 回渲染产物对象 |
| `content_map` | 实体、关系、图例、数据映射、来源 |
| `compliance_checks` | 闸门汇总与合同状态 |
| `exceptions` | 未决、未确定性、限制与 P0/P1 发现 |
| `title` / `summary` | 图题 / 计数摘要 |
| `entities` / `relations` / `compartments` / `legend` / `data_mappings` | 对应 BioIR 列表 |
| `evidence` / `sources` / `provenance` | 证据数组（string 类型时输出 `file#locator`） |
| `limitations` | 限制说明数组 |
| `svg` / `png` / `pdf` / `figure` | 产物相对路径 |
| `artifacts` / `outputs` / `files` | 产物数组或 `{fmt: name}` |

嵌套对象递归填充；数组元素为对象时按元素字段名逐一填充。

## 4. 支持的 schema 关键字

| 关键字 | 支持情况 |
|-|-|
| `type`（含 `["string","null"]` 联合与 nullable） | 支持 |
| `required`（对象级名字列表，以及字段级布尔） | 支持 |
| `properties` / `fields`（映射或列表两种写法） | 支持 |
| `items`（数组元素） | 支持 |
| `enum` / `pattern` | 支持 |
| `additionalProperties: false` | 支持（多余字段报 C004） |
| `format: path/file` 与 `type: path` | 支持（越出输出目录报 C007，不存在报 C003） |
| `oneOf` / `anyOf` / `allOf` / `$ref` / `if-then-else` 等 | **不支持**：显式记入 `unsupported_keywords`，合同状态最高 `contract_partial` |

## 5. 校验码

| 码 | 级别 | 含义 |
|-|-|-|
| C001 | P0 | 必填字段缺失 |
| C002 | P0 | 字段类型不符 |
| C003 | P0 | `path` 字段指向的文件不存在 |
| C004 | P0 | 值不在 `enum` 内，或出现 `additionalProperties:false` 禁止的字段 |
| C005 | P0 | 值不匹配 `pattern` |
| C006 | P0 | `case_id` 与案例不一致 |
| C007 | P0 | 路径越出输出目录 |

## 6. 状态与复核

1. 先写 `result.json`，再**读回磁盘上的那份文件**做校验；`contract_report.recheck.sha256_of_result` 是这份文件的哈希，`disk_status` 是它的 `status`。
2. 合同的 `status` 字段只表达实际状态，不为了让枚举通过而改写。
3. 合同无法表达实际状态时（如只允许 `partial` 而运行确实成功），记 `contract_incompatible` 与 `C004`，`run_status.status` 降为 `partial`，`actual_run_status` 保留真实状态，`result_status_on_disk` 与磁盘一致。
4. `contract_report.status` ∈ `contract_valid` / `contract_partial` / `contract_incompatible` / `contract_absent`。
5. `compliance_checks.contract` 在首次校验后回填状态与违规数并再次读回校验；`result.json` 中不出现 `pending` 占位。
6. 生成、编辑、数据映射三类任务共用同一最终结果流程：先定真实状态，再生成 `result.json`，写盘后复核。

## 7. 纪律

1. **不臆造字段**。字段名只来自实际案例或公开资源。
2. **路径可相对且不越界**。产物路径写相对 `out_dir` 的 POSIX 风格路径。
3. **合同缺失要说清**。`contract_absent` 时 `status` 置 `partial`。
4. **内部 BioIR 与官方合同不混用**：`bioir.json` 是内部语义模型，`result.json` 是交付对象。
