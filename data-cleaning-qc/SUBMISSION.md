# SUBMISSION — research-data-cleaning-qc（科研数据清洗与处理 Skill）

作品：**research-data-cleaning-qc**（`SKILL.md` + `scripts/` + `reference/` + `templates/` + `examples/`）
公开链接：https://github.com/Ficere/research-data-skills/tree/main/data-cleaning-qc

## 好任务

**解决什么真实问题**：科研数据进入分析前，往往要经过一段很脏的路——编码错误、题头带单位、
缺失值写成空格/`-999`/`<LOD`/`NA`、同一主键重复出现、越界值分不清是真实高值还是录入失误。
现有 Agent 的典型失败是：不读数据字典直接给通用脚本；缺失值按列均值一填了事，把"未检出"和
"检测为 0"混为一谈；去重只删整行相同的记录；格式转换丢精度；质量报告的数字和清洗后的表对不上；
失败时覆盖原文件。本题要的不是代码量或支持格式数，而是：**每个字段的处理都有明确规则和依据，
清洗后的表能直接支撑下游统计，整个过程能按记录复跑并逐字段核对**。

**为什么值得做**：数据清洗的口径如果不留痕，下游统计就会把清洗带来的差异误当作实验现象。
本作品把"读字典/规则 → 解码映射 → 逐格清洗 → 去重 → 报告自检"做成一条确定性的标准库流水线：
不填补、不推断总体统计；每个缺失单元格有语义分类台账；每个改动/标注单元格有审计；报告数字
由独立校验器从清洗表与台账重算，杜绝"报告与结果表不一致"。

## 好作品

**一条命令完成清洗、去重、报告与自检**（全 Python 3 标准库，无网络、无案例硬编码）：

```bash
SKILL=/skills/weekly-skill; W=/app/work; O=/app/output
python3 "$SKILL/scripts/probe_env.py"     --work "$W"
python3 "$SKILL/scripts/discover.py"      --input /input --work "$W"
python3 "$SKILL/scripts/clean_run.py"     --input /input --work "$W" --out "$O"
python3 "$SKILL/scripts/verify_outputs.py" --input /input --out "$O"    # 只读复核
```

**分工**：

- `SKILL.md`：触发条件、10 条不变量、运行契约、Step 0–5 流程、错误码修法表、异常处理表、局限。
- `scripts/common.py`：解码（BOM/UTF-8/GB18030/Big5/Shift_JIS/CP1252/latin-1 + 逐行 latin-1→UTF-8
  乱码修复）、表头单位拆分、单位规范化与换算矩阵（浓度/质量比/摩尔浓度/长度/面积/体积/质量/时间/
  压力/能量/温度）、`parse_number`（千分位、欧式小数逗号、全角数字、科学计数法）、`format_number`、
  `normalize_date`（ISO/斜杠/点/中文日期/英文月份/Excel 序列号、日月歧义标注）、
  `classify_missing`（七类语义）。
- `scripts/discover.py`：按 `case.json` 路径提示 > 文件名 > 内容嗅探给文件定角色
  （table/dictionary/rules/workorder/binary/unreadable…），支持 `work/overrides.json` 纠正。
- `scripts/cleaning_lib.py`：解析字典（JSON/CSV/Markdown/key:value；字段别名、类型、单位、范围、
  允许值、缺失码、同义词、主键、必填）与规则（规范单位、换算因子、范围、允许值、LOD、缺失码/哨兵、
  去重键/保留规则、QC 动作、日期顺序、不填补策略；合并工作单文字提示）；逐表解码/映射/逐格清洗
  （缺失语义 → 文本规范化 → 数值/单位/QC → 日期 → 字符串/允许值）；按主键或整行内容去重并写
  `dedupe_log.json`。
- `scripts/clean_run.py`：写 16 类产物（`cleaned_tables/`、`tables_manifest.json`、`inventory.json`、
  `dictionary_resolved.json`、`rules_applied.json`、`issues.json`、`missing_ledger.csv`、
  `cell_audit.csv`、`dedupe_log.json`、`quality_report.md/.json`、`operation_log.json`、
  `change_log.json`、`validation.json`、`result.json`）；`result.json` 覆盖 `case_id` 与
  `output_contract` 每个键。
- `scripts/verify_outputs.py`：独立重读 `/input` 与产物做 24 项检查——盘点覆盖/哈希、表覆盖/形状、
  编码记录、**不填补**（原始缺失→清洗必须为空、空单元格→必有台账）、**逐格可追溯**（改动必有审计、
  审计与表一致）、去重算术、缺失语义、问题计数、报告计数（JSON + `QC_COUNTS:` 行）、结果摘要、
  字典/必填列、合同/元信息。
- `scripts/selfcheck.py`：自造 3 张带注入故障的合成表 + 字典 + 规则 + 工作单端到端运行，54 项断言 +
  确定性 + 12 个负例 + 二进制/不可读小案例。
- `reference/`：输入契约、清洗规则（含单位表、缺失语义、去重保留规则）、输出契约、质量清单；
  `templates/`：result / overrides 模板；`examples/`：合成案例与示例输出（全文本，明确标注示例）。

**输入/输出**：输入 `/input`（`case.json`、`task.md`、数据表、数据字典、指标级单位/QC 规则、清洗工作单）；
输出 `/app/output` 的清洗后 CSV、缺失台账、逐格审计、重复处置记录、问题清单、质量报告、规则/字典
解析结果、输入快照、操作日志、变更日志、校验结果与 `result.json`。

**关键判断规则**：缺失七类语义（blank/not_detected/below_lod/sentinel/declared/unparseable/rule），
**不填补、不推断总体统计**；单位只在有因子（规则显式因子或内置同量纲表）时换算，否则标注
`unit_incompatible` 并保留源值；越界/不允许值默认 `flag` 并保留（按规则可 `set_missing`/`cap`/`drop_row`）；
重复按规则/字典主键或整行内容分组，`most_complete`（默认）> 最新日期 > 较后行，丢弃行完整保留在
`dedupe_log.json`；日期日月歧义标注；未映射列保留并告警。

**适用条件**：字典或规则至少提供字段/类型/单位/缺失码之一即可运行（无字典时按表头与样本推断）；
文本表格 CSV/TSV 等。**不适用**：不填补缺失、不做统计建模/假设检验、不解析 xlsx/ods 二进制表格
（需先转 CSV）、不做图表美化与论文写作。

## 好效果

**实际做过的验证（可复跑）**：`scripts/selfcheck.py` → `RESULT: PASS (54/54 checks)`，在自造合成案例
（**非任一正式案例**）上真实跑了完整流程：

- 输入 8 个文件（case/task/dictionary/rules/workorder + 3 张表），3 张表 15 行 → 13 行（丢弃 2 条重复）；
  21 列、95 个单元格、8 个缺失；审计单元格 23（其中单位换算 6）；10 行带 QC 标记；问题 25 条。
- 故障与处置：`water_quality_2023.csv`（UTF-8 BOM、逗号、表头带单位、`"1,234.5"` 千分位、`６.８` 全角、
  `12.5 µg/mL` 值内单位、` W-004 ` 空白、` b ` 大小写、`2023/13/40` 坏日期、`01/04/2023` 日/月歧义、
  `-999` 哨兵、`NA`/`ND`/`<LOD`、pH 15.2 与 nitrate 120 越界、0.03 低于 LOD 0.05、主键 W-001 两行）——
  清洗后：`phosphate 12.5 µg/mL → 12.5 mg/L`（审计 `ug/ml->mg/l`，6 格换算）、`1,234.5 → 1234.5`、
  `６.８ → 6.8`、` b → B`、`01/04/2023 → 2023-04-01`（`date_ambiguous`）、坏日期置缺失
  （`missing_unparseable` + `date_unparseable`）、`-999 → ""`（`missing_sentinel`）、`ND → ""`
  （`missing_not_detected`）、`<LOD → ""`（`below_lod`）、越界值保留并标 `out_of_range`、
  0.03 标 `below_lod`；W-001 重复组按最完整保留 r1、丢弃 r4（差异字段 `turbidity`）。
- `soil_leachate_2024.csv`（GB18030、分号、中文列 `备注` 未映射保留、`-9999` 哨兵、整行重复）——
  `3.0 µg/mL → 3`、`12.0 → 12`（规范化）、`-9999 → ""`（`missing_sentinel`）、S-001 完全重复保留 r1 丢弃 r4。
- `air_quality_2023.csv`（UTF-8 乱码题头 `Âµg/m3`）—— 乱码修复为 `µg/m3` 并对齐 `pm25` 字段，
  `<LOD → ""`、`１５.０ → 15`；`encoding_repaired=true` 与 `mojibake_repaired` 入清单。
- 一致性：`quality_report.md` 的 `QC_COUNTS:`、`quality_report.json.summary`、`result.summary` 与
  校验器从清洗表/台账重算值一致；`validation.json` 24 项检查全 PASS。
- **确定性**：同一输入重跑两次，全部产物（含清洗表、台账、报告）字节一致。
- **12 个负例逐个命中错误码**：填入缺失值 → `E_NO_IMPUTATION`；删一条缺失台账 → `E_NO_IMPUTATION`；
  改一个换算后的值（不更新审计）→ `E_VALUE_TRACEABLE`；改报告 `cells_missing` → `E_QC_MD_COUNTS`；
  删清洗表一行 → `E_TABLE_SHAPE`；删清洗表文件 → `E_TABLE_SHAPE`；改 `case_id` → `E_CASE_ID`；
  删 `result.quality_report` → `E_CONTRACT_MISSING`；改 `issues.total` → `E_ISSUES_COUNTS`；
  改 manifest `rows_dropped` → `E_DEDUPE_ARITHMETIC`；改盘点 sha → `E_INVENTORY_HASH`；
  清空 `result.json` → `E_OUTPUT_MISSING`。
- **边界小案例**（工作目录内，不进示例）：`notes.xlsx` 记为 `binary` 并跳过；chmod 000 的 CSV 记为
  `unreadable`、进 `result.skipped`、校验仍 PASS（不静默、不把跳过写成完成）。

**仍会失败/有限制**：正式固定案例的列名/字典结构/规则写法未见，全部按 `reference/` 的容错规则解析；
角色判断错误可用 `overrides.json` 纠正后重跑。二进制表格（xlsx/ods）不解析；单位换算仅限显式因子与
同量纲单位表（化合物换算到摩尔浓度需分子量，不做）；日月歧义按规则或默认日-月-年解析并标注；
近似重复只按清洗后规范值比较；检索无关。**没有做过的验证**：未在平台固定案例上运行、未做基础 Agent
对照打分（均由平台产生）；本文件不含平台分数；`examples/` 为合成示例。
