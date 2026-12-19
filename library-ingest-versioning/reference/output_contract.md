# 输出契约（output contract）

所有产物写入 `/app/output`；`/input` 只读。`library/` 里的文件是输入资料的**副本**
（运行时可能包含输入中的二进制副本，属运行产物；提交的 Skill 包本身只含文本）。

## 1. 产物

| 顺序 | 文件 | 必需 | 生成者 |
|---|---|---|---|
| 1 | `inventory.json` | 是 | `library_audit.py` |
| 2 | `manifest.csv` | 是 | 同上 |
| 3 | `duplicates.json` | 是 | 同上 |
| 4 | `aliases.json` | 是 | 同上 |
| 5 | `version_chains.json` | 是 | 同上 |
| 6 | `families.json` | 是 | 同上 |
| 7 | `metadata.json` | 是 | 同上 |
| 8 | `search_answers.json` | 是 | 同上 |
| 9 | `index.json` | 是 | 同上 |
| 10 | `recovery_plan.json` | 是 | 同上 |
| 11 | `operation_log.json` | 是 | 同上 |
| 12 | `library/**` | 是（有资料项时） | 同上 |
| 13 | `audit_report.md` | 是 | 同上 |
| 14 | `change_log.json` | 是 | 同上 |
| 15 | `validation.json` | 是 | `verify_outputs.py`（`library_audit.py` 末尾调用） |
| 16 | `result.json` | 是 | `library_audit.py`（校验后重写状态） |

## 2. `result.json` 骨架

```json
{
 "case_id": "原样取自 case.json",
 "status": "ok | partial",
 "topic": "科研资料库与文件管理：整理文件，也保留版本关系",
 "summary": {"files_total": 0, "documents": 0, "text_documents": 0, "binary_documents": 0,
             "metadata_records": 0, "metadata_conflicts": 0, "exact_duplicate_groups": 0,
             "near_duplicate_groups": 0, "families": 0, "families_with_versions": 0,
             "current_documents": 0, "superseded_documents": 0, "questions": 0,
             "answers_found": 0, "answers_not_found": 0, "library_files": 0,
             "operations": 0, "recovered": 0, "skipped_files": 0},
 "inventory": "inventory.json", "manifest": "manifest.csv", "duplicates": "duplicates.json",
 "aliases": "aliases.json", "version_chains": "version_chains.json", "families": "families.json",
 "metadata": "metadata.json", "search_answers": "search_answers.json", "index": "index.json",
 "recovery_plan": "recovery_plan.json", "operation_log": "operation_log.json",
 "audit_report": "audit_report.md", "change_log": "change_log.json",
 "validation": "validation.json", "library_dir": "library/",
 "output_contract": {"…": "原样保留 case.json 的 output_contract"},
 "contract_fields": {"每个 contract 键": "对应产物文件或值"},
 "deliverables": {"文件名": "说明"},
 "files": ["所有产物的相对路径"],
 "sources": {"input_root": "/input", "case_json": "case.json", "task_md": "task.md",
             "metadata_files": ["…"], "question_files": ["…"], "version_note_files": ["…"]},
 "uncertainty": ["…"],
 "limitations": ["…"],
 "skipped": ["…"]
}
```

`status`：`validation.json` 为 `PASS` 时写 `ok`，否则 `partial`（校验失败的错误码会保留在
`validation.json` 中；不给假 0、不把失败写成完成）。

## 3. `output_contract` 键 → 产物映射

`contract_fields` 由 `contract_value()` 生成，顺序：

| 键/描述包含 | 映射 |
|---|---|
| `case_id` / `id` | `result.case_id` |
| `metadata` / 元数据 | `metadata.json` |
| `duplicate` / `dedup` / 重复 | `duplicates.json` |
| `alias` / 别名 | `aliases.json` |
| `version` / 版本 / 链 | `version_chains.json` |
| `answer/search/question/query/qa` / 检索 / 问答 | `search_answers.json` |
| `index` / 索引 | `index.json` |
| `log/operation/action/history` / 日志 | `operation_log.json` |
| `recover` / 恢复 / 修复 | `recovery_plan.json` |
| `report/audit` / 报告 | `audit_report.md` |
| `library/archive/directory/tree` / 目录 / 归档 | `library/` |
| `change` / 变更 | `change_log.json` |
| `inventory` / 盘点 | `inventory.json` |
| `manifest/catalog/file_list` / 清单 | `manifest.csv` |
| 其他 | `{note, contract_description}`（见 `deliverables`） |

每个 `output_contract` 键都会出现在 `result.json` 顶层（已存在同名键则沿用），
所以外部按字段取值不会落空。

## 4. 校验（`validation.json`）

`verify_outputs.py --input /input --out /app/output` 重新读输入与产物，独立重算：

- 覆盖：`inventory` 列出 `/input` 全部文件，且 sha256 与字节一致（不可读文件不得带 hash）；
- 计数：`manifest.csv` 行数 = `inventory.n_files`；`audit_report.md` 的 `COUNTS:` 行与
  `manifest/exact_groups/version_chains/metadata/answers/library/operations` 重算值一致；
- 重复：exact 组内 sha 与组 sha 相同；near 组 sim ≥ 0.75；
- 版本：`supersedes_edges` 无环、不逆序；`current` 在 versions 中且 sha 与 inventory 一致；
- 元数据：每字段有 `source/confidence`；`in_document_header` 的 `quote` 在文件中逐字存在；
  `metadata_table` 的来源文件存在；
- 答案：每个问题有非空 `answer`、qid 唯一；`found=false` 不带证据；`passage/note_line` 的
  `quote` 在对应文件逐字存在且行号区间正确（长度 ≤2000 时要求与行区间完全相等）；
  `metadata_field` 的 value 在文件中存在；
- 归档：`library/` 每个文件都有 `status=ok` 的 copy 记录且字节哈希与记录的 `sha256_target` 一致；
  不得两次不同内容写同一目标；有资料项时 `library/` 不能为空；
- 索引：`index.json.postings` 形状为 `{token: [[id, tf], ...]}`；
- 结果：`case_id` 与 `case.json` 一致；`output_contract` 每个键在 `result.json` 顶层；
  `status ∈ {ok, partial}`；`result.files` 非空；`result.summary` 与重算计数一致。

错误码全表见 `SKILL.md` §错误码与修法；`validation.json.errors[]` 带 `{code, detail}`。

## 5. 重跑与清理

- 重跑同一 `--out`：脚本覆盖同名产物（包括 `library/` 下同名文件）；若此前手工改过
  `library/`，建议先 `rm -rf /app/output/library` 再重跑，避免旧文件没有日志对应。
- 不要在 `/input` 里写任何东西；不要改 `case.json`/`task.md`。
