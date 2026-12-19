# 质量清单（对照评分维度自查）

评分维度：实际效果 40（完成度 15 / 正确性 15 / 完整性 5 / 可核验性 5）、使用增益 25、
创新增益 15、可靠体验 10、生态贡献 10；GitHub 公开链接 +5。

## 实际效果

- [ ] `/app/output` 下 `inventory.json`、`manifest.csv` 与输入文件一一对应（`n_files` = 输入文件数，
      含不可读/二进制/case/task），没有"静默跳过"。
- [ ] 每个资料项有 `sha256`、`mtime`、`role`；不可读/超大/二进制分别列在 `unreadable/oversize/binary`。
- [ ] 重复判断按内容：`duplicates.exact_groups` 的 sha 与组内文件一致；canonical 规则写在
      `keep_rule`；文件名从不单独作为重复依据。
- [ ] 同名但内容不同的文件没有被合并；改名但内容相同的文件被识别为别名（`aliases.json`）。
- [ ] 版本链唯一当前版本、顺序有 `basis`；管理版本说明的原文行在 `evidence` 里；
      每步有 `diff_from_previous`（增删行/首处变化/相似度）。
- [ ] 元数据每个字段都有 `{value, source, confidence}`；冲突在 `conflicts[]` 两边保留；
      缺失字段在 `missing_fields`，没有被猜出来的值。
- [ ] 每个问题都有 `answer`；`found=true` 的证据片段是原文逐字子串且行号正确；
      `found=false` 时 `evidence=[]` 且 `answer` 明确写没找到。
- [ ] `library/` 是完整的整理副本（current/superseded/aliases/_admin[/recovered]）；
      `operation_log` 每条 copy 的 `sha256_source == sha256_target`；无覆盖。
- [ ] `recovery_plan.json` 列清缺失引用、可恢复候选、需人工确认项、零字节文件。
- [ ] `validation.json` 为 PASS；`result.json.status` 为 `ok` 仅当 PASS。

## 使用增益 / 可核验性

- [ ] 复跑一次得到字节一致的产物（`selfcheck.py` 的 `determinism:byte_identical`；脚本无 wall-clock）。
- [ ] 他人可按 `audit_report.md` 的 `COUNTS:` 行与各 JSON 独立重算（校验器即如此做）。
- [ ] 对比基础 Agent：本 Skill 固定输出盘点/哈希/版本证据/元数据出处/原文证据，而不是只给分类建议；
      题面固定案例的对照由平台运行（本包不伪造对照分数）。
- [ ] 手工修改任一产物（改引文、删 manifest 行、破坏 copy）能被 `verify_outputs.py` 以对应错误码发现。

## 创新增益

- [ ] 内容优先：sha256 + shingle 近似 + 管理版本说明 + 版本号/mtime 的合成排序，而不是"按文件名"。
- [ ] 元数据字段级出处与冲突保留（表 > 题头 > 标题/文件名）。
- [ ] 检索答案逐条原文证据 + 行号，未找到如实标注。
- [ ] 归档操作可复跑：前后哈希、冲突改名、恢复候选仅接受内容一致或唯一同名的文件。
- [ ] 规则与阈值写进 `reference/rules.md`，非黑盒。

## 可靠体验

- [ ] 空输入、无元数据表、无版本说明、无问题文件、无可读文件时脚本不崩溃并如实输出空计数。
- [ ] 文件不可读 → 记 skipped，不静默；二进制 → 只做哈希/重复/版本，不解析正文。
- [ ] `overrides.json` 可纠正角色误判；`discover.py` 的告警写入 `warnings`。
- [ ] 输出目录重跑安全；不修改 `/input`。

## 生态贡献

- [ ] `SKILL.md`：触发条件、不变量、运行契约、Step 0–5 命令、错误码表、异常处理表齐全。
- [ ] `reference/`：输入契约、判定规则、输出契约、质量清单；`templates/`：result 与 overrides 模板。
- [ ] `examples/`：自造合成案例与示例输出（全文本，明确标注为示例，不是正式案例答案）。
- [ ] 依赖只有 Python 3 标准库；脚本路径以 `$SKILL` 为准，无本机绝对路径依赖。

## 提交包

- [ ] 根目录有 `SKILL.md`（有效 name/description frontmatter）、`SUBMISSION.md`（好任务/好作品/好效果）、
      `GITHUB_URL.txt`（第一行公开链接，未登录可打开）。
- [ ] 只有文本文件（≤50 个、单文件 ≤500KB、≤2MB）；无 png/pdf/docx/xlsx/zip/pyc。
- [ ] 示例输出不含主机绝对路径、凭据或 API Key。
- [ ] 未提交预置的正式案例答案；`examples/` 为合成数据。
