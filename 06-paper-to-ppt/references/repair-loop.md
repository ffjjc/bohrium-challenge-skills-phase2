# 修复循环

校验分两级：P0 必须清零才能交付；P1 应修复或在 uncertainty 中说明；P2 记录即可。

## 科学性问题

| code | 含义 | 处理 |
| --- | --- | --- |
| `number_not_in_source` | 论点里的数值在所引证据中找不到 | 回原文核对；数值错则改数，证据错则换 evidence_id，两者都对则删句 |
| `unit_mismatch` | 数值相同单位不符 | 按原文单位改写，不换算除非原文给了换算 |
| `attribution_conflict` | 把他人结果写成本文结果 | 改写为"文献报道"，并补来源 |
| `causal_overreach` | 相关证据用了因果措辞 | 改为"伴随/相关"，或补因果证据 |
| `figure_reference_unlinked` | 引用了图 2 却只绑了图 1 的证据 | 绑定正确图注，或改引用编号 |
| `evidence_id_missing` | 引用的 evidence_id 不存在 | 重新抽取或修正 ID |
| `weak_semantic_support` | 论点与证据词重叠低 | 人工确认语义是否对应，必要时换证据 |

## 版式问题

| code | 含义 | 处理 |
| --- | --- | --- |
| `placeholder_idx_not_in_layout` | 幻灯片占位符 idx 在版式中不存在 | 改用版式实际存在的 idx，或改成文本框 |
| `shape_out_of_bounds` | 形状越出画布 | 按版式几何重算位置 |
| `text_overflow_estimated` | 估算文本高度超出文本框 | 缩字号（不低于 14 pt）或拆页 |
| `overlap` | 文本/图片重叠超过 15% | 调整图片框或改双栏版式 |
| `image_aspect_changed` | 图片被拉伸 | 按原纵横比重新 fit |
| `zip_corrupt` / `*_part_missing` | 包结构损坏 | 重新生成，不回退到手工修补 |

## 循环边界

- 每轮修复后必须重新渲染，不能只看 XML。
- 两轮后仍有 P0：停止重排，把问题写入 `uncertainty`，status 置 `partial`，交付已生成的真实产物。
- 不通过反复微调字号来"看起来没溢出"；溢出说明该页信息量过大。
