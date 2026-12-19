# 判定规则（rules）：重复、别名、版本、元数据、检索

本文件是 `library_audit.py` 里每个判断的书面口径，便于人工复核或换实现时对齐。

## 1. 盘点

- 遍历 `/input`（不跟随符号链接；跳过 `__pycache__`/`.git`/隐藏目录）。
- 每个文件记录：`id=F001…`（按路径排序）、`path`、`name`、`ext`、`role`、`size`、`sha256`（原始字节）、
  `mtime`（UTC ISO，来自 stat）、`is_text`、`encoding`、`lossy`、`readable`、`error`、`symlink`、`lines`。
- 解码顺序：UTF-8 BOM → UTF-16 BOM → 含 NUL/控制字符判二进制 → UTF-8 → GB18030 → Big5 →
  Shift_JIS → cp1252/latin-1（标 `lossy`）。二进制文件仍计哈希。
- 不可读文件：`role=unreadable`、无 `sha256`、`operation_log` 记 `skipped`，不算"全部完成"。

## 2. 重复与别名（按内容，不按文件名）

- **完全相同（exact）**：原始字节 `sha256` 相同（跨所有可读文件）。组内选 canonical：
  `非 copy/backup/副本/备份 名 > 被元数据表引用 > 父子目录更浅 > 路径更短 > 字典序`；
  结果在 `duplicates.exact_groups[].canonical_path`，`keep_rule` 写明。
- **近似重复（near）**：对规范化文本（NFKC、小写、空白折叠）取 5-token shingle，Jaccard ≥ 0.75，
  且 `sha256` 不同；连通分量成组，输出 `max_similarity/min_similarity`。只提示，不自动合并。
- **别名**：
  1. 同内容（sha 相同）的文件并入同一家族，保留 canonical 为版本代表，其余列在 `versions[].aliases`；
  2. 同家族内同内容即别名；
  3. 别名表（`alias_map.*`）逐条记录，能解析到文件的在 `alias_item/canonical_item` 给出，
     解析不到的保留原样并在 `aliases.warnings` 与 `recovery_plan.missing_references` 出现。
- 文件名只用于**家族键**（推断"可能是同一文档"）和别名表；任何重复结论都不以文件名相等为依据。

## 3. 家族与版本链

### 3.1 家族归并（union-find）

同一家族由任一条件成立即合并：

1. 文件名家族键相同：去扩展名、去版本标记（`v2 / ver2 / rev3 / (2) / - copy / _final / _draft /
   _old / _new / 日期标记 / (copy)` 等）、NFKC 小写、分隔符归一；
2. `sha256` 相同（同内容一定是同一文档的副本/别名）；
3. 文本近似的 shingle Jaccard ≥ 0.75；
4. 管理版本说明中同一行同时提到两个文件（或同一家族）；
5. 别名表把两个文件连起来；
6. 元数据表里 `doc_id/document_id/item_id/record_id/id` 相同（非空且不是占位 id）。

### 3.2 排序（每个家族内）

1. **管理版本说明的边**：先按关系词判定方向：
   - `A supersedes/replaces B`、`A 替代/取代 B`、`A → B`、`旧版: B / 新版: A` ⇒ `B` 旧、`A` 新；
   - `B is superseded/replaced by A`、`B 作废/obsolete/deprecated`、`B 由 A 替代` ⇒ `B` 旧、`A` 新；
   - 单边（谁替代谁）作为拓扑约束；`is current / latest / 最新 / 以此为准` 标为当前版本。
2. 其余节点按排序键：`(日期标记 YYYYMMDD, 版本号 tuple, stage(draft<review<final<published), (n), mtime, 名字)`。
3. 用"受边约束的稳定拓扑排序"合并 1 与 2：每次在无前驱的节点中取排序键最小者。
4. 成环时按排序键断开并在 `version_chains.warnings` 记录（校验会报 `E_VERSION_CYCLE`）。

### 3.3 版本与别名

- 排序后相邻的同内容文件合并为一个版本（代表 = canonical）；不同内容依次为 `version_index=1..n`。
- `current` = 最后一个版本（若管理说明标了当前版本且它在家族内，取被标记者）。
- 每步 `basis`：有管理说明边 → `admin_note`；否则按版本号/日期/mtime/`content_changed` 标注。
- `diff_from_previous`：行级 `difflib`（最多 4000 行）：`added_lines/removed_lines/first_change/
  similarity_ratio`；二进制给 `textual_diff=false`。同内容 `identical_content=true`。
- `supersedes_edges` 记录家族内所有管理说明边（older→newer + 原文证据行）。

## 4. 元数据

### 4.1 字段别名（规范化）

`file/filename/path → path`、`title/标题 → title`、`author(s)/作者 → authors`、`year/年份 → year`、
`date/日期 → date`、`doi`、`journal/venue/期刊 → venue`、`project/grant/项目 → project`、
`keywords/关键词 → keywords`、`version/版本 → version`、
`doc_id/document_id/item_id/record_id/id/编号 → doc_id`、`type/文献类型 → doc_type`、
`status/状态`、`url/链接`、`license/许可`、`pages/页`、`abstract/摘要`、`notes/备注`。

### 4.2 出处与优先级

| 顺序 | 来源 | `kind` | `confidence` |
|---|---|---|---|
| 1 | 元数据表行 | `metadata_table` | `high` |
| 2 | 正文题头（`Title:`/`Author:`/`Year:`/`DOI:`…前 60 行）或首行 `# 标题` | `in_document_header` | `medium` |
| 3 | 正文中首个 markdown 标题 | `first_heading` | `low` |
| 4 | 文件名（仅 title） | `filename` | `low` |

- 每个字段 `{value, source, confidence, kind, [quote]}`；`source` 形如 `metadata.csv#row2`、
  `library/x.md#L3`、`filename`。
- 冲突（表值 ≠ 题头值，日期/年份仅按前缀比较）：表值胜出，`conflicts[]` 两边都保留各自 source。
- `missing_fields`：所有元数据表出现过的字段（`schema_fields`）里，该文件缺失的字段；
  没有表时按题头字段集合。缺失即缺失，不猜。
- 未匹配到文件的元数据行 → `unmatched_records`（随后进恢复计划，找同名/同家族候选）。
- `doc_id`：取表中 id 列；没有时用 `Fxxx`。

## 5. 检索与问答

### 5.1 意图路由

| intent | 触发词（中英） | 答案来源 |
|---|---|---|
| `version` | 版本/最新/latest/current/替代/supersede/哪版 | `version_chains` 的当前版本 + 链 + 管理说明原文 |
| `duplicate` | 重复/duplicate/副本/别名/相同/identical | `duplicates.exact_groups` + `aliases` |
| `metadata` | 作者/年份/DOI/标题/期刊/author/year/title/journal | `metadata.records`（题目点名的字段优先） |
| `count` | 多少/几个/总数/how many/count | `summary.counts` |
| `files` | 哪些文件/列出/list files/文件名 | 检索命中的文件 + 原文 |
| `search` | 其他 | tf-idf + 原文滑窗 |

问题中点名的文件/标题/家族会限制或优先对应记录（按文件名、stem、元数据 title 匹配，
要求词边界，避免 `v1` 命中 `v1_copy`）。

### 5.2 原文检索

- token：ASCII 词（长度 ≥2，去停用词）+ CJK 二元组（单字成词时用单字）。
- 文档打分：`sum_t idf(t) * (1 + ln tf(t))`，`idf = ln(1 + N/(1+df))`。
- 片段：行滑窗（1–3 行）取匹配 token 覆盖最多且最紧的窗口；`quote` 是原文件对应行的
  **逐字**文本（`"\n".join(lines[a-1:b])`，超 2400 字符截断前缀）；`line_start/line_end` 为 1-based。
- 无匹配：`found=false`、`answer="未在资料库中找到支持该问题的原文片段（no supporting passage found）"`、
  `evidence=[]`、`confidence=low`。
- 结构化意图也会附带原文检索作为补充证据（`supporting`）。

### 5.3 证据对象

```json
{"kind": "passage", "file": "library/x.md", "line_start": 12, "line_end": 14,
 "quote": "原文逐字片段", "sha256": "…", "score": 3.21, "matched_terms": ["…"]}
{"kind": "note_line", "file": "version_notes.md", "line": 3, "quote": "…"}
{"kind": "metadata_field", "file": "metadata.csv", "ref": "metadata.csv#row1", "field": "authors", "value": "CHEN Yu"}
```

校验规则：`passage`/`note_line` 的 `quote` 必须是对应输入文件的逐字子串且行号区间正确；
`metadata_field` 的 `value` 必须出现在该文件文本里。

## 6. 归档、索引与恢复

- 归档（`organize`）：

  | 来源 | 目标 |
  |---|---|
  | 家族当前版本代表 | `library/current/<文件名>` |
  | 同内容别名 | `library/aliases/<family_key>/<文件名>` |
  | 旧版本代表 | `library/superseded/<family_key>/<文件名>` |
  | 管理文件（metadata/version_note/alias/questions/workorder/…） | `library/_admin/<role>/<文件名>` |
  | 恢复的缺失引用 | `library/recovered/<原引用路径>` |

  所有复制都是字节复制并记 `sha256_source/sha256_target`；目标冲突改名 `__N`（永不覆盖）。

- 恢复（仅当工作单/`case.json` 要求 `recover/恢复/修复/restore` 时实际执行）：
  1. 元数据未匹配行：按家族键/同名找候选，找不到 → `missing_references`；
  2. 输入里形如 manifest/index/catalog 的清单（CSV/JSON，含 path + sha256）：对照当前文件，
     缺失条目按 `sha256`（唯一）或同 basename（唯一）找候选；`recover` 开启时复制到
     `library/recovered/` 并记 op；否则只列 `needs_review`；
  3. 零字节文件：列入 `needs_review`，不删除。
- 索引（`index.json`）：`documents[]`（id/path/sha256/n_tokens/n_distinct）+ `postings{token:[[id,tf]]}`；
  去掉出现在 >max(50, 90% 文档) 的常见词，并列出 `pruned_common_tokens`。

## 7. 确定性

- 所有排序有稳定的最终字典序键；输出不含 wall-clock 时间；同一输入重跑字节一致
  （`selfcheck.py` 的 `determinism:byte_identical` 检查）。
- `operation_log` 的 `seq` 按输入文件 id 顺序；`library/` 的目录顺序由家族顺序决定。
