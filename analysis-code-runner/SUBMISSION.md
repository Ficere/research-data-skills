# SUBMISSION — research-analysis-code-runner（科研代码生成与执行 Skill）

作品：**research-analysis-code-runner**（`SKILL.md` + `scripts/` + `reference/` + `templates/` + `examples/`）
公开链接：https://github.com/Ficere/research-data-skills/tree/main/analysis-code-runner

## 好任务

**解决什么真实问题**：科研数据要得出一个站得住的结论，中间必须写代码、配环境、跑通、核对结果、
处理一路报错。现有 Agent 的失败很少是"写不出来"，而是"看起来对了"：依赖没装/路径写死/字段对不上
导致跑不起来；或代码顺利跑完却静默算错——缺失当 0 参与均值、没去重就分组、t 检验前提没查就报 p、
图表口径与数据不一致、查询条件漏字段导致行数偏多；环境与随机种子不记录，隔天重跑又是一套数字。
本题要的是：**代码能在给定数据与环境下真正跑通、数值与统计口径对得上、过程与失败原因能被复核**。

**为什么值得做**：把"生成 → 真实执行 → 独立重算验证 → 复跑一致"做成固定闭环，用机器抓"跑通了但算错了"：
每个统计量都能从原始输入重算；回归检查正规方程梯度；SQL 重跑比对；SQLite 与 CSV 快照交叉核对；
生成脚本可在只有 Python 3 的环境里脱离 skill 复跑并校验哈希与结果。

## 好作品

**一条命令完成计划、生成、执行、验证与组装**（全 Python 3 标准库，无网络、无随机）：

```bash
SKILL=/skills/weekly-skill; W=/app/work; O=/app/output
python3 "$SKILL/scripts/probe_env.py"  --work "$W"
python3 "$SKILL/scripts/discover.py"   --input /input --work "$W"
python3 "$SKILL/scripts/run_analysis.py" --input /input --work "$W" --out "$O"
python3 "$SKILL/scripts/verify_results.py" --input /input --out "$O"   # 只读重算
python3 "$SKILL/scripts/verify_outputs.py" --input /input --out "$O"   # 产物/复跑校验
```

**分工**：

- `SKILL.md`：触发条件、10 条不变量、运行契约、Step 0–5 流程（含追加请求/修正请求的迭代方式）、
  双验证错误码表、异常处理表、局限。
- `scripts/common.py`：解码（UTF-8/GB18030/…+乱码修复）、表格解析、数值/日期工具。
- `scripts/discover.py`：按 `case.json` 路径提示 > 文件名 > 内容嗅探给文件定角色
  （dataset/database/dictionary/requests/workorder/binary…）；只读打开 SQLite 列出表与行数；
  `work/overrides.json` 可纠错。
- `scripts/analysis_lib.py`：核心分析与计划执行——CSV/TSV 与 SQLite 统一加载；类型推断与缺失口径
  （缺失不当作 0）；描述统计（均值/中位数/线性插值分位数/样本标准差/和/极值）；分组统计与
  Welch t（正则化不完全 Beta 求双侧 p）/ 单因素 ANOVA；Pearson/Spearman；带部分主元的 OLS
  （正规方程；奇异报 `rank_deficient`）；`dataset_overview / missing_report / numeric_profile /
  categorical_profile / group_compare / correlation / regression / sql_query / sql_overview`；
  逐请求 try/except 隔离错误；默认计划与文字请求解析。
- `scripts/run_analysis.py`：解析字典/请求 → `analysis_plan.json` → 生成 `generated/analysis.py`
  + 固定库副本 `generated/lib/` + `requirements.txt` + README（脚本内嵌 plan/lib 哈希）→ 子进程执行
  （捕获命令/退出码/stdout/stderr/环境/代码哈希写 `execution_log.json`）→ `verify_results` →
  `schema.json`（类型/缺失/重复）与 `sqlite_report.json`（SQLite↔CSV 交叉核对）→ `report.md`
  （含 `SUMMARY_COUNTS` 行）→ `change_log.json` → `result.json` → `verify_outputs` → `validation.json`。
- `scripts/verify_results.py`：从原始输入独立重算每类结果（40 项检查：均值/中位数/分位数/和、
  缺失当 0 守卫、分组计数与加权均值、t/ANOVA 由摘要与原始分组双路重算、相关性、回归残差与
  正规方程梯度、SQL 重跑、SQLite↔CSV 行数/数值和交叉核对、错误列表一致性）。
- `scripts/verify_outputs.py`：18 项产物检查——产物齐全、case_id/合同、代码/库/计划哈希、
  退出码/环境、计划与结果计数、验证 PASS、**重跑生成脚本结果完全一致**（`E_REPRODUCIBLE`）、
  summary/status、报告 `SUMMARY_COUNTS`、变更日志、路径存在。
- `scripts/selfcheck.py`：自造确定性合成数据 + 端到端 + 48 项断言 + 12 个负例 + 错误处理/默认计划
  两个小案例 + 二进制/不可读边界。
- `reference/`：输入契约（角色、字典、请求 schema 与文字解析、默认计划）、分析与验证规则（公式、
  检查码、执行复现、确定性）、输出契约、质量清单；`templates/`：result/overrides 模板；
  `examples/`：合成案例（CSV/字典/请求）与示例输出（全文本；SQLite 在运行时生成）。

**输入/输出**：输入 `/input` 的 `case.json`、`task.md`、数据字典、CSV/TSV 快照、SQLite 数据库与请求；
输出 `/app/output` 的 `analysis_plan.json`、`generated/`（可执行脚本 + 固定库副本）、
`results/analysis_results.json`、`execution_log.json`、`environment.json`、`verification.json`、
`schema.json`、`sqlite_report.json`、`report.md`、`change_log.json`、`validation.json`、`result.json`。

**关键判断规则**：缺失按缺失排除、不当作 0、不填补（`n_used/n_missing/n_total` 并列 + 缺失当 0 守卫）；
回归用完整案例并报 `n_dropped_missing`；分组检验 Welch t（两组）/ 单因素 ANOVA（多组），跳过写原因；
SQLite 只读、只允许单条 SELECT/WITH；SQL 查询重跑比对；同名 SQLite 表与 CSV 快照做行数/数值和交叉核对；
逐请求错误隔离；`ok` 仅当两验证 PASS 且 `errors==0`。

**适用条件**：CSV/TSV 与 SQLite 表格数据、有或没有数据字典、有或没有显式请求（无请求用确定性默认计划）、
有或没有文字工作单（启发式解析并标注出处）。**不适用**：实验设计、机理解释、论文写作、出版级图表美化；
写库/删库 SQL；二进制表格（xlsx/ods 需先转 CSV）；需要随机抽样/贝叶斯等需要随机性的分析。

## 好效果

**实际做过的验证（可复跑）**：`scripts/selfcheck.py` → `RESULT: PASS (48/48 checks)`，在自造合成案例
（**非任一正式案例**）上真实跑了完整流程：

- 输入：确定性合成的 `iris.csv`（150×6，2 个缺失 sepal_width）、`wine.csv`（178×14）、
  `concrete.csv`（1030×9）、`wine.sqlite`（表 wine 178 行，与 wine.csv 同源）、`lab.db`（表 sensors 6 行，
  2 个缺失、1 个重复行）、`data_dictionary.json`、12 条显式请求、`case.json`、`task.md`。
- 计划与执行：`mode=explicit_requests`，12 请求全部成功（`ok=12, errors=0`），生成
  `generated/analysis.py` + `generated/lib/`（哈希入 `execution_log.json`），子进程退出码 0，
  `PYTHONHASHSEED=0`、`seed: null`、仅标准库。
- 分析结果：Iris 数值 profile（sepal_width n_used=148、n_missing=2，均值只按非缺失算）；petal_length
  按 species 单因素 ANOVA F=3091.32，df=(2,147)，p≈7.9e-121；sepal_length↔petal_width Pearson r=0.886；
  Concrete 回归 R²=0.9998、RMSE=4.16、n=1030（8 个系数）；Wine alcohol~flavanoids+proline R²=0.765、
  n=178；Welch t（setosa vs versicolor，petal_width）t=−67.4、p≈6.9e-84；SQL
  `SELECT cultivar, COUNT(*) ... GROUP BY cultivar` 返回 59/71/48；`lab.db::sensors` 缺失 2/18、重复 1。
- 验证：`verify_results.py` PASS（40 项检查，0 失败）；SQLite↔CSV 交叉核对（wine.sqlite::wine vs wine.csv）
  行数一致、数值列和一致；`verify_outputs.py` PASS（18 项检查，含**重跑生成脚本结果完全一致**）。
- **确定性**：同一输入重跑两次，全部产物字节一致（计划/生成代码/结果/报告/验证/执行日志）。
- **12 个负例逐个命中错误码**：改结果均值 → `E_NUMERIC_PROFILE`（`verify_results`）；改回归系数 →
  `E_REG_NORMAL_EQUATIONS`；删生成脚本 → `E_OUTPUT_MISSING`；改结果不更新验证 → `E_REPRODUCIBLE`；
  改验证状态 → `E_VERIFICATION_PASS`；改 case_id → `E_CASE_ID`；删合同键 → `E_CONTRACT_MISSING`；
  改退出码 → `E_EXECUTION`；改报告计数 → `E_REPORT_COUNTS`；改代码哈希 → `E_CODE_HASH`；
  改 summary → `E_RESULT_SUMMARY`；清空 result → `E_OUTPUT_MISSING`。
- **错误处理 mini 案例**：一个请求引用不存在的列 → 该请求 error（列出可用列）、另一请求照常完成
  （`ok=1, errors=1`）、`result.status=partial`、`validation` 仍 PASS、`verification` PASS。
- **默认计划 mini 案例**：删除请求文件后自动生成 overview/missing/numeric profile/categorical profile/
  小组比较/相关/末列回归，`mode=default_plan`，验证与校验均 PASS、`result.status=ok`。

**仍会失败/有限制**：固定案例的具体列名/请求写法/字典结构未见，全部按 `reference/` 的容错规则解析；
文字请求解析是启发式的（解析结果写入 `request_sources` 与 `interpretation`，必要时写明确请求 JSON 后重跑）；
不做正态性/方差齐性检验、不含交互项/正则化；SQLite 只读单句；二进制表格不解析；大数据集（>50MB）不加载。
**没有做过的验证**：未在平台固定案例上运行、未做基础 Agent 对照打分（均由平台产生）；本文件不含平台分数；
`examples/` 为合成示例（SQLite 文件为二进制，仅在 selfcheck 运行时生成，不随提交包分发）。
