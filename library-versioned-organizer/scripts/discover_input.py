#!/usr/bin/env python3
"""Inventory /input: files with sha256/size/mtime/ext + normalise case.json.

Handles the library-management input profile: documents, aliases, administrative
version notes, metadata tables, search questions, workorder, output_contract.
Writes <work>/input_manifest.json and <work>/case_info.json.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import mllib as L  # noqa: E402

FILENAME_RE = re.compile(r"^[\w./\-]+\.(md|markdown|json|jsonl|csv|tsv|txt|html|xml|yaml|yml|svg|bib|ris|sqlite|db|zip)$", re.I)


def looks_like_file(s) -> bool:
    return isinstance(s, str) and bool(FILENAME_RE.match(s.strip()))


def walk_files(inp: Path):
    out = []
    for p in sorted(inp.rglob("*")):
        if not p.is_file() or p.name in L.IGNORE_NAMES:
            continue
        rel = p.relative_to(inp).as_posix()
        st = p.stat()
        out.append({"path": rel, "bytes": st.st_size, "mtime": int(st.st_mtime),
                    "ext": p.suffix.lower(), "sha256": L.sha256_file(p),
                    "text_like": p.suffix.lower() in (L.TEXT_EXTS | L.DOC_EXTS)})
    return out


def add_contract(entries, field, spec):
    cands = []

    def scan(v):
        if isinstance(v, str) and looks_like_file(v):
            cands.append(v.strip().lstrip("./"))
        elif isinstance(v, list):
            for x in v:
                scan(x)
        elif isinstance(v, dict):
            for k in ("file", "filename", "path", "output", "name", "files", "required_files"):
                if k in v:
                    scan(v[k])

    scan(spec)
    if not field and cands:
        field = Path(cands[0]).stem
    entries.append({"field": field, "spec": spec, "candidate_files": sorted(set(cands))})


def collect_questions(case: dict):
    out = []
    for k in ("questions", "queries", "search_questions", "search_requests", "requests",
              "search_queries", "searches", "workorder_questions"):
        v = case.get(k)
        if isinstance(v, str):
            out.append({"query_id": f"Q{len(out) + 1:02d}", "question": v})
        elif isinstance(v, list):
            for x in v:
                if isinstance(x, str):
                    out.append({"query_id": f"Q{len(out) + 1:02d}", "question": x})
                elif isinstance(x, dict):
                    q = x.get("question") or x.get("query") or x.get("text") or x.get("request") or ""
                    out.append({"query_id": str(x.get("query_id") or x.get("id") or f"Q{len(out) + 1:02d}"),
                                "question": str(q), "type": x.get("type") or x.get("kind") or "",
                                "raw": x})
        elif isinstance(v, dict):
            for qid, q in v.items():
                if isinstance(q, dict):
                    out.append({"query_id": str(qid), "question": str(q.get("question") or q.get("query") or q.get("text") or ""),
                                "type": q.get("type") or "", "raw": q})
                else:
                    out.append({"query_id": str(qid), "question": str(q)})
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="/input")
    ap.add_argument("--work", default="/app/work")
    a = ap.parse_args()
    inp, work = Path(a.input), Path(a.work)
    work.mkdir(parents=True, exist_ok=True)
    files = walk_files(inp)
    cases = {}
    for p in sorted(inp.glob("*.json")):
        d = L.read_json(p)
        if isinstance(d, dict) and any(k in d for k in ("case_id", "id", "output_contract", "questions", "queries",
                                                        "search_questions", "workorder", "work_order")):
            if p.name in ("case.json", "input.json", "metadata.json") or "case_id" in d:
                cases = {**cases, **d}
    cid = str(cases.get("case_id") or cases.get("id") or cases.get("caseId") or "")
    if not cid:
        cp = inp / "case.json"
        cid = (L.sha256_file(cp)[:12] if cp.is_file() else "unknown-case")
    contract = cases.get("output_contract") or cases.get("outputContract") or cases.get("outputs") or {}
    entries = []
    if isinstance(contract, dict):
        for k, v in contract.items():
            add_contract(entries, str(k), v)
    elif isinstance(contract, list):
        for v in contract:
            add_contract(entries, (v if isinstance(v, str) and not looks_like_file(v) else ""), v)
    elif isinstance(contract, str):
        add_contract(entries, "", contract)
    if not entries:
        entries = [{"field": "library_index", "spec": "auto", "candidate_files": ["index.json"]},
                   {"field": "manifest", "spec": "auto", "candidate_files": ["manifest.csv"]},
                   {"field": "operations_log", "spec": "auto", "candidate_files": ["operations_log.json"]}]
    task_md = inp / "task.md"
    task_text = task_md.read_text(encoding="utf-8", errors="replace") if task_md.is_file() else ""
    workorder = cases.get("workorder") or cases.get("work_order") or ""
    info = {
        "case_id": cid,
        "case_keys": sorted(cases.keys()),
        "case": cases,
        "questions": collect_questions(cases),
        "output_contract": contract,
        "contract_fields": entries,
        "task_md": task_text[:20000],
        "workorder": workorder if isinstance(workorder, (str, dict, list)) else str(workorder),
        "rules": cases.get("organization_rules") or cases.get("rules") or cases.get("library_rules") or {},
        "materials": [f["path"] for f in files if f["path"] not in ("task.md", "case.json")],
    }
    L.write_json(work / "input_manifest.json", {"input": str(inp), "files": files})
    L.write_json(work / "case_info.json", info)
    print("case_id   :", cid)
    print("files     :", len(files), "unique sha:", len({f['sha256'] for f in files}))
    print("questions :", len(info["questions"]))
    print("contract  :", ", ".join(f"{e['field']}<-{e['candidate_files'] or 'auto'}" for e in entries))
    for f in files:
        print(f"  - {f['path']} ({f['bytes']} B, {f['ext'] or 'no-ext'}, sha {f['sha256'][:10]})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
