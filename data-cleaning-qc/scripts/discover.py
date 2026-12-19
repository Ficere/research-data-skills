#!/usr/bin/env python3
"""Discover and classify cleaning inputs: tables, data dictionary, per-metric
unit/QC rules, workorder. Writes <work>/discovery.json.

Order of evidence: case.json path hints > filename hints > content sniffing >
<work>/overrides.json (highest priority).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from common import (decode_text, detect_delimiter, iso_from_mtime, parse_table, read_bytes,
                    read_json, rel_posix, sha256_bytes, write_json)  # noqa: E402

SKIP_DIRS = {"__pycache__", ".git", ".svn", ".hg", "node_modules", ".ipynb_checkpoints"}
TABLE_EXT = {".csv", ".tsv", ".dat", ".txt", ".tab", ".psv"}
BINARY_EXT = {".xlsx", ".xls", ".ods", ".pdf", ".docx", ".doc", ".pptx", ".png", ".jpg",
              ".jpeg", ".zip", ".gz", ".parquet", ".feather", ".pkl", ".npy", ".npz", ".db",
              ".sqlite", ".sqlite3"}

KEY_HINTS = [
    ("dictionary", ("dictionary", "data_dict", "datadict", "dict", "codebook", "schema", "fields",
                    "variables", "columns_spec", "字段", "字典")),
    ("rules", ("rule", "qc", "quality_rule", "constraint", "unit_rule", "metric", "spec",
               "threshold", "规则", "质控", "单位", "阈值")),
    ("workorder", ("workorder", "work_order", "instruction", "requirement", "clean_order",
                   "cleaning_order", "readme", "任务", "工单", "清洗要求")),
    ("tables", ("table", "tables", "data", "dataset", "datasets", "files", "sources", "csv")),
]

NAME_HINTS = [
    ("dictionary", ("dictionary", "data_dict", "datadict", "codebook", "schema", "字段", "字典")),
    ("rules", ("rule", "rules", "qc", "quality_rule", "constraint", "metric_rules", "unit_rules",
               "threshold", "spec", "规则", "质控")),
    ("workorder", ("workorder", "work_order", "instruction", "requirements", "clean_order",
                   "cleaning_order", "readme", "工单", "清洗要求")),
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
        if keys & {"fields", "columns", "variables", "dictionary", "data_dictionary"}:
            return "dictionary"
        if keys & {"canonical_units", "unit_conversions", "ranges", "lod", "dedupe", "rules",
                   "allowed_values", "missing_values", "missing_codes", "quality_rules", "qc_rules",
                   "metrics", "checks", "field_rules"}:
            return "rules"
        if keys & {"questions", "queries"}:
            return "other"
    if isinstance(obj, list) and obj and isinstance(obj[0], dict):
        ks = {str(k).lower() for k in obj[0]}
        if ks & {"field", "name", "column", "variable"} and ks & {"type", "unit", "description",
                                                                   "range", "allowed_values",
                                                                   "missing_codes", "synonyms"}:
            return "dictionary"
        if ks & {"metric", "field", "rule", "min", "max", "lod", "canonical_unit", "action"} and \
                any(k in ks for k in ("min", "max", "lod", "rule", "canonical_unit", "action", "unit")):
            return "rules"
    return None


def sniff_table_like(text):
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if len(lines) < 2:
        return False
    delim = detect_delimiter(lines[0])
    return all(delim in ln for ln in lines[:min(len(lines), 5)])


def sniff_csv_role(header):
    hs = {h.strip().lower() for h in header}
    dict_cols = {"field", "name", "column", "variable", "字段", "变量", "列名"}
    meta_cols = {"type", "unit", "description", "range", "min", "max", "allowed_values",
                 "missing_codes", "synonyms", "primary_key", "required", "规则", "类型", "单位", "说明"}
    rule_cols = {"metric", "field", "rule", "min", "max", "lod", "canonical_unit", "from_unit",
                 "to_unit", "factor", "action", "allowed", "allowed_values", "指标", "规则"}
    if hs & dict_cols and len(hs & meta_cols) >= 2 and not (hs & {"sample_id", "id", "row"}):
        return "dictionary"
    if len(hs & rule_cols) >= 2 and hs & {"min", "max", "lod", "canonical_unit", "from_unit",
                                          "to_unit", "factor", "action", "allowed", "allowed_values"}:
        return "rules"
    return "table"


def classify_by_name(name: str):
    low = name.lower()
    stem = Path(low).stem
    for role, words in NAME_HINTS:
        if any(w in stem for w in words):
            return role
    return None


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
            rec = {"path": rp, "name": fn, "ext": p.suffix.lower(), "size": 0, "role": "table",
                   "readable": True, "is_text": False, "encoding": None, "repaired": False,
                   "lossy": False, "sha256": None, "error": None, "mtime": None,
                   "mtime_epoch": 0.0, "symlink": p.is_symlink()}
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
            if rec["size"] > 30 * 1024 * 1024:
                rec.update(role="oversize", is_text=False, error="larger than 30MB")
                warnings.append(f"file larger than 30MB, hashed but not parsed: {rp}")
                rec["sha256"] = sha256_bytes(read_bytes(p)) if rec["size"] <= 100 * 1024 * 1024 else None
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
            info = decode_text(data)
            rec["is_text"] = info["text"] is not None
            rec["encoding"] = info["encoding"]
            rec["repaired"] = info["repaired"]
            rec["lossy"] = info["lossy"]
            text = info["text"]
            if text is None:
                rec["role"] = "binary"
                rec["binary_reason"] = info["reason"]
                files.append(rec)
                continue
            role = None
            if rp == "case.json":
                role = "case"
            elif rp == "task.md":
                role = "task"
            elif rp in overrides:
                role = overrides[rp]
            elif rp in hints:
                role = hints[rp]
            else:
                role = classify_by_name(fn)
                if role is None:
                    ext = rec["ext"]
                    if ext == ".json":
                        try:
                            obj = json.loads(text)
                        except Exception:
                            obj = None
                        role = sniff_json(obj) if obj is not None else None
                    elif ext == ".jsonl":
                        role = "table"
                    elif ext in (".csv", ".tsv", ".tab", ".dat", ".psv", ".txt"):
                        if sniff_table_like(text) and ext != ".txt":
                            header, _ = parse_table(text[:200000])
                            role = sniff_csv_role(header) if header else "table"
                        elif sniff_table_like(text):
                            header, _ = parse_table(text[:200000])
                            sniffed = sniff_csv_role(header) if header else "table"
                            role = sniffed if sniffed in ("dictionary", "rules") else "table"
                    elif ext in (".md", ".markdown", ".yaml", ".yml"):
                        role = "workorder" if ext == ".md" else "other"
                    elif ext in BINARY_EXT:
                        role = "binary"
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
    for w in warnings:
        print("WARN", w)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
