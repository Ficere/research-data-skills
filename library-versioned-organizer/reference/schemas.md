# 数据契约（资料管理）

## 输入（尽量兼容各种形态）

- `case.json` 常见键：`case_id`、`questions`/`queries`/`search_requests`（字符串、对象或 dict；
  可有 `query_id`/`id`、`type`）、`workorder`/`work_order`、`organization_rules`/`rules`
  （`categories`、`naming_template`、`keep_names`）、`metadata`/`catalog`、`aliases`/`alias_map`、
  `version_notes`/`administrative_notes`、`output_contract`。
- 元数据表（CSV/JSON）若含 `file/filename/path/name` 与 `title/year/authors/doi/version` 列，
  自动作为文件元数据来源。
- 管理版本说明（md/txt/json）：扫 "A supersedes/replaces B"、"B is superseded by A"、
  "X is an alias of Y / renamed to" 等句式；也可从 `case.json` 的 `version_notes` 读取。

## 工作区产物（`/app/work`，不提交）

| 文件 | 内容 |
|---|---|
| `input_manifest.json` | 输入文件 path/bytes/mtime/ext/sha256/text_like |
| `case_info.json` | case_id、questions、workorder、rules、contract_fields、task_md |
| `library.json` | 每文件 file_id、path、sha256、role、readable、extract_status、title/year/authors/identifiers、aliases、notes、version_token、text、blocks、supersedes_edges、alias_entries |
| `plan.json` / `plan.md` | families（成员/顺序/current/supersedes 依据）、operations（copy/dedupe/skip + target + reason）、conflicts、near_duplicates、notes |

## 输出（`/app/output`）

| 文件 | 内容 |
|---|---|
| `library/` | 副本目录树：`<category>/`（当前版）、`<category>/_versions/<family_id>/`（旧版）、`_admin/`、`_unreadable/` |
| `index.json` | 每个库内文件：file_id、library_path、source_path、sha256、actual_sha256、exists、category、family_id、version_role(current/superseded/duplicate)、canonical_name、title/year/authors/identifiers、readable、extract_status、aliases（相同 sha 的其他输入路径）、original_name、notes；by_category 计数 |
| `manifest.csv` | 清单表：file_id,library_path,source_path,sha256,bytes,category,family_id,version_role,title,year,authors,identifiers,readable,extract_status,original_name,aliases,exists |
| `operations_log.json` | mode、operations[{op_id,action,file_id,source,target,expected_sha256,before_hash,after_hash,status,error,timestamp,family_id,version_role,reason}]、summary.by_status |
| `version_graph.json` | families[{family_id,current,current_library_path,members[{file_id,name,sha256,version_role,duplicate_of,version_token,library_path,source_path,is_current,order}],order_newest_to_oldest,supersedes_evidence}]、near_duplicates、duplicate_groups |
| `search_answers.json` | answers[{query_id,question,intent,status,answer,evidence[{file_id,library_path,source_path,locator,quote,sha256,note}],candidates,confidence,notes}]、n_questions、n_answered |
| `search_answers.md` | 人读版答复（含证据） |
| `recovery_report.json` | mode(baseline/recover)、checked/intact/restored/unrecoverable、orphans、actions、status |
| `verification.json` | ok、errors、warnings、checks、stats |
| `handover.md` | 交接说明（输入/目录/文件清单/版本关系/重复别名/操作摘要/答复/恢复方法/限制） |
| `result.json` | case_id、status(ok/partial)、summary、outputs（契约字段→文件名）、files、families、answers、recovery、verification、limitations、changes、run + 契约字段 |

## 状态与枚举

- 操作状态：`done`、`skipped_idempotent`、`conflict_resolved`、`failed`、`skipped`。
- 版本角色：`current`、`superseded`、`duplicate`。
- 问题意图：`latest_version`、`duplicates`、`alias`、`unreadable`、`content`。
- 问题状态：`answered`、`not_found`、`partial`。
- 证据：`quote`（原文逐字 + `locator: line N`）或 `sha256`（相等性）或 `note`（仅关系说明，warn）。
