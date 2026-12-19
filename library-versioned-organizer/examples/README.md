# 示例（合成，非正式案例）

- `synthetic_case/`：自造的最小资料库输入（task.md、case.json、2 个协议版本 + 管理版本说明、
  一份 CSV 数据及其完全重复的备份、结果摘要、metadata.csv、workorder.md、一份损坏 PDF）。
  `selfcheck.py` 运行时在临时目录生成两个真实 `.docx` 与损坏 PDF，以便验证 DOCX/PDF 抽取与
  不可读处理；提交包不能含二进制，所以这里不包含它们（docx 由 zip+word/document.xml 生成）。
- `example_output/`：在合成输入上跑完整流程后的输出（`case_id=SELF-LIB-01`），包括
  `library_index.json`（契约文件名映射）、`manifest.csv`、`operations_log.json`、
  `version_graph.json`、`search_answers.json`、`recovery_report.json`、`handover.md`、
  `result.json` 等。**这是示例，不是任何正式/隐藏案例的答案。**

复现：

```bash
PYTHONDONTWRITEBYTECODE=1 python3 scripts/selfcheck.py --work /tmp/lib-selfcheck
# → RESULT: PASS (42/42 checks)
```
