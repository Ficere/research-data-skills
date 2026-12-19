# 分析与验证规则（analysis & verification rules）

`analysis_lib.py` 计算、`verify_results.py` 独立重算的书面口径。全部仅用 Python 标准库，无随机数。

## 1. 数据读取

- CSV/TSV：按首个非空行识别 `, ; \t |`；`csv.reader` 解析（引号内逗号安全）；UTF-8 BOM/GBK/乱码按
  `common.decode_text` 处理；空值/缺失 token：`"" / NA / N/A / NaN / null / None / ? / missing / ND / n.d. / — / -`
  （不把 `-999` 当缺失，除非字典 `missing_codes` 显式列出）。
- SQLite：`file:<path>?mode=ro` 只读打开；表名来自 `sqlite_master`（排除 `sqlite_%`）；`SELECT * FROM "表"`
  读为行字典；NULL → `""`。只允许单条 `SELECT/WITH`，其他语句或分号多语句拒绝执行。
- 数据集引用：CSV 为相对路径（如 `iris.csv`）；SQLite 表为 `<db路径>::<表名>`（如 `wine.sqlite::wine`）。

## 2. 字段类型与缺失

- 类型：字典 `type` 优先（number/date/string/bool）；否则样本中 ≥90% 非空值可解析为 float → `number`，
  其余 `categorical`。
- 数值列：`to_float` 失败或缺失 token → 不参与统计；`n_used + n_missing = n_total`，三者都写进结果。
- **不把缺失当 0**：均值 = 非缺失值之和 / 非缺失个数；验证器重算该均值并核对（`E_MISSING_ZERO_GUARD`）。

## 3. 统计公式

| 名称 | 公式 |
|---|---|
| mean | `fsum(xs) / n` |
| median / q1 / q3 | 排序后线性插值分位数（`pos=(n-1)q`，numpy 默认口径） |
| stdev | 样本标准差：`sqrt(Σ(x-mean)²/(n-1))`（n<2 → null） |
| sum | `math.fsum(xs)` |
| Welch t | `t=(m1-m2)/sqrt(v1/n1+v2/n2)`；`df=(v1/n1+v2/n2)² / ((v1/n1)²/(n1-1)+(v2/n2)²/(n2-1))`；双侧 p 由正则化不完全 Beta 函数 `I_{df/(df+t²)}(df/2, 1/2)` 计算；任一组 n<2 或两组方差都 0 → `skipped` 并写原因 |
| 单因素 ANOVA | `SS_between=Σ n_g (m_g - grand_mean)²`；`SS_within=Σ (n_g-1) v_g`；`F=(SS_b/(k-1))/(SS_w/(N-k))`；p = `I_{d2/(d2+d1 F)}(d2/2, d1/2)`；有效组 <2 或 `df2<=0` 或 `SS_w=0` → `skipped` |
| Pearson r | `r=Σ(x-x̄)(y-ȳ)/sqrt(Σ(x-x̄)² Σ(y-ȳ)²)`（成对完整值，n<3 → null）；`t=r√((n-2)/(1-r²))`，双侧 p |
| Spearman rho | 平均秩（并列取平均）后的 Pearson；n<3 → null |
| OLS | 完整案例（response 与全部 predictors 非缺失）；设计矩阵 `[1, X]`；正规方程 `(XᵀX)β=Xᵀy` 用带部分主元的高斯消元求解；奇异（主元 <1e-12）→ `rank_deficient` 错误；`R²=1-SSE/SST`，`adj-R²=1-(1-R²)(n-1)/(n-p)`，`RMSE=sqrt(SSE/n)` |

- 分位数/统计量在 `analysis_lib.describe_numeric`；结果以 `format(x, ".10g")` 写为 float（JSON 由 Python 序列化）。
- 所有检验为双侧；不进行正态性/方差齐性检验（写入 `report.md` 限制）。

## 4. 独立验证（`verify_results.py`）

对结果文档中的每个 `status=ok` 的请求，从 `/input` 重新读原始数据重算：

| 检查码 | 内容 |
|---|---|
| `E_OVERVIEW_ROWS/COLS/DUPES/MISSING` | 概览行/列数、重复行数、每列缺失（数值列按不可用数，字符串列按缺失 token） |
| `E_MISSING_COUNTS/TOTAL` | 每列缺失、总缺失、总单元格 |
| `E_NUMERIC_PROFILE` | n_total/n_used/n_missing 与 mean/median/stdev/sum/min/max/q1/q3 全量重算（相对容差 1e-7） |
| `E_MISSING_ZERO_GUARD` | 有缺失的列：报告的 mean 必须等于非缺失值均值（若等于"缺失当 0"的均值则 FAIL） |
| `E_CATEGORICAL_PROFILE` | 类别数、每类计数、计数和 ≤ 行数 |
| `E_GROUP_SET/STATS/COUNTS_SUM/WEIGHTED_MEAN` | 分组集合（考虑请求的 `groups` 过滤）、每组 n/mean、计数和、组均值按 n 加权 = 全体均值 |
| `E_TEST_RECOMPUTE/RANGE/SKIPPED_REASON` | Welch t/ANOVA F 与 p 由重算的分组再算一遍（容差 1e-5）；p ∈ [0,1]；跳过的检验必须有原因 |
| `E_CORRELATION_RECOMPUTE` | 每对的 Pearson r/p 与 Spearman rho 重算（r 容差 1e-6，p 容差 1e-5）；p ∈ [0,1] |
| `E_REG_N/R2/RMSE/NORMAL_EQUATIONS/R2_RANGE` | 完整案例数；用报告系数对原始行预测求残差：R²、RMSE 重算；正规方程梯度 `Xᵀr` 最大绝对值 ≤ 1e-4×(Σ|y|+1)；R² ∈ [-1e-9, 1+1e-9] |
| `E_SQL_OVERVIEW` | 重开 SQLite 比表名/行数 |
| `E_SQL_QUERY` | 重跑 SQL 比列名/行数/前 200 行（数值容差 1e-9，文本精确） |
| `E_SQLITE_CSV_CROSSCHECK` | 计划中每个 SQLite 表若存在同名 CSV 快照：行数相等、每个共有数值列的和相等（容差 1e-9） |
| `E_ERRORS_LISTED/REQUEST_COUNT/OK_COUNT/DETERMINISM_FLAG/E_ERROR_RECORDED` | 结果文档内部一致性；失败请求有错误说明且不带结果 |

验证结果写入 `verification.json`（`status`、`checks[]`、`n_checks`、`failed`、`errors[]`、`skipped_requests`、`crosschecks`）。

## 5. 产物验证（`verify_outputs.py`）

| 检查码 | 内容 |
|---|---|
| `E_OUTPUT_MISSING/EMPTY_OUTPUT/JSON_PARSE` | 必需产物齐全非空、JSON 可解析 |
| `E_CASE_ID/CONTRACT_MISSING/RESULT_FILES/RESULT_PATHS` | `case_id`、`output_contract` 每键在顶层、`files`、产物路径存在 |
| `E_CODE_HASH` | `execution_log.code.generated_script_sha256 / analysis_lib_sha256 / plan_sha256` 与文件实际哈希一致 |
| `E_EXECUTION/E_ENVIRONMENT` | `exit_code==0`、`status ∈ {ok,partial}`、环境记录 Python 版本、`deterministic=true` |
| `E_PLAN_REQUESTS/E_REQUEST_IDS/E_ERRORS_LISTED` | 计划请求数/id 唯一；结果数为请求数；错误列表与 error 结果一致 |
| `E_VERIFICATION_PASS/E_VERIFICATION_SHAPE` | `verification.json` 为 PASS、`failed=0`、检查列表与 `n_checks` 一致 |
| `E_REPRODUCIBLE` | **在临时目录重跑 `generated/analysis.py`**，结果 JSON 与 `results/analysis_results.json` 完全相等 |
| `E_RESULT_SUMMARY/E_RESULT_STATUS` | summary 与结果/验证/执行日志一致；`ok` 仅当 `errors==0` 且验证 PASS |
| `E_REPORT_COUNTS/E_REPORT_NONEMPTY` | `report.md` 的 `SUMMARY_COUNTS:` 与结果一致 |
| `E_CHANGE_LOG` | 记录了缺失口径与执行决策 |

两者 Exit 0=PASS，1=FAIL。

## 6. 执行与复现

- 生成脚本 `generated/analysis.py` 头部内嵌 plan/lib 哈希；`generated/lib/` 是本次运行时的库副本，
  所以即使 skill 目录不可用也能复跑：
  `python3 generated/analysis.py --plan analysis_plan.json --data-dir /input --out results`
- 子进程环境：`PYTHONDONTWRITEBYTECODE=1`、`PYTHONHASHSEED=0`；超时 900s；退出码/标准输出/标准错误
  写入 `execution_log.json`；无时钟、无随机。
- 单请求错误在脚本内被捕获并写入 `errors[]`，不影响其他请求；脚本整体仍以 0 退出（部分成功），
  `result.status=partial`。若解释器级失败（非 0 退出），`results` 仍写出错误占位，验证 FAIL、`status=partial`。

## 7. 确定性

同一输入、同一 Python 版本重跑，所有产物（计划、生成代码、结果、报告、验证、执行日志）字节一致；
`E_REPRODUCIBLE` 与 `selfcheck.py` 的 `determinism:byte_identical` 均检查这一点。
