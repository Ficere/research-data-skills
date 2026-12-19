# 科研数据清洗质量报告（quality & QC report）

- 清洗口径：字典驱动字段映射；缺失/未检出/低于检出限/哨兵值一律记为缺失并留痕，**不填补、不推断总体统计量**；单位按规则换算到规范单位（无因子时不换算并标注）；越界/不允许值默认标注（按规则可置缺失或盖帽）；重复按真实主键或整行内容判定，保留一条并记录依据。

## 1. 总览

- 表：3；行：输入 15 → 输出 13（重复丢弃 2）；列：21；单元格：95；缺失：8（缺失率 8.42%）
- 审计单元格（值被规范化/换算/标注）：23（其中单位换算 6）；带 QC 标记的行：10；问题条目：25
- 重复：分组 2，丢弃 2；保留规则 `most_complete`，主键由字典 primary_key / 规则 dedupe.key 推导

## 2. 分表

| 表 | 输入行 | 输出行 | 丢弃 | 列 | 缺失 | 缺失率 | 审计 | 换算 | 标记行 | 输入编码 | 编码修复 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| air_quality_2023.csv | 3 | 3 | 0 | 4 | 1 | 0.083333 | 1 | 0 | 1 | utf-8 | yes |
| soil_leachate_2024.csv | 4 | 3 | 1 | 9 | 1 | 0.037037 | 3 | 2 | 2 | gb18030 | no |
| water_quality_2023.csv | 8 | 7 | 1 | 8 | 6 | 0.107143 | 19 | 4 | 7 | utf-8-sig | no |

## 3. 缺失与异常（按语义分类，全部保留在 missing_ledger.csv / issues.json）

| 缺失类型 | 数量 | 含义 |
|---|---:|---|
| missing_blank | 0 | 空白或 NA/—/缺失 等空标记 |
| missing_not_detected | 1 | 未检出（ND / n.d. / 未检出） |
| below_lod | 3 | 低于检出限（<LOD / BDL / <检出限）；数值低于 LOD 规则值也会标注 |
| missing_sentinel | 2 | 数值哨兵（-999 / -9999 等，来自字典/规则或默认哨兵表） |
| missing_declared | 1 | 规则/字典显式声明的缺失码 |
| missing_unparseable | 1 | 格式无法解析（非数值/日期无法识别），原值保留在台账，未猜值 |
| missing_rule | 0 | 按 QC 规则置为缺失（如越界/不允许值设置为缺失） |
| other | 0 | 其他 |

## 4. 单位换算与规范化

- `ug/ml->mg/l`：6 个单元格

## 5. 重复记录处置

- 主键 `sample_id`，保留规则 `most_complete`：
  - 组 1（sample_id=s-001）：保留 `soil_leachate_2024:r1`（identical_rows）；丢弃 `soil_leachate_2024:r4`
- 主键 `sample_id`，保留规则 `most_complete`：
  - 组 1（sample_id=w-001）：保留 `water_quality_2023:r1`（conflict_kept_most_complete）；丢弃 `water_quality_2023:r4`；差异字段：turbidity

## 6. 规则与字典摘要

- 字段：9（规范名 → 类型/单位/缺失码/范围/允许值）；主键：sample_id
- 规范单位：{"nitrate": "mg/l", "phosphate": "mg/l", "ph": "ph", "turbidity": "ntu", "cod": "mg/l", "pm25": "ug/m3", "files": "mg/l", "concentrations": "ug/ml"}
- 缺失码：-999, -9999, <lod, n.d., n/a, na, nd, —, 未检出；数值哨兵：-999, -999.0, -9999, -9999.0, -99999, 9999, 99999
- QC 动作：越界 `flag`、不允许值 `flag`、低于 LOD `flag`；不填补 = True

## 7. 一致性与局限

- 本报告所有计数由 `verify_outputs.py` 从 `cleaned_tables/*.csv`、`missing_ledger.csv`、`cell_audit.csv` 独立重算核对（见 `validation.json`）；报告与结果表数字一致。
- 未做的事：不填补缺失、不推断总体统计、不猜单位因子、不删除原始行（重复行保留在 `dedupe_log.json`）。
- 局限：损坏到无法解码的字节无法还原；无因子的单位不换算；日期日月顺序不明确时按规则/默认（日-月-年）解析并标注 `date_ambiguous`；字典未列出的列保留为规范名并标 `unmapped_column`。

QC_COUNTS: tables=3; rows_in=15; rows_out=13; rows_dropped=2; columns_total=21; cells_total=95; cells_missing=8; cells_audited=23; cells_converted=6; cells_flagged=10; dedupe_groups=2; dup_dropped=2; issues_total=25; missing_blank=0; missing_not_detected=1; below_lod=3; missing_sentinel=2; missing_declared=1; missing_unparseable=1; missing_rule=0
