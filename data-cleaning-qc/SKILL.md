---
name: research-data-cleaning-qc
description: 科研数据清洗与质控：读取数据字典、指标级单位/QC 规则和清洗工作单，对带有存储/编码故障（BOM、GB18030、乱码题头、分隔符、千分位/全角数字、哨兵值、未检出/低于检出限/空白）的科研汇总表做字段映射、无损单位换算、按语义分类的缺失处理（不填补、不推断总体统计）、真实主键去重、越界/不允许值标注，并输出清洗后 CSV、缺失台账、单元格审计台账、重复处置记录、质量报告（数字与结果表自检一致）和符合 output_contract 的 result.json。适用于「清洗这份数据/统一单位/处理缺失和异常/合并重复记录/出一份和数据表对得上的质量报告/按字典和规则清洗科研表」等请求；输出 cleaned_tables/、missing_ledger.csv、cell_audit.csv、dedupe_log.json、quality_report.md、quality_report.json、issues.json、result.json（科研数据清洗与处理，research data cleaning, encoding repair, unit conversion, QC flags, no imputation, deduplication, data quality report）。
---

# 科研数据清洗：先读字典和规则，再逐格留痕，最后自检数字

科研表进分析前要经过一段很脏的路：编码不对、题头带单位、缺失值有的写空格有的写 `-999` 有的写
`<LOD`、同一主键重复出现、异常值可能是真高值也可能是录入错误。本 Skill 不"按列均值一填了事"，
也不靠猜，而是固定做五件事：

1. **读字典和规则**：字段名/类型/单位/范围/允许值/缺失码/主键；指标级单位与 QC 规则；工作单要求
   （例如"一律 mg/L""不填补""按 sample_id 去重保留最完整的一行"）。
2. **解码与映射**：识别 BOM/UTF-8/GB18030/Big5/CP1252，修复 latin-1→UTF-8 乱码；按字典别名把
   题头映射到规范字段名；未映射列保留并告警；输出统一 UTF-8。
3. **逐格清洗**：缺失按语义分类（空白 / 未检出 / 低于检出限 / 数值哨兵 / 声明缺失码 / 无法解析 /
   规则置缺失）；单位只在有因子时换算；数值、日期规范化；越界/不允许值按规则动作（默认标注并保留）；
   **不填补、不推断总体统计**。
4. **去重**：按真实主键（或整行内容）分组，保留一条并写明依据（最完整 > 最新日期 > 较后行），
   其余进 `dedupe_log.json`，不静默删除。
5. **出报告并自检**：每个空单元格对应 `missing_ledger.csv` 一行；每个改动/标注的单元格对应
   `cell_audit.csv` 一行；`quality_report.md` 的 `QC_COUNTS:` 与 `quality_report.json` 由
   `verify_outputs.py` 从清洗表和台账独立重算核对。

## 何时使用

- 输入是 `/input/case.json` + `task.md` + 科研数据表（CSV/TSV 等文本）+ 数据字典 + 指标级单位/QC 规则 +
  清洗工作单（workorder）。
- 用户要求"清洗这批数据""把单位统一成 X""缺失值怎么处理""找出并合并重复记录""出一份质量报告"
  "按数据字典核对字段"。
- 英译触发：clean research data tables, decode/repair encoding faults, convert units, classify
  missing values, deduplicate by key, produce a QC report consistent with the cleaned tables.

**不适用**：不做统计建模/假设检验、不做事后拟合、不做图表美化、不写论文；不修改 `/input` 原文件；
不填补缺失值、不推断总体统计量；不捏造缺失字段或缺失文件。

## 不变量（任何一步都不能破）

1. **不填补、不推断**：缺失/无效单元格在清洗表中保持空；不得用均值/中位数/回归/总体分布补值；
   `missing_ledger.csv` 逐格记录原值与缺失语义。
2. **逐格可追溯**：任何被规范化、换算、标注、置缺失的单元格都必须在 `cell_audit.csv` 有
   `raw → cleaned`、`action`、`rule`、`flags`；清洗表里"空单元格"必有缺失台账行。
3. **单位只在有因子时换算**：优先规则里的显式因子，其次内置单位表（同量纲）；量纲不明/不兼容时
   标注 `unit_incompatible` 并保留源单位数值，不猜换算。
4. **缺失按语义分开**：`missing_blank`（空白/NA/—）、`missing_not_detected`（ND/n.d./未检出）、
   `below_lod`（<LOD/BDL/数值<LOD）、`missing_sentinel`（-999/-9999/9999 等）、`missing_declared`
   （规则/字典声明码）、`missing_unparseable`（文本/日期无法解析）、`missing_rule`（QC 规则置缺失）。
   "未检出"和"零"不是一回事，不得混同。
5. **重复按真实主键或整行内容**：主键来自规则 `dedupe.key` 或字典 `primary_key`；键比较做
   NFKC/空白折叠/大小写归一并按数值规范化；整行内容相同也算重复；保留规则 `keep`（默认
   `most_complete`），丢弃行完整保留在 `dedupe_log.json` 并记录差异字段。
6. **QC 动作有出处**：越界/不允许值/LOD 的处置来自规则 `on_violation`（默认 `flag` 保留原值并标注）；
   置缺失/盖帽等动作都在 `cell_audit.csv` 与 `issues.json` 留痕。
7. **/input 只读**：只读输入，全部写入 `/app/output` 与 `/app/work`；原始表不改名/不编辑。
8. **报告与结果表一致**：`quality_report.md` 的 `QC_COUNTS:`、`quality_report.json`、`result.summary`
   必须等于从 `cleaned_tables/*.csv`、`missing_ledger.csv`、`cell_audit.csv` 重算的值；
   `verify_outputs.py` FAIL 时 `result.json.status` 只能是 `partial`。
9. **未知布局容错**：角色（table/dictionary/rules/workorder）由文件名、`case.json` 路径提示、内容嗅探
   判定；判错用 `/app/work/overrides.json` 纠正；未映射列保留不丢。
10. **诚实边界**：二进制表格不解析、无法解码字节不还原、日期日月歧义要标注、缺因子不换算；
    不预置答案，`examples/` 只是自造合成示例。

## 运行契约

- Skill 挂载 `/skills/weekly-skill`；输入 `/input/case.json`、`/input/task.md` 与材料；工作目录
  `/app/work`；最终产物 `/app/output`。
- 预算：64 次模型请求、900 秒；Skill 资源 ≤50 个 UTF-8 文本文件、单文件 ≤500KB、总计 ≤2MB；
  提交包只含文本（.md/.json/.py/.csv/.txt/.yaml…），不放 png/pdf/docx/xlsx 等二进制。
- 依赖：Python 3 标准库；无网络；无案例硬编码。
- 输入常见布局（以 `discover.py` 为准）：`data_dictionary.json|csv`、`qc_rules.json|csv`、
  `cleaning_workorder.md`、若干 `*.csv|tsv` 表；`case.json` 里可能有 `output_contract` 与
  路径提示（`tables`/`dictionary`/`rules`/`workorder`）。

## 工作流（按顺序，不要跳步）

```bash
SKILL=/skills/weekly-skill; W=/app/work; O=/app/output
mkdir -p "$W" "$O"
```

### Step 0 — 环境探测

```bash
python3 "$SKILL/scripts/probe_env.py" --work "$W"
```

只用标准库；记下 Python 版本即可。

### Step 1 — 读题与发现输入

```bash
python3 "$SKILL/scripts/discover.py" --input /input --work "$W"
```

- 先读 `/input/case.json` 与 `/input/task.md`：`case_id`、`task_instruction`、`output_contract`、
  工作单的明确要求（规范单位、去重主键/保留规则、缺失策略、QC 动作、要求的输出）。
- 看 `$W/discovery.json` 的 `counts` 与每个文件的 `role`（`table/dictionary/rules/workorder/...`）；
  `warnings` 列出不可读/符号链接/超大文件。
- 角色判错时写 `$W/overrides.json`（`{"相对路径": "table|dictionary|rules|workorder"}`）后重跑 Step 1。

### Step 2 — 运行清洗流水线

```bash
python3 "$SKILL/scripts/clean_run.py" --input /input --work "$W" --out "$O"
```

一条命令完成：盘点 → 解析字典 → 解析规则+工作单提示 → 逐表解码/映射/逐格清洗 → 去重 →
写 `cleaned_tables/*.csv`、`tables_manifest.json`、`missing_ledger.csv`、`cell_audit.csv`、
`dedupe_log.json`、`issues.json`、`dictionary_resolved.json`、`rules_applied.json`、
`quality_report.md/.json`、`operation_log.json`、`change_log.json` → `verify_outputs.py` →
`validation.json` → `result.json`。标准输出：`CLEAN PASS: tables=… rows_in=… rows_out=… missing=… converted=… issues=…`；
`CLEAN FAIL`/`partial` 时按错误码修（见 §错误码表）后重跑。

### Step 3 — 读校验结果并人工复核

```bash
python3 -c "import json;d=json.load(open('/app/output/validation.json'));print(d['status'],d['failed']);[print(e) for e in d['errors']]"
```

逐项确认：

1. **字段映射**：`tables_manifest.json` 的 `column_map` 把每个原始题头映射到规范字段；未映射列在
   `unmapped_columns` 且 `issues.json` 有 `unmapped_column`；字典 required 字段缺失有
   `missing_required_column`。
2. **编码**：每张表 `encoding`/`encoding_repaired` 有记录；`issues.json` 有 `encoding_normalized` /
   `mojibake_repaired`（如适用）；输出 CSV 一律 UTF-8。
3. **缺失**：`missing_ledger.csv` 的每一行 = 清洗表里一个空单元格（`row_kept=true`）；语义分类在
   `status`；没有填出来的值。
4. **换算/规范化/标注**：`cell_audit.csv` 的 `raw→cleaned` 与清洗表一致；单位换算的 `rule` 写明
   `from->to` 与 factor；越界/不允许/低于 LOD 在 `issues.json` 与行 `qc_flags` 同时出现。
5. **重复**：`dedupe_log.json` 每组写清 key 值、保留行、丢弃行、原因、差异字段；清洗表行数 =
   输入行数 − 丢弃数。
6. **报告**：`quality_report.md` 的 `QC_COUNTS:` 与 `quality_report.json.summary`、`result.summary`
   与重算一致；分表、缺失语义表、单位换算表、重复表都在报告里。
7. **合同**：`result.json` 含 `case_id` 与 `output_contract` 每个键（`contract_fields` 给出映射）。

### Step 4 — 按题面/工作单补充针对性交付（如有）

- 若工作单指定了规范单位、主键/保留规则、`on_violation` 动作、要求的输出文件名，先在
  `rules_applied.json` 确认它们被解析到；没解析到就把它写进规则文件或 `case.json.rules` 后重跑，
  或在 `work/overrides.json` 指定角色。
- 若题面点名某个具体问题（如"哪几行被去重/哪些值越界/某指标缺失率"），在 `quality_report.md`
  末尾追加 `## 题面专项答复`，只引用已产出的台账/字段/行号。
- 若数据是宽表转长表、跨表主键对齐等额外要求：先按本流程清洗出规范表，再基于清洗表做对齐；
  对齐口径写进 `change_log.json`，不要改清洗表事实。

### Step 5 — 最终只读自检

```bash
python3 "$SKILL/scripts/verify_outputs.py" --input /input --out /app/output
```

`VERIFY PASS` 即完成；`VERIFY FAIL` 会打印错误码。提交前确认 `/app/output/result.json` 为最新
（重跑后覆盖）、`validation.json` 为 PASS。

## 产物一览（写入 `/app/output`）

| 文件 | 内容 |
|---|---|
| `cleaned_tables/<表名>.csv` | UTF-8 清洗表：`row_id` + 规范字段列 + `qc_flags` + `source_row`；缺失为空，不填补 |
| `tables_manifest.json` | 输入表→清洗表、sha256、编码/修复/分隔符、行列数、列映射 `column_map`、字段类型、主键、未映射/缺失列、QC 标记统计 |
| `dictionary_resolved.json` | 解析后的字典：字段（名称/类型/单位/描述/缺失码/范围/允许值/别名/主键/必填）与别名表 |
| `rules_applied.json` | 解析并应用的规则：规范单位、范围、允许值、LOD、缺失码/哨兵、去重键与保留规则、QC 动作、来源与工作单提示 |
| `issues.json` | 问题清单：文件级（编码/乱码/未映射列/…）、单元格级（非数值/单位不兼容/越界/低于 LOD/不允许/日期…）、行级（重复丢弃/多余单元格），含原值、规则、严重度与计数 |
| `missing_ledger.csv` | 逐单元格缺失台账：`table,row_id,field,raw,status,note,row_kept`（status 为语义分类） |
| `cell_audit.csv` | 逐单元格审计：`table,row_id,field,raw,cleaned,action,rule,detail,flags,row_kept` |
| `dedupe_log.json` | 每表重复组：key 值、保留行、丢弃行、原因、差异字段、保留规则 |
| `quality_report.md` | 给人看的质量报告（总览/分表/缺失语义/单位换算/重复处置/规则摘要/一致性与局限 + `QC_COUNTS:` 行） |
| `quality_report.json` | 机器可读质量报告（与结果表一致） |
| `inventory.json` | 输入快照：每个文件的角色、大小、sha256、编码/修复/可读性 |
| `operation_log.json` | 处理步骤日志（deterministic，无 wall-clock） |
| `change_log.json` | 决策（不填补、编码、映射、单位、QC、去重、缺失语义）、告警、跳过、未解决项、局限 |
| `validation.json` | 独立复核结果（错误码与重算计数） |
| `result.json` | `case_id`、`status`、`summary`、`missing_by_status`、`no_imputation`、各产物路径、`output_contract`、`contract_fields`、`deliverables`、`files`、`sources`、`uncertainty`、`limitations`、`skipped` |

`result.json` 至少包含 `case_id` 与 `output_contract` 的每个键；`status` ∈ {`ok`,`partial`}；
`summary` 的数字与报告/清洗表/台账一致。

## 错误码与修法（`validation.json` / `verify_outputs.py`）

| 错误码 | 含义 | 修法 |
|---|---|---|
| `E_OUTPUT_MISSING` / `E_EMPTY_OUTPUT` | 必需产物缺失或为空 | 重跑 Step 2；确认 `--out /app/output` |
| `E_JSON_PARSE` | 产物 JSON 非法 | 重跑；不要手改 JSON 造成语法错误 |
| `E_CASE_ID` | `result.case_id` 与 `case.json` 不一致 | 从 `case.json` 原样读取 |
| `E_CONTRACT_MISSING` | `output_contract` 某键不在 `result.json` 顶层 | 重跑 Step 2 |
| `E_INVENTORY_COVERAGE` / `E_INVENTORY_HASH` | 输入文件没进 `inventory.json` 或 sha256 不符 | 重跑 Step 2；不要手改盘点 |
| `E_TABLE_COVERAGE` | 有 role=table 的输入没被清洗 | 检查 `discover.py` 分类/`overrides.json`；重跑 |
| `E_TABLE_SHAPE` | 清洗表列/行数与 manifest 不符或清洗文件缺失 | 重跑 Step 2；不要手改清洗表 |
| `E_ENCODING_LOGGED` | manifest 缺 encoding/encoding_repaired | 重跑 Step 2 |
| `E_NO_IMPUTATION` | 原始缺失单元格被填值，或清洗表空单元格缺缺失台账行 | 不填补；重跑 Step 2 |
| `E_VALUE_TRACEABLE` | 清洗值与原值不同却没有审计行，或审计行与清洗表不一致 | 重跑 Step 2；不要手改值 |
| `E_LEDGER_CONSISTENT` | 审计行指向不存在的行/字段 | 重跑 Step 2 |
| `E_DEDUPE_ARITHMETIC` / `E_DEDUPE_TOTAL` | `rows_out != rows_in − dropped` 或 dedupe 计数不符 | 重跑 Step 2；不要手改 manifest/dedupe_log |
| `E_MISSING_SEMANTICS` | 台账 status 不在语义集合 | 重跑 Step 2 |
| `E_ISSUES_COUNTS` | `issues.json` 的 total/by_code 与条目不符 | 重跑 Step 2 |
| `E_REPORT_CONSISTENCY` / `E_REPORT_MISSING` / `E_QC_MD_COUNTS` | 报告计数与重算不一致 | 重跑 Step 2（报告由脚本生成） |
| `E_RESULT_SUMMARY` | `result.summary` 与重算不一致 | 重跑 Step 2 |
| `E_DICTIONARY` / `E_REQUIRED_COLUMNS` | 字典结构非法，或 required 字段缺失且未标注 | 检查字典解析/列映射；重跑 |
| `E_NO_IMPUTATION_POLICY` / `E_CHANGE_LOG` | `no_imputation` 或变更日志缺不填补决策 | 重跑 Step 2 |

## 异常处理（输入不完整时）

| 情形 | 处置 |
|---|---|
| 文件编码未知/乱码 | 按 UTF-8→GB18030→Big5→Shift_JIS→CP1252/latin-1 解码并尝试 latin-1→UTF-8 乱码修复；记录 `encoding`/`encoding_repaired` 与 issue |
| 分隔符不是逗号 | 自动识别 `, ; \t |`；按该分隔符解析并记录在 manifest |
| 表头带单位/别名 | 括号或后缀单位拆出并用于换算；字段名按字典别名映射；未映射列保留为规范名并告警 |
| 单元格带单位/百分号/千分位/全角数字 | 拆出单位→换算；千分位/小数逗号/全角数字规范化并记审计；范围/日期歧义标注 |
| 缺失码/哨兵值 | 按规则/字典/默认哨兵表识别；语义分类入台账；**不填补**；`-999` 等不当作真值 |
| `<LOD` / 数值低于 LOD | 记 `below_lod`；数值仍为数字时保留并标注（或按规则置缺失/盖帽） |
| 越界/不允许值 | 默认 `flag` 标注并保留；规则为 `set_missing`/`cap`/`drop_row` 时按规则动作并留痕 |
| 主键重复但值不同 | 按 `keep` 保留（默认最完整 > 最新日期 > 较后行），其余进 dedupe_log 并写差异字段 |
| 整行内容相同 | 保留首次出现，其余丢弃并记录 |
| 日期日月顺序不明 | 按规则 `date_format` 或默认日-月-年解析为 ISO 并标 `date_ambiguous`；无法解析则置缺失并记 `missing_unparseable` |
| 单位量纲不明/不兼容 | 标注 `unit_incompatible`，保留源单位数值，不换算 |
| 二进制表格（xlsx/ods） | 不解析（标准库）；在 `inventory.binary`/`result.skipped`/`issues` 记录，不写成"已清洗" |
| 文件不可读 | `inventory` 记 `unreadable`、`result.skipped` 列出；校验仍 PASS（不静默） |
| 空表/全列缺失 | 输出空表（仅表头）与文件级 issue；不崩溃；报告如实写 0 |
| 重跑 | 覆盖同名产物；先删旧 `cleaned_tables/` 避免残留（`clean_run.py` 会清空该目录下的旧 csv） |

## 设计要点（为什么这样做）

- **字典驱动**：字段名/单位/范围/允许值/缺失码都以字典和规则为唯一来源；未知列保留而不是丢弃。
- **逐格留痕**：清洗表、缺失台账、审计台账三表互相对得上；报告数字由校验器从这三者重算，
  杜绝"报告说 8 个缺失、结果表里 7 个空"。
- **语义化缺失**：未检出/低于检出限/哨兵/空白/无法解析/规则置缺失分开计数，不把"未检出"当 0。
- **可逆的去重**：丢弃行留在 dedupe_log 里（含原 row_id、原因、差异字段），不是删除。
- **标准库、无 wall-clock**：同一输入重跑输出字节一致；可在任意 Python 3 环境复跑。

## 局限与诚实边界

- 只解析文本表格（CSV/TSV 等）；xlsx/ods 等二进制表格需要先转成 CSV 再放入输入。
- 单位换算依赖显式因子或内置同量纲单位表；化合物浓度到摩尔浓度需要分子量（本 Skill 不做）。
- 日期日月歧义按规则或默认日-月-年解析，已标注 `date_ambiguous`；关键结论前请人工确认。
- 近似重复（大小写/空白/单位写法不同但内容相同）按清洗后规范值比较；编辑距离级近似重复不处理。
- 本 Skill 用合成案例自检（`scripts/selfcheck.py`），正式固定案例在平台运行时才首次见到。
