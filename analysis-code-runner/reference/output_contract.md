# 输出契约（output contract）

产物写入 `/app/output`；`/input` 只读。提交的 Skill 包只含文本；运行时的 CSV/JSON 产物也是文本
（SQLite 输入不入提交包；`generated/lib/` 为文本副本）。

## 1. 产物

| 文件 | 说明 |
|---|---|
| `analysis_plan.json` | `case_id`、`plan_id`、`mode`（`explicit_requests`/`default_plan`）、`dictionary`（fields/missing_codes/order）、`requests[]`、`datasets[]`、`databases[]`、`request_sources`、`notes` |
| `generated/analysis.py` | 可执行驱动脚本（`--plan --data-dir --out`；内嵌 plan/lib 哈希） |
| `generated/lib/analysis_lib.py`、`generated/lib/common.py` | 本次运行固定的库副本（sha256 入 `execution_log.json`） |
| `generated/requirements.txt`、`generated/README.md` | 依赖声明（仅标准库）与复跑说明 |
| `results/analysis_results.json` | `case_id`、`plan_id`、`results[]`（`id/type/request/dataset/status/result` 或 `error`）、`errors[]`、`n_requests`、`n_ok`、`n_error`、`deterministic: true`、`seed: null`、`method` |
| `execution_log.json` | `command`、`command_argv_template`、`cwd`、`exit_code`、`stdout`、`stderr`、`status`（ok/partial/execution_failed）、`environment`、`code{generated_script, generated_script_sha256, analysis_lib, analysis_lib_sha256, common_lib, common_lib_sha256, plan_sha256, requirements, entrypoint}`、`plan_mode`、`n_requests/n_ok/n_error` |
| `environment.json` | `python`、`python_implementation`、`platform`、`machine`、`executable`、`packages`、`seed`、`deterministic`、`pythonhashseed`、`randomised` |
| `verification.json` | `status`、`errors[]`、`checks[]`（`code/ok/detail`）、`n_checks`、`failed`、`skipped_requests`、`n_results_checked`、`crosschecks[]`、`verified_against` |
| `schema.json` | `dictionary`（fields/order/aliases/missing_codes/sources）、`datasets[]`（name/kind/n_rows/columns/missing_cells/duplicate_rows/source/table）、`databases[]`、`inferred_columns`、`missing_policy` |
| `sqlite_report.json` | `databases[]`、`crosschecks[]`（database_table、csv、rows_equal、sums_equal、mismatches）、`policy` |
| `report.md` | 数据/交叉核对/逐请求结果/验证与失败处理/限制 + `SUMMARY_COUNTS:` 行 |
| `change_log.json` | `decisions[]`（missing values、code generation、execution、verification、default plan、randomness）、`warnings[]`、`errors[]`、`skipped[]`、`limitations[]` |
| `validation.json` | 产物校验：`status`、`errors[]`、`checks[]`、`n_checks`、`failed` |
| `result.json` | `case_id`、`status`、`topic`、`summary`、各产物路径（`analysis_plan/generated_code/generated_lib/results/execution_log/environment/verification/schema/sqlite_report/report/change_log/validation`）、`output_contract`、`contract_fields`、`deliverables`、`files`、`sources`、`uncertainty`、`limitations`、`skipped`、`validation_status` |

## 2. `result.json` 的 `output_contract` 映射

| 键/描述包含 | 映射 |
|---|---|
| `case_id` / `id` | `result.case_id` |
| `code` / `script` / `generated` / `program` / 代码/脚本 | `generated/analysis.py` |
| `plan` / 计划 | `analysis_plan.json` |
| `result` / 结果 | `results/analysis_results.json` |
| `verif` / 验证 / 校验 | `verification.json` |
| `log` / `execution` / `command` / 日志 | `execution_log.json` |
| `env` / 环境 | `environment.json` |
| `report` / 报告 / 结论 | `report.md` |
| `schema` / `dictionary` / `column` / 字段 | `schema.json` |
| `sql` / `database` / `query` | `sqlite_report.json` |
| 其他 | `{note, contract_description}` |

若 `output_contract` 键与 `result.json` 已有字段同名（如 `results`、`verification`、`analysis_plan`），
沿用已有值；`contract_fields` 记录实际映射。

## 3. 校验（`validation.json` 与 `verification.json`）

`verify_outputs.py --input /input --out /app/output`：产物齐全、case_id/合同、代码/计划/库哈希与
`execution_log` 一致、退出码为 0、环境记录、计划与结果请求数一致、验证 PASS、**重跑生成脚本结果一致**
（`E_REPRODUCIBLE`）、summary/status 一致、报告 `SUMMARY_COUNTS:` 一致、变更日志记录缺失口径与执行决策、
结果路径存在。

`verify_results.py --input /input --out /app/output`：从原始输入重算每类结果（见 `analysis_rules.md` §4），
含缺失当 0 的守卫、分组计数/加权均值、t/ANOVA 重算、相关性重算、回归残差与正规方程梯度、SQL 重跑、
SQLite 与 CSV 快照交叉核对；任何失败 `status=FAIL`。

`result.status`：`ok` 仅当 `validation.json` 与 `verification.json` 都 PASS 且结果 `errors==0`；
否则 `partial` 并在 `report.md`/`result.uncertainty` 写明失败请求。

## 4. `SUMMARY_COUNTS:` 行

```
SUMMARY_COUNTS: requests=<n>; ok=<n>; errors=<n>; datasets=<n>; checks=<n>; failed=<n>
```

- `requests/ok/errors` 来自 `results/analysis_results.json`；`datasets` = `schema.json.datasets` 数；
  `checks/failed` 来自 `verification.json`。`verify_outputs.py` 重算核对。

## 5. 重跑与清理

- 重跑 `run_analysis.py`：重写 `analysis_plan.json`、`generated/`、`results/`、报告、验证与 `result.json`；
  旧生成文件被覆盖（库副本按字节复制）。
- 不要手改 `generated/`、`results/`、`verification.json`、`report.md`；需要改口径/请求时改请求文件或
  `work/overrides.json` 后重跑 Step 2（校验会以 `E_CODE_HASH` / `E_REPRODUCIBLE` 等发现手改）。
- 生成脚本可脱离 skill 复跑：`python3 generated/analysis.py --plan analysis_plan.json --data-dir /input --out results`。
