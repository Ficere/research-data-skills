# 方法说明

## 1. 盘点与角色
`discover_input.py` 记录每个输入文件的路径/大小/mtime/sha256/扩展名；`index_library.py` 抽取
文本并给 `role`：document / admin_note / metadata / alias_table / workorder / task / case_meta。
不把 task.md/case.json 当资料复制；管理/元数据/别名/工作单放 `_admin/`。

## 2. 重复判定（内容优先）
1. **完全重复**：sha256 相同 → 同一物理副本；其余在 `dedupe` 操作中记录 `target` 指向副本，
   并在 `index.json` 的 `aliases` 与 `version_graph` 中列出原路径。
2. **近似重复**：归一化文本 5-gram shingle Jaccard ≥ 0.85 → 同一版本族，但各自保留副本（除非
   另有管理说明），`plan.near_duplicates` 记录相似度。
3. 绝不按文件名判重复；`copy/副本/backup/(1)` 等只是选出"保留哪一份"时的偏好（非证据）。

## 3. 版本族与排序
- 合并依据：管理版本说明（supersedes/replaces/is superseded by）、别名表、shared DOI、
  normalized title、文件名主干（去掉 vN/draft/final/日期/copy）、近似文本。
- 排序：supersedes 边做拓扑（newer→older）；同层按版本标记分（draft<preprint<submitted<
  revised<corrected<updated<accepted<final<proof<published）与 vN 数字、年份/日期、mtime、
  路径字典序。环时按同一键打破并记 `cycle`。
- 当前版 = 排序后第一个非重复成员；旧版放 `_versions/<family_id>/`。
- 管理说明原文保存在 `version_graph.families[].supersedes_evidence`，交接说明引用它。

## 4. 分类与命名
- 若 `rules.categories` 提供：按 keywords/patterns 或 extensions 匹配（顺序优先）。
- 否则默认：protocol→protocols；report/summary→reports；manuscript/paper→manuscripts；
  figure/table/plot→figures；csv/tsv/json/xlsx→data；其余 documents；管理文件 _admin；
  不可读 _unreadable。
- 命名：`rules.naming_template` 优先；否则 `{year}_{author}_{title}_{version}.{ext}`
  （缺年写 `nd`，缺作者取文件名首段字母，版本取 vN/state，旧版无标记写 `old`）；
  `keep_names=true` 或 `rename=false` 时保留原名。
- 目标冲突：加 `__<sha8>` 后缀并记录 `plan.conflicts`；apply 时目标已被不同哈希占用则写
  替代名并标 `conflict_resolved`，不覆盖不删除。

## 5. 落盘与日志
- copy：源哈希 = 计划哈希 → 临时文件 → 改名 → 校验目标哈希；已存在且同哈希 → `skipped_idempotent`。
- 日志每条记录 before/after 哈希与状态；失败写 error，不写 done。
- `index.json` 的 `actual_sha256` 为落盘后实际哈希，`exists` 反映实际文件。

## 6. 检索答复
| 意图 | 触发 | 依据 |
|---|---|---|
| latest_version | latest/newest/current/latest version/最新版/哪一版/最终版… | 版本图 current + 成员顺序 + 管理说明 |
| duplicates | duplicate/identical/same content/重复/副本… | sha256 相同组、近似重复 |
| alias | alias/also known as/renamed/别名/改名… | 别名表、管理说明、dedupe 记录 |
| unreadable | unreadable/corrupt/missing/could not be read/损坏/打不开… | `readable=false` 清单 + 提取状态 |
| content | 其他 | 关键词命中排序（name+title+text），取得分最高的原文段落/行作逐字引文 |

证据规则：quote 必须在源文本中逐字出现（空白/引号/连字符规范化后）；否则用 sha256 相等证据；
都没有则 `not_found` + 原因。多个问题按 `query_id` 输出，不合并、不省略。

## 7. 恢复与重建索引
- `--rebuild-index`：只读现有 `library/` 重建 index/manifest/graph 并报告缺失（不写文件）。
- `--recover`：对每个 copy 目标计算实际哈希并与计划哈希比较：
  - 一致 → intact；
  - 缺失/不一致 → 在 `/input` 中找 source 哈希匹配的副本恢复；否则在库内找同哈希副本恢复；
  - 都没有 → `unrecoverable`（记录 expected/actual），不伪造；
  - 库内未在计划/日志中的文件 → `orphans`（只报告不删除）。
- 恢复后重建索引并写 `recovery_report.json`；`verify_outputs.py` 会检查 recover 报告无 unrecoverable。

## 8. 门禁（verify_outputs.py）
输入全覆盖且每文件恰一操作；copy 目标存在且哈希一致；library 无缺失/孤儿；index/graph 与
实际一致；每个问题有答复且证据可核验；要求的输出文件齐全；result 若存在则 case_id/契约字段
正确。不修改任何文件，只写 `verification.json`。
