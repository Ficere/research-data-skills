# 质量清单（对照评分维度自查）

评分维度：实际效果 40（完成度 15 / 正确性 15 / 完整性 5 / 可核验性 5）、使用增益 25、
创新增益 15、可靠体验 10、生态贡献 10；GitHub 公开链接 +5。

## 实际效果

- [ ] 已读 `case.json`、`task.md`、数据字典与请求/工作单；请求写入 `analysis_plan.json`（含 `mode`），
      每条请求有 id/type/dataset/参数；无法解析的文字请求在 `interpretation` 标注。
- [ ] 生成并真实运行了 `generated/analysis.py`：`execution_log.json` 有命令、退出码 0、stdout/stderr、
      Python 版本、代码/计划/库哈希；`environment.json` 记录依赖（仅标准库）与确定性。
- [ ] 结果完整：每个请求都有 `status` 与 `result`（或 `error`）；失败请求不吞、不猜值；`n_requests == n_ok + n_error`。
- [ ] 数值正确：均值/中位数/分位数/和、分组均值、t/ANOVA、Pearson/Spearman、OLS 系数与 R²/RMSE
      都通过 `verify_results.py` 从原始输入重算。
- [ ] 缺失不当作 0、不填补：每个数值结果有 `n_used/n_missing/n_total`；`E_MISSING_ZERO_GUARD` 通过。
- [ ] 回归 n_used = 完整案例数、`n_dropped_missing` 报告；共线/样本不足时该请求 error，不编造。
- [ ] 分组检验：Welch t（两组）/ ANOVA（多组）；跳过写原因；p ∈ [0,1]。
- [ ] SQLite：只读打开、只跑 SELECT/WITH 单句；查询结果被重跑比对；同名 CSV 快照做行数与数值和交叉核对。
- [ ] `verification.json` PASS；`validation.json` PASS（含 `E_REPRODUCIBLE` 重跑结果一致）。
- [ ] `result.status`：`ok` 仅当两验证 PASS 且 `errors==0`；否则 `partial` 并写明原因。

## 使用增益 / 可核验性

- [ ] 生成脚本可**脱离 skill 目录**复跑（`generated/lib/` 副本 + 哈希）；`E_REPRODUCIBLE` 实际重跑比对。
- [ ] 同输入重跑输出字节一致（`determinism:byte_identical`）；无时钟、无随机（`seed: null`）。
- [ ] 负例：手改结果 → `verify_results` 报 `E_NUMERIC_PROFILE`/`E_REG_NORMAL_EQUATIONS`；手改结果后
      `verify_outputs` 报 `E_REPRODUCIBLE`；删生成脚本 → `E_OUTPUT_MISSING`；改验证状态 →
      `E_VERIFICATION_PASS`；改退出码 → `E_EXECUTION`；改代码哈希 → `E_CODE_HASH`。
- [ ] 坏请求（列不存在）→ `result.status=partial`、`errors[]` 写明可用列、其余请求照常完成、验证 PASS。
- [ ] 无请求时默认计划可跑通（`mode=default_plan`），覆盖 overview/missing/profile/小组比较/相关/回归。

## 创新增益

- [ ] 声明式请求 → 生成可执行代码（哈希固定、自带库副本、可复跑）→ 子进程执行 → 独立重算验证闭环。
- [ ] "跑通但算错"防线：缺失当 0 守卫、t/F 由摘要与原始分组双路重算、回归正规方程梯度、SQL 重跑、
      SQLite 与 CSV 快照交叉核对。
- [ ] 逐请求错误隔离 + `skipped_requests` 进验证；partial 结果诚实。
- [ ] 默认计划（无请求时）与文字请求启发式解析；请求解析出处写入 `request_sources`。
- [ ] 规则/公式写在 `reference/analysis_rules.md`，非黑盒。

## 可靠体验

- [ ] 列不存在、数据集不存在、共线/小样本、组<2、零方差、坏 SQL、非 SELECT、坏 SQLite、缺失、重复行、
      无法解析请求、xlsx/二进制、不可读文件、生成脚本非 0 退出、重跑——都有明确处置。
- [ ] `overrides.json` 可纠角色误判；`discovery.json` 的 warnings 进 `change_log.warnings`。
- [ ] `/input` 只读；SQLite 只读；重跑覆盖输出安全。

## 生态贡献

- [ ] `SKILL.md`：触发条件、不变量、运行契约、Step 0–5 命令、错误码表、异常处理表、局限。
- [ ] `reference/`：输入契约、分析与验证规则、输出契约、质量清单；`templates/`：result/overrides 模板；
      `examples/`：自造合成案例与示例输出（全文本，标注示例；SQLite 运行时生成）。
- [ ] 仅依赖 Python 3 标准库；脚本路径以 `$SKILL` 为准；无本机绝对路径依赖。

## 提交包

- [ ] 根目录有 `SKILL.md`（有效 frontmatter）、`SUBMISSION.md`（好任务/好作品/好效果）、
      `GITHUB_URL.txt`（第一行公开链接，未登录可打开）。
- [ ] 只有文本文件（≤50 个、单文件 ≤500KB、≤2MB）；无 png/pdf/docx/xlsx/zip/sqlite/pyc。
- [ ] 示例输出不含主机绝对路径、凭据或 API Key。
- [ ] 未提交预置的正式案例答案；`examples/` 为合成数据。
