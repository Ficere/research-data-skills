#!/usr/bin/env python3
"""Discover analysis inputs: datasets (CSV/TSV), SQLite databases, data
dictionary, analysis requests/workorder. Writes <work>/discovery.json."""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from common import (decode_text, detect_delimiter, iso_from_mtime, parse_table, read_bytes,
                    read_json, rel_posix, sha256_bytes, write_json)  # noqa: E402

SKIP_DIRS = {"__pycache__", ".git", ".svn", ".hg", "node_modules", ".ipynb_checkpoints"}
DB_EXT = {".sqlite", ".sqlite3", ".db", ".db3", ".s3db"}
KEY_HINTS = [
    ("requests", ("request", "question", "task", "analysis", "query", "query", "workorder", "instruction")),
    ("dictionary", ("dictionary", "data_dict", "datadict", "codebook", "schema", "fields", "variables")),
    ("database", ("database", "sqlite", "db_path", "db", "sql")),
    ("datasets", ("dataset", "datasets", "data", "tables", "files", "sources", "csv")),
]
NAME_HINTS = [
    ("dictionary", ("dictionary", "data_dict", "datadict", "codebook", "schema", "字段", "字典")),
    ("requests", ("request", "requests", "workorder", "work_order", "analysis_plan", "questions",
                  "tasks", "instructions", "readme", "要求", "任务")),
]


def walk_strings(obj, path=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from walk_strings(v, f"{path}.{k}" if path else k)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from walk_strings(v, f"{path}[{i}]")
    elif isinstance(obj, str):
        yield path, obj


def sniff_json(obj):
    if isinstance(obj, dict):
        keys = {str(k).lower() for k in obj}
        if keys & {"requests", "questions", "tasks", "queries", "analyses", "analysis_requests"}:
            return "requests"
        if keys & {"fields", "columns", "variables", "dictionary"}:
            return "dictionary"
    if isinstance(obj, list) and obj and isinstance(obj[0], dict):
        ks = {str(k).lower() for k in obj[0]}
        if ks & {"type", "kind", "request", "question", "query", "sql"} or ("dataset" in ks and ks & {"column", "response", "group_by"}):
            return "requests"
        if ks & {"field", "name", "column"} and ks & {"type", "description", "unit"}:
            return "dictionary"
    return None


def sqlite_info(path: Path):
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        cur = con.cursor()
        tabs = [r[0] for r in cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()]
        info = {}
        for t in tabs:
            cols = cur.execute(f'PRAGMA table_info("{t}")').fetchall()
            n = cur.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
            info[t] = {"rows": n, "columns": [{"name": c[1], "type": c[2]} for c in cols]}
        con.close()
        return {"tables": info, "error": None}
    except Exception as exc:  # noqa: BLE001
        return {"tables": {}, "error": f"{exc.__class__.__name__}: {exc}"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="/input")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    root = Path(args.input).resolve()
    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    overrides = read_json(work / "overrides.json", default={}) or {}
    case = read_json(root / "case.json", default=None)
    case = case if isinstance(case, dict) else {}

    hints = {}
    for kp, val in walk_strings(case):
        if not isinstance(val, str) or not val.strip() or "\n" in val:
            continue
        cand = (root / val.strip()).resolve()
        try:
            cand.relative_to(root)
        except Exception:
            continue
        if not cand.is_file():
            continue
        kl = kp.lower()
        role = None
        for r, words in KEY_HINTS:
            if any(w in kl for w in words):
                role = r
                break
        if role:
            hints[rel_posix(cand, root)] = role

    warnings = []
    files = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
        for fn in sorted(filenames):
            p = Path(dirpath) / fn
            rp = rel_posix(p, root)
            rec = {"path": rp, "name": fn, "ext": p.suffix.lower(), "size": 0, "role": "dataset",
                   "readable": True, "is_text": False, "encoding": None, "sha256": None,
                   "error": None, "mtime": None, "mtime_epoch": 0.0, "symlink": p.is_symlink()}
            try:
                st = p.stat()
                rec["size"] = st.st_size
                rec["mtime"] = iso_from_mtime(st.st_mtime)
                rec["mtime_epoch"] = st.st_mtime
            except OSError as exc:
                rec.update(readable=False, role="unreadable", error=f"stat-failed: {exc.__class__.__name__}")
                files.append(rec)
                continue
            if rec["symlink"]:
                warnings.append(f"symlink inventoried without following: {rp}")
            if rec["size"] > 50 * 1024 * 1024:
                rec.update(role="oversize", is_text=False, error="larger than 50MB")
                warnings.append(f"file larger than 50MB, not parsed: {rp}")
                files.append(rec)
                continue
            try:
                data = read_bytes(p)
            except (PermissionError, OSError) as exc:
                rec.update(readable=False, role="unreadable", error=f"read-failed: {exc.__class__.__name__}")
                warnings.append(f"unreadable file recorded as skipped: {rp}")
                files.append(rec)
                continue
            rec["sha256"] = sha256_bytes(data)
            ext = rec["ext"]
            if ext in DB_EXT or (data[:16] == b"SQLite format 3\x00"):
                rec["role"] = "database"
                rec["is_text"] = False
                info = sqlite_info(p)
                rec["sqlite"] = info
                if info["error"]:
                    warnings.append(f"sqlite open failed for {rp}: {info['error']}")
                files.append(rec)
                continue
            info = decode_text(data)
            rec["is_text"] = info["text"] is not None
            rec["encoding"] = info["encoding"]
            rec["repaired"] = info.get("repaired", False)
            rec["lossy"] = info.get("lossy", False)
            text = info["text"]
            role = None
            if rp == "case.json":
                role = "case"
            elif rp == "task.md":
                role = "task"
            elif rp in overrides:
                role = overrides[rp]
            elif rp in hints:
                role = hints[rp]
            elif text is None:
                role = "binary"
            else:
                low = fn.lower()
                stem = Path(low).stem
                for r, words in NAME_HINTS:
                    if any(w in stem for w in words):
                        role = r
                        break
                if role is None:
                    if ext in (".json", ".jsonl"):
                        try:
                            obj = json.loads(text)
                        except Exception:
                            obj = None
                        if obj is not None:
                            role = sniff_json(obj)
                    elif ext in (".csv", ".tsv", ".tab", ".dat"):
                        lines = [ln for ln in text.splitlines() if ln.strip()]
                        role = "dataset" if len(lines) >= 2 and detect_delimiter(lines[0]) in lines[0] else "other"
                    elif ext == ".sql":
                        role = "requests"
                    elif ext in (".md", ".txt"):
                        role = "other"
                    else:
                        role = "other"
            rec["role"] = role or "other"
            files.append(rec)

    counts = {}
    for f in files:
        counts[f["role"]] = counts.get(f["role"], 0) + 1
    discovery = {
        "input_root": str(root),
        "case_id": case.get("case_id") or case.get("id") or "",
        "case_keys": sorted(case.keys()),
        "output_contract": case.get("output_contract") or {},
        "hints": hints,
        "overrides": overrides,
        "counts": counts,
        "files": files,
        "warnings": warnings,
    }
    out = Path(args.out) if args.out else work / "discovery.json"
    write_json(out, discovery)
    print(f"discovered {len(files)} files: " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    for f in files:
        if f["role"] == "database":
            tabs = (f.get("sqlite") or {}).get("tables", {})
            print(f"  database {f['path']}: " + ", ".join(f"{t}({v['rows']} rows)" for t, v in tabs.items()))
    for w in warnings:
        print("WARN", w)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
