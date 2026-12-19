# 输入契约（input contract）

运行时的输入是 `/input`，由平台把本题的固定案例挂进去。本 Skill 不假设具体文件名，
而是通过三条线索给每个文件定角色：文件名/扩展名提示、`case.json` 里的路径提示、内容嗅探；
必要时用 `/app/work/overrides.json` 显式指定。

## 1. 固定文件

| 路径 | 作用 |
|---|---|
| `/input/case.json` | `case_id`、任务指令（`task_instruction` / `instruction` / `task`）、`output_contract`（键→说明）、可能含 `questions`/`operations`/`sources` 等 |
| `/input/task.md` | 题面与运行契约；也用于判断工作单要求（盘点/去重/版本/元数据/检索/恢复/索引） |

## 2. 资料库文件（角色由 `discover.py` 判定）

| 角色 `role` | 典型文件 | 用途 |
|---|---|---|
| `document` | `.md/.txt/.csv/.tsv/.json/.html/.tex/.bib/.log…` | 资料本体：参与盘点、重复、版本链、元数据、索引、检索、归档 |
| `binary` | `.pdf/.docx/.xlsx/.png/.zip…` 或含 NUL 字节的文件 | 参与盘点/重复/版本（按字节、名字、mtime、版本说明），不解析正文 |
| `metadata` | `metadata.csv/json`、`catalog.*`、`records.*`、markdown/key-value 表 | 每行一个文件一条记录，字段带出处；支持的列名别名见 `rules.md` §4 |
| `version_note` | `version_notes.md`、`changelog.*`、`admin_notes.*`、`*version*`/`*history*` | 管理版本说明：谁替代谁、哪个是当前版本 |
| `alias` | `alias_map.csv/json`、`renames.*`、`mapping.*` | 别名/改名映射（旧名 → 当前名） |
| `questions` | `questions.json/csv/md/txt`、`search_requests.*`、`queries.*` | 检索/问答问题；也可直接写在 `case.json.questions` |
| `workorder` | `workorder.md`、`requirements.*`、`README*` | 工作单：要求了哪些操作（恢复/索引/归档等） |
| `case` / `task` | `case.json` / `task.md` | 只用于读契约，不当作资料项 |
| `unreadable` | 权限不足的文件 | 记入盘点与 skipped，不静默丢弃 |
| `oversize` | >20MB 文件 | 记哈希、不解析正文 |

## 3. 角色覆盖（`/app/work/overrides.json`）

```json
{
  "library/notes_v1.md": "document",
  "admin/version_notes.txt": "version_note",
  "tables/file_metadata.tsv": "metadata",
  "qa/requests.csv": "questions"
}
```

- 键是相对 `/input` 的 POSIX 路径；值 ∈ `document|metadata|version_note|alias|questions|workorder|binary|recovery`。
- 改完重跑 `discover.py` 与 `library_audit.py`（脚本每次会重新读取 discovery）。

## 4. 常见输入形态与脚本行为

- **元数据表**：CSV/TSV（自动识别 `, ; \t |` 分隔符，去 BOM）、JSON（列表 / `{"files":[...]}` /
  `{"路径": {...}}` / `{"路径": "..."}`）、JSONL、markdown 表格、`key: value` 块、
  `key=value; key=value` 行。
- **版本说明**：逐行解析；一行里出现两个文件提及并带替代语义（`supersedes / replaces / 替代 /
  取代 / 作废 / superseded by / obsolete / old→new`），或箭头 `-> / →`，或 `旧版/新版` 标注，
  或只出现版本号（如 `v2`）且整份说明只涉及一个家族时，生成"旧→新"边并记录原文行。
- **问题文件**：JSON（字符串列表 / 对象列表 / `{"questions":[...]}`）、CSV/TSV（question 列 +
  id/target 列）、Markdown/TXT（`Q1:`/`1.`/`1)`/`问题1：` 行或问号结尾行，或每个非空行）。
  每条问题可带 `file`/`target`/`scope` 指定只在某些文件中检索。
- **case.json 里的问题/操作**：没有 questions 文件时用 `case.json.questions`；`operations/requests/
  tasks` 列表或工作单文字里出现 `recover/恢复/修复/restore` 时会执行恢复（复制候选到
  `library/recovered/`）。

## 5. 与 `output_contract` 的关系

`case.json.output_contract` 的键名是平台验收字段。`library_audit.py` 会把每个键映射到对应产物
（或原样值）写入 `result.json` 顶层（若键名与已有字段冲突则沿用已有字段），并在
`contract_fields` 中列出映射；未识别的键以 `{note, contract_description}` 说明去向。
映射规则见 `output_contract.md` §3。
