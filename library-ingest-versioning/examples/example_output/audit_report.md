# 资料库审计与交接报告（audit / handover report）

- case_id：`SYN-LIB-01`
- 输入根：`/input`；共 17 个文件（资料项 11，文本 11，二进制 0）
- 判断口径：重复按内容 sha256 / 文本相似度判断，版本按管理版本说明 > 版本号/日期标记 > 修改时间 > 内容相似度排序；元数据逐字段带出处；检索答案逐条给可回查的原文片段；未完成/未找到如实列出。

## 1. 盘点与角色

| 角色 | 文件数 |
|---|---:|
| alias | 1 |
| case | 1 |
| document | 11 |
| metadata | 1 |
| questions | 1 |
| version_note | 1 |
| workorder | 1 |

## 2. 重复与别名（按内容，不按文件名）

- 完全相同（sha256）组：2；近似重复组（5-token shingle Jaccard ≥ 0.75）：0；别名条目：4
  - sha256 `c4ad2ba7ec0a…`（352 B）：library/project_notes_v1.md、library/project_notes_v1_copy.md；保留 `library/project_notes_v1.md`
  - sha256 `bd01e8d2c6a9…`（352 B）：library/protocol_2022 (copy).txt、library/protocol_2022.txt；保留 `library/protocol_2022.txt`

## 3. 版本链

- 家族数：5；含多版本的链条：3；当前版本 5 个，被替代版本 6 个
- `fam-001`（2 版，依据 version_token, content_changed）：`library/old/grant_draft_v1.md` → `library/old/grant_draft_v2.md`；当前 `library/old/grant_draft_v2.md`
- `fam-003`（3 版，依据 admin_note）：`library/project_notes_v1.md` → `library/project_notes_v2.md` → `library/project_notes_v3_final.md`；当前 `library/project_notes_v3_final.md`
- `fam-004`（2 版，依据 admin_note）：`library/protocol_2022.txt` → `library/protocol_v2.txt`；当前 `library/protocol_v2.txt`

## 4. 元数据

- 元数据表记录：3；覆盖资料项：11；字段冲突：1；未匹配记录：1
- 每字段值为 `{value, source, confidence, kind}`：元数据表（high）> 正文题头/DOI（medium）> 标题/文件名（low）。
  - 冲突 library/project_notes_v2.md `year`：'2023' (metadata.csv#row2) vs '2024' (library/project_notes_v2.md#L3) → 取前者（metadata_table_over_in_document_header）

## 5. 检索与问答

- 问题数：6（有依据 5，未找到 1）；每个答案给出 intent、可回查证据（文件+行号+原文）、置信度与限制。
- `Q1` [search] # Coastal Microbiome Survey - final notes  Sampling sites: Station A, Station B, Station C and Station D. （found=true, confidence=high）
- `Q2` [version] 当前版本：library/project_notes_v3_final.md（sha256 7e01f02e75ec…）；版本链（3 版）：library/project_notes_v1.md → library/project_notes_v2.md → library/project_notes_v3_final… （found=true, confidence=high）
- `Q3` [duplicate] 内容完全相同（sha256 bd01e8d2c6a9…）：library/protocol_2022 (copy).txt、library/protocol_2022.txt；canonical=library/protocol_2022.txt （found=true, confidence=high）
- `Q4` [metadata] library/protocol_2022 (copy).txt：authors=CHEN Yu；doi=10.1234/syn.2022.001；library/protocol_2022.txt：authors=CHEN Yu；doi=10.1234/syn.2022.001；library/protocol_v2… （found=true, confidence=high）
- `Q5` [search] 未在资料库中找到支持该问题的原文片段（no supporting passage found） （found=false, confidence=low）
- `Q6` [count] files_total=17；documents=11；exact_duplicate_groups=2；families=5；questions=6 （found=true, confidence=high）

## 6. 索引、归档与操作记录

- 输出归档 `library/`：17 个文件（current / superseded / aliases / _admin / recovered）；操作 17 条，全部记录前后 sha256，不覆盖同名不同内容的文件（改名为 `__N`）。
- 索引 `index.json`：11 篇文档，token→文档 postings。
- 恢复计划：missing=1，recovered=0，needs_review=0，zero_byte=0

## 7. 校验与限制

- 自检：PASS（20 项检查，失败 0）；详见 validation.json。
- 未做的事：不修改 /input 原文件；不臆造缺失字段/文件；不把未找到的检索问题写成有依据；二进制文件仅做哈希/重复/版本（按字节与文件名、mtime），不做正文解析。

COUNTS: files_total=17; documents=11; exact_duplicate_groups=2; near_duplicate_groups=0; families=5; version_chains=3; metadata_records=11; questions=6; answers_found=5; library_files=17; operations=17
