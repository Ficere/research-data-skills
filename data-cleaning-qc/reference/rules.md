# 清洗规则（rules）：逐格口径、单位表、缺失语义、去重

本文件是 `cleaning_lib.py` / `common.py` 判断口径的书面版，便于人工复核或换实现对齐。

## 1. 解码与编码修复

- 顺序：UTF-8 BOM → UTF-16 BOM → 含 NUL/控制字符判二进制 → UTF-8 → GB18030 → Big5 → Shift_JIS →
  CP1252/latin-1（标 `lossy`）。
- **乱码修复**（latin-1/cp1252 误解码的 UTF-8）：文本含 `Ã`/`Â`/`â€`/`Âµ`/`Â°` 等标记时，逐行尝试
  `line.encode('latin-1'|'cp1252').decode('utf-8')`，修复后标记减少才采用；记录 `mojibake_repaired`。
- 输出一律 UTF-8（无 BOM）；每表 `encoding` / `encoding_repaired` / `lossy_decode` 进 manifest 与 issue。

## 2. 表格解析与字段映射

- 分隔符：按首个非空行对 `, ; \t |` 的计数取最大；用 `csv.reader` 解析（支持引号内逗号）。
- 完全空行跳过并计数（`empty_rows_skipped`）；行宽度大于表头时忽略多余单元格并记 `extra_cells`。
- 表头：NFKC、去首尾空白、压缩空白；拆括号/后缀单位 `name (unit)`、`name_unit`、`name [unit]`
  → `name` + 原始单位 token（用于换算）。
- 规范字段名：`_norm_key(name)`（NFKC 小写、空白/`-`/`/`→`_`、去非字母数字下划线 CJK、合并 `_`）；
  查字典 `aliases`（规范名 + label + synonyms + 去单位后的同义词）；再试去掉 `_value/_measured/_conc/
  _concentration/_result/_reading/_level/_total/_mean/_avg/_in/_as/_of` 后缀；再匹配字段名本身。
- 未映射列：保留为规范名 `_norm_key(name)`（冲突加 `_2…`），记 `unmapped_column`；
  映射到的列记 `header_normalized`；字典 `required` 字段缺列记 `missing_required_column`。

## 3. 单元格清洗（顺序固定）

1. **缺失判定**（先于数值解析）：
   - 空串 → `missing_blank`；
   - `MISSING_ND`：`nd / n.d. / not detected / 未检出 / non-detect / nondetect` → `missing_not_detected`；
   - `MISSING_LOD`：`<lod / <loq / bdl / below detection / <检出限 / <dl / <mdl`，或 `<` 且含 lod/loq/dl/mdl/检出
     → `below_lod`；
   - 数值哨兵：`sentinel_values`（规则/字典里的数值缺失码 ∪ 默认 `-999/-9999/-999.0/-9999.0/9999/99999/-99999`），
     含小数容差比较 → `missing_sentinel`；
   - 规则/字典 `missing_codes` 中其余项 → `missing_declared`（含 `<` 的归 below_lod，含 nd/未检出的归 not_detected）；
   - 其他空白标记 `— – - -- / na n/a nan null none nil missing 缺失 未测 无 空 unknown …` → `missing_blank`。
   缺失 → 清洗值空、`missing_ledger.csv` 一行、**不填补**。
2. **文本规范化**：NFKC（全角→半角）、NBSP→空格、空白折叠、去首尾空白。
3. **数值字段**（字典 `type=number`，或未声明类型时按样本 ≥60% 可解析为数值推断）：
   - 先尝试 `split_value_unit` 拆出尾部单位（如 `12.5 µg/mL`、`45%`）；
   - `parse_number`：去空格/下划线；`− – —` → `-`；全角数字 NFKC；`1,234.5` → 千分位；
     `1.234,56` → 欧式小数；`1,234`（1–3 位+3 位）→ 千分位；纯一个逗号且非千分位 → 小数逗号；
     科学计数法保留；尾部 `%` 记为数值（单位由列/值单位决定）。
   - 无法解析 → `missing_unparseable`（原值留在台账/issue `non_numeric`，不猜值）。
   - **单位换算**：源单位 = 值内单位 > 表头单位 > 字典/规则单位；目标单位 = 规则 `canonical_units` 或字典 `unit`；
     若不同：先用规则显式 `factor`（`conversion_factors`，from_unit 匹配），否则查内置单位表同量纲换算；
     温度按公式；无因子/量纲不兼容 → 标 `unit_incompatible` 并保留源单位数值（不改数字）。
     成功 → `cell_audit` 行 `action=convert_unit`，`rule="源->目标"`，`detail="factor=…"`。
   - 数值格式：`format_number`（整数去 `.0`，否则 10 位有效数字，`e` 小写）；与原始 strip 文本不同 →
     `normalize_number` 审计（NFKC/千分位/全角/小数位）。
4. **QC 规则**（在规范单位数值上）：
   - 范围 `ranges[field] = {min, max, action}`：越界 → 动作 `action`（规则/`on_violation.range`，默认 `flag`）：
     `flag`=保留并标 `out_of_range` + issue；`set_missing`=置空 + `missing_rule` + 审计；
     `cap`=夹到边界 + 审计；`drop_row`=保留并标（并在 issue 记 `row_flagged_for_drop`）。
   - 允许值 `allowed_values[field] = {values, action}`：归一化小写比较；匹配则写规范写法（`case_normalize`）；
     不匹配 → 默认 `flag`（`not_allowed`）或 `set_missing`。
   - LOD `lod[field] = {value, action}`：数值 `< value` → 默认 `flag_below_lod`（保留数值并标 `below_lod`），
     或按 `action` 置缺失（`below_lod`）。
5. **日期字段**（字典 `type=date`，或字段名含 date/time/日期/时间且未声明类型）：
   - 支持 `YYYY-MM-DD`、`YYYY/M/D`、`YYYY.M.D`、`YYYYMMDD`、带时间、`YYYY年M月D日`、
     `D/M/YYYY` / `M/D/YYYY`（日月均 ≤12 时按规则 `date_format` 或默认日-月-年，并标 `date_ambiguous`）、
     `D-M-YYYY`、`D.M.YYYY`、`%d %b %Y`、`%b %d, %Y`、`YYYY-MM`、Excel 序列号（20000–80000）。
   - 输出 ISO `YYYY-MM-DD`；格式变化 → `normalize_date` 审计；无法解析 → `missing_unparseable`
     + `date_unparseable` issue。
6. **字符串/分类字段**：NFKC + 空白规范化；与原始 strip 文本不同 → `normalize_text` 审计；
   `allowed_values` 匹配时做大小写规范化；不匹配默认标 `not_allowed`。
7. 每个被标注/改变/置缺失的单元格 → `cell_audit.csv` 一行（`action` ∈ `convert_unit / normalize_number /
   normalize_text / normalize_date / case_normalize / flag_out_of_range / flag_below_lod / flag_not_allowed /
   flag_unit_incompatible / flag_date_ambiguous / cap_value / set_missing_rule / set_missing_lod`）；
   每个空单元格 → `missing_ledger.csv` 一行。

## 4. 缺失语义（写进 `missing_ledger.status`）

| status | 含义 | 例子 |
|---|---|---|
| `missing_blank` | 空/空白标记 | `""`, `NA`(未声明时), `—`, `未测` |
| `missing_not_detected` | 未检出 | `ND`, `n.d.`, `未检出` |
| `below_lod` | 低于检出限 | `<LOD`, `BDL`, `<检出限`；数值 `< lod` 且规则要求置缺失 |
| `missing_sentinel` | 数值哨兵 | `-999`, `-9999`, `9999` |
| `missing_declared` | 规则/字典声明的缺失码 | 规则 `missing_codes` 中的 `NA`、`—` |
| `missing_unparseable` | 格式无法解析 | 非数值文本、坏日期；原值在台账 |
| `missing_rule` | QC 规则置缺失 | 越界/不允许值且 `action=set_missing` |

## 5. 重复记录

- 主键：规则 `dedupe.key` / `dedupe_key` / `primary_key` > 字典 `primary_key` 字段 > 首列；
  键值规范化：NFKC、空白折叠、数值规范化、大小写归一并保留显示值。
- 键全空的行不按键分组，只参与"整行内容"重复判定。
- 分组：同键 → 若清洗后整行内容相同（`identical_rows`）保留首行，其余 `duplicate_key_exact`；
  否则按 `keep_rule` 选保留行，其余 `duplicate_key_conflict` 并记录 `differing_fields`：
  - `most_complete`（默认）：非缺失单元格多者胜；平手 → 日期字段最大（较新）；仍平手 → `source_row` 较大（较后出现）；
  - `latest` / `newest`：日期字段最大 > 完整度 > 较后行；
  - `first` / `last`：按出现顺序。
- 键不同但清洗后整行内容完全相同：保留首次出现，其余 `duplicate_content`。
- 被丢弃的行**不进清洗表**，但完整保留在 `dedupe_log.json`（row_id、source_row、原因、差异字段），
  并在 `issues.json` 记 `duplicate_dropped`；其缺失/审计台账行保留但 `row_kept=false`。

## 6. 单位表（内置，同量纲换算）

| 量纲（基准单位） | 可用单位（到基准的因子） |
|---|---|
| mass_conc（mg/L） | ng/L 1e-6, ug/L 1e-3, mg/L 1, g/L 1000, kg/L 1e6, ug/mL 1, ng/mL 1e-3, mg/mL 1000, g/mL 1e6, mg/dL 10, ug/dL 0.01, g/dL 10000, ppm 1, ppb 1e-3, ppt 1e-6, mg/m3 1e-3, ug/m3 1e-6, g/m3 1 |
| mass_ratio（mg/kg） | ng/g 1e-6, ug/kg 1e-3, ug/g 1, mg/kg 1, g/kg 1000, mg/g 1000, kg/kg 1e6, mg/100g 10, g/100g 10000, % 10000, ppm 1, ppb 1e-3, wt% 10000 |
| molar_conc（umol/L） | nmol/L 1e-3, umol/L 1, mmol/L 1000, mol/L 1e6, nM 1e-3, uM 1, mM 1000, M 1e6 |
| length（m） | nm 1e-9, um 1e-6, mm 1e-3, cm 1e-2, m 1, km 1000 |
| area（m2） | mm2 1e-6, cm2 1e-4, m2 1, km2 1e6, ha 1e4 |
| volume（L） | uL 1e-6, mL 1e-3, dL 0.1, L 1, m3 1000 |
| mass（g） | ng 1e-9, ug 1e-6, mg 1e-3, g 1, kg 1000, t 1e6 |
| time（s） | ms 1e-3, s 1, min 60, h 3600, d 86400 |
| pressure（kPa） | Pa 1e-3, kPa 1, MPa 1000, bar 100, atm 101.325, mmHg 0.133322, psi 6.894757 |
| energy（kJ） | J 1e-3, kJ 1, MJ 1000, cal 4.184e-3, kcal 4.184 |
| temp | °C / K / °F 公式换算 |

单位 token 规范化：NFKC、小写、`µ/μ→u`、`⁻¹→-1`、`·` 去掉、空格/下划线归一、`mgL-1→mg/l` 等别名表。
`%` 作为单位时单独量纲 `percent`（不做 0–1 缩放，保持百分数数值）。

## 7. 输出确定性

- 无 wall-clock 时间戳；表按输入路径排序；行按输入顺序；JSON 键顺序固定；重复运行字节一致
  （`selfcheck.py` 的 `determinism:byte_identical` 检查）。
