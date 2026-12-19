# 输入契约（input contract）

运行时输入在 `/input`：`case.json`、`task.md` 与材料。`discover.py` 按 `case.json` 路径提示 >
文件名提示 > 内容嗅探 给每个文件定角色；可用 `/app/work/overrides.json` 覆盖。

## 1. 角色

| 角色 | 典型文件 | 用途 |
|---|---|---|
| `dataset` | `*.csv`、`*.tsv` | 表格数据（≥2 行、有分隔符）；每张表一个数据集（名 = 相对路径） |
| `database` | `*.sqlite`、`*.db`、`*.sqlite3` 或 SQLite 文件头 | 只读打开；每个表作为一个数据集 `<路径>::<表名>`；`sql_overview`/`sql_query` 直接查库 |
| `dictionary` | `data_dictionary.json/csv`、`codebook.*`、`schema.*` | 字段名、类型、单位、描述、缺失码、同义词、目标列 |
| `requests` | `analysis_requests.json`、`requests.csv`、`workorder.*`、`README*` | 分析请求（结构化 JSON/CSV，或可解析的文字/工作单） |
| `workorder` | `instructions.*`、`requirements.*` | 工作单文字（解析出的请求与出处写入计划） |
| `case` / `task` | `case.json` / `task.md` | `case_id`、任务指令、`output_contract`，可能直接带 `requests` |
| `binary` | xlsx/pdf/png/zip 等 | 不解析；进 `result.skipped` |
| `unreadable` / `oversize` | 权限不足 / >50MB | 记录、不静默；可读的仍计哈希 |

同一 SQLite 表与同名 CSV 快照（如 `wine.sqlite::wine` 与 `wine.csv`）同时存在时，验证器会做行数与数值和交叉核对。

## 2. 数据字典结构

**JSON**：`{"fields": [...]}`、`{"columns": [...]}`、`{"variables": [...]}`、`{"dictionary": {...}}`、
`{"字段名": {spec}}`、裸列表；每个 spec 支持
`name/field/column/variable`、`type/dtype`（number/float/int/date/string/bool）、`unit(s)`、`description/desc`、
`missing_codes/missing_values`、`synonyms/aliases`、`role`（`target` 标记目标列）。

**CSV/TSV**：表头含 `field|name|column|variable` + `type|unit|description|missing_codes|role`。

**Markdown 表格**：同上列名。

字典的作用：数值/分类类型判定（`column_type`）、缺失码合并进分析口径、报告中的字段说明；
没有字典时按样本推断（≥90% 非缺失值可解析为数值 → number）。

## 3. 分析请求

### 3.1 结构化 JSON

```json
{"requests": [
  {"id": "R1", "type": "numeric_profile", "dataset": "iris.csv",
   "columns": ["sepal_length", "sepal_width"]},
  {"id": "R2", "type": "group_compare", "dataset": "iris.csv", "column": "petal_length",
   "group_by": "species", "method": "anova"},
  {"id": "R3", "type": "correlation", "dataset": "iris.csv", "columns": ["sepal_length", "petal_width"]},
  {"id": "R4", "type": "regression", "dataset": "concrete.csv", "response": "compressive_strength",
   "predictors": ["cement", "slag", "water", "age"]},
  {"id": "R5", "type": "sql_query", "dataset": "wine.sqlite",
   "sql": "SELECT cultivar, COUNT(*) AS n FROM wine GROUP BY cultivar ORDER BY cultivar"},
  {"id": "R6", "type": "sql_overview", "dataset": "wine.sqlite"},
  {"id": "R7", "type": "missing_report", "dataset": "lab.db::sensors"},
  {"id": "R8", "type": "dataset_overview", "dataset": "wine.csv"},
  {"id": "R9", "type": "categorical_profile", "dataset": "iris.csv", "column": "species"}
]}
```

- 也接受：顶层为列表、`{"questions":[...]}`、`{"tasks":[...]}`、`{"analyses":[...]}`；`case.json` 的同名键。
- `type` 别名：`mean/describe/summary/stats → numeric_profile`；`ttest/welch/compare/anova → group_compare`；
  `corr/correlations → correlation`；`regress/ols/linear_regression → regression`；`query/sql → sql_query`；
  `sqlite → sql_overview`；`missing/missingness → missing_report`；`categorical/distribution → categorical_profile`；
  `overview → dataset_overview`。
- 参数别名：`metric/variable → column`；`group/by/groupby → group_by`；`x,y → columns`；
  `target → response`；`predictors` 可为逗号字符串；`group_compare` 可选 `groups: ["setosa","versicolor"]`
  与 `method: auto|welch_t|t_test|anova|group_summary`；`correlation` 的 `columns` 可为 `"all_numeric"`
  与 `max_pairs`。
- `dataset` 省略时按列名匹配自动找数据集；`dataset` 用文件名、stem 或 `db::table`。
- 请求 id 重复或缺失时自动补 `R<n>`；`id` 保留。

### 3.2 CSV 请求表

列：`id,type,dataset,column,columns,group_by,groups,method,response,predictors,sql`（可缺省列）。

### 3.3 文字工作单（启发式解析）

支持行：`SQL: SELECT ...`；`regress(ion) of Y on X1, X2`；`correlation between X and Y`；
`t-test / ANOVA / compare of X by/across/between G`；`mean/median/summary of X [by G]`；
`missing / duplicate`；`overview / shape / rows`。解析结果写入 `request_sources`；解析不了的行退化为
`dataset_overview` 并在 `interpretation` 与 `result.uncertainty` 标注。

### 3.4 默认计划（没有请求时）

对每个数据集（含 SQLite 表）：`dataset_overview`、`missing_report`、`numeric_profile`（全部数值列）、
`categorical_profile`（2–8 类的分类列）、`group_compare`（每个小组分类列 vs 首个数值列，method=auto）、
`correlation`（全部数值对，按 |r| 取前 10）、`regression`（最后一个数值列 ~ 其余数值列）。
`analysis_plan.json.mode = "default_plan"` 并在 `change_log.json` 记录。

## 4. 请求参数语义（速查）

| type | 参数 | 输出 |
|---|---|---|
| `dataset_overview` | dataset | 行/列数、列类型、每列缺失、重复行数、编码/分隔符 |
| `missing_report` | dataset | 总缺失格/占比、每列缺失与占比、重复行；口径"缺失不当作 0" |
| `numeric_profile` | columns（可选） | 每列 n_used/n_missing/n_total/n_zero/mean/median/stdev/min/max/q1/q3/sum |
| `categorical_profile` | column(s)（可选） | n_unique、计数 Top20、n_rows |
| `group_compare` | column, group_by, groups(可选), method | 每组 n/mean/median/stdev；Welch t（两组）或 ANOVA（多组）；跳过写原因 |
| `correlation` | columns / "all_numeric", max_pairs | 每对 Pearson r/p、Spearman rho/p、n |
| `regression` | response, predictors（省略=其余数值列） | OLS 系数、intercept、R²、adj-R²、RMSE、n_used、n_dropped_missing |
| `sql_query` | dataset(库文件), sql | 列、行数、前 200 行；只读单条 SELECT/WITH |
| `sql_overview` | dataset(库文件) | 每表行数与列/类型 |

## 5. 角色覆盖（`/app/work/overrides.json`）

```json
{
  "admin/lab_spec.tsv": "dataset",
  "admin/requests_extra.json": "requests",
  "admin/codebook.json": "dictionary",
  "admin/snapshots/clinical.db": "database"
}
```

## 6. 与 `output_contract` 的关系

`case.json.output_contract` 每个键映射到产物并出现在 `result.json` 顶层（`contract_fields`）：
`code/script/generated/program` → `generated/analysis.py`；`plan` → `analysis_plan.json`；
`results/结果` → `results/analysis_results.json`；`verif/验证/校验` → `verification.json`；
`log/execution` → `execution_log.json`；`env/环境` → `environment.json`；`report/报告` → `report.md`；
`schema/dictionary/column/字段` → `schema.json`；`sql/database/query` → `sqlite_report.json`；
未识别键以 `{note, contract_description}` 说明去向。
