# SUBMISSION — 科研资料管理：整理文件，也保留版本关系

## 好任务

**真实问题**：科研资料散在文件夹、云盘和个人工具里——命名不统一、`copy`/`备份`/`最终版`混在
一起、同一份文件改过名就出现多份、谁替代了谁只写在某个人的"管理说明"里、元数据靠印象、
检索问题（"最新版是哪份""哪些重复""这个文件改过名吗""哪些打不开"）难以给出可核对的答案。
现有做法常见失败是：只给分类建议不落库；移动文件不留哈希/日志；同名覆盖导致版本链断裂；
对损坏/不可读文件静默跳过却写"已完成"；答案靠"看起来像"而不是原文或哈希。本 Skill 面向的是
**给定一批真实文件（文档、别名表、管理版本说明、元数据表、检索问题、工作单/恢复要求）**，
交付一份可交接、可复跑、可恢复的资料库。

**为什么值得做**：资料库交接必须满足三点——目录/清单与输入一一对应；重复与版本按内容判定
且有依据（管理说明优先）；整个过程他人可按日志复跑核对、缺/损坏可按哈希恢复。平台用 3 个
固定案例、基础 Agent vs Skill Agent（每条件 3 次重复）评效果、增益、创新、体验、生态；本
Skill 把"盘点 → 哈希/内容判重 → 管理说明重建版本链 → 带出处元数据 → 分类命名副本落盘 →
日志/索引/版本图 → 证据化检索 → 恢复/重建索引 → 只读门禁"固化为可重复流水线。

**边界**：不改写/删除输入文件；不联网、不做文献语义综述；元数据是带出处的启发式抽取；
未恢复/不可读/失败项如实标注。不处理纯文件夹权限审计（只记录可读性）。

## 好作品

**入口**：`SKILL.md`（合法 `name`/`description` frontmatter；触发条件、不变量、运行契约、
Step 0–8 可复制命令、版本/分类/命名规则、异常处理、限制、自检）。

**文件清单**（文本文件，无二进制；≤50 文件/≤500KB 单文件/≤2MB）：

| 路径 | 作用 |
|---|---|
| `SKILL.md` | 主流程、不变量、规则、异常处理、限制 |
| `scripts/probe_env.py` | 探测 PDF/DOCX 抽取路线 |
| `scripts/discover_input.py` | 盘点 `/input`（sha256/size/mtime/ext）、解析 case.json（问题/工作单/规则/元数据/别名/版本说明/契约） |
| `scripts/index_library.py` | 每文件：角色、抽取文本（PDF/DOCX/TXT/MD/CSV/JSON/HTML）、标题/年份/作者/DOI、别名、管理说明中的 supersedes/alias 关系、版本标记、文本块 |
| `scripts/plan_organization.py` | 内容判重（sha256 + shingle Jaccard）、版本族与排序（管理说明优先、拓扑+版本标记+日期/mtime）、分类/命名、目标路径、冲突 |
| `scripts/apply_plan.py` | 副本落盘 + 前后哈希日志 + index/manifest/version_graph；`--recover` 按哈希恢复；`--rebuild-index` 重建索引 |
| `scripts/answer_queries.py` | 意图路由（最新版/重复/别名/不可读/内容检索）+ 逐字引文/行号或 sha256 证据；not_found 写原因 |
| `scripts/assemble_outputs.py` | `handover.md` + `result.json` + 契约字段映射 |
| `scripts/verify_outputs.py` | 只读门禁：输入全覆盖/目标哈希/无缺失无孤儿/index 与图一致/答复与证据可核验/恢复无 unrecoverable |
| `scripts/mllib.py` | 哈希、JSON、文本规范化/引文匹配/行号、shingle/Jaccard、PDF/DOCX/文本抽取 |
| `scripts/selfcheck.py` | 合成 11 文件资料库端到端自检（42 项，含恢复与负例） |
| `reference/schemas.md` / `method.md` / `quality_checklist.md` | 输入输出契约、方法规则、交付清单 |
| `templates/*.json` | plan 与 case 规则模板 |
| `examples/` | 合成输入与示例输出（明确标注示例，非正式案例答案） |

**关键设计**：

1. **内容优先、可追溯**：sha256 相同才判完全重复；近似重复用 5-gram shingle Jaccard（≥0.85）；
   版本关系来自管理说明（supersedes/replaces/alias 句式，扫正文和 case）、别名表、DOI/标题/
   文件名主干、近似文本；顺序=拓扑+版本标记+日期/mtime；依据写入 `version_graph` 与交接说明。
2. **副本落盘 + 操作留痕**：只写 `/app/output/library/`，源文件不动；每条 copy 校验前后哈希，
   状态区分 done / skipped_idempotent / conflict_resolved / failed；同名不同内容加 `__<sha8>`
   不覆盖；失败操作不写成完成。
3. **索引/清单/版本图同源**：`index.json`/`manifest.csv`/`version_graph.json` 都由落盘后的实际
   文件重新计算 `actual_sha256` 与 `exists`；alias 记录相同 sha 的其他输入路径。
4. **证据化检索**：latest_version → 版本图当前版+管理说明依据；duplicates/alias → sha256 组；
   unreadable → `readable=false` 清单；内容 → 关键词命中排序+原文段落逐字引文+行号；
   找不到 → `not_found` + 原因。
5. **真实恢复/重建索引**：`--recover` 对每个目标比较哈希，缺失/损坏从 `/input` 或库内同哈希
   副本恢复，找不到标 `unrecoverable`；孤儿文件只报告不删除；`--rebuild-index` 只读重建并报告缺失。
6. **只读门禁**：`verify_outputs.py` 不修改文件，逐项检查输入覆盖/哈希/孤儿/索引一致/答复证据/
   恢复结果；`result.json` 的 status 与门禁一致（失败=partial）。
7. **输入形态不固定也能走**：questions/queries/search_requests 任意形态归一；output_contract
   为 dict/list/string；元数据来自 case 或 metadata*.csv/json；有 case 规则时按规则分类/命名。

**最小调用**（合成示例见 `examples/`）：

```bash
SKILL=/skills/weekly-skill; W=/app/work; O=/app/output; I=/input
mkdir -p "$W" "$O"
python3 "$SKILL/scripts/probe_env.py" --work "$W"
python3 "$SKILL/scripts/discover_input.py" --input "$I" --work "$W"
python3 "$SKILL/scripts/index_library.py" --input "$I" --work "$W"
python3 "$SKILL/scripts/plan_organization.py" --work "$W"
python3 "$SKILL/scripts/apply_plan.py" --input "$I" --work "$W" --output "$O"
python3 "$SKILL/scripts/answer_queries.py" --work "$W" --output "$O"
python3 "$SKILL/scripts/assemble_outputs.py" --input "$I" --work "$W" --output "$O"
python3 "$SKILL/scripts/verify_outputs.py" --input "$I" --work "$W" --output "$O"
# 需要恢复/重建索引时：
python3 "$SKILL/scripts/apply_plan.py" --input "$I" --work "$W" --output "$O" --recover
python3 "$SKILL/scripts/apply_plan.py" --input "$I" --work "$W" --output "$O" --rebuild-index
```

**适用条件**：输入是文件型资料库（任何常见格式）且输出要求清单/索引/版本/检索/恢复中的
若干；若资料库超大（数百文件）文本抽取耗时，可先索引元数据/按问题裁剪——但覆盖门禁仍要求
每个输入有交代。若 case 指定了非默认目录结构/命名规则，优先按 `organization_rules` 执行。

## 好效果

**本地真实执行证据**（合成自备案例 `SELF-LIB-01`，**不涉及任何隐藏/正式案例**）：

```bash
cd <skill-dir>
PYTHONDONTWRITEBYTECODE=1 python3 scripts/selfcheck.py --work work
# → RESULT: PASS (42/42 checks)
```

合成输入：11 个文件——`task.md`、`case.json`（5 个问题、工作单、分类规则、版本说明、别名、
元数据、契约）、两个真实 `.docx` 协议版本（v1/v2，含 "magnetic beads"）、管理版本说明
（v2 supersedes v1；backup 是 data 的别名）、`pilot_data.csv` 与其完全重复的
`pilot_data_backup.csv`、结果摘要、损坏 PDF、`metadata.csv`、`workorder.md`。自检覆盖：

- **索引**：11 个输入全部索引；DOCX 用内置 zip+document.xml 抽取；损坏 PDF 标 `readable=false`；
  管理说明中的 supersedes 边被识别；元数据来自 `metadata.csv` + case。
- **规划**：`pilot_data_backup.csv` 判为 dedupe（sha256 相同）；v2 为当前版、v1 为旧版且
  `_versions/` 保留；管理说明依据进入 `version_graph`；分类/命名（protocols/data/reports/
  _unreadable/_admin）与 canonical 文件名符合规则；task.md/case.json 只 skip。
- **落盘**：8 次 copy（done）+ 1 次 dedupe + 2 次 skip；`index.json` 8 个库内文件且含重复的
  aliases；`manifest.csv` 与 `operations_log.json` 齐备。
- **检索**：Q1 最新版→v2（带库内路径与版本依据）；Q2 重复→pilot_data_backup.csv；
  Q3 别名→backup→canonical；Q4 内容检索命中协议原文 "magnetic beads"；Q5 不可读→
  corrupt_scan.pdf；证据均为逐字引文（行号）或 sha256。
- **恢复**：拷一份输出后删除 v2、篡改 results_summary → `--recover` 恢复 2 个文件（哈希与
  输入一致），恢复后 `verify_outputs.py` PASS；再模拟"目标缺失且 /input 源也缺失"→ 标
  `unrecoverable` 且退出码非 0，不伪造。
- **负例（均被门禁拒绝）**：篡改库内文件（COPY_TARGET/INDEX_HASH）、放入孤儿文件
  （NO_ORPHAN_FILES）、在答复中伪造引文（EVIDENCE_QUOTE）、漏掉一个问题（ANSWER_Q）。
- **确定性**：同输入重复运行结果一致（除时间戳）。

**尚未验证 / 限制（如实说明）**：

- 未在平台 3 个固定隐藏案例上运行，**没有平台分数**；本报告不含 benchmark 分数；
- 未做本地"基础 Agent vs Skill Agent"对照——由平台在固定案例 × 3 次重复产生；
- 隐藏案例的规则/命名/问题形态未知：`organization_rules` 无规则时走默认启发式；问题意图按
  中英文关键词路由，复杂/多跳问题会落到内容检索（关键词）或 not_found；
- 元数据（标题/年份/作者/DOI）是启发式，能回溯来源但不能保证与人工元数据一致（case 给
  元数据表时优先）；
- PDF 复杂版式/表格抽取可能丢结构；DOCX 表格按段落粗略抽取；
- 恢复只覆盖计划/日志记录的目标，人为改名/移出的文件作为 orphan 报告，不自动归类。
