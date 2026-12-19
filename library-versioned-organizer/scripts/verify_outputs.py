#!/usr/bin/env python3
"""Read-only verification of the library deliverables (gate).

Checks:
  - every input file is accounted for in plan (copy/dedupe/skip) exactly once
  - every copy op has a target in the library whose sha256 equals the input's
  - no target escapes the output dir; no unexpected/missing library files
  - index/manifest/version_graph agree with actual files and hashes
  - every query has an answer; every evidence quote is verbatim in the cited
    source text and every evidence sha256 exists; nothing is fabricated
  - recovery_report.json (if run) has no unrecoverable items

Writes <output>/verification.json; exit 1 on error. Never modifies outputs.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import mllib as L  # noqa: E402


class Gate:
    def __init__(self):
        self.errors, self.warnings, self.checks = [], [], []

    def check(self, code, ok, msg=""):
        self.checks.append({"code": code, "ok": bool(ok), "message": "" if ok else msg})
        if not ok:
            self.errors.append({"code": code, "message": msg})
        return ok

    def warn(self, code, msg):
        self.warnings.append({"code": code, "message": msg})


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="/input")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--output", default="/app/output")
    a = ap.parse_args()
    inp, work, out = Path(a.input), Path(a.work), Path(a.output)
    g = Gate()
    manifest = L.read_json(work / "input_manifest.json", {}) or {}
    in_files = manifest.get("files") or []
    plan = L.read_json(work / "plan.json", {}) or {}
    lib = L.read_json(work / "library.json", {}) or {}
    index = L.read_json(out / "index.json", {}) or {}
    graph = L.read_json(out / "version_graph.json", {}) or {}
    log = L.read_json(out / "operations_log.json", {}) or {}
    answers = L.read_json(out / "search_answers.json", {}) or {}
    recovery = L.read_json(out / "recovery_report.json", {}) or {}
    recs = {r["file_id"]: r for r in (lib.get("records") or [])}
    in_paths = {f["path"]: f for f in in_files}
    ops = plan.get("operations") or []
    # 1. every input accounted exactly once
    op_by_src = {}
    for op in ops:
        op_by_src.setdefault(op.get("source"), []).append(op)
    missing = sorted(set(in_paths) - set(op_by_src))
    g.check("PLAN_ACCOUNTING", not missing, f"inputs not present in plan.operations: {missing}")
    dup = sorted(k for k, v in op_by_src.items() if len(v) > 1)
    g.check("PLAN_SINGLE_OP", not dup, f"inputs with more than one plan operation: {dup}")
    g.check("ALL_INPUTS_INDEXED", set(in_paths) == {r.get("path") for r in recs.values()},
            "library.json records do not match input_manifest paths")
    # 2. every copy target exists with right hash; no path escape
    for op in ops:
        if op.get("action") != "copy":
            continue
        t = str(op.get("target") or "")
        if t.startswith("/") or ".." in t.split("/"):
            g.check("PATH_SAFE_" + op["op_id"], False, f"unsafe target {t}")
            continue
        dest = out / t
        ok = dest.is_file() and L.sha256_file(dest) == op.get("sha256")
        g.check("COPY_TARGET_" + op["op_id"], ok, f"target missing/hash mismatch: {t} (source {op.get('source')})")
    # 3. library files vs plan targets
    lib_root = out / "library"
    expected = {op["target"] for op in ops if op.get("action") == "copy"}
    actual = {p.relative_to(out).as_posix() for p in lib_root.rglob("*") if p.is_file()} if lib_root.is_dir() else set()
    extra = sorted(actual - expected)
    lost = sorted(expected - actual)
    g.check("NO_MISSING_FILES", not lost, f"planned targets missing from output/library: {lost}")
    g.check("NO_ORPHAN_FILES", not extra, f"unexpected files under output/library: {extra}")
    # 4. index/manifest/graph consistency
    entries = index.get("entries") or []
    g.check("INDEX_PRESENT", bool(entries), "index.json has no entries")
    for e in entries:
        dest = out / e.get("library_path", "")
        ok = dest.is_file() and L.sha256_file(dest) == e.get("sha256") and e.get("exists")
        g.check("INDEX_HASH_" + e.get("file_id", "?"), ok, f"index hash/exists mismatch for {e.get('file_id')} {e.get('library_path')}")
    g.check("MANIFEST_PRESENT", (out / "manifest.csv").is_file() and (out / "manifest.csv").stat().st_size > 0, "manifest.csv missing/empty")
    g.check("GRAPH_PRESENT", bool(graph.get("families")), "version_graph.json has no families")
    fam_ids = {f["family_id"] for f in graph.get("families") or []}
    for f in graph.get("families") or []:
        g.check("FAMILY_CURRENT_" + f["family_id"], f.get("current") in [m["file_id"] for m in f.get("members", [])],
                f"family {f['family_id']} current not in members")
        for m in f.get("members", []):
            g.check("FAMILY_MEMBER_" + f["family_id"] + "_" + m["file_id"],
                    m["file_id"] in recs and m.get("sha256") == recs.get(m["file_id"], {}).get("sha256"),
                    f"family member {m['file_id']} missing/mismatched in library")
    # 5. answers & evidence
    qids = [q.get("query_id") for q in (L.read_json(work / "case_info.json", {}) or {}).get("questions") or []]
    ans_by_id = {x.get("query_id"): x for x in answers.get("answers") or []}
    for qid in qids:
        g.check("ANSWER_" + str(qid), qid in ans_by_id, f"no answer entry for query {qid}")
    for x in answers.get("answers") or []:
        g.check("ANSWER_STATUS_" + str(x.get("query_id")), x.get("status") in ("answered", "not_found", "partial"),
                f"query {x.get('query_id')} has invalid status {x.get('status')}")
        if x.get("status") == "not_found":
            g.check("NOT_FOUND_REASON_" + str(x.get("query_id")), bool(x.get("notes")),
                    f"not_found query {x.get('query_id')} must state why")
        for i, e in enumerate(x.get("evidence") or []):
            where = f"{x.get('query_id')}[{i}]"
            r = recs.get(e.get("file_id"))
            if not r:
                g.check("EVIDENCE_FILE_" + where, False, f"evidence references unknown file_id {e.get('file_id')}")
                continue
            if e.get("quote"):
                ok = L.quote_in_text(e["quote"], r.get("text") or "")
                g.check("EVIDENCE_QUOTE_" + where, ok, f"quote not verbatim in {r['path']}: {e['quote'][:60]!r}")
            elif e.get("sha256"):
                ok = e["sha256"] == r.get("sha256")
                g.check("EVIDENCE_SHA_" + where, ok, f"sha256 mismatch for evidence {where}")
            elif e.get("note"):
                g.warn("EVIDENCE_NOTE_ONLY", f"{where}: evidence is note only ({e.get('note')[:60]})")
            else:
                g.check("EVIDENCE_GROUNDED_" + where, False, f"evidence {where} has neither quote, sha256 nor note")
    # 6. recovery
    if recovery and recovery.get("mode") == "recover":
        g.check("RECOVERY_OK", recovery.get("unrecoverable", 0) == 0 and recovery.get("status") == "ok",
                f"recovery has {recovery.get('unrecoverable')} unrecoverable items")
    # 7. completeness of deliverable files
    for fn in ("index.json", "manifest.csv", "operations_log.json", "version_graph.json",
               "search_answers.json", "recovery_report.json"):
        p = out / fn
        g.check("OUTPUT_" + fn.replace(".", "_"), p.is_file() and p.stat().st_size > 0, f"required output missing/empty: {fn}")
    # result.json is produced by assemble_outputs.py; verify it when present (read-only gate)
    rp = out / "result.json"
    if rp.is_file():
        res = L.read_json(rp, {}) or {}
        g.check("RESULT_CASE_ID", res.get("case_id") == (L.read_json(work / "case_info.json", {}) or {}).get("case_id"),
                "result.json case_id does not match case_info.json")
        for field in [e.get("field") for e in (L.read_json(work / "case_info.json", {}) or {}).get("contract_fields") or []]:
            g.check("RESULT_FIELD_" + str(field), bool(res.get(field)), f"result.json missing contract field {field}")
    else:
        g.warn("RESULT_NOT_YET", "result.json not present (assemble_outputs.py has not run yet)")
    val = {"ok": not g.errors, "errors": g.errors, "warnings": g.warnings, "checks": g.checks,
           "stats": {"input_files": len(in_files), "copy_ops": sum(1 for o in ops if o.get("action") == "copy"),
                     "dedupe_ops": sum(1 for o in ops if o.get("action") == "dedupe"),
                     "skip_ops": sum(1 for o in ops if o.get("action") == "skip"),
                     "library_files": len(actual), "families": len(fam_ids),
                     "questions": len(qids), "answered": sum(1 for q in qids if ans_by_id.get(q, {}).get("status") == "answered")}}
    L.write_json(out / "verification.json", val)
    print(f"checks: {sum(1 for c in g.checks if c['ok'])}/{len(g.checks)} passed; errors={len(g.errors)} warnings={len(g.warnings)}")
    for e in g.errors[:30]:
        print("  ERROR", e["code"], "—", e["message"])
    for w in g.warnings[:10]:
        print("  WARN ", w["code"], "—", w["message"])
    print("RESULT:", "PASS" if val["ok"] else "FAIL")
    return 0 if val["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
