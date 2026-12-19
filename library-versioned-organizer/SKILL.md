---
name: research-materials-versioned-library
description: 科研资料管理：对一批科研文件做盘点（哈希/大小/类型/角色）、按内容判定重复与别名、依据管理版本说明重建版本链（谁替代谁）、抽取带出处的元数据、按工作单把资料以副本整理进分类目录，输出索引、清单、版本关系图、操作日志、带逐字或哈希证据的检索答复、恢复报告与交接说明；支持重建索引与按哈希恢复缺失/损坏文件。适用于「整理/交接/归档资料」「找出重复文件」「哪份是最新版」「别名/版本关系」「按原文/元数据回答检索问题」「恢复丢失或损坏的库内文件」等请求（research document library, inventory, dedupe, version chains, aliases, metadata, search over files, index rebuild, recovery/recovery log）。
---

# 科研资料库：整理文件，也保留版本关系

输入是一堆散落的科研文件（论文/手稿/协议/数据/报告 + 管理版本说明 + 元数据表 + 别名表 +
工作单 + 检索问题）。你要把它们**以副本**整理成可交接的资料库：每个文件盘点清楚；重复与
别名按内容判定；版本链有依据（管理版本说明优先）；元数据带出处；检索答复有逐字引文或哈希
证据；每一步操作有前后哈希日志；缺/损坏的文件能按日志恢复；没做完的绝不写成完成。

## 何时使用

- 「整理这批资料/交接/归档」「找出重复文件和别名」「这个文档最新版是哪一版/版本怎么演化」
  「按元数据或原文回答这些问题」「重建索引/恢复丢失或损坏的文件」。
- 输入：`/input/case.json`（可能含 `questions`/`queries`/`search_requests`、`workorder`、
  `organization_rules`/`rules`、`metadata`、`aliases`/`version_notes`、`output_contract`）+
  `/input/task.md` + 一个资料库（文档、管理版本说明、元数据表、别名表、工作单等；数量/命名随
  案例变化，例如 9 个文档 + 管理说明 + 元数据 + 问题）。
- 输出：`/app/output/` 下 `library/` 分类目录树 + `index.json`、`manifest.csv`、
  `operations_log.json`、`version_graph.json`、`search_answers.json`、`recovery_report.json`、
  `verification.json`、`handover.md`、`result.json` 及按 `output_contract` 命名的文件。

**不适用**：改写/删除原文件；联网检索或外部数据库；对文档内容做文献语义综述；凭文件名/猜测
补造缺失文件、缺失字段或未恢复的数据。

## 不变量

1. **只读 `/input`，只写 `/app/output`**：整理动作一律是副本（copy），原文件不动；目标路径不得
   逃出输出目录。
2. **内容优先**：重复 = sha256 相同；近似重复 = 文本 shingle Jaccard；版本关系来自管理版本
   说明（supersedes/replaces/alias）、别名表、共享 DOI/标题/文件名主干、近似文本；文件名只是弱证据。
3. **版本链有依据且可追溯**：每个族给顺序、当前版、依据（管理说明原文或版本标记/日期/mtime）；
   循环/冲突记录在 `plan.json`，不静默覆盖。
4. **每个输入文件都要有交代**：要么被复制（copy）、要么因重复只记别名（dedupe）、要么明确
   skip（如 task.md/case.json）；未抽取成功的文件保留原样并标 `_unreadable/`。
5. **证据可核验**：检索答复的证据要么是原文逐字 `quote`（带行号，规范化后可在该文件文本中
   找到），要么是 `sha256` 相等（重复/别名），要么明确 `not_found` + 原因；不得编造。
6. **操作留痕**：每条 copy 记录 source/target/expected/after sha256 与状态（done /
   skipped_idempotent / conflict_resolved / failed / skipped）；失败不写成完成。
7. **可恢复**：`--recover` 按日志核对目标哈希，缺失/损坏时从 `/input`（或库内同哈希副本）
   恢复；找不到就标 unrecoverable；不伪造字节。孤儿文件只报告不删除。
8. **先落盘再改进**：时间/预算紧时先把已完成部分写出（`status: partial` + 限制），再补。

## 运行契约

- 输入 `/input/case.json`、`/input/task.md` 与资料库文件；输出 `/app/output`；工作目录 `/app/work`；
  Skill 目录 `/skills/weekly-skill`。
- `result.json` 必须含 `case_id` 与 `output_contract` 的每个字段（相对文件名）；预算 64 请求 /
  900 秒 / 16384 tokens；仅 Python 3 标准库（PDF 优先 pypdf/fitz，回退内置文本流解析；DOCX
  优先 python-docx，回退 zip+document.xml）。

## 工作流（按顺序；可复制命令）

```bash
SKILL=/skills/weekly-skill; W=/app/work; O=/app/output; I=/input
mkdir -p "$W" "$O"
```

### Step 0 — 环境探测

```bash
python3 "$SKILL/scripts/probe_env.py" --work "$W"
```

### Step 1 — 盘点输入与工作单

```bash
python3 "$SKILL/scripts/discover_input.py" --input "$I" --work "$W"
```

读 `$W/case_info.json`：`case_id`、`questions`（问题清单，可能带 `type`）、`workorder`、`rules`、
`contract_fields`；**完整读 `/input/task.md` 与 `case.json`**（工作单可能要求特定命名/分类/恢复
操作，规则优先于默认启发式）。

### Step 2 — 建资料索引（哈希/角色/文本/元数据/备注）

```bash
python3 "$SKILL/scripts/index_library.py" --input "$I" --work "$W"
```

产物 `$W/library.json`（仅工作区，不提交）：每个文件 `file_id/path/sha256/bytes/mtime/ext/role
/readable/title/year/authors/identifiers/aliases/notes/version_token/text/blocks`。
- `role`：document / admin_note / metadata / alias_table / workorder / task / case_meta。
- 自动收集元数据：`case.json` 的 `metadata`/`catalog`，文件名为 metadata*.csv/json 的表，
  文件名里的年份，正文首行标题，DOI 正则；管理说明中提到的文件名→supersedes/alias 关系。
- 先检查 `readable=false` 的文件（扫描件/损坏/二进制），这些文件后面进 `_unreadable/` 并在
  答复/交接里如实说明。

### Step 3 — 生成整理计划（重复/版本族/分类/命名/目标路径）

```bash
python3 "$SKILL/scripts/plan_organization.py" --work "$W"
```

读 `$W/plan.json`（+ `plan.md`）：`families`（成员、顺序、current、supersedes 依据）、
`operations`（action=copy/dedupe/skip + target + reason）、`conflicts`、`near_duplicates`。
- 如 case 给了 `organization_rules`/`rules`：`categories`（名称+keywords/extensions）、
  `naming_template`（如 `{year}_{author}_{title}_{version}.{ext}`）、`keep_names` 会生效；
  否则默认：文档→`library/<category>/<year>_<author>_<title>_<version>.<ext>`，旧版→
  `library/<category>/_versions/<family_id>/...`，管理/元数据文件→`library/_admin/`。
- 检查 `plan.families`：当前版是否合理（管理版本说明优先，其次版本标记 draft<revised<final<
  accepted<published / vN，再次日期/年份/mtime）；不对就改 `library.json` 或 `plan.json` 后重跑
  `apply_plan`（不要手改输出后的索引）。
- 检查 `plan.conflicts` 与 `plan.notes`（命名冲突/版本循环）。

### Step 4 — 落盘：副本 + 索引 + 版本图 + 操作日志

```bash
python3 "$SKILL/scripts/apply_plan.py" --input "$I" --work "$W" --output "$O"
```

写出 `library/`（副本，逐条校验哈希）、`operations_log.json`（前后哈希/状态）、`index.json`
（每个库内文件：来源、分类、版本族/角色、别名、元数据、可读性、did存在）、`manifest.csv`、
`version_graph.json`、初始 `recovery_report.json`（mode=baseline）。

### Step 5 — 回答检索问题（逐字/哈希证据）

```bash
python3 "$SKILL/scripts/answer_queries.py" --work "$W" --output "$O"
```

意图路由：`latest_version`（最新版/哪一版）→ 版本图当前版；`duplicates`（重复/副本）→ sha256
相同组；`alias`（别名/改名）→ 别名/重复记录；`unreadable`（无法读取/损坏/缺失）→ 不可读
文件清单；其余 → 内容检索（关键词命中排序 + 原文段落引文 + 行号）。
写出 `search_answers.json` + `search_answers.md`。问题答不了就 `not_found` 并写原因。

### Step 6 — 组装交付

```bash
python3 "$SKILL/scripts/assemble_outputs.py" --input "$I" --work "$W" --output "$O"
```

写 `handover.md`、`result.json`（`case_id`、`status`、summary、outputs、families、answers、
recovery、verification、契约字段…），并把 `output_contract` 字段映射到实际文件（如
`library_index.json`、`manifest.csv`、`operations_log.json`、`version_graph.json`、
`search_answers.json`、`handover.md`）。

### Step 7 — 只读门禁 + 恢复/重建索引（如需要）

```bash
python3 "$SKILL/scripts/verify_outputs.py" --input "$I" --work "$W" --output "$O"
```

必须 `RESULT: PASS`。门禁检查：输入全覆盖且每个恰一个计划操作；每个 copy 目标存在且哈希
等于输入；library 下无缺失/孤儿文件；index/manifest/version_graph 与实际一致；每个问题都有
答复且证据是逐字引文/哈希相等；恢复报告无 unrecoverable。**未过就按 error 修/重跑，不改检查。**

若题目要求（或怀疑文件缺失/损坏/索引过期）：

```bash
# 按操作日志逐目标核对哈希；缺失/损坏则从 /input 或库内同哈希副本恢复，并重建索引
python3 "$SKILL/scripts/apply_plan.py" --input "$I" --work "$W" --output "$O" --recover
# 仅重建索引/清单/版本图并报告缺失（不改文件）
python3 "$SKILL/scripts/apply_plan.py" --input "$I" --work "$W" --output "$O" --rebuild-index
python3 "$SKILL/scripts/verify_outputs.py" --input "$I" --work "$W" --output "$O"
```

恢复后若 `recovery_report.json` 为 partial（有 unrecoverable），在 `result.json`（重跑
`assemble_outputs`）与交接说明中如实写明；不要伪造恢复。

### Step 8 — 交付前自检

1. `verify_outputs.py` → PASS；
2. `$O/result.json` 有 `case_id` 与全部契约字段且指向非空文件；
3. `handover.md` 有目录结构、版本链（含依据）、重复/别名、操作摘要、答复、恢复方法、限制；
4. 失败/冲突/未恢复/不可读项在日志与交接中可见；`status` 与 verification 一致；
5. 时间不够：先交付已通过的部分并在 `result.json`/`handover.md` 写清未完成项。

## 命名/分类/版本规则备忘

- 重复（同 sha256）：只保留一个物理副本，其余列入 `dedupe` 操作并以 `aliases` 记录在
  `index.json`（source_path 指向副本；aliases 列原路径）。绝不静默删除。
- 版本顺序证据优先级：① 管理版本说明（"A supersedes B"/"B is superseded by A"/"A replaces B"）
  ② 版本标记与数字（draft<revised<final<accepted<published；v1<v2<…）③ 日期/年份 ④ mtime
  ⑤ 路径字典序。循环时按上述键打破并记录 `cycle` note。
- 旧版本保留在 `_versions/<family_id>/`；当前版在分类目录根部；文件名以 `canonical_name` 体现
  年/作者/标题/版本；同名冲突加 `__<sha8>` 并在 `plan.conflicts` 记录。
- 无法抽取文本的文件：`library/_unreadable/<canonical>`；元数据可能只有文件名/年份。
- 管理/元数据/别名/工作单文件：`library/_admin/`（保持原名）；`task.md`/`case.json` 只记录 skip。

## 异常处理

| 情况 | 处置 |
|---|---|
| 文件损坏/扫描件/二进制读不出 | 标 `readable=false`、`extract_status`；原样复制到 `_unreadable/`；检索答复说明不可读；交接列出 |
| 同名目标冲突 | 加 `__<sha8>` 后缀并记 `conflicts`；不覆盖已有文件（日志 `conflict_resolved`） |
| 版本顺序循环/矛盾 | 按确定性键排序并在 `plan.notes` 记 `cycle`；在交接说明列出证据 |
| 重复文件 | 只保留一份，其余 dedupe + aliases；不删输入 |
| 问题无法回答 | `status=not_found` + 原因（无匹配/文件不可读）；不猜 |
| 恢复源找不到 | `unrecoverable` + 期望/实际哈希；`recovery_report.status=partial`；重跑 assemble 标 partial |
| 缺 metadata/rules | 用文件名/正文/年份启发式；在交接说明标注启发式来源 |
| 校验失败 | 读 `verification.json` 的 error 逐条修/重跑；禁止改检查或伪造文件 |
| 预算将尽 | 至少完成 apply+answer+assemble 的诚实版本（verification 可能 partial 或未跑）并在限制中写明 |

## 限制

- 不联网、不做语义综述；元数据为启发式（可回溯来源），标题/年份可能不准。
- 版本排序在无管理说明时依赖版本标记/日期/mtime，可能与人工判断不同（依据写入 plan）。
- PDF 复杂版式/表格抽取可能丢结构；内置解析只覆盖简单文本流；DOCX 表格按段落粗略抽取。
- 内容检索是关键词重叠排序+原文引文，不做向量语义匹配；找不到就 `not_found`。
- 恢复仅针对计划/日志记录的目标；库里人为改名后的文件作为孤儿报告，不自动猜测归属。

## 本地自检

```bash
PYTHONDONTWRITEBYTECODE=1 python3 scripts/selfcheck.py --work /tmp/lib-selfcheck
# → RESULT: PASS (42/42 checks)
```

合成案例（自造，非正式）：11 个输入文件（两个版本的 DOCX 协议 + 管理版本说明 + 完全重复的
CSV 备份 + 元数据表 + 结果摘要 + 损坏 PDF + task/case/workorder），覆盖：重复 dedupe、
supersedes 版本链、分类/命名、8 次 copy、5 个问题（最新版/重复/别名/内容检索/不可读）、
删除+篡改后 `--recover` 恢复 2 个文件、源缺失时标 unrecoverable、篡改/孤儿/伪造引文/漏答复
四类负例均被门禁拒绝。
