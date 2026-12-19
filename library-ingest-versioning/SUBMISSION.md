# SUBMISSION — research-library-ingest（科研资料库入库、版本管理与归档 Skill）

作品：**research-library-ingest**（`SKILL.md` + `scripts/` + `reference/` + `templates/` + `examples/`）
公开链接：https://github.com/Ficere/research-data-skills/tree/main/library-ingest-versioning

## 好任务

**解决什么真实问题**：课题结题交接时，一批资料里混着原始记录、补充材料、旧版分析、改过名的备份
和只存在于某人记忆里的元数据。现有 Agent 的典型失败是：只给分类建议不落库；移动文件不留哈希和
日志；对不可读/超大/二进制文件静默跳过却在报告里写"全部完成"；同名文件直接覆盖导致版本链断裂；
元数据靠文件名猜。这个任务要的不是"整理了多少文件"，而是：**目录与清单是否与输入一一对应、
重复与版本是否按内容判断、整个过程能否被他人按记录复跑核对**。

**为什么值得做**：资料库是科研流程里最容易断链的一环。本作品把"入库/去重/版本/元数据/检索/归档"
做成一条可复跑、带证据链的流水线：内容优先判定、管理版本说明优先排序、字段级出处、逐字原文证据、
副本归档 + 前后哈希日志，并自带独立校验器与合成案例自检。

## 好作品

**一条命令完成审计与交接**（全 Python 3 标准库，无网络、无案例硬编码）：

```bash
SKILL=/skills/weekly-skill; W=/app/work; O=/app/output
python3 "$SKILL/scripts/probe_env.py"   --work "$W"
python3 "$SKILL/scripts/discover.py"    --input /input --work "$W"
python3 "$SKILL/scripts/library_audit.py" --input /input --work "$W" --out "$O"
python3 "$SKILL/scripts/verify_outputs.py" --input /input --out "$O"   # 只读复核
```

**分工**：

- `SKILL.md`：触发条件、10 条不变量、运行契约、Step 0–5 流程、错误码修法表、异常处理表、局限。
- `scripts/common.py`：哈希/解码（UTF-8/UTF-16/GB18030/Big5/Shift_JIS/cp1252）、表格解析、
  中英 token、版本标记与家族键、安全文件名。
- `scripts/discover.py`：按文件名提示 + `case.json` 路径提示 + 内容嗅探 + `work/overrides.json`
  给每个文件定角色（document/binary/metadata/version_note/alias/questions/workorder/unreadable…），
  输出 `discovery.json`。
- `scripts/librarylib.py`：核心分析——盘点与哈希；按 sha256 完全相同组、5-token shingle 近似组、
  别名表；union-find 建家族（家族键 / 同 sha / 近似 / 管理说明边 / 别名表 / 元数据 doc_id）；
  管理版本说明逐行解析替代关系（中英关系词、箭头、旧版/新版、bare vN 上下文）并做受约束拓扑排序；
  元数据表与正文题头合并（字段级 `value/source/confidence/kind`、冲突双方保留、缺失列 `missing_fields`）；
  检索意图路由（version/duplicate/metadata/count/files/search）+ tf-idf 1–3 行滑窗原文证据。
- `scripts/library_audit.py`：写全部产物；`organize()` 以字节副本建 `library/current|superseded|aliases|_admin`，
  目标冲突改名 `__N` 永不覆盖，逐条记 `sha256_source/sha256_target`；`plan_recovery()` 处理元数据未匹配行、
  清单缺失条目（sha256 唯一或同名唯一才恢复）、零字节文件；生成 `audit_report.md`（含 `COUNTS:` 行）、
  `change_log.json`、`result.json`（`case_id` + `output_contract` 每个键 + `contract_fields`）。
- `scripts/verify_outputs.py`：独立重读 `/input` 与产物重算 20 项检查（覆盖/哈希/计数/重复/版本无环/
  当前版/元数据出处/答案逐字/归档哈希/索引形状/报告计数/合同/摘要），输出 `validation.json` 与错误码。
- `scripts/selfcheck.py`：自造 17 文件合成库端到端运行 + 确定性（重跑字节一致）+ 11 个负例 +
  二进制/不可读小案例。
- `reference/`：输入契约、判定规则（阈值/优先级/证据对象）、输出契约与 `output_contract` 映射、质量清单。
- `templates/`：`result.template.json`、`overrides.template.json`。
- `examples/`：合成案例输入（全文本）与其示例输出（明确标注为示例）。

**输入/输出**：输入是 `/input`（`case.json`、`task.md` 与资料库）；输出是 `/app/output` 的
`inventory.json`、`manifest.csv`、`duplicates.json`、`aliases.json`、`version_chains.json`、
`families.json`、`metadata.json`、`search_answers.json`、`index.json`、`recovery_plan.json`、
`operation_log.json`、`library/`、`audit_report.md`、`change_log.json`、`validation.json`、`result.json`。

**关键判断规则**：完全相同 = sha256；近似 = 5-token shingle Jaccard ≥ 0.75；canonical =
非 copy 名 > 被元数据引用 > 路径更浅 > 字典序；版本排序 = 管理说明 > 版本号/日期 > mtime > 内容相似度；
元数据优先级 = 表(high) > 题头/DOI(medium) > 标题/文件名(low)，冲突取表并留两边；检索无逐字证据 →
`found=false`、`evidence=[]`；归档只复制不移动、冲突改名、前后哈希入日志；`verify PASS` 才写 `ok`。

**适用条件**：资料库以文本文件为主（二进制按字节/名称/mtime/管理说明参与去重与版本）；有或没有
别名表、版本说明、元数据表、问题文件都能跑。**不适用**：改写文档内容、删除/移动原文件、凭猜测补造
缺失字段或缺失文件、语义级文献综述。

## 好效果

**实际做过的验证（可复跑）**：`scripts/selfcheck.py` → `RESULT: PASS (60/60 checks)`，在自造合成库
（非任一正式案例）上真实跑了完整流程与负例：

- 17 个输入文件（11 文档 + 元数据/版本说明/别名/问题/工作单/case），`inventory` 全覆盖且 sha256 与
  字节一致；roles `document=11, metadata=1, version_note=1, alias=1, questions=1, workorder=1`。
- 重复/别名：2 个完全相同组（`project_notes_v1.md` ↔ `project_notes_v1_copy.md`；
  `protocol_2022.txt` ↔ `protocol_2022 (copy).txt`），canonical 分别为 `project_notes_v1.md` 与
  `protocol_2022.txt`（非 copy 名规则）；别名表 2 行中 1 行解析成功、1 行（`project_notes_old.md`）
  不存在并进入 `aliases.warnings` 与恢复缺失清单。
- 版本链：`project_notes` 3 版（v1 → v2 → v3_final，由管理说明 `supersedes/replaces` 定序，v1_copy 记为
  v1 别名）；`protocol` 2 版（`protocol_2022.txt` → `protocol_v2.txt`，copy 记为 v1 别名）；
  `grant_draft` 2 版（v1 → v2）；每条链唯一当前版本、`supersedes_edges` 无环、每步有差异摘要。
- 元数据：元数据表 3 行，覆盖 11 项（表值 high + 正文题头 medium + 标题/文件名 low）；
  `project_notes_v2.md` 的 `year` 冲突（表 2023 vs 题头 2024）取表值并两方保留；
  `missing_doc_v9.md` 未匹配 → `unmatched_records` 与 `recovery_plan.missing_references`。
- 检索问答：6 问，5 问有证据、1 问（"methane enrichment incubation temperature"）`found=false`、
  `evidence=[]`；Q1 原文命中 "Sampling sites: Station A, Station B, Station C and Station D."；
  Q2 指向 `project_notes_v3_final.md` 为当前版；Q3 列出 protocol 同内容文件；Q4 给出
  `authors=CHEN Yu, doi=10.1234/syn.2022.001`；Q6 计数与产物一致；所有引文逐字回查通过。
- 归档/索引：`library/` 17 个文件（current/superseded/aliases/_admin），17 条 copy 操作全部
  `sha256_source == sha256_target`；`index.json` 11 篇文档；`recovery_plan` 记录 1 条缺失引用。
- **确定性**：同一输入重跑两次，全部产物（含 `library/`）字节一致。
- **11 个负例逐个命中错误码**：删 manifest → `E_OUTPUT_MISSING`；改答案引文 → `E_QUOTE_NOT_VERBATIM`；
  manifest 少一行 → `E_MANIFEST_COUNT`；给版本链加反向边 → `E_VERSION_CYCLE`；改 `library/` 副本 →
  `E_LIBRARY_HASH`；改 `case_id` → `E_CASE_ID`；删 `result.search_answers` → `E_CONTRACT_MISSING`；
  改报告 COUNTS → `E_AUDIT_COUNTS`；改盘点 sha → `E_INVENTORY_HASH`；清空 `result.json` →
  `E_OUTPUT_MISSING`；追加空答案 → `E_ANSWER_MISSING`。
- **边界输入**：含二进制文件的迷你案例——二进制入盘点（role=binary）、按字节复制且哈希一致、
  不参与文本检索；不可读（chmod 000）文件——盘点记 `unreadable`、复制记 `skipped`、
  `result.skipped` 列出，校验仍 PASS（不静默、不把跳过写成完成）。

**仍会失败/有限制**：正式 3 个案例的具体文件布局/问题措辞/版本说明写法未见，解析全部按 `reference/`
的规则做了容错；若某文件角色判断错误，用 `overrides.json` 纠正后重跑。二进制文档不解析正文；
缺少管理说明时版本顺序依赖版本号/日期/mtime，可能与作者意图不同（`basis` 会标明）；近似重复阈值
对摘要级改写不敏感且只提示不合并；检索是词面匹配，证据不足时宁可 `found=false`。**没有做过的验证**：
未在平台正式案例上运行、未做基础 Agent 对照打分（均由平台产生）；本文件不含平台分数；
`examples/` 为合成示例。
