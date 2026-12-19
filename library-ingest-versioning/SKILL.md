---
name: research-library-ingest
description: 科研资料库入库、版本管理与归档：对一批科研文件做盘点（哈希/大小/角色）、按内容判定重复与别名、重建版本链（管理版本说明 > 版本号/日期 > 修改时间）、抽取带出处的元数据、按原文证据回答检索问题，并输出整理后的资料树、索引、操作日志与恢复计划。适用于「整理/交接/归档一批科研文件」「哪些文件重复或有多个版本」「这个文档最新版是哪一版」「按元数据或者原文回答问题」「重建索引/恢复丢失的引用」等请求；输出 inventory/manifest/duplicates/version_chains/metadata/search_answers/index/operation_log/result.json（科研资料库与文件管理，research file ingestion, versioning, deduplication, archiving, library repair, evidence-grounded search）。
---

# 科研资料库：先按内容落库，再按记录交接

一批结题资料里混着原始记录、补充材料、旧版分析和改过名的备份。文件名相同不一定是同一份，
名字不同也可能只是副本。本 Skill 不靠"看起来像"来整理，而是按固定顺序做五件事：

1. **盘点**：每个文件都有 id、sha256、大小、mtime、角色和可读性；
2. **按内容判重复与别名**：完全相同看 sha256；近似看归一化文本的 shingle Jaccard；不拿文件名当证据；
3. **版本链**：管理版本说明（谁替代谁）优先，其次版本号/日期标记、修改时间、内容相似度；
4. **元数据带出处**：每个字段给 `{value, source, confidence}`，冲突两边都保留；
5. **检索有证据**：每个答案给文件+行号+逐字原文；没证据就写没找到，不猜。

最后把整理动作**以副本落盘**（`library/current|superseded|aliases|_admin`）并逐条记 sha256，
重建 `index.json`，产出 `audit_report.md` 与 `result.json`。

## 何时使用

- 输入是 `/input/case.json` + `task.md` + 一个资料库：文档、别名表、管理版本说明、元数据表、
  检索问题、工作单（workorder）。
- 用户要求"整理/交接/归档资料库""找出重复文件、重建版本链、回答检索问题""重建索引/恢复丢失引用"。
- 英译触发：inventory and organize a research document library; detect duplicates by content;
  rebuild version chains; answer search questions with evidence; archive with an operation log.

**不适用**：不重新撰写/改写文档内容；不删除文件；不凭文件名或猜测补造缺失字段/缺失文件；
不做文献语义综述或外部检索。

## 不变量（任何一步都不能破）

1. **/input 只读**：只读 `/input`，一切写入 `/app/output` 与 `/app/work`；输入文件永不改名/删除/覆盖。
2. **重复按内容**：`sha256` 相同 = 同内容；近似重复 = 归一化文本 5-token shingle Jaccard ≥ 0.75；
   文件名只用于"家族/别名线索"，不得单独作为重复判据。
3. **版本有序且可解释**：管理版本说明 > 版本号/日期标记 > mtime > 内容相似度；每步写 `basis` 和证据行；
   当前版本唯一；同内容副本算别名不算新版本。
4. **元数据不猜**：每个字段来自元数据表（high）、正文题头/DOI（medium）、标题/文件名（low）之一，
   必带 `source`；表与正文冲突取表并记录两边；缺字段写 `missing_fields`，不填假值。
5. **答案有证据**：检索/问答答案必须能回查（文件+行号+逐字片段，或元数据表行）；证据不足时
   `found=false`、`evidence=[]`，不得写"看起来合理"的答案。
6. **文件全都有交代**：每个输入文件要么成功复制（哈希一致），要么以原因记录为 skipped；
   不静默跳过不可读/超大/二进制文件。
7. **不覆盖**：目标同名但内容不同 → 改名 `__N` 并记日志；每次复制记录前后 sha256。
8. **归档是副本**：`library/` 是整理后的副本树（current / superseded / aliases / _admin / recovered），
   不移动原文件；`operation_log.json` 可复跑核对。
9. **校验门禁**：`verify_outputs.py` 必须 PASS 才把 `result.json.status` 写成 `ok`；失败写 `partial`
   并在 `validation.json` 列出错误码。
10. **不预置答案**：所有字段来自本次 `/input`；`examples/` 只是自造的合成示例，不是任一正式案例答案。

## 运行契约

- Skill 挂载在 `/skills/weekly-skill`；原始输入 `/input/case.json`、`/input/task.md` 与材料文件；
  工作目录 `/app/work`；最终产物 `/app/output`。
- 预算：64 次模型请求、900 秒；Skill 资源 ≤50 个 UTF-8 文本文件、单文件 ≤500KB、总计 ≤2MB；
  提交包只含文本（.md/.json/.py/.csv/.txt/.yaml…），不放 png/pdf/docx 等二进制。
- 依赖：Python 3 标准库（无需 pandas/numpy）；所有脚本无网络、无硬编码案例路径。
- 输入目录布局未知：`discover.py` 按文件名、`case.json` 路径提示、内容嗅探和 `work/overrides.json`
  给每个文件定角色（`document/binary/metadata/version_note/alias/questions/workorder/...`）。
  角色错了就写 `overrides.json`（`{"路径": "角色"}`）后从 Step 1 重跑。

## 工作流（按顺序，不要跳步）

```bash
SKILL=/skills/weekly-skill; W=/app/work; O=/app/output
mkdir -p "$W" "$O"
```

### Step 0 — 环境探测

```bash
python3 "$SKILL/scripts/probe_env.py" --work "$W"
```

记下 Python 版本与可用模块；本 Skill 只用标准库，无需安装依赖。

### Step 1 — 读题与发现输入

```bash
python3 "$SKILL/scripts/discover.py" --input /input --work "$W"
```

- 先读 `/input/case.json` 与 `/input/task.md`：`case_id`、任务指令、`output_contract` 字段、
  工作单要求（盘点/去重/版本/元数据/检索/恢复/重建索引）。
- 看 `$W/discovery.json` 的 `counts` 与每个文件的 `role`；`warnings` 列出不可读/符号链接/超大文件。
- 若某文件角色判断不对（如元数据表被当普通文档），写 `$W/overrides.json` 再重跑 Step 1。
- 如题面要求只做其中一部分，也仍可跑全流程（多出的产物是证据），但 `result.json` 的
  `contract_fields` 要覆盖 `output_contract` 每个键。

### Step 2 — 全量审计 + 整理 + 组装输出

```bash
python3 "$SKILL/scripts/library_audit.py" --input /input --work "$W" --out "$O"
```

一次完成：盘点 → 重复/别名 → 版本链 → 元数据 → 检索问答 → 归档副本 → 恢复计划 → 索引 →
校验 → `result.json`。标准输出会打印一行 `AUDIT PASS: files=… docs=… dup_groups=… families=…
answers=…/… library_files=…`；若打印 `AUDIT FAIL` 或 `partial`，按错误码修（见 §错误码表）后重跑。

### Step 3 — 读校验结果并人工复核（重要）

```bash
python3 -c "import json;d=json.load(open('/app/output/validation.json'));print(d['status'],d['failed']);[print(e) for e in d['errors']]"
```

逐项确认：

1. **盘点覆盖**：`inventory.json` 的 `n_files` 等于 `/input` 下文件数（含不可读、二进制、case/task）；
   `unreadable/oversize/binary` 一一列出，没有"静默跳过"。
2. **重复**：`duplicates.json` 的 exact groups 每组的 `sha256` 与组内所有文件一致；canonical 按
   规则选出（非 copy 名 > 被元数据引用 > 路径更浅 > 字典序）。
3. **版本**：`version_chains.json` 每条链 `current` 唯一、`versions[i].basis` 有依据、
   `supersedes_edges` 无环；管理版本说明的原文在 `evidence` 里。
4. **元数据**：`metadata.json` 每字段都有 `source/confidence`；冲突在 `conflicts[]` 两边保留；
   未匹配的行在 `unmatched_records`。
5. **问答**：`search_answers.json` 每个问题都有 `answer`；`found=true` 的证据片段能在源文件逐字找到；
   `found=false` 的证据为空。若答案与题面要求不一致，可改 `metadata.csv`/`questions.json` 的
   解析逻辑或 `overrides.json`，不要手改事实。
6. **归档**：`operation_log.json` 每条 copy 的 `sha256_source == sha256_target`（否则是 hash_mismatch）；
   `library/` 下文件与日志一致；`recovery_plan.json` 列出缺失引用/零字节/需人工确认项。
7. **合同**：`result.json` 含 `case_id` 与 `output_contract` 每个键（`contract_fields` 给出映射）；
   `status` 为 `ok` 仅当 `validation.json` 为 PASS。

### Step 4 — 按题面补充针对性交付（如有）

- 若题面点名了某个具体问题/操作（例如"给出恢复步骤""列出冲突元数据""比较两版差异"），
  在 `audit_report.md` 末尾追加一节 `## 题面专项答复`，内容只能引用已产出的证据
  （文件/行号/字段/哈希），不引入新事实。
- 若输入没有元数据表：`metadata.json` 仍会从正文题头/标题抽字段，confidence 为 medium/low。
- 若输入没有版本说明：版本链依据版本号/日期/mtime/内容相似度，`basis` 会如实标出。
- 若输入没有检索问题：`search_answers.json` 的 `n_questions=0`，仍保留 `index.json` 供后续检索。

### Step 5 — 最终只读自检（不要改 `/input`）

```bash
python3 "$SKILL/scripts/verify_outputs.py" --input /input --out /app/output
```

输出 `VERIFY PASS` 即完成；`VERIFY FAIL` 会逐条打印错误码。提交前确认 `/app/output` 下
`result.json` 为最新（重跑后覆盖）、`validation.json` 为 PASS。

## 产物一览（写入 `/app/output`）

| 文件 | 内容 |
|---|---|
| `inventory.json` | 盘点：每个文件的 id、相对路径、角色、大小、sha256、mtime、是否文本/编码/可读、家族与版本标注 |
| `manifest.csv` | 每文件一行：id, path, role, size, sha256, mtime, is_text, family, version, of_versions, is_current, duplicate_of, title, authors, year, doi, metadata_sources |
| `duplicates.json` | `exact_groups`（按 sha256）、`near_groups`（shingle Jaccard）、判据与保留规则 |
| `aliases.json` | `alias_entries`（别名表逐条，含是否解析到文件）、`content_alias_groups`（同内容同家族别名）、告警 |
| `version_chains.json` | `chains[]`：family、versions[]（version_index/path/sha256/aliases/evidence/basis/diff_from_previous）、current、current_path、supersedes_edges、basis、evidence |
| `families.json` | 家族归组（family_key、item_ids、n_versions、current） |
| `metadata.json` | `records{id: {path, doc_id, fields{field:{value,source,confidence,kind}}, missing_fields}}`、`conflicts`、`unmatched_records`、`schema_fields` |
| `search_answers.json` | `answers[]`：qid、question、intent、found、answer、structured、evidence、supporting、confidence、notes |
| `index.json` | token → `[doc_id, tf]` postings 与文档清单（可重建） |
| `recovery_plan.json` | 缺失引用、可恢复候选、已恢复、需人工确认、零字节文件 |
| `operation_log.json` | 所有 copy/recover 操作：seq、source、target、sha256_source、sha256_target、status、note |
| `library/` | 整理后的资料树：`current/`、`superseded/<family>/`、`aliases/<family>/`、`_admin/<role>/`、`recovered/` |
| `audit_report.md` | 给人看的审计与交接报告（含 `COUNTS:` 行，与产物一一对应） |
| `validation.json` | 独立复核：`status`、`checks`、`errors[{code, detail}]`、重算的计数 |
| `change_log.json` | 决策、跳过、告警、未解决项 |
| `result.json` | `case_id`、`status`、`summary`、各产物路径、`output_contract`、`contract_fields`、`deliverables`、`files`、`sources`、`uncertainty`、`limitations`、`skipped` |

`result.json` 至少包含：`case_id` + `output_contract` 的每个键（映射见 `contract_fields`）；
`status` ∈ {`ok`,`partial`}；`summary` 的数字与 `audit_report.md` 的 `COUNTS:`、产物计数一致。

## 错误码与修法（`validation.json` / `verify_outputs.py`）

| 错误码 | 含义 | 修法 |
|---|---|---|
| `E_OUTPUT_MISSING` | 必需产物缺失或为空 | 重跑 Step 2；确认 `--out /app/output` |
| `E_JSON_PARSE` | 产物 JSON 无法解析 | 重跑；不要手改 JSON 造成语法错误 |
| `E_CASE_ID` | `result.case_id` 与 `case.json` 不一致 | 从 `case.json` 原样读取 `case_id` |
| `E_CONTRACT_MISSING` | `output_contract` 某键不在 `result.json` 顶层 | 重跑 Step 2（`contract_fields` 会回填） |
| `E_INVENTORY_COVERAGE` | 有输入文件没进 `inventory.json` | 重跑 Step 1/2；检查是否被 `overrides` 排除 |
| `E_INVENTORY_HASH` | 盘点 sha256 与输入字节不符（或不可读文件带了 hash） | 重跑 Step 2；不要手改盘点 |
| `E_MANIFEST_COUNT` / `E_MANIFEST_IDS` | manifest 行数/id 与盘点不一致 | 重跑 Step 2 |
| `E_DUPLICATE_GROUP` | exact 组内 sha 不一致 | 重跑 Step 2；不要手工合并文件 |
| `E_NEAR_DUPLICATE_THRESHOLD` | 近似组相似度低于 0.75 | 重跑 Step 2 |
| `E_VERSION_CYCLE` / `E_VERSION_CURRENT` | 版本链有环/与边矛盾/当前版本不唯一或哈希不符 | 检查管理版本说明是否有循环或矛盾；在 `change_log` 记录并重跑 |
| `E_METADATA_PROVENANCE` | 字段缺出处/置信度、题头引文不是原文、来源文件不存在 | 重跑 Step 2；不要手填元数据 |
| `E_ANSWER_MISSING` | 问题缺答案、qid 重复/缺失、found=false 却带证据 | 重跑 Step 2；检查 `questions.json` 解析 |
| `E_QUOTE_NOT_VERBATIM` | 答案证据片段不是源文件逐字片段/行号不符 | 只引用原文；不要改写证据 |
| `E_LIBRARY_HASH` / `E_LIBRARY_EMPTY` | 归档副本与日志 sha 不符/缺失，或有文档但 library 为空 | 重跑 Step 2；删除手改过的 `library/` 后重跑 |
| `E_OPERATION_OVERWRITE` | 同一目标被不同内容写两次 | 重跑 Step 2（冲突会改名 `__N`） |
| `E_AUDIT_COUNTS` / `E_SUMMARY_COUNTS` | 报告 `COUNTS:` 或 `result.summary` 与重算不一致 | 重跑 Step 2（报告由脚本生成） |
| `E_INDEX_SHAPE` | `index.json` postings 结构不合法 | 重跑 Step 2 |

## 异常处理（输入不完整时）

| 情形 | 处置 |
|---|---|
| 某文件不可读（权限不足） | `inventory` 标 `role=unreadable`、`readable=false`、`error`；`operation_log` 记 `skipped`；`result.skipped` 列出；校验仍 PASS |
| 二进制/无法解码文件（pdf/docx/图片） | 仍算 sha256、参与重复/别名/版本（按字节、文件名、mtime、版本说明）；`is_text=false`，不解析正文；`result.limitations` 说明 |
| 文件超大（>20MB） | 记 `oversize`、计算哈希但不解析正文；不静默丢弃 |
| 元数据表无法解析 | `metadata.json.warnings` 记录；继续用正文题头；不编造字段 |
| 版本说明互相矛盾/成环 | 按排序键断开并在 `version_chains.warnings`/`change_log` 记录；校验若仍报环则人工确认后改 `overrides` |
| 别名表指向不存在的文件 | 保留 `alias_entries`（`alias_item=null`）并写 `aliases.warnings`；列入 `recovery_plan.missing_references` |
| 问题无原文依据 | `found=false`、`evidence=[]`、`answer="未在资料库中找到支持该问题的原文片段…"`、`confidence=low`；不猜 |
| 没有检索问题文件 | `search_answers.json` 仍输出（`n_questions=0`），保留 `index.json` |
| 恢复请求但无候选 | `recovery_plan.missing_references` 列出引用/期望 sha/来源；不创建假文件 |
| 输出目录已有旧产物 | 重跑覆盖同名产物；不要接续旧 `library/`（重跑前可清空 `--out`） |

## 设计要点（为什么这样做）

- **内容优先**：`sha256` 决定"是否同一份"，家族/版本/近似决定"是否同一文档的不同状态"，
  文件名只是线索；因此改名副本不会漏、同名不同内容不会混。
- **管理说明优先**：结题资料里"谁替代谁"常写在 `version_notes.md` 里而不是文件名里，
  所以管理版本说明的边优先于版本号/mtime。
- **出处可查**：元数据逐字段带源（表行/题头行号/文件名），冲突两边保留，让接手的人能自己判断。
- **答案可核对**：检索走 tf-idf + 1–3 行滑窗，只返回原文片段并复核行号；无证据就承认没找到。
- **归档可复跑**：`library/` 是副本，`operation_log.json` 记前后哈希；`verify_outputs.py`
  重新读 `/input` 和产出逐项核对（行数、哈希、原文、版本无环、计数一致）。
- **纯文本、标准库**：脚本只用 Python 标准库；运行产物（输入二进制副本）不进提交包。

## 局限与诚实边界

- 二进制文档只按字节/名称/mtime/管理说明参与去重与版本，不解析正文；需要正文请另用文本工具
  提取成 `.txt/.md` 再放进输入（提取结果作为新文件时按同名家族加入版本链）。
- 版本顺序在缺少管理说明时依赖版本号/日期/mtime；若文件名没有这些信息，顺序可能与作者意图不同，
  `basis` 会标 `mtime`/`content_changed`，请据此人工确认。
- 近似重复阈值 0.75 对大幅改写（摘要级）不敏感；近似组只提示，不自动合并。
- 检索是词面匹配（中英文 token/二元组 + tf-idf），不做语义嵌入；证据不足时宁可 `found=false`。
- 本 Skill 本地用合成案例自检（`scripts/selfcheck.py`），正式 3 个案例在平台运行时才首次见到。
