# 科研资料库交接说明（handover）

- **Case**：`SELF-LIB-01`  
- **状态**：`ok`  
- **生成时间（UTC）**：2026-12-19T01:16:07Z  
- **输入**：11 个文件（唯一 sha256 10 个）→ 库内 8 个文件；版本族 4 个；问题 5 个（已答 5 个）  
- **校验**：PASS（checks 61/61，errors 0）

## 1. 输入与工作单

```
Deduplicate, rebuild version chains from admin notes, answer questions.
```

**task.md 摘要**：

> # Synthetic library task Organize the shared folder, keep version relations, answer the search questions and keep a recovery log.

## 2. 目录结构

- `library/<category>/`：当前版本（canonical 文件名）
- `library/<category>/_versions/<family_id>/`：被替代的旧版本（保留以便追溯）
- `library/_admin/`：管理版本说明、元数据表、别名表、工作单
- `library/_unreadable/`：无法抽取文本的文件（原样保留）
- `index.json` / `manifest.csv`：文件清单+元数据+来源；`version_graph.json`：版本链
- `operations_log.json`：逐条操作（前后哈希/状态）；`recovery_report.json`：恢复记录

## 3. 文件清单

| library_path | 类别 | 版本族 | 角色 | 标题 | 年份 | sha8 | 原路径 |
|---|---|---|---|---|---|---|---|
| `library/_admin/admin_version_notes.md` | `_admin` | `` | `admin` | `Administrative version notes` | `` | `79506476` | `admin_version_notes.md` |
| `library/_admin/workorder.md` | `_admin` | `` | `admin` | `Workorder` | `` | `09349c4a` | `workorder.md` |
| `library/_unreadable/nd_corrupt_corrupt-scan_v1.pdf` | `_unreadable` | `FAM01` | `current` | `corrupt scan` | `` | `efe3d6ef` | `corrupt_scan.pdf` |
| `library/_admin/metadata.csv` | `data` | `` | `admin` | `file,title,authors,year,doi` | `2023` | `5be4d327` | `metadata.csv` |
| `library/data/2023_smith-j_pilot-data-2023_v1.csv` | `data` | `FAM02` | `current` | `Pilot data 2023` | `2023` | `3ff21a68` | `pilot_data.csv` |
| `library/protocols/2023_smith-j_smith-2023-dna-extraction-protocol_v2.docx` | `protocols` | `FAM04` | `current` | `Smith 2023 DNA extraction protocol` | `2023` | `cb25f94c` | `smith2023_protocol_v2.docx` |
| `library/protocols/_versions/FAM04/2023_smith-j_smith-2023-dna-extraction-protocol_v1.docx` | `protocols` | `FAM04` | `superseded` | `Smith 2023 DNA extraction protocol` | `2023` | `0dab3dd6` | `smith2023_protocol_v1.docx` |
| `library/reports/2024_lee-k_results-summary-2024_v1.md` | `reports` | `FAM03` | `current` | `Results summary 2024` | `2024` | `3f866a2d` | `results_summary.md` |

## 4. 版本关系

- **FAM01**：当前 `corrupt_scan.pdf` → `library/_unreadable/nd_corrupt_corrupt-scan_v1.pdf`；顺序 ['F03']
  - `corrupt_scan.pdf`（current，sha `efe3d6ef`） → `library/_unreadable/nd_corrupt_corrupt-scan_v1.pdf`
- **FAM02**：当前 `pilot_data.csv` → `library/data/2023_smith-j_pilot-data-2023_v1.csv`；顺序 ['F05', 'F06']
  - `pilot_data.csv`（current，sha `3ff21a68`） → `library/data/2023_smith-j_pilot-data-2023_v1.csv`
  - `pilot_data_backup.csv`（duplicate，重复于 F05，sha `3ff21a68`）（未单独复制，记录为别名）
- **FAM03**：当前 `results_summary.md` → `library/reports/2024_lee-k_results-summary-2024_v1.md`；顺序 ['F07']
  - `results_summary.md`（current，sha `3f866a2d`） → `library/reports/2024_lee-k_results-summary-2024_v1.md`
- **FAM04**：当前 `smith2023_protocol_v2.docx` → `library/protocols/2023_smith-j_smith-2023-dna-extraction-protocol_v2.docx`；顺序 ['F09', 'F08']
  - `smith2023_protocol_v2.docx`（current，sha `cb25f94c`） → `library/protocols/2023_smith-j_smith-2023-dna-extraction-protocol_v2.docx`
  - `smith2023_protocol_v1.docx`（superseded，sha `0dab3dd6`） → `library/protocols/_versions/FAM04/2023_smith-j_smith-2023-dna-extraction-protocol_v1.docx`
  - 依据：- smith2023_protocol_v2.docx supersedes smith2023_protocol_v1.docx (updated lysis volume and incubation time).
  - 依据："smith2023_protocol_v2.docx supersedes smith2023_protocol_v1.docx"
  - 依据：smith2023_protocol_v2.docx supersedes smith2023_protocol_v1.docx

## 5. 重复与别名

- `library/data/2023_smith-j_pilot-data-2023_v1.csv`（pilot_data.csv）的相同内容别名：pilot_data_backup.csv

## 6. 操作日志摘要

- {'operations': 11, 'by_status': {'done': 8, 'skipped': 3}}
- OP006 dedupe/skipped: pilot_data_backup.csv → library/data/2023_smith-j_pilot-data-2023_v1.csv（identical sha256 to F05 (pilot_data.csv); recorded as alias, no second copy）

## 7. 检索问题答复

- **Q1** What is the latest version of the Smith 2023 protocol? → [answered] 最新版是 smith2023_protocol_v2.docx（smith2023_protocol_v2.docx）→ 库内位置 library/protocols/2023_smith-j_smith-2023-dna-extraction-protocol_v2.docx；版本族 FAM04，顺序 ['F09', 'F08']。
- **Q2** Are there duplicate files in the library? → [answered] 按 sha256 判定的重复/别名共 1 组：['pilot_data_backup.csv'] == pilot_data.csv
- **Q3** Which files are aliases or renamed copies? → [answered] 别名/改名关系：pilot_data_backup.csv → library/data/2023_smith-j_pilot-data-2023_v1.csv; pilot_data_backup.csv → pilot_data.csv
- **Q4** Which protocol mentions magnetic beads for DNA extraction? → [answered] 在库内 3 个文件找到与问题关键词相关的内容（按关键词命中数排序）：smith2023_protocol_v1.docx; smith2023_protocol_v2.docx; results_summary.md
- **Q5** Which files could not be read? → [answered] 有 1 个文件无法抽取文本/可能损坏：corrupt_scan.pdf (empty)。已保留原样并记录；未按其内容作答。

## 8. 恢复与重建索引

```bash
python3 scripts/apply_plan.py --input /input --work /app/work --output /app/output --rebuild-index   # 仅重建索引并报告缺失
python3 scripts/apply_plan.py --input /input --work /app/work --output /app/output --recover         # 按操作日志校验哈希并恢复缺失/损坏文件
python3 scripts/verify_outputs.py --input /input --work /app/work --output /app/output            # 只读复核（门禁）
```
- 当前恢复报告：mode=baseline status=not_run checked=0 intact=0 restored=0 unrecoverable=0

## 9. 边界与限制

- 只对 `/input` 下的文件做副本整理，不修改/删除原文件；未完成或失败的操作在日志中标明，不写成完成。
- 元数据字段来自输入的元数据表/文件名/正文启发式；每个字段可在 index.json 中回查来源（source_path）。
- 版本顺序依据：管理版本说明 > 版本标记/日期 > 修改时间；冲突与循环在 plan.json 的 notes/conflicts 中记录。
- 文本抽取失败（扫描件/二进制/损坏）的文件保留原样并在 `_unreadable/` 与 `verification.json` 中标出。
- 不联网；不做文献语义综述；检索答复只依据库内文本与哈希，找不到就写 not_found。

