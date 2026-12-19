# 质量检查清单（交付前逐项）

## 盘点与规划
- [ ] `discover_input.py` 识别 case_id、questions、workorder、rules、output_contract
- [ ] 每个输入文件在 `plan.operations` 中恰有一条（copy / dedupe / skip）
- [ ] 不可读/损坏文件已标记并进 `_unreadable/`，未按内容作答
- [ ] 重复按 sha256 判定；近似重复有相似度记录；未按文件名猜重复
- [ ] 版本链有依据（管理版本说明 > 版本标记 > 日期/mtime）；循环/冲突已记录
- [ ] 分类/命名符合 case 规则（若有），否则默认规则可解释
- [ ] 目标路径都在 `library/` 内，无 `..`/绝对路径

## 落盘与索引
- [ ] 每条 copy 的 after_hash == 输入哈希；无失败操作（或失败已写明）
- [ ] `index.json` 的库内文件数与 `library/` 实际文件数一致
- [ ] `manifest.csv` 与 index 一致；`version_graph.json` 每个族有 current 与顺序
- [ ] 重复只保留一个物理副本，其余在 aliases/dedupe 中可追溯
- [ ] 管理/元数据/别名/工作单在 `_admin/`；task.md/case.json 只 skip

## 检索答复
- [ ] 每个问题都有 `query_id` 对应条目（answered 或 not_found+原因）
- [ ] latest_version 答复给出当前版文件与库内路径，并引用版本关系依据
- [ ] duplicates/alias 答复基于 sha256 相同组/别名记录
- [ ] unreadable 答复列出不可读文件并说明未按其内容作答
- [ ] content 答复的证据是原文逐字 quote + 行号
- [ ] 证据要么 quote 逐字、要么 sha256 相等、要么 note；不编造

## 恢复与门禁
- [ ] 报告要求恢复时：`--recover` 输出 checked/intact/restored/unrecoverable 与 actions
- [ ] 无法恢复的项标 unrecoverable，不伪造
- [ ] `--rebuild-index` 能重建且报告缺失
- [ ] `verify_outputs.py` → `RESULT: PASS`
- [ ] `result.json` 含 case_id、status、全部契约字段；契约文件非空
- [ ] `handover.md` 含目录、清单、版本链依据、重复/别名、答复、恢复方法、限制
- [ ] 未写假完成；未修改 `/input`；未生成预置答案
