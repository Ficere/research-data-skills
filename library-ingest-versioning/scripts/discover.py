#!/usr/bin/env python3
"""Discover and classify the input library: documents, metadata, version notes,
aliases, questions, workorder. Writes <work>/discovery.json.

Unknown case layouts are handled by (a) filename hints, (b) explicit path hints
inside case.json, (c) content sniffing for JSON/CSV tables, and (d) an optional
<work>/overrides.json written by the operator or the agent.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from common import (BINARY_EXT, decode_bytes, iso_from_mtime, parse_table, read_bytes,
                    read_json, rel_posix, sha256_bytes, write_json)  # noqa: E402

SKIP_DIRS = {"__pycache__", ".git", ".svn", ".hg", "node_modules", ".ipynb_checkpoints"}
MAX_SNIFF = 2_000_000

ROLE_KEY_HINTS = [
    ("workorder", ("workorder", "work_order", "work-order", "task_instruction", "requirement",
                   "instruction", "README", "readme")),
    ("metadata", ("metadata", "meta_data", "catalog", "catalogue", "records", "bibliographic",
                  "file_metadata", "biblio")),
    ("version_note", ("version_note", "version_notes", "versionnote", "changelog", "change_log",
                      "admin_note", "admin_notes", "revision", "history", "supersed", "notes")),
    ("alias", ("alias", "aliases", "rename", "mapping", "别名")),
    ("questions", ("question", "questions", "query", "queries", "search", "requests", "qas")),
    ("recovery", ("recovery", "recover", "index_file", "manifest_file", "existing_index", "archive")),
    ("documents", ("document", "documents", "files", "library", "items", "sources")),
]

NAME_HINTS = [
    ("workorder", ("workorder", "work_order", "work-order", "instructions", "requirements", "readme")),
    ("questions", ("question", "questions", "queries", "query", "search", "qa", "问题", "检索",
                   "search_requests")),
    ("alias", ("alias", "aliases", "rename", "mapping", "别名", "重命名")),
    ("version_note", ("version", "changelog", "change_log", "admin", "history", "revision",
                      "supersed", "版本", "变更", "管理记录")),
    ("metadata", ("metadata", "meta_data", "catalog", "catalogue", "manifest", "records", "biblio")),
]


def role_from_name(name: str, role: str):
    low = name.lower()
    stem = Path(low).stem
    for r, words in NAME_HINTS:
        if r == "metadata" and role in ("metadata",):
            return r
        if any(w.lower() in stem for w in words):
            return r
    return role


def exists_under(root: Path, value: str):
    if not isinstance(value, str) or not value.strip() or "\n" in value:
        return None
    v = value.strip()
    cand = (root / v).resolve()
    try:
        cand.relative_to(root.resolve())
    except Exception:
        return None
    return cand if cand.exists() else None


def walk_key_hints(obj, path=""):
    """Yield (key_path, string value) for path-like hint fields in case.json."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            kp = f"{path}.{k}" if path else k
            yield from walk_key_hints(v, kp)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from walk_key_hints(v, f"{path}[{i}]")
    elif isinstance(obj, str):
        yield path, obj


def sniff_content(path: Path, role: str, data: bytes):
    name = path.name.lower()
    ext = path.suffix.lower()
    if ext == ".json":
        try:
            obj = json.loads(data.decode("utf-8-sig"))
        except Exception:
            return role
        if isinstance(obj, dict):
            keys = {str(k).lower() for k in obj}
            if keys & {"questions", "queries", "search_requests"}:
                return "questions"
            if keys & {"aliases", "rename", "mappings"}:
                return "alias"
            if keys & {"files", "records", "items"} and isinstance(
                    obj.get("files") or obj.get("records") or obj.get("items"), list):
                lst = obj.get("files") or obj.get("records") or obj.get("items")
                if lst and isinstance(lst[0], dict):
                    ks = {str(k).lower() for k in lst[0]}
                    if ks & {"question", "query", "q", "prompt"}:
                        return "questions"
                    if ks & {"file", "path", "filename", "file_name", "source"}:
                        return "metadata"
        if isinstance(obj, list) and obj and isinstance(obj[0], dict):
            ks = {str(k).lower() for k in obj[0]}
            if ks & {"question", "query", "q", "prompt"}:
                return "questions"
            if ks & {"file", "path", "filename", "file_name", "source"} and len(ks) >= 2:
                return "metadata"
            if ks & {"alias", "old", "new", "from", "to", "renamed_from"}:
                return "alias"
        return role
    if ext in (".csv", ".tsv"):
        try:
            text = data.decode("utf-8-sig", errors="replace")
        except Exception:
            return role
        header, _ = parse_table(text[:20000])
        hs = {h.lower() for h in header}
        if {"question", "query", "q", "prompt"} & hs or {"question", "query"} & hs:
            return "questions"
        if {"alias", "old_name", "new_name", "old", "new", "renamed_from"} & hs:
            return "alias"
        if {"file", "path", "filename", "file_name", "source", "document"} & hs and len(hs) >= 3:
            if role in ("document", "other", ""):
                return "metadata"
        return role
    if ext in (".md", ".txt", ".yaml", ".yml", ".jsonl"):
        head = data[:8000].decode("utf-8", errors="replace").lower()
        if role in ("document", "other", "") and name not in ("task.md", "case.json"):
            if ("supersedes" in head or "superseded by" in head or "替代" in head or "取代" in head) \
                    and ("version" in head or "版本" in head or "版本说明" in head or "note" in head):
                return "version_note"
        return role
    return role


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
    case_path = root / "case.json"
    case = read_json(case_path, default=None)
    if not isinstance(case, dict):
        case = {}

    hints = {}
    warnings = []
    # explicit path hints from case.json
    for kp, val in walk_key_hints(case):
        cand = exists_under(root, val)
        if cand is None or not cand.is_file():
            continue
        kl = kp.lower()
        role = None
        for r, words in ROLE_KEY_HINTS:
            if any(w.lower() in kl for w in words):
                role = r
                break
        if role:
            hints[rel_posix(cand, root)] = role

    files = []
    n = 0
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
        for fn in sorted(filenames):
            p = Path(dirpath) / fn
            rp = rel_posix(p, root)
            n += 1
            rec = {"path": rp, "name": fn, "ext": p.suffix.lower(), "size": 0, "is_text": False,
                   "encoding": None, "lossy": False, "role": "document", "readable": True,
                   "symlink": p.is_symlink(), "error": None}
            try:
                st = p.stat()
                rec["size"] = st.st_size
                rec["mtime"] = iso_from_mtime(st.st_mtime)
                rec["mtime_epoch"] = st.st_mtime
            except OSError as exc:
                rec["readable"] = False
                rec["error"] = f"stat-failed: {exc.__class__.__name__}"
                rec["role"] = "unreadable"
                files.append(rec)
                continue
            if rec["symlink"]:
                warnings.append(f"symlink inventoried without following: {rp}")
            if rec["size"] > 20 * 1024 * 1024:
                rec["role"] = "oversize"
                warnings.append(f"file larger than 20MB, hashed but not parsed as text: {rp}")
            try:
                data = read_bytes(p) if rec["size"] <= 50 * 1024 * 1024 else b""
            except (PermissionError, OSError) as exc:
                rec["readable"] = False
                rec["error"] = f"read-failed: {exc.__class__.__name__}"
                rec["role"] = "unreadable"
                warnings.append(f"unreadable file recorded as skipped: {rp}")
                files.append(rec)
                continue
            rec["sha256"] = sha256_bytes(data)
            text, enc, lossy, reason = decode_bytes(data[:MAX_SNIFF])
            rec["is_text"] = text is not None
            rec["encoding"] = enc
            rec["lossy"] = lossy
            if text is None:
                rec["binary_reason"] = reason
                rec["role"] = "binary" if rec["ext"] in BINARY_EXT or reason == "binary-bytes" else "binary"
            display = rp
            low_name = fn.lower()
            if rp == "case.json":
                rec["role"] = "case"
            elif rp == "task.md":
                rec["role"] = "task"
            elif rp in overrides:
                rec["role"] = overrides[rp]
            elif rp in hints:
                rec["role"] = hints[rp]
            elif text is not None:
                rec["role"] = role_from_name(fn, "document")
            else:
                rec["role"] = "binary"
            # content-based reclassification of ambiguous items
            if rec["role"] in ("document", "other") and text is not None:
                rectext = data if len(data) <= 3_000_000 else data[:3_000_000]
                rec["role"] = sniff_content(p, rec["role"], rectext)
                if rec["role"] == "document" and low_name.endswith(".md") is False:
                    pass
            # strings that look like role hints inside content of case-managed files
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
