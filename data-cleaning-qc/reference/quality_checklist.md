# 质量清单（对照评分维度自查）

评分维度：实际效果 40（完成度 15 / 正确性 15 / 完整性 5 / 可核验性 5）、使用增益 25、
创新增益 15、可靠体验 10、生态贡献 10；GitHub 公开链接 +5。

## 实际效果

- [ ] 已读 `data_dictionary.*`、指标级 `*rules*`、`workorder` 与 `case.json`；字段按字典别名映射，
      未映射列保留并告警，required 缺列有 issue。
- [ ] 编码故障被识别：BOM/GB18030/乱码题头/分隔符/全角数字/千分位；每表 `encoding` 与
      `encoding_repaired` 记录在 manifest。
- [ ] 缺失按语义分类（blank / not_detected / below_lod / sentinel / declared / unparseable / rule），
      每个缺失单元格在 `missing_ledger.csv` 有一行；**没有任何缺失被填补**。
- [ ] `result.no_imputation = true`；没有推断总体统计量（均值/中位数/回归补值、总体参数估计）。
- [ ] 单位换算只在有因子时发生：`cell_audit` 的 `convert_unit` 行写明 `from->to` 与 factor；
      无因子/不兼容标注 `unit_incompatible` 且保留源单位数值。
- [ ] 越界/不允许值/LOD 按规则动作处置并留下 `issues.json` 与行 `qc_flags`。
- [ ] 重复按真实主键或整行内容判定；每组写明保留行、丢弃行、原因与差异字段；
      `rows_out = rows_in − rows_dropped`。
- [ ] 清洗表 `cleaned_tables/*.csv` 为 UTF-8，列 = row_id + 规范列 + qc_flags + source_row；
      每个空单元格 = 一条缺失台账；每个改动/标注单元格 = 一条审计。
- [ ] 质量报告数字与结果表一致：`quality_report.md` 的 `QC_COUNTS:`、`quality_report.json.summary`、
      `result.summary` 与校验器重算值一致。
- [ ] `validation.json` 为 PASS；`result.status` 仅在此情况下为 `ok`。

## 使用增益 / 可核验性

- [ ] 同输入重跑输出字节一致（`determinism:byte_identical`；无 wall-clock 时间戳）。
- [ ] 他人可只凭 `/app/output` 逐格复算：从原始表 + 台账 → 清洗表；从清洗表 + 台账 → 报告数字。
- [ ] 手工填一个缺失值 → `E_NO_IMPUTATION`；改一个换算值 → `E_VALUE_TRACEABLE`；
      改报告数字 → `E_QC_MD_COUNTS`；删一行 → `E_TABLE_SHAPE`（`selfcheck.py` 负例）。
- [ ] 相比基础 Agent：固定输出缺失语义分类、逐格审计、单位换算因子、去重依据与报告自检；
      平台对照由平台运行（本包不伪造对照分数）。

## 创新增益

- [ ] 字典驱动的字段/单位/范围/允许值/缺失码/主键规则，指标级 QC 与工作单提示合并。
- [ ] 缺失语义化（未检出 ≠ 0、低于检出限、哨兵、无法解析、规则置缺失分开计数）。
- [ ] 逐格三表（清洗表 / 缺失台账 / 审计台账）+ 报告自检（校验器从数据重算）。
- [ ] 单位换算矩阵与可逆去重（丢弃行进 dedupe_log，不删除）。
- [ ] 多格式容错：JSON/CSV/TSV/Markdown/YAML-ish 的字典与规则、多种单位/日期写法。

## 可靠体验

- [ ] 空表、全列缺失、非数值文本、坏日期、乱码、单位不明、主键冲突、重复运行都有明确处置。
- [ ] 二进制表格/不可读文件被记录为 skipped，不静默、不写成"已清洗"。
- [ ] `overrides.json` 可纠正角色误判；`discover.py` 告警进 `inventory.warnings`。
- [ ] 重跑安全；不清空用户目录；不修改 `/input`。

## 生态贡献

- [ ] `SKILL.md`：触发条件、不变量、运行契约、Step 0–5 命令、错误码表、异常处理表、局限。
- [ ] `reference/`：输入契约、清洗规则（单位表/缺失语义/去重）、输出契约、质量清单。
- [ ] `templates/`：result / overrides 模板；`examples/`：自造合成案例与示例输出（全文本，标注示例）。
- [ ] 仅依赖 Python 3 标准库；脚本路径以 `$SKILL` 为准。

## 提交包

- [ ] 根目录有 `SKILL.md`（有效 frontmatter）、`SUBMISSION.md`（好任务/好作品/好效果）、
      `GITHUB_URL.txt`（第一行公开链接，未登录可打开）。
- [ ] 只有文本文件（≤50 个、单文件 ≤500KB、≤2MB）；无 png/pdf/docx/xlsx/zip/pyc。
- [ ] 示例输出不含主机绝对路径、凭据或 API Key。
- [ ] 未提交预置的正式案例答案；`examples/` 为合成数据。
