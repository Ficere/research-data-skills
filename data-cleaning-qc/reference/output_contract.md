# 输出契约（output contract）

产物写入 `/app/output`；`/input` 只读。提交的 Skill 包只含文本；运行时的清洗表也是文本 CSV。

## 1. 产物

| 文件 | 必需 | 说明 |
|---|---|---|
| `cleaned_tables/<表名>.csv` | 是（有表时） | UTF-8；列 = `row_id` + 规范字段（manifest 顺序）+ `qc_flags` + `source_row`；缺失为空；被去重丢弃的行不在表内 |
| `tables_manifest.json` | 是 | `tables[]`：name、clean_table、sha256、encoding、encoding_repaired、delimiter、rows_in、rows_out、rows_dropped、columns_raw、columns_canonical、column_map（index/raw/canonical/mapped/header_unit）、unmapped_columns、missing_columns、field_types、key_fields、qc_flag_counts、empty_rows_skipped |
| `inventory.json` | 是 | 输入快照：每个文件 role/size/sha256/encoding/encoding_repaired/readable；unreadable/binary/oversize 列表 |
| `dictionary_resolved.json` | 是 | fields（规范名→spec）、order、aliases、key_fields、missing_codes、sources、warnings |
| `rules_applied.json` | 是 | rules（canonical_units/conversion_factors/ranges/allowed_values/lod/dedupe_key/keep_rule/on_violation/missing_codes/sentinel_values/no_imputation/date_format）、sources、notes、hints_from_workorder、applied（实际用到的换算次数） |
| `issues.json` | 是 | `issues[]`（id/level/code/severity/table/row_id/field/raw/detail/rule）、by_code、by_severity、total |
| `missing_ledger.csv` | 是 | 列：`table,row_id,field,raw,status,note,row_kept`；每个缺失单元格一行（含被丢弃行的，`row_kept=false`） |
| `cell_audit.csv` | 是 | 列：`table,row_id,field,raw,cleaned,action,rule,detail,flags,row_kept`；每个被改动/标注/置缺失的单元格一行 |
| `dedupe_log.json` | 是 | `tables[]`（每表：key_fields、keep_rule、groups[]（key_values、kept、dropped[{row_id,source_row,reason,differing_fields}]、resolution）、dropped_total）、policy |
| `quality_report.md` | 是 | 人类可读报告（总览/分表/缺失语义/单位换算/重复/规则摘要/一致性与局限）；最后一行 `QC_COUNTS: k=v; …` |
| `quality_report.json` | 是 | 机器可读：summary、missing_by_status、flag_counts、action_counts、unit_conversions、issues_by_code、issues_by_severity、tables[]、no_imputation、consistency_rule |
| `operation_log.json` | 是 | 步骤日志（discover/parse_dictionary/parse_rules/clean_table/dedupe/assemble） |
| `change_log.json` | 是 | decisions（imputation=none、encoding、headers、units、QC、dedupe、missing semantics）、warnings、skipped、limitations、unresolved |
| `validation.json` | 是 | `verify_outputs.py` 结果：status、checks[]、errors[{code,detail}]、重算计数 |
| `result.json` | 是 | `case_id`、`status`、`topic`、`summary`（与报告 summary 同名同值）、`missing_by_status`、`no_imputation`、各产物路径、`output_contract`、`contract_fields`、`deliverables`、`files`、`sources`、`uncertainty`、`limitations`、`skipped` |

## 2. `result.json` 的 `output_contract` 映射

`contract_fields` 对每个 `output_contract` 键给出产物；每个键也会出现在 `result.json` 顶层：

| 键/描述包含 | 映射 |
|---|---|
| `case_id` / `id` | `result.case_id` |
| `cleaned*` / `clean_table` / 清洗表 | `cleaned_tables/` |
| `quality` / `report` / 报告/质量 | `quality_report.md` |
| `missing` / 缺失 | `missing_ledger.csv` |
| `dedup*` / `duplicate` / 重复 | `dedupe_log.json` |
| `issue*` / `anomal*` / 问题/异常 | `issues.json` |
| `dictionary` / `codebook` / 字典 | `dictionary_resolved.json` |
| `rule` / 规则 | `rules_applied.json` |
| `audit` / `cell` / 变更 | `cell_audit.csv` |
| `manifest` / `tables` / 清单 | `tables_manifest.json` |
| `log` / `operation` / 日志 | `operation_log.json` |
| `summary` / 统计 | `result.json#summary` |
| 其他 | `{note, contract_description}` |

注意：若 `output_contract` 的键名与 `result.json` 已有字段同名（如 `missing`、`rules`、`tables`），
沿用已有路径值；`contract_fields` 记录实际映射。

## 3. 校验（`validation.json`）

`verify_outputs.py --input /input --out /app/output` 重新读输入与产物：

1. `E_INVENTORY_COVERAGE` / `E_INVENTORY_HASH`：`/input` 全部文件列入 `inventory.json` 且 sha256 与字节一致
   （不可读文件标 `readable=false` 且不得带 hash）。
2. `E_TABLE_COVERAGE`：`inventory` 里每个 `role=table` 的文件都在 `tables_manifest.json` 中。
3. `E_TABLE_SHAPE`：清洗表文件存在、表头 = `row_id + columns_canonical + qc_flags + source_row`、
   行数 = `rows_out`。
4. `E_ENCODING_LOGGED`：每张表有 `encoding` 与 `encoding_repaired`。
5. `E_NO_IMPUTATION`：清洗表中每个空单元格都有 `missing_ledger.csv` 行；原始值被判定为缺失的单元格，
   清洗值必须为空（有值即判为填补）；原始缺失单元格必须在台账里。
6. `E_VALUE_TRACEABLE`：清洗值非空且与原始 strip 文本不同时必须有 `cell_audit.csv` 行；
   `cell_audit` 的 `cleaned` 必须等于清洗表当前值。
7. `E_LEDGER_CONSISTENT`：`row_kept=true` 的审计行指向清洗表中存在的行。
8. `E_DEDUPE_ARITHMETIC`：每表 `rows_out == rows_in − rows_dropped`；`E_DEDUPE_TOTAL`：
   dedupe_log 丢弃总数 = manifest 丢弃总数 = dedupe `dropped_total`。
9. `E_MISSING_SEMANTICS`：台账 status ∈ 七类语义。
10. `E_ISSUES_COUNTS`：`issues.json.total`/`by_code`/`by_severity` 与条目重算一致。
11. `E_REPORT_CONSISTENCY` / `E_REPORT_MISSING` / `E_QC_MD_COUNTS`：`quality_report.json.summary`、
    `missing_by_status`、`quality_report.md` 的 `QC_COUNTS:` 与从清洗表/台账重算的值一致
    （tables/rows_in/rows_out/rows_dropped/columns_total/cells_total/cells_missing/cells_audited/
    cells_converted/cells_flagged/dedupe_groups/dup_dropped/issues_total/各缺失语义计数）。
12. `E_RESULT_SUMMARY`：`result.summary` 与重算一致。
13. `E_NO_IMPUTATION_POLICY` / `E_CHANGE_LOG`：`result.no_imputation=true` 且 change_log 记录 imputation=none。
14. `E_DICTIONARY` / `E_REQUIRED_COLUMNS`：字典结构合法；required 字段缺列且有 `missing_required_column` issue。
15. `E_CASE_ID` / `E_CONTRACT_MISSING` / `E_RESULT_STATUS` / `E_RESULT_FILES`：结果元信息。

错误码修法见 `SKILL.md` §错误码表。

## 4. 一致性定义（`QC_COUNTS:` 行）

```
QC_COUNTS: tables=3; rows_in=15; rows_out=13; rows_dropped=2; columns_total=21; cells_total=95;
cells_missing=8; cells_audited=23; cells_converted=6; cells_flagged=10; dedupe_groups=2;
dup_dropped=2; issues_total=25; missing_blank=0; missing_not_detected=1; below_lod=3;
missing_sentinel=2; missing_declared=1; missing_unparseable=1; missing_rule=0
```

- `cells_total = Σ(rows_out × 列数)`；`cells_missing` = 清洗表空单元格数 = `row_kept=true` 的缺失台账行数；
  `cells_audited` = `row_kept=true` 的 `cell_audit` 行数；`cells_converted` = 其中 `convert_unit`；
  `cells_flagged` = `qc_flags` 非空的行数；`dedupe_groups` = dedupe_log 的组数；
  `dup_dropped` = 丢弃行数；`issues_total` = `issues.json.total`。
- 上述定义由 `verify_outputs.py` 重算（见 `compute_report` / `run_verify`）。

## 5. 重跑与清理

- `clean_run.py` 重跑会清空 `cleaned_tables/` 下旧 CSV 再写；其他产物覆盖写。
- 不要手改清洗表/台账/报告；需要修正口径时改字典/规则/`overrides.json` 后重跑 Step 2。
