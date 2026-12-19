# 检索问题与答复（search_answers）

- case: `SELF-LIB-01`；问题 5 个，已答 5 个

## Q1 — What is the latest version of the Smith 2023 protocol?

- 意图：`latest_version`；状态：`answered`；置信度：`high`
- 答复：最新版是 smith2023_protocol_v2.docx（smith2023_protocol_v2.docx）→ 库内位置 library/protocols/2023_smith-j_smith-2023-dna-extraction-protocol_v2.docx；版本族 FAM04，顺序 ['F09', 'F08']。
  - 证据：`library/protocols/2023_smith-j_smith-2023-dna-extraction-protocol_v2.docx` line 1: “Smith 2023 DNA extraction protocol — version 2
Use 20 mL lysis buffer and magnetic beads for DNA extraction.
Incubate at 56 C for 45 minutes; added a wash step.”
  - 证据：smith2023_protocol_v2.docx sha256 `cb25f94c6973fe23…` version relation evidence
  - 证据：smith2023_protocol_v1.docx sha256 `0dab3dd6139549d2…` version relation evidence
  - 注：ordering supported by administrative note: - smith2023_protocol_v2.docx supersedes smith2023_protocol_v1.docx (updated lysis volume and incubation time).

## Q2 — Are there duplicate files in the library?

- 意图：`duplicates`；状态：`answered`；置信度：`high`
- 答复：按 sha256 判定的重复/别名共 1 组：['pilot_data_backup.csv'] == pilot_data.csv
  - 证据：pilot_data_backup.csv sha256 `3ff21a6877ea0c14…` identical sha256 to pilot_data.csv

## Q3 — Which files are aliases or renamed copies?

- 意图：`alias`；状态：`answered`；置信度：`moderate`
- 答复：别名/改名关系：pilot_data_backup.csv → library/data/2023_smith-j_pilot-data-2023_v1.csv; pilot_data_backup.csv → pilot_data.csv
  - 证据：pilot_data_backup.csv sha256 `3ff21a6877ea0c14…` alias of library/data/2023_smith-j_pilot-data-2023_v1.csv
  - 证据：pilot_data_backup.csv sha256 `3ff21a6877ea0c14…` alias of pilot_data.csv
  - 证据：pilot_data_backup.csv sha256 `3ff21a6877ea0c14…` alias of pilot_data.csv

## Q4 — Which protocol mentions magnetic beads for DNA extraction?

- 意图：`content`；状态：`answered`；置信度：`moderate`
- 答复：在库内 3 个文件找到与问题关键词相关的内容（按关键词命中数排序）：smith2023_protocol_v1.docx; smith2023_protocol_v2.docx; results_summary.md
  - 证据：`library/protocols/_versions/FAM04/2023_smith-j_smith-2023-dna-extraction-protocol_v1.docx` line 1: “Smith 2023 DNA extraction protocol — version 1
Use 10 mL lysis buffer and magnetic beads for DNA extraction.
Incubate at 56 C for 30 minutes.”
  - 证据：`library/protocols/2023_smith-j_smith-2023-dna-extraction-protocol_v2.docx` line 1: “Smith 2023 DNA extraction protocol — version 2
Use 20 mL lysis buffer and magnetic beads for DNA extraction.
Incubate at 56 C for 45 minutes; added a wash step.”
  - 证据：`library/reports/2024_lee-k_results-summary-2024_v1.md` line 3: “In 2024 we processed 3 pilot samples. Mean yield was 436.7 ng. All samples used the magnetic beads DNA extraction workflow.”

## Q5 — Which files could not be read?

- 意图：`unreadable`；状态：`answered`；置信度：`moderate`
- 答复：有 1 个文件无法抽取文本/可能损坏：corrupt_scan.pdf (empty)。已保留原样并记录；未按其内容作答。
  - 证据：corrupt_scan.pdf sha256 `efe3d6ef19b2d6f4…` empty

