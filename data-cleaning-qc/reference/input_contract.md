# 输入契约（input contract）

运行时输入在 `/input`：`case.json`、`task.md` 与材料。`discover.py` 按
`case.json` 路径提示 > 文件名提示 > 内容嗅探 给每个文件定角色；可用 `/app/work/overrides.json` 覆盖。

## 1. 角色

| 角色 | 典型文件 | 用途 |
|---|---|---|
| `table` | `*.csv`、`*.tsv`、`*.dat`、制表符文本 | 待清洗的数据表（每张表独立清洗、去重） |
| `dictionary` | `data_dictionary.json/csv`、`codebook.*`、`schema.*` | 字段名、类型、单位、描述、缺失码、范围、允许值、别名、主键、必填 |
| `rules` | `qc_rules.json/csv`、`unit_rules.*`、`metric_rules.*`、`constraints.*` | 指标级规范单位、换算、范围、允许值、LOD、缺失码、去重键/保留规则、QC 动作 |
| `workorder` | `cleaning_workorder.md`、`workorder.*`、`instructions.*`、`README*` | 工作单：明确要求的单位/去重/不填补/动作/输出 |
| `case` / `task` | `case.json` / `task.md` | 契约：`case_id`、任务指令、`output_contract` |
| `binary` | `*.xlsx`、`*.xls`、`*.pdf`、`.png` … | 不解析，记入 `inventory.binary`、`result.skipped` 与 `issues` |
| `unreadable` / `oversize` | 权限不足 / >30MB | 记录不静默；可读的仍计哈希 |
| `other` | 其他文本 | 仅入盘点 |

## 2. 字典支持的结构

**JSON**：

```json
{"fields": [{"name": "nitrate", "type": "number", "unit": "mg/L", "description": "Nitrate-N",
             "synonyms": ["NO3", "nitrate_mg_l"], "missing_codes": ["NA", "<LOD"], "range": [0, 100],
             "primary_key": false, "required": false}]}
```

也支持：`{"columns": [...]}`、`{"variables": [...]}`、`{"dictionary": {...}}`、
`{"字段名": {spec}}`（dict 映射，自动补 `field`）、裸列表、列表元素为字符串（仅字段名）。
字段键别名：`field/name/column/variable`；`type/dtype`；`unit/units/canonical_unit`；
`description/desc/meaning`；`synonyms/aliases/aka`；`missing_codes/missing_values/na_values/sentinels`；
`min/max/range/limits`；`allowed_values/enum/values`；`lod/loq/mdl`；`primary_key/key/unique`；
`required/mandatory`。

**CSV/TSV**：表头含 `field|name|column|variable` + 至少两个元数据列（`type|unit|description|range|...`）。

**Markdown 表格 / `key: value` 块**：同名字段。

类型：`number/integer/float` → `number`；`date/datetime/timestamp` → `date`；`bool` → `bool`；
其余 `string`（含 `categorical`）。

## 3. 规则支持的结构

**JSON（兼容多种写法）**：

```json
{
 "canonical_units": {"nitrate": "mg/L", "phosphate": "mg/L"},
 "unit_conversions": [{"field": "nitrate", "from": "ug/mL", "to": "mg/L", "factor": 1}],
 "ranges": {"ph": {"min": 0, "max": 14}, "nitrate": [0, 100]},
 "allowed_values": {"station": ["A", "B", "C"]},
 "lod": {"nitrate": 0.05},
 "missing_codes": ["NA", "-999", "<LOD", "ND"],
 "missing_values": ["-999", "-9999"],
 "dedupe": {"key": ["sample_id"], "keep": "most_complete"},
 "on_violation": {"range": "flag", "allowed": "flag", "lod": "flag"},
 "no_imputation": true,
 "date_format": "dmy",
 "checks": [{"field": "nitrate", "min": 0, "max": 100, "lod": 0.05, "canonical_unit": "mg/L", "action": "flag"}],
 "quality_rules": [{"metric": "ph", "min": 0, "max": 14}]
}
```

- `unit_conversions` 也支持 `{"field": [{"from": "...", "to": "...", "factor": ...}]}`、
  `{"从单位": {"to": "目标单位", "factor": 1}}`、`{"field": {"ug/ml": 1}}`。
- 列表式规则键：`metric_rules / field_rules / rules / checks / metrics / constraints / per_metric /
  qc_rules / quality_rules`（元素为 dict：`metric|field` + `canonical_unit|unit`、`min/max`、`lod`、
  `allowed`、`action`、`from_unit/to_unit/factor`、`missing_codes`）。
- `dedupe` 也支持 `/dedupe_key`、`/primary_key`、`/keep`、`/keep_rule`。
- `no_imputation` 也可用 `"impute": false` / `"allow_imputation": false`。

**CSV/TSV 规则表**：表头含 `metric|field` + 至少两个规则列（`min|max|lod|canonical_unit|from_unit|to_unit|
factor|action|allowed|allowed_values|missing_codes|keep|range`）。

**工作单文字提示**（仅当规则文件没给出时作为补充）：`report ... in mg/L`/`convert ... to mg/L`/
`单位统一为 mg/L` → 规范单位；`deduplicate by <key>`/`去重 ... 按 <key>` → 主键；
`keep the most complete/latest/first/last`/`保留最完整/最新` → 保留规则；
`do not impute`/`不填补`/`不插补` → `no_imputation=true`；
`do not infer population statistics` → 记录为限制（始终不推断）。

规则解析结果全部写入 `rules_applied.json`（含来源与 `hints_from_workorder`），便于核对。

## 4. 角色覆盖（`/app/work/overrides.json`）

```json
{
  "tables/lab_export.tsv": "table",
  "admin/field_dictionary.csv": "dictionary",
  "admin/unit_and_qc_limits.yaml": "rules",
  "admin/README.md": "workorder"
}
```

键是相对 `/input` 的路径，值 ∈ `table|dictionary|rules|workorder|binary|other`。

## 5. 与 `output_contract` 的关系

`case.json.output_contract` 每个键都会映射到产物并出现在 `result.json` 顶层（`contract_fields` 记录映射）：
`cleaned_tables*` → `cleaned_tables/`；`missing*` → `missing_ledger.csv`；
`quality_report*`/`report` → `quality_report.md`；`dedupe*`/`duplicate*` → `dedupe_log.json`；
`issue*`/`anomal*` → `issues.json`；`dictionary*` → `dictionary_resolved.json`；`rule*` → `rules_applied.json`；
`audit*`/`cell*` → `cell_audit.csv`；`manifest*` → `tables_manifest.json`；`log*` → `operation_log.json`。
未识别的键以 `{note, contract_description}` 说明去向。
