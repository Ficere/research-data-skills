#!/usr/bin/env python3
"""Assemble result.json + handover.md and map every output_contract field.

Base artifacts already written by apply_plan / answer_queries / verify_outputs:
index.json, manifest.csv, operations_log.json, version_graph.json,
search_answers.json, recovery_report.json, verification.json.
"""
from __future__ import annotations

import argparse
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import mllib as L  # noqa: E402

DEFAULT_FILES = {
    "index": "index.json", "manifest": "manifest.csv", "operations": "operations_log.json",
    "graph": "version_graph.json", "answers": "search_answers.json",
    "recovery": "recovery_report.json", "verification": "verification.json",
    "plan": "plan.json", "handover": "handover.md", "result": "result.json",
}


def classify(field: str, cand: str) -> str:
    t = (field + " " + cand).lower()
    ext = cand.rsplit(".", 1)[-1].lower() if "." in cand else ""
    if "result" in t:
        return "result"
    if any(k in t for k in ("recover",)):
        return "recovery"
    if any(k in t for k in ("operation", "oplog", "change_log", "changelog", "action_log", "log.")):
        return "operations"
    if any(k in t for k in ("version", "lineage", "family", "families", "graph", "history")):
        return "graph"
    if any(k in t for k in ("search", "answer", "query", "question")):
        return "answers"
    if any(k in t for k in ("manifest", "inventory", "csv", "table")):
        return "manifest"
    if any(k in t for k in ("index", "catalog", "knowledge", "json_tree")):
        return "index"
    if any(k in t for k in ("handover", "readme", "report", "summary", "doc")):
        return "handover"
    if any(k in t for k in ("plan",)):
        return "plan"
    if any(k in t for k in ("verify", "verification", "qa", "check")):
        return "verification"
    if ext == "csv":
        return "manifest"
    if ext == "md":
        return "handover"
    return "index"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="/input")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--output", default="/app/output")
    a = ap.parse_args()
    inp, work, out = Path(a.input), Path(a.work), Path(a.output)
    out.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    info = L.read_json(work / "case_info.json", {}) or {}
    lib = L.read_json(work / "library.json", {}) or {}
    plan = L.read_json(work / "plan.json", {}) or {}
    index = L.read_json(out / "index.json", {}) or {}
    graph = L.read_json(out / "version_graph.json", {}) or {}
    log = L.read_json(out / "operations_log.json", {}) or {}
    answers = L.read_json(out / "search_answers.json", {}) or {}
    recovery = L.read_json(out / "recovery_report.json", {}) or {}
    verification = L.read_json(out / "verification.json", {}) or {}
    case_id = info.get("case_id") or "unknown-case"
    status = "ok" if verification.get("ok") else "partial"
    notes = []
    if not verification.get("ok"):
        notes.append("verification.json 未通过：结果标记为 partial，见 verification.json 错误列表")
    if not lib.get("records"):
        notes.append("library.json 为空：未索引任何输入文件")
    # copy plan.json into output for handover (text, small)
    if (work / "plan.json").is_file():
        shutil.copyfile(work / "plan.json", out / "plan.json")
    # ------------------------------------------------------------ handover.md
    entries = index.get("entries") or []
    lines = ["# 科研资料库交接说明（handover）", "",
             f"- **Case**：`{case_id}`  ",
             f"- **状态**：`{status}`  ",
             f"- **生成时间（UTC）**：{now}  ",
             f"- **输入**：{len(lib.get('records') or [])} 个文件（唯一 sha256 {len({r['sha256'] for r in lib.get('records') or []})} 个）→ "
             f"库内 {len(entries)} 个文件；版本族 {len(graph.get('families') or [])} 个；"
             f"问题 {answers.get('n_questions', 0)} 个（已答 {answers.get('n_answered', 0)} 个）  ",
             f"- **校验**：{'PASS' if verification.get('ok') else 'FAIL'}"
             f"（checks {sum(1 for c in verification.get('checks') or [] if c.get('ok'))}/{len(verification.get('checks') or [])}，"
             f"errors {len(verification.get('errors') or [])}）", "",
             "## 1. 输入与工作单", ""]
    if info.get("workorder"):
        wo = info["workorder"]
        lines.append("```\n" + (wo if isinstance(wo, str) else str(wo))[:1500] + "\n```")
    lines.append("")
    if info.get("task_md"):
        lines.append("**task.md 摘要**：\n")
        lines.append("> " + " ".join(info["task_md"].split())[:700] + "\n")
    lines += ["## 2. 目录结构", "",
              "- `library/<category>/`：当前版本（canonical 文件名）",
              "- `library/<category>/_versions/<family_id>/`：被替代的旧版本（保留以便追溯）",
              "- `library/_admin/`：管理版本说明、元数据表、别名表、工作单",
              "- `library/_unreadable/`：无法抽取文本的文件（原样保留）",
              "- `index.json` / `manifest.csv`：文件清单+元数据+来源；`version_graph.json`：版本链",
              "- `operations_log.json`：逐条操作（前后哈希/状态）；`recovery_report.json`：恢复记录", "",
              "## 3. 文件清单", "",
              "| library_path | 类别 | 版本族 | 角色 | 标题 | 年份 | sha8 | 原路径 |",
              "|---|---|---|---|---|---|---|---|"]
    for e in entries:
        lines.append("| `" + "` | `".join(str(x or "") for x in (
            e["library_path"], e["category"], e["family_id"], e["version_role"], e["title"],
            e["year"], e["sha256"][:8], e["source_path"])) + "` |")
    lines += ["", "## 4. 版本关系", ""]
    for fam in graph.get("families") or []:
        cur = next((m for m in fam["members"] if m["is_current"]), None)
        lines.append(f"- **{fam['family_id']}**：当前 `{cur['name'] if cur else ''}` → `{fam.get('current_library_path', '')}`；"
                     f"顺序 {fam.get('order_newest_to_oldest')}")
        for m in fam["members"]:
            role = m["version_role"]
            extra = f"，重复于 {m['duplicate_of']}" if m.get("duplicate_of") else ""
            lines.append(f"  - `{m['name']}`（{role}{extra}，sha `{m['sha256'][:8]}`）"
                         + (f" → `{m['library_path']}`" if m.get("library_path") else "（未单独复制，记录为别名）"))
        for s in fam.get("supersedes_evidence") or []:
            lines.append(f"  - 依据：{s.get('evidence', '')[:200]}")
    lines += ["", "## 5. 重复与别名", ""]
    dups = [e for e in entries if e.get("aliases")]
    if dups:
        for e in dups:
            lines.append(f"- `{e['library_path']}`（{e['source_path']}）的相同内容别名：" +
                         "; ".join(a["input_path"] for a in e["aliases"]))
    else:
        lines.append("- 未发现 sha256 完全相同的重复文件。")
    near = plan.get("near_duplicates") or []
    if near:
        lines.append("- 近似重复（文本相似，保留各自副本）：" +
                     "; ".join(f"{x['a']}~{x['b']} (J={x['jaccard']})" for x in near[:10]))
    lines += ["", "## 6. 操作日志摘要", "",
              f"- {log.get('summary', {})}"]
    for e in (log.get("operations") or []):
        if e["action"] == "dedupe" or e["status"] in ("failed", "conflict_resolved"):
            lines.append(f"- {e['op_id']} {e['action']}/{e['status']}: {e['source']} → {e['target']}（{e['reason'] or e.get('error', '')}）")
    failed = [e for e in (log.get("operations") or []) if e["status"] == "failed"]
    if failed:
        lines.append(f"- **失败操作**：{len(failed)} 条（见 operations_log.json，未写成完成）")
    lines += ["", "## 7. 检索问题答复", ""]
    for x in answers.get("answers") or []:
        lines.append(f"- **{x['query_id']}** {x['question']} → [{x['status']}] {x['answer'][:300]}")
    lines += ["", "## 8. 恢复与重建索引", "",
              "```bash",
              "python3 scripts/apply_plan.py --input /input --work /app/work --output /app/output --rebuild-index   # 仅重建索引并报告缺失",
              "python3 scripts/apply_plan.py --input /input --work /app/work --output /app/output --recover         # 按操作日志校验哈希并恢复缺失/损坏文件",
              "python3 scripts/verify_outputs.py --input /input --work /app/work --output /app/output            # 只读复核（门禁）",
              "```",
              f"- 当前恢复报告：mode={recovery.get('mode')} status={recovery.get('status')} "
              f"checked={recovery.get('checked', 0)} intact={recovery.get('intact', 0)} "
              f"restored={recovery.get('restored', 0)} unrecoverable={recovery.get('unrecoverable', 0)}", "",
              "## 9. 边界与限制", "",
              "- 只对 `/input` 下的文件做副本整理，不修改/删除原文件；未完成或失败的操作在日志中标明，不写成完成。",
              "- 元数据字段来自输入的元数据表/文件名/正文启发式；每个字段可在 index.json 中回查来源（source_path）。",
              "- 版本顺序依据：管理版本说明 > 版本标记/日期 > 修改时间；冲突与循环在 plan.json 的 notes/conflicts 中记录。",
              "- 文本抽取失败（扫描件/二进制/损坏）的文件保留原样并在 `_unreadable/` 与 `verification.json` 中标出。",
              "- 不联网；不做文献语义综述；检索答复只依据库内文本与哈希，找不到就写 not_found。", ""]
    handover = "\n".join(lines) + "\n"
    L.write_text(out / "handover.md", handover)
    # --------------------------------------------------------- contract mapping
    contract_outputs = {}
    for e in info.get("contract_fields") or []:
        field = str(e.get("field") or "")
        cands = list(e.get("candidate_files") or [])
        cand = cands[0] if cands else ""
        kind = classify(field, cand or field)
        if kind == "result":
            contract_outputs[field] = "result.json"
            continue
        src_name = DEFAULT_FILES.get(kind, "handover.md")
        src = out / src_name
        if not src.is_file():
            src = work / src_name
        if not src.is_file():
            src = out / "handover.md"
            src_name = "handover.md"
        fname = cand if cand and cand.lower() != "result.json" else src_name
        if fname != src.name:
            shutil.copyfile(src, out / fname)
        contract_outputs[field] = fname
    summary = {
        "input_files": len(lib.get("records") or []),
        "unique_input_sha": len({r["sha256"] for r in lib.get("records") or []}),
        "library_files": len(entries),
        "families": len(graph.get("families") or []),
        "multi_version_families": sum(1 for f in graph.get("families") or [] if len(f.get("members") or []) > 1),
        "duplicates": sum(1 for e in entries if e.get("aliases")),
        "operations": log.get("summary", {}),
        "recovery": {"mode": recovery.get("mode"), "status": recovery.get("status"),
                     "restored": recovery.get("restored", 0), "unrecoverable": recovery.get("unrecoverable", 0)},
        "questions": answers.get("n_questions", 0), "answered": answers.get("n_answered", 0),
        "verification": {"ok": bool(verification.get("ok")),
                         "errors": len(verification.get("errors") or []),
                         "warnings": len(verification.get("warnings") or [])},
    }
    result = {
        "case_id": case_id, "status": status, "skill": "research-materials-versioned-library",
        "generated_at": now,
        "summary": summary,
        "outputs": contract_outputs,
        "files": sorted({p.name for p in out.iterdir() if p.is_file()} | {"result.json"}),
        "library_root": "library/",
        "index_file": "index.json", "manifest_file": "manifest.csv",
        "operations_log": "operations_log.json", "version_graph": "version_graph.json",
        "search_answers": "search_answers.json", "recovery_report": "recovery_report.json",
        "verification_file": "verification.json",
        "families": [{"family_id": f["family_id"], "current": f["current"],
                      "current_library_path": f.get("current_library_path", ""),
                      "members": [{"file_id": m["file_id"], "name": m["name"], "version_role": m["version_role"],
                                   "sha256": m["sha256"], "library_path": m.get("library_path", "")}
                                  for m in f.get("members", [])]} for f in graph.get("families") or []],
        "answers": [{"query_id": x["query_id"], "question": x["question"], "intent": x["intent"],
                     "status": x["status"], "answer": x["answer"],
                     "evidence_count": len(x.get("evidence") or [])} for x in answers.get("answers") or []],
        "recovery": recovery,
        "verification": verification,
        "limitations": ["只读 /input 的副本整理；未修改原文件",
                        "元数据含启发式抽取（标题/年份），无元数据表时可能不准，可在 index.json 回溯来源",
                        "文本抽取失败的文件保留在 _unreadable/ 并标注，不参与内容型回答",
                        "版本顺序在无管理说明时退化为版本标记/日期/mtime，循环/冲突已记录",
                        "不联网；只回答库内可定位的问题"],
        "changes": [{"step": "discover", "what": "盘点输入+解析 case.json/workorder/契约"},
                    {"step": "index", "what": "哈希/抽取/元数据/别名/版本说明"},
                    {"step": "plan", "what": "重复/版本族/命名/目标路径计划"},
                    {"step": "apply", "what": "副本落盘+前后哈希日志+索引/版本图"},
                    {"step": "answer", "what": "按问题检索并逐字/哈希给证据"},
                    {"step": "verify+assemble", "what": "只读门禁与 result.json/交接说明"}],
        "run": {"work_dir": str(work), "input": str(inp)},
    }
    for field, fname in contract_outputs.items():
        if field:
            result[field] = fname
    L.write_json(out / "result.json", result)
    gate = []
    for field, fname in contract_outputs.items():
        p = out / fname
        if not p.is_file() or p.stat().st_size == 0:
            gate.append(f"contract output missing/empty: {field} -> {fname}")
    for fn in ("index.json", "manifest.csv", "operations_log.json", "version_graph.json",
               "search_answers.json", "recovery_report.json", "handover.md", "result.json"):
        if not (out / fn).is_file():
            gate.append(f"missing deliverable: {fn}")
    L.write_json(out / "run_gate.json", {"ok": not gate, "errors": gate, "status_notes": notes,
                                         "outputs": contract_outputs,
                                         "files": sorted(p.name for p in out.iterdir() if p.is_file())})
    print("STATUS:", status)
    print("SUMMARY:", {k: summary[k] for k in ("input_files", "unique_input_sha", "library_files", "families", "questions", "answered")})
    print("CONTRACT:", contract_outputs or "(none; defaults written)")
    print("FILES:", sorted(p.name for p in out.iterdir() if p.is_file()))
    for e in gate:
        print("GATE_ERROR:", e)
    for e in notes:
        print("STATUS_NOTE:", e)
    print("RESULT:", "PASS" if not gate else "FAIL")
    return 0 if not gate else 1


if __name__ == "__main__":
    raise SystemExit(main())
