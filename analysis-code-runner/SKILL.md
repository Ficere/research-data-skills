---
name: research-analysis-code-runner
description: 科研代码生成与执行：读数据字典与分析请求（或从题面/工作单解析），把分析写成可复跑的声明式计划，生成可执行的 Python 分析脚本（仅标准库、哈希固定、可脱离 skill 复跑），在子进程中真实运行并记录命令/退出码/stdout/stderr/环境，然后从原始输入独立重算每一条结果（均值/中位数/分位数、分组均值与 Welch t / 单因素 ANOVA、Pearson/Spearman 相关、OLS 回归残差与正规方程梯度、SQL 查询重跑、SQLite 与 CSV 快照交叉核对），发现"跑通但算错"的静默错误，逐请求隔离错误并如实报告 partial；适用于「写并运行分析代码/对这些 CSV 和 SQLite 做统计分析/回归和显著性检验/核对结果与数据是否一致/复跑分析」等请求；输出 analysis_plan.json、generated/analysis.py、results/analysis_results.json、execution_log.json、verification.json、report.md、result.json（科研代码生成与执行，research data analysis code generation, execution, debugging, verification, SQLite queries, reproducibility）。
---

# 科研分析代码：先生成，再真实运行，最后从原始数据重算

科研人员要的不只是"能跑的代码"，而是：**代码在给定数据和环境下真能跑通、数字与统计口径对得上、
过程与失败原因能被别人复核**。本 Skill 把这件事拆成固定四步：

1. **读数据与请求**：数据字典（字段/类型/单位/缺失码）+ 数据集（CSV 快照、SQLite 数据库）+
   分析请求（`analysis_requests.json`、`case.json`、工作单文字、或没有请求时的默认分析计划）。
2. **生成代码**：把请求写成 `analysis_plan.json`，生成 `generated/analysis.py`，把本次使用的
   分析库副本固定在 `generated/lib/`（可脱离 skill 目录复跑），写 `generated/requirements.txt`。
3. **真实执行**：用子进程运行生成的脚本，记录命令、退出码、stdout/stderr、Python 版本与平台、
   代码/计划/库的 sha256；逐请求 try/except，一个请求失败不丢其他结果，失败写进 `errors`。
4. **独立验证**：`verify_results.py` 从原始输入重算每一条结果并交叉核对，`verify_outputs.py`
   再检查产物契约、代码哈希、**重跑生成脚本结果一致**、报告与 summary 计数；`validation.json` PASS
   且无请求错误才把 `result.json.status` 写成 `ok`。

## 何时使用

- 输入是 `/input/case.json` + `task.md` + 数据（CSV/TSV、SQLite `.sqlite/.db`）+ 数据字典 +
  分析请求/工作单。
- 用户要求"写分析代码并跑出结果""做描述统计/分组比较/相关/回归""查询 SQLite 并按字段汇总"
  "核对数字和原始数据/图表口径是否一致""复跑分析并留日志"。
- 英译触发：generate and run research data analysis code; descriptive statistics / group comparison /
  regression / correlation; query SQLite databases; verify results against raw data; reproducible
  execution log.

**不适用**：不做实验设计、机理解释、论文写作与出版级图表美化；不编造缺失值或"看起来合理"的数字；
不执行写库/删库 SQL（只读 `SELECT`）；不解析二进制表格（xlsx/ods 需先转 CSV）。

## 不变量（任何一步都不能破）

1. **数字只从输入算**：结果全部由原始数据集计算得出；缺失值按缺失排除（不当作 0、不填补）；
   回归用完整案例并在结果里写 `n_used` / `n_dropped_missing`；不得手写/猜测结果。
2. **代码真实存在且可复跑**：`generated/analysis.py` 是真实可执行脚本；`generated/lib/` 是本次
   使用的库副本；代码哈希、计划哈希、库哈希写入 `execution_log.json`；重跑脚本必须得到相同结果。
3. **执行留痕**：命令、退出码、stdout/stderr、Python 版本/平台、依赖（仅标准库）、随机种子（无）
   全部写进 `execution_log.json` 与 `environment.json`；无 wall-clock 时间戳。
4. **逐请求错误隔离**：每个请求结果带 `status`；失败请求进 `errors[]`（含错误类型与原因），
   其他请求照常完成；不把失败写成成功，不静默丢请求，不用猜测值替代。
5. **独立验证**：`verify_results.py` 必须从 `/input` 重新读数据重算：数值均值/中位数/分位数/和、
   分组计数与加权均值、由报告摘要重算 Welch t / ANOVA F 与 p、Pearson/Spearman、回归系数预测
   残差与正规方程梯度、SQL 查询重跑、SQLite 表与同名 CSV 快照的行数/数值和交叉核对。
6. **"跑通但算错"防线**：`E_MISSING_ZERO_GUARD`（均值必须是"非缺失值均值"而不是"缺失当 0 的均值"）、
   `E_NUMERIC_PROFILE`、`E_GROUP_COUNTS_SUM`、`E_TEST_RECOMPUTE`、`E_REG_NORMAL_EQUATIONS`、
   `E_SQL_QUERY`、`E_SQLITE_CSV_CROSSCHECK` 等；任一失败则 `verification.status=FAIL`。
7. **只读输入**：`/input` 只读；SQLite 只以 `mode=ro` 打开，只允许 `SELECT/WITH` 单条语句；
   全部写操作在 `/app/output` 与 `/app/work`。
8. **产物契约**：`result.json` 含 `case_id` 与 `output_contract` 每个键（`contract_fields` 给映射）；
   `status` ∈ {`ok`,`partial`}，仅当校验 PASS 且 `errors==0` 时为 `ok`。
9. **可解释的默认计划**：没有显式请求时，对每个数据集生成固定默认分析（overview/missing/数值与分类
   profile/小组比较/相关性/末列数值对其它数值的回归），并在 `change_log.json` 写明；有请求时以请求为准。
10. **诚实边界**：不预置答案；`examples/` 是自造合成数据；未做的检验（正态性/方差齐性）与限制写进
    `report.md`、`result.json.limitations` 与 `change_log.json`。

## 运行契约

- Skill 挂载 `/skills/weekly-skill`；输入 `/input/case.json`、`/input/task.md`、数据字典、数据集与请求；
  工作目录 `/app/work`；最终产物 `/app/output`。
- 预算：64 次模型请求、900 秒；Skill 资源 ≤50 个 UTF-8 文本文件、单文件 ≤500KB、总计 ≤2MB；
  提交包只含文本（.md/.json/.py/.csv/.txt/.yaml…），不放 png/pdf/docx/xlsx/sqlite 等二进制。
- 依赖：Python 3 标准库（`math`, `statistics` 级别自实现；不依赖 numpy/scipy/pandas）；无网络；
  无随机数（`seed: null`、`PYTHONHASHSEED=0`）。
- 输入常见布局：`data_dictionary.json|csv`、`*_requests.json`（或 `analysis_plan.json`、`requests.csv`、
  `workorder.md`）、若干 `*.csv` 快照与 `*.sqlite/.db` 数据库；`case.json` 可能直接带 `requests`。
  角色由 `discover.py` 判定（`dataset/database/dictionary/requests/workorder/...`），可用
  `/app/work/overrides.json` 纠正。

## 工作流（按顺序，不要跳步）

```bash
SKILL=/skills/weekly-skill; W=/app/work; O=/app/output
mkdir -p "$W" "$O"
```

### Step 0 — 环境探测

```bash
python3 "$SKILL/scripts/probe_env.py" --work "$W"
```

只用标准库；记下 Python 版本即可（版本会写入 `environment.json`）。

### Step 1 — 读题与发现输入

```bash
python3 "$SKILL/scripts/discover.py" --input /input --work "$W"
```

- 先读 `/input/case.json` 与 `/input/task.md`：`case_id`、`task_instruction`、`output_contract`、
  请求文件位置、数据集与 SQLite 文件清单。
- 看 `$W/discovery.json` 的 `counts`、每个文件的 `role`，以及 `database` 文件下列出的表和行数；
  `warnings` 列出不可读/符号链接/超大文件。
- 角色判错时写 `$W/overrides.json`（`{"相对路径": "dataset|database|dictionary|requests|workorder"}`）后重跑 Step 1。

### Step 2 — 一条命令：计划 → 生成代码 → 执行 → 验证 → 组装

```bash
python3 "$SKILL/scripts/run_analysis.py" --input /input --work "$W" --out "$O"
```

它完成：

1. 解析字典（字段/类型/单位/缺失码）与请求（`case.json` 的 `requests/questions/tasks`、请求 JSON/CSV、
   工作单文字解析）；没有请求时生成默认计划（`change_log.json` 记录）。
2. 写 `analysis_plan.json`（请求清单 + 字典 + 口径说明）。
3. 生成 `generated/analysis.py`、`generated/lib/analysis_lib.py`、`generated/lib/common.py`、
   `generated/requirements.txt`、`generated/README.md`（脚本内嵌 plan/lib 哈希）。
4. 子进程执行 `python3 generated/analysis.py --plan analysis_plan.json --data-dir /input --out results`，
   写 `results/analysis_results.json` 与 `execution_log.json`（命令/退出码/stdout/stderr/环境/哈希）。
5. `verify_results.py` 独立重算 → `verification.json`；`report.md`、`change_log.json`、`schema.json`、
   `sqlite_report.json`、`result.json`；`verify_outputs.py` → `validation.json`；重写 `result.json.status`。
6. 标准输出：`ANALYSIS PASS: datasets=… requests=… ok=… errors=… verification=PASS checks=… exit=0`；
   `ANALYSIS FAIL`/`partial` 时按错误码修（见 §错误码表）后重跑。

### Step 3 — 读验证结果并复核

```bash
python3 -c "import json;d=json.load(open('/app/output/verification.json'));print(d['status'],d['failed']);[print(e) for e in d['errors']]"
python3 -c "import json;d=json.load(open('/app/output/validation.json'));print(d['status'],d['failed']);[print(e) for e in d['errors']]"
```

逐项确认：

1. **请求是否被正确理解**：`analysis_plan.json.requests[]` 的 `type/dataset/column/group_by/response/
   predictors/sql` 与题面/请求文件一致；`mode` 是 `explicit_requests` 还是 `default_plan`；
   文字请求被解析结果是否合理（`request_sources` 列出出处）。
2. **结果**：`results/analysis_results.json` 的每条 `result` 带 `n_used/n_missing`（数值）、
   `group_counts_sum`（分组）、`r2/adj_r2/rmse/n_used`（回归）、`n_rows`（SQL）；失败请求在 `errors[]`。
3. **验证**：`verification.json` 为 PASS；检查项包括重算均值/中位数/分位数、缺失当 0 的守卫、
   分组计数与加权均值、t/ANOVA 重算、相关性重算、回归残差与正规方程梯度、SQL 重跑、
   SQLite 与 CSV 快照交叉核对；`skipped_requests` 列出未计算成功的请求。
4. **执行与复跑**：`execution_log.json` 的 `exit_code=0`、命令、环境、代码/计划/库哈希；
   `validation.json` 的 `E_REPRODUCIBLE` 表示重跑生成脚本得到完全相同的 `analysis_results.json`。
5. **报告与 summary**：`report.md` 的 `SUMMARY_COUNTS:` 与 `result.summary`、`schema.json` 数据集数、
   结果文档计数一致。
6. **合同**：`result.json` 含 `case_id` 与 `output_contract` 每个键（`contract_fields`）。

### Step 4 — 按题面补充/修正请求（迭代）

- 题面要求了计划外的分析（如新分组、特定子集、额外 SQL、指定响应变量）：
  1. 在 `/app/work/` 写 `extra_requests.json`（`{"requests":[...]}`），字段可参考
     `reference/analysis_requests.md`；把请求合并进 `/input` 同名请求文件不推荐（`/input` 只读），
     推荐做法：在 `$W/overrides.json` 把该文件标为 `requests` 并让 `discover.py` 读到；或直接把请求追加到
     `$O/analysis_plan.json` 后重跑生成脚本（见下）。
  2. 最快：编辑 `$O/analysis_plan.json` 追加请求 → 运行
     `python3 "$SKILL/scripts/run_analysis.py" --input /input --work "$W" --out "$O"` 会**重新生成计划并覆盖**
     手工修改；所以更稳的是把新请求写进 `$W/overrides.json` 指向的请求文件后重跑 Step 2。
- 若某请求因列名写错失败：`errors[]` 会列出 `columns not found: [...]` 与可用列；对照
  `schema.json` 修正请求后重跑 Step 2（`generated/` 与结果一起重新生成，哈希自动更新）。
- 若题面要求"给出图表/代码清单/复跑命令"：在 `report.md` 末尾追加 `## 题面专项答复`，只引用已产出的
  结果/哈希/日志，不改数字；图表如需生成，用标准库输出文本/SVG（`report.md` 内嵌）或调用运行时的
  绘图工具，图的数据必须来自 `results/analysis_results.json`。
- 若数据集有重复行/多表：`missing_report`/`dataset_overview` 会报告重复行数；是否去重由请求决定
  （默认**保留全部行**，不静默去重；如需去重请在请求或报告里说明口径，并保留原始计数）。

### Step 5 — 最终只读复核

```bash
python3 "$SKILL/scripts/verify_results.py" --input /input --out /app/output
python3 "$SKILL/scripts/verify_outputs.py" --input /input --out /app/output
```

两者都 PASS 即完成。提交前确认 `result.json` 为最新、`validation.json`/`verification.json` 为 PASS；
若有请求错误，`result.status` 必须是 `partial` 且在 `report.md` 与 `result.uncertainty` 说明。

## 产物一览（写入 `/app/output`）

| 文件 | 内容 |
|---|---|
| `analysis_plan.json` | 请求清单（id/type/dataset/参数）、字典与缺失码、口径说明、`mode`、`request_sources` |
| `generated/analysis.py` | 生成的分析脚本（可执行、可脱离 skill 复跑；内嵌计划与库哈希） |
| `generated/lib/analysis_lib.py`、`generated/lib/common.py` | 本次运行固定的库副本（哈希入执行日志） |
| `generated/requirements.txt`、`generated/README.md` | 依赖声明（仅标准库）与复跑说明 |
| `results/analysis_results.json` | 逐请求结果（`results[]` 含 `status/result/request`，失败在 `errors[]`）、`n_requests/n_ok/n_error`、`deterministic`、`seed` |
| `execution_log.json` | 命令、退出码、stdout/stderr、cwd、环境、代码/计划/库哈希、计划模式、计数 |
| `environment.json` | Python 版本/实现/平台/机器/依赖/种子/确定性/`PYTHONHASHSEED` |
| `verification.json` | 独立重算：`checks[]`（`code/ok/detail`）、`n_checks`、`failed`、`errors[]`、`skipped_requests`、`crosschecks` |
| `schema.json` | 字典解析 + 数据集/表结构、类型推断、缺失/重复统计 |
| `sqlite_report.json` | SQLite 表结构与行数、与同名 CSV 快照的交叉核对 |
| `report.md` | 分析报告（数据/结果/验证/限制 + `SUMMARY_COUNTS:` 行） |
| `change_log.json` | 决策、告警、请求错误、跳过、限制 |
| `validation.json` | 产物契约与一致性校验（含 `E_REPRODUCIBLE` 重跑比对） |
| `result.json` | `case_id`、`status`、`summary`、各产物路径、`output_contract`、`contract_fields`、`deliverables`、`files`、`sources`、`uncertainty`、`limitations`、`skipped` |

`result.json.summary`：`datasets`、`databases`、`requests`、`ok`、`errors`、`verification_status`、
`verification_checks`、`verification_failed`、`exit_code`、`plan_mode`；与结果/验证/报告计数一致。

## 错误码与修法（`verification.json` / `validation.json`）

| 错误码 | 来源 | 含义 | 修法 |
|---|---|---|---|
| `E_NUMERIC_PROFILE` | verify_results | 均值/中位数/分位数/和/极值/计数与重算不符 | 重跑 Step 2；不要手改结果 |
| `E_MISSING_ZERO_GUARD` | verify_results | 均值像是"缺失当 0"而不是非缺失均值 | 重跑 Step 2；检查口径 |
| `E_GROUP_SET` / `E_GROUP_STATS` / `E_GROUP_COUNTS_SUM` / `E_GROUP_WEIGHTED_MEAN` | verify_results | 分组集合/统计/计数/加权均值不符 | 重跑 Step 2 |
| `E_TEST_RECOMPUTE` / `E_TEST_RANGE` / `E_SKIPPED_REASON` | verify_results | t/ANOVA 复算不符、p 越界、跳过无原因 | 重跑；检查组样本量/零方差 |
| `E_CORRELATION_RECOMPUTE` | verify_results | Pearson/Spearman 复算不符 | 重跑 Step 2 |
| `E_REG_N` / `E_REG_R2` / `E_REG_RMSE` / `E_REG_NORMAL_EQUATIONS` / `E_REG_R2_RANGE` | verify_results | 回归完整案例数、R²、RMSE、正规方程梯度不符 | 重跑；检查共线性/响应列 |
| `E_SQL_OVERVIEW` / `E_SQL_QUERY` | verify_results | SQLite 表结构/行数或查询结果与重跑不符 | 重跑；检查 SQL 是否只读单句 |
| `E_SQLITE_CSV_CROSSCHECK` | verify_results | 同名 SQLite 表与 CSV 快照行数/数值和不一致 | 确认数据版本差异并如实记录（不要硬改一致） |
| `E_ERRORS_LISTED` / `E_REQUEST_COUNT` / `E_OK_COUNT` / `E_DETERMINISM_FLAG` | verify_results | 错误/计数/确定性标记不一致 | 重跑 Step 2 |
| `E_ERROR_RECORDED` | verify_results | 失败请求没有错误说明或带了伪造结果 | 重跑；修请求列名/类型 |
| `E_OVERVIEW_*` / `E_MISSING_*` / `E_CATEGORICAL_PROFILE` | verify_results | 概览/缺失/分类统计与重算不符 | 重跑 Step 2 |
| `E_OUTPUT_MISSING` / `E_EMPTY_OUTPUT` / `E_JSON_PARSE` | verify_outputs | 产物缺失/为空/非法 JSON | 重跑 Step 2 |
| `E_CASE_ID` / `E_CONTRACT_MISSING` / `E_RESULT_FILES` / `E_RESULT_PATHS` | verify_outputs | 结果元信息/合同/路径问题 | 重跑 Step 2 |
| `E_CODE_HASH` | verify_outputs | 执行日志中的代码/库/计划哈希与文件不符 | 重跑 Step 2（不要手改生成文件） |
| `E_EXECUTION` / `E_ENVIRONMENT` | verify_outputs | 退出码/状态/环境记录异常 | 读 `execution_log.json.stdout/stderr` 定位，修请求/数据后重跑 |
| `E_PLAN_REQUESTS` / `E_REQUEST_IDS` | verify_outputs | 计划请求数/id 与结果不符 | 重跑 Step 2 |
| `E_VERIFICATION_PASS` / `E_VERIFICATION_SHAPE` | verify_outputs | 验证未通过或结构异常 | 看 `verification.json.errors` 修后重跑 |
| `E_REPRODUCIBLE` | verify_outputs | 重跑生成脚本得到的结果与 `results/` 不同 | 检查是否手改结果/运行时有随机性；重跑 Step 2 |
| `E_RESULT_SUMMARY` / `E_RESULT_STATUS` | verify_outputs | summary 与产物不一致，或状态与错误数/验证不符 | 重跑 Step 2 |
| `E_REPORT_COUNTS` / `E_REPORT_NONEMPTY` | verify_outputs | 报告 `SUMMARY_COUNTS:` 与结果不一致 | 重跑 Step 2（报告由脚本生成） |
| `E_CHANGE_LOG` | verify_outputs | 变更日志缺缺失/执行决策 | 重跑 Step 2 |

## 异常处理（输入不完整时）

| 情形 | 处置 |
|---|---|
| 请求引用的列不存在 | 该请求记为 error（列出可用列），其余请求照常完成；`result.status=partial`；修请求后重跑 |
| 数据集文件不存在 / 路径写错 | 该请求 error；`result.skipped`/`sandbox` 记录；修 `dataset` 后重跑 |
| 回归列共线/样本不足（n ≤ p） | `ols` 抛 `rank_deficient` / `not enough complete observations`，该请求 error；不编造系数 |
| 分组 <2 组或某组 n<2 / 零方差 | 检验 `skipped` 并写原因；分组统计仍输出；验证检查跳过原因存在 |
| 缺失值 | 参与统计时排除，写 `n_used/n_missing`；不当作 0、不填补；`E_MISSING_ZERO_GUARD` 验证 |
| 重复行 | `duplicate_rows` 报告；默认保留全部行，不静默去重；是否去重由请求/口径说明 |
| SQL 不是 SELECT / 多语句 / 语法错 | 拒绝执行（`only read-only SELECT queries are allowed` / sqlite error），该请求 error；原样记录 SQL |
| SQLite 文件损坏/不是数据库 | `discover.py` 告警/`sqlite_info` 记录；该请求 error；不中断其他数据集 |
| 同名 SQLite 表与 CSV 快照不一致 | 交叉核对报 `E_SQLITE_CSV_CROSSCHECK`（验证 FAIL）；不硬改一致，需在题面/变更日志说明版本差异 |
| 请求无法解析（自由文本） | 退化为 `dataset_overview` 请求并在 `interpretation` 与 `result.uncertainty` 标注；不假装理解 |
| 没有请求文件 | 用默认计划（overview/missing/profile/小组比较/相关/末列回归），`mode=default_plan` 写入计划与变更日志 |
| xlsx/二进制文件 | 不解析（role=binary）；进 `result.skipped`；提示先转 CSV |
| 文件不可读 | `inventory`/`discover` 记 `unreadable`、`result.skipped` 列出；不中断 |
| 生成脚本执行失败（非 0 退出） | `execution_log.exit_code` 与 stderr 记录；`result.status=partial`；`validation` FAIL（`E_EXECUTION`）；按 stderr 修后重跑 |
| 重跑 | `run_analysis.py` 覆盖生成代码/结果/报告；旧文件清理由覆盖完成；不要手改生成文件 |

## 设计要点（为什么这样做）

- **代码即产物**：`generated/analysis.py` + 固定库副本 + 哈希，任何人可在只有 Python 3 的环境复跑；
  `E_REPRODUCIBLE` 在校验时真的重跑一遍并比对结果。
- **独立重算**：`verify_results.py` 不信任结果文档，从原始数据重新计算；回归用残差与正规方程梯度
  抓"系数合理但没解对"的静默错误；t/ANOVA 从报告摘要与原始分组双路重算。
- **缺失语义**：`n_used/n_missing/n_total` 三者并列 + `E_MISSING_ZERO_GUARD`，杜绝"缺失当 0"。
- **SQLite 交叉核对**：同名 CSV 快照与数据库表行数/数值和互校，发现快照版本错配。
- **逐请求隔离**：一个坏请求不丢其他结果；`errors[]` 写清原因与可用列；`skipped_requests` 进验证。
- **无随机、无时钟**：同一输入重跑字节一致；`seed: null`、`PYTHONHASHSEED=0` 记录在案。

## 局限与诚实边界

- 不做正态性/方差齐性检验；Welch t 与单因素 ANOVA 的 p 值仅作参考，不能替代假设检验前提检查；
  Spearman 使用平均秩处理并列；回归为 OLS + 完整案例，不含交互项/正则化/诊断图。
- 分组比较默认只对数值列、按分类列分组；自由文本请求解析是启发式的，解析结果写入 `request_sources`
  与 `interpretation`，必要时写明确请求 JSON 后重跑。
- SQLite 只读、只允许单条 `SELECT/WITH`；二进制表格不解析；大数据集（>50MB）不加载。
- 不预置答案；`examples/` 是自造合成数据（iris/wine/concrete 形状的模拟值，SQLite 在运行时生成），
  不是任一正式案例的结果；正式 3 个固定案例在平台运行时才首次见到。
