#!/usr/bin/env python3
"""Core analysis for the research-library skill: inventory, content-based
duplicates/aliases, version chains (admin notes + name tokens + mtime),
field-level metadata with provenance, and evidence-grounded search answers.

Everything is deterministic and reads only the input tree. No input file is
modified in place; all writes go to the work/output directories.
"""
from __future__ import annotations

import difflib
import json
import math
import os
import re
import unicodedata
from pathlib import Path

from common import (CORE_VERSION_RE, DATE_TOKEN_RE, cell, decode_bytes, family_key_for_name,
                    iso_from_mtime, jaccard, line_spans, norm_text, norm_ws, parse_table,
                    parse_version_hints, read_bytes, read_json, rel_posix, sha256_bytes,
                    shingles, strip_version_markers, tokenize, tokenize as _tok,
                    version_sort_key, write_json, write_text)

LIB_ROLES = {"document", "binary", "other"}
ADMIN_ROLES = {"metadata", "version_note", "alias", "questions", "workorder", "case", "task",
               "recovery", "unreadable", "oversize"}

# --------------------------------------------------------------- metadata schema
FIELD_ALIASES = [
    ("path", ["file", "filename", "file_name", "path", "source", "relative_path", "relpath",
              "document", "filepath", "文件", "文件名", "路径", "source_file"]),
    ("title", ["title", "标题", "题目", "name_of_document", "doc_title"]),
    ("authors", ["author", "authors", "作者", "creator", "creators"]),
    ("year", ["year", "年份", "年度", "publication_year", "pub_year"]),
    ("date", ["date", "日期", "created", "created_at", "modified", "modified_at", "timestamp"]),
    ("doi", ["doi"]),
    ("venue", ["journal", "venue", "期刊", "会议", "container", "proceedings", "publisher"]),
    ("project", ["project", "项目", "项目号", "grant", "grant_id", "study"]),
    ("keywords", ["keywords", "keyword", "关键词", "tags"]),
    ("version", ["version", "版本", "rev", "revision"]),
    ("doc_id", ["doc_id", "document_id", "item_id", "record_id", "id", "编号", "记录号", "bibid"]),
    ("doc_type", ["type", "doc_type", "document_type", "类型", "文献类型", "format"]),
    ("status", ["status", "状态"]),
    ("url", ["url", "link", "source_url", "链接"]),
    ("license", ["license", "licence", "许可", "rights"]),
    ("pages", ["pages", "页", "page_range"]),
    ("abstract", ["abstract", "摘要"]),
    ("notes", ["notes", "note", "备注", "remark", "comment"]),
]
HEADER_LABELS = {
    "title": "title", "标题": "title", "题目": "title",
    "author": "authors", "authors": "authors", "作者": "authors",
    "year": "year", "年份": "year", "年度": "year",
    "date": "date", "日期": "date",
    "doi": "doi",
    "journal": "venue", "venue": "venue", "期刊": "venue", "会议": "venue", "publisher": "venue",
    "project": "project", "项目": "project", "项目号": "project", "grant": "project",
    "keywords": "keywords", "关键词": "keywords", "tags": "keywords",
    "version": "version", "版本": "version",
    "type": "doc_type", "doc_type": "doc_type", "文献类型": "doc_type", "类型": "doc_type",
    "status": "status", "状态": "status",
    "url": "url", "链接": "url",
    "license": "license", "许可": "license",
    "abstract": "abstract", "摘要": "abstract",
    "notes": "notes", "备注": "notes",
    "pages": "pages", "页": "pages",
}
HEADER_RE = re.compile(
    r"^\s*(?:[-*+]\s+|#+\s*)?(title|authors?|year|date|doi|journal|venue|project|keywords|version|"
    r"type|doc_type|status|url|license|abstract|notes|pages|标题|作者|年份|年度|日期|期刊|会议|项目|"
    r"项目号|关键词|版本|文献类型|类型|状态|链接|许可|摘要|备注|页)\s*[:：]\s*(.+?)\s*$", re.I)
DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s\"'<>,;]+)", re.I)
SUPERSEDE_FORWARD = re.compile(
    r"\b(supersedes|supersede|replaces|replace|newer than|takes precedence over|overrides)\b|"
    r"(替代|取代|代替|替换|更新为|升级为|优先于)", re.I)
SUPERSEDE_BACKWARD = re.compile(
    r"\b(superseded\s+by|replaced\s+by|obsolete|deprecated|outdated|archived\s+by|"
    r"no\s+longer\s+current|old\s+version)\b|(作废|废弃|已过时|过时|旧版|被替代|已被替代|失效)", re.I)
CURRENT_MARK = re.compile(
    r"\b(current|latest|authoritative|canonical|use\s+this|in\s+use|active)\b|(最新|当前|现行|以此为准|以.{0,12}为准|以此版本为准|正式版)",
    re.I)
ALIAS_KEYS = [("alias", ["alias", "old_name", "old", "from", "renamed_from", "别名", "原名", "旧名"]),
              ("canonical", ["canonical", "new_name", "new", "to", "current", "target", "当前名", "新名", "正式名"])]
QUESTION_KEYS = ["question", "q", "query", "text", "prompt", "ask", "问题", "查询"]
QID_KEYS = ["id", "qid", "question_id", "编号", "no", "index"]
TARGET_KEYS = ["file", "files", "document", "documents", "path", "target", "scope", "文件", "范围"]


def norm_field(name: str) -> str:
    low = unicodedata.normalize("NFKC", str(name)).strip().lower().replace(" ", "_").replace("-", "_")
    for canon, alist in FIELD_ALIASES:
        if low in alist:
            return canon
    return low


def item_stem(path: str) -> str:
    return Path(path).stem


# ------------------------------------------------------------------- loading
def load_inputs(input_root: Path, discovery: dict):
    """Attach decoded text and tokens to every discovery record."""
    files = []
    for i, rec in enumerate(discovery["files"], start=1):
        r = dict(rec)
        r["id"] = f"F{i:03d}"
        r["path"] = r["path"]
        r["name"] = r.get("name") or Path(r["path"]).name
        r["text"] = None
        r["lines"] = []
        r["norm"] = ""
        r["tokens"] = []
        r["shingles"] = set()
        r["lineno_text"] = None
        if r.get("readable", True) and r.get("sha256"):
            full = input_root / r["path"]
            try:
                data = read_bytes(full)
                sha = sha256_bytes(data)
                r["sha256"] = sha
                r["size"] = len(data)
                if r.get("is_text") or r["role"] in ("metadata", "version_note", "alias", "questions",
                                                     "workorder", "document", "other", "case", "task"):
                    text, enc, lossy, reason = decode_bytes(data)
                    if text is not None:
                        r["text"] = text
                        r["encoding"] = enc
                        r["lossy"] = lossy
                        r["is_text"] = True
                        r["lines"] = text.splitlines()
                        r["norm"] = norm_text(text)
                        toks = tokenize(text)
                        r["tokens"] = toks[:200000]
                        r["shingles"] = shingles(r["tokens"], 5) if len(r["tokens"]) <= 200000 else set()
                    else:
                        r["is_text"] = False
                        r["binary_reason"] = reason
            except OSError as exc:
                r["readable"] = False
                r["error"] = f"read-failed: {exc.__class__.__name__}"
                r["role"] = "unreadable"
        files.append(r)
    return files


def index_by_id(files):
    return {f["id"]: f for f in files}


def index_by_path(files):
    return {f["path"]: f for f in files}


# ------------------------------------------------------------- metadata parsing
def _record_from_dict(d: dict, source: str):
    fields = {}
    raw = {}
    for k, v in d.items():
        if v is None:
            continue
        val = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
        val = val.strip()
        if val == "":
            continue
        raw[str(k)] = val
        nk = norm_field(k)
        if nk and nk not in fields:
            fields[nk] = val
    return {"_source": source, "_fields": fields, "_raw": raw}


def parse_metadata_file(f: dict):
    """Return (records, warning)."""
    path = f["path"]
    text = f["text"]
    if text is None:
        return [], f"metadata file not decodable as text: {path}"
    ext = f["ext"]
    recs = []
    if ext == ".json":
        try:
            obj = json.loads(text)
        except Exception as exc:
            return [], f"metadata JSON parse failed: {path}: {exc}"
        if isinstance(obj, dict):
            lst = None
            for k in ("files", "records", "items", "documents", "entries", "metadata"):
                if isinstance(obj.get(k), list):
                    lst = obj[k]
                    break
            if lst is None:
                # dict keyed by path -> mapping
                if all(isinstance(v, (dict, str)) for v in obj.values()) and obj:
                    for k, v in obj.items():
                        d = {"path": k} if isinstance(v, str) else dict(v)
                        if not (set(norm_field(x) for x in d) & {"path"}):
                            d["path"] = k
                        recs.append(_record_from_dict(d, f"{path}#{k}"))
                    return recs, ""
                return [], f"unrecognized metadata JSON shape: {path}"
            for i, d in enumerate(lst):
                if isinstance(d, dict):
                    recs.append(_record_from_dict(d, f"{path}#{i}"))
                elif isinstance(d, str):
                    recs.append(_record_from_dict({"path": d}, f"{path}#{i}"))
            return recs, ""
        if isinstance(obj, list):
            for i, d in enumerate(obj):
                if isinstance(d, dict):
                    recs.append(_record_from_dict(d, f"{path}#{i}"))
                elif isinstance(d, str):
                    recs.append(_record_from_dict({"path": d}, f"{path}#{i}"))
            return recs, "" if recs else f"empty metadata list: {path}"
        return [], f"unrecognized metadata JSON shape: {path}"
    if ext == ".jsonl":
        for i, line in enumerate(text.splitlines(), start=1):
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            if isinstance(d, dict):
                recs.append(_record_from_dict(d, f"{path}#L{i}"))
        return recs, "" if recs else f"no JSON objects in {path}"
    if ext in (".csv", ".tsv"):
        header, body = parse_table(text)
        if not header:
            return [], f"empty metadata table: {path}"
        # if header looks like key/value not records, still treat each row as record row
        for i, row in enumerate(body):
            recs.append(_record_from_dict(row, f"{path}#row{i + 1}"))
        return recs, "" if recs else f"no metadata rows in {path}"
    if ext in (".md", ".txt", ".yaml", ".yml"):
        # markdown table
        lines = text.splitlines()
        table_rows = [ln for ln in lines if ln.strip().startswith("|") and ln.count("|") >= 2]
        if len(table_rows) >= 3:
            header = [c.strip() for c in table_rows[0].strip().strip("|").split("|")]
            for i, ln in enumerate(table_rows[2:]):
                cells = [c.strip() for c in ln.strip().strip("|").split("|")]
                cells += [""] * (len(header) - len(cells))
                d = {h: c for h, c in zip(header, cells) if c}
                if d:
                    recs.append(_record_from_dict(d, f"{path}#row{i + 1}"))
            if recs:
                return recs, ""
        # key: value blocks separated by blank lines or '---'
        blocks = re.split(r"\n\s*\n|\n---+\s*\n", text)
        for bi, block in enumerate(blocks):
            d = {}
            for ln in block.splitlines():
                m = re.match(r"^\s*(?:[-*]\s+)?([^\s:：][^:：]{0,40})\s*[:：]\s*(.+?)\s*$", ln)
                if m:
                    d[m.group(1).strip()] = m.group(2).strip()
            if d and (set(norm_field(k) for k in d) & {"path", "title", "doc_id"}):
                recs.append(_record_from_dict(d, f"{path}#block{bi + 1}"))
        if recs:
            return recs, ""
        # one-line per record: "path | author=.. | year=.." or "key=value; key=value"
        for i, ln in enumerate(lines, start=1):
            if "=" in ln:
                d = {}
                for part in re.split(r"[;|]\s*", ln):
                    if "=" in part:
                        k, v = part.split("=", 1)
                        d[k.strip()] = v.strip()
                if d:
                    recs.append(_record_from_dict(d, f"{path}#L{i}"))
        return recs, "" if recs else f"could not parse key/value metadata from {path}"
    return [], f"unsupported metadata extension: {path}"


def parse_alias_file(f: dict):
    """Return list of {alias, canonical, source}."""
    out = []
    text = f["text"]
    if text is None:
        return out
    path = f["path"]
    ext = f["ext"]
    if ext == ".json":
        try:
            obj = json.loads(text)
        except Exception:
            return []
        if isinstance(obj, dict):
            for k in ("aliases", "rename", "mapping", "mappings"):
                if isinstance(obj.get(k), (list, dict)):
                    obj = obj[k]
                    break
            if isinstance(obj, dict):
                for k, v in obj.items():
                    if isinstance(v, str):
                        out.append({"alias": k, "canonical": v, "source": f"{path}#{k}"})
                    elif isinstance(v, dict):
                        a = cell(v, ["alias", "old", "from", "old_name"]) or k
                        c = cell(v, ["canonical", "new", "to", "new_name", "current", "target"])
                        if c:
                            out.append({"alias": a, "canonical": c, "source": f"{path}#{k}"})
            elif isinstance(obj, list):
                for i, d in enumerate(obj):
                    if isinstance(d, dict):
                        a = cell(d, ["alias", "old", "from", "old_name", "别名", "原名"])
                        c = cell(d, ["canonical", "new", "to", "new_name", "current", "target", "当前名"])
                        if a and c:
                            out.append({"alias": a, "canonical": c, "source": f"{path}#[{i}]"})
        return out
    if ext in (".csv", ".tsv"):
        header, body = parse_table(text)
        for i, row in enumerate(body):
            a = cell(row, ALIAS_KEYS[0][1])
            c = cell(row, ALIAS_KEYS[1][1])
            if a and c:
                out.append({"alias": a, "canonical": c, "source": f"{path}#row{i + 1}"})
        return out
    for i, ln in enumerate(text.splitlines(), start=1):
        m = re.match(r"^\s*[-*]?\s*(.+?)\s*(?:->|=>|→|=>)\s*(.+?)\s*$", ln)
        if m:
            out.append({"alias": m.group(1).strip(), "canonical": m.group(2).strip(),
                        "source": f"{path}#L{i}"})
    return out


def parse_question_file(f: dict):
    """Return list of raw question dicts {qid, question, targets, source, raw_line}."""
    text = f["text"]
    if text is None:
        return []
    path = f["path"]
    ext = f["ext"]
    out = []
    if ext == ".json":
        try:
            obj = json.loads(text)
        except Exception:
            return []
        lst = None
        if isinstance(obj, dict):
            for k in ("questions", "queries", "search_requests", "items", "qas", "requests"):
                if isinstance(obj.get(k), list):
                    lst = obj[k]
                    break
            if lst is None:
                lst = [obj] if any(norm_field(k) in ("title",) or k.lower() in QUESTION_KEYS for k in obj) else []
        elif isinstance(obj, list):
            lst = obj
        for i, q in enumerate(lst or []):
            if isinstance(q, str):
                out.append({"qid": f"Q{i + 1}", "question": q.strip(), "targets": [],
                            "source": f"{path}#[{i}]", "raw_line": None})
            elif isinstance(q, dict):
                qtext = cell(q, QUESTION_KEYS)
                if not qtext:
                    continue
                qid = cell(q, QID_KEYS) or f"Q{i + 1}"
                targets = []
                for k, v in q.items():
                    if norm_field(k) in ("path", "file", "files", "document", "documents", "target", "scope"):
                        if isinstance(v, list):
                            targets += [str(x) for x in v]
                        elif isinstance(v, str):
                            targets.append(v)
                out.append({"qid": qid, "question": qtext, "targets": targets,
                            "source": f"{path}#[{i}]", "raw_line": None,
                            "qtype": cell(q, ["type", "kind", "intent"])})
        return out
    if ext in (".csv", ".tsv"):
        header, body = parse_table(text)
        for i, row in enumerate(body):
            qtext = cell(row, QUESTION_KEYS)
            if not qtext:
                continue
            qid = cell(row, QID_KEYS) or f"Q{i + 1}"
            targets = []
            for k, v in row.items():
                if norm_field(k) in ("path", "file", "files", "document", "documents", "target", "scope") and v:
                    targets.append(v)
            out.append({"qid": qid, "question": qtext, "targets": targets,
                        "source": f"{path}#row{i + 1}", "raw_line": None,
                        "qtype": cell(row, ["type", "kind", "intent"])})
        return out
    # markdown / txt: numbered or Q:-prefixed lines, else lines ending in ?/？
    cands = []
    for ln_no, ln in enumerate(text.splitlines(), start=1):
        s = ln.strip()
        if not s or s.startswith("#") or s.startswith("```"):
            continue
        m = re.match(r"^(?:[-*+]\s+)?(?:Q\s*\d*|问题\s*\d*|第\s*\d+\s*[题个]|\d+\s*[.)、:：])\s*[:：]?\s*(.+)$",
                     s, re.I)
        if m:
            q = m.group(1).strip()
            if len(q) >= 4:
                qid_m = re.match(r"^(?:Q\s*(\d+)|问题\s*(\d+)|第\s*(\d+)|(\d+))", s, re.I)
                qid = f"Q{next((g for g in (qid_m.groups() if qid_m else []) if g), len(cands) + 1)}"
                cands.append({"qid": qid, "question": q, "targets": [], "source": f"{path}#L{ln_no}",
                              "raw_line": s, "qtype": ""})
            continue
        if s.endswith("?") or s.endswith("？"):
            cands.append({"qid": f"Q{len(cands) + 1}", "question": s.rstrip("?？ "),
                          "targets": [], "source": f"{path}#L{ln_no}", "raw_line": s, "qtype": ""})
    if not cands:
        for ln_no, ln in enumerate(text.splitlines(), start=1):
            s = ln.strip()
            if len(s) >= 8 and not s.startswith("#"):
                cands.append({"qid": f"Q{len(cands) + 1}", "question": s, "targets": [],
                              "source": f"{path}#L{ln_no}", "raw_line": s, "qtype": ""})
    return cands


# ------------------------------------------------------------- version notes
def _mentions_in_line(line: str, items: list):
    """Find item mentions in a line: [(start, item)] sorted by position, first occurrence."""
    low = unicodedata.normalize("NFKC", line).lower()
    hits = {}
    for it in items:
        name = it["name"].lower()
        stem = Path(name).stem.lower()
        path = it["path"].lower()
        best = None
        for token, kind in ((path, "path"), (name, "name"), (stem, "stem")):
            if len(token) < 3:
                continue
            idx = low.find(token)
            while idx >= 0:
                after = low[idx + len(token):idx + len(token) + 1]
                if after and (after.isalnum() or after == "_"):
                    idx = low.find(token, idx + 1)
                    continue
                break
            if idx >= 0 and (best is None or idx < best[0] or (idx == best[0] and len(token) > best[1])):
                best = (idx, len(token))
        if best:
            hits[it["id"]] = (best[0], best[1])
    ordered = sorted(((s, -ln, iid) for iid, (s, ln) in hits.items()))
    return [(s, iid) for s, _, iid in ordered]


def _version_label_mentions(line: str, items: list):
    """Bare 'v2' / 'version 2' labels -> items by parsed version tuple."""
    out = []
    for m in CORE_VERSION_RE.finditer(unicodedata.normalize("NFKC", line)):
        vt = tuple(int(x) for x in re.split(r"[._]", m.group(1)))
        cands = [it for it in items if parse_version_hints(it["name"])["version"] == vt]
        if len(cands) == 1:
            out.append((m.start(), cands[0]["id"]))
    return out


def parse_version_notes(note_files: list, lib_items: list):
    """Return (edges, current_marks, warnings).

    edges: [{older, newer, basis, evidence}]
    current_marks: [{item, evidence}]
    """
    edges, current_marks, warnings = [], [], []
    by_id = {it["id"]: it for it in lib_items}
    for f in note_files:
        if f.get("text") is None:
            continue
        file_hits = set()
        for ln in f["text"].splitlines():
            for _, iid in _mentions_in_line(ln, lib_items):
                file_hits.add(iid)
        for ln_no, raw in enumerate(f["text"].splitlines(), start=1):
            line = raw.strip()
            if not line:
                continue
            norm_line = unicodedata.normalize("NFKC", line)
            mentions = _mentions_in_line(norm_line, lib_items)
            ids = []
            for _, iid in mentions:
                if iid not in ids:
                    ids.append(iid)
            if not ids:
                # bare version labels only when the file context names a single family
                fams = set()
                for iid in file_hits:
                    fams.add(family_key_for_name(item_stem(by_id[iid]["name"])))
                if len(fams) == 1:
                    vhits = _version_label_mentions(norm_line, lib_items)
                    ids = []
                    for _, iid in vhits:
                        if iid not in ids:
                            ids.append(iid)
                    if not ids:
                        continue
                    mentions = vhits
                else:
                    continue
            ev = {"kind": "note_line", "file": f["path"], "line": ln_no, "quote": raw}
            # current marks
            if CURRENT_MARK.search(norm_line):
                # single mention, or "X (v2) is current"; mark the last mentioned before the mark word
                if len(ids) == 1:
                    current_marks.append({"item": ids[0], "evidence": ev})
                else:
                    cm = CURRENT_MARK.search(norm_line)
                    before = [iid for pos, iid in mentions if pos < (cm.start() if cm else len(norm_line))]
                    if before:
                        current_marks.append({"item": before[-1], "evidence": ev})
            if len(ids) < 2:
                continue
            decided = []
            # explicit "old: X / new: Y"
            mo = re.search(r"(?:old|旧版|旧)\s*[:：]?\s*", norm_line, re.I)
            mn = re.search(r"(?:new|新版|新)\s*[:：]?\s*", norm_line, re.I)
            if mo and mn:
                for pos, iid in mentions:
                    if mo.end() <= pos and (mn.start() is None or pos < mn.start()):
                        decided.append((iid, "old"))
                    elif mn.end() <= pos:
                        decided.append((iid, "new"))
                olds = [i for i, tag in decided if tag == "old"]
                news = [i for i, tag in decided if tag == "new"]
                if olds and news:
                    edges.append({"older": olds[0], "newer": news[0], "basis": "admin_note_old_new",
                                  "evidence": ev})
                    continue
            # backward: "X is superseded by Y" / "X 被 Y 替代"
            m = SUPERSEDE_BACKWARD.search(norm_line)
            if m:
                before = [iid for pos, iid in mentions if pos < m.start()]
                after = [iid for pos, iid in mentions if pos >= m.end()]
                if before and after:
                    edges.append({"older": before[-1], "newer": after[0], "basis": "admin_note_superseded_by",
                                  "evidence": ev})
                    continue
            # forward: "Y supersedes X" / "Y 替代 X"
            m = SUPERSEDE_FORWARD.search(norm_line)
            if m:
                before = [iid for pos, iid in mentions if pos < m.start()]
                after = [iid for pos, iid in mentions if pos >= m.end()]
                if before and after:
                    edges.append({"older": after[0], "newer": before[-1],
                                  "basis": "admin_note_supersedes", "evidence": ev})
                    continue
            # arrow: old -> new
            m = re.search(r"->|→|=>", norm_line)
            if m:
                before = [iid for pos, iid in mentions if pos < m.start()]
                after = [iid for pos, iid in mentions if pos >= m.end()]
                if before and after:
                    edges.append({"older": before[-1], "newer": after[0], "basis": "admin_note_arrow",
                                  "evidence": ev})
                    continue
            # no relation keyword: let the version tokens decide, but only when they differ
            keep = [i for i in ids if i in by_id]
            if len(keep) >= 2:
                h0, h1 = parse_version_hints(by_id[keep[0]]["name"]), parse_version_hints(by_id[keep[1]]["name"])
                if h0["version"] and h1["version"] and h0["version"] != h1["version"]:
                    older, newer = (keep[0], keep[1]) if h0["version"] < h1["version"] else (keep[1], keep[0])
                    edges.append({"older": older, "newer": newer, "basis": "note_version_tokens",
                                  "evidence": ev})
    # de-duplicate edges
    seen = set()
    uniq = []
    for e in edges:
        key = (e["older"], e["newer"])
        if key not in seen and e["older"] != e["newer"]:
            seen.add(key)
            uniq.append(e)
    return uniq, current_marks, warnings


# ------------------------------------------------------------- family building
class UnionFind:
    def __init__(self):
        self.p = {}

    def find(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[rb] = ra

    def groups(self):
        out = {}
        for x in list(self.p):
            out.setdefault(self.find(x), []).append(x)
        return out.values()


def canonical_key(it: dict, meta_paths: set):
    name = it["name"].lower()
    penalty = 0
    if re.search(r"(copy|backup|bak|duplicate|dup|副本|备份|拷贝|复制)", name):
        penalty += 3
    if re.search(r"[\(\uff08]\d+[\)\uff09]", name):
        penalty += 1
    if re.search(r"(old|旧版|draft|初稿)", name):
        penalty += 2
    if it["path"] in meta_paths:
        penalty -= 2
    depth = it["path"].count("/")
    return (penalty, depth, len(it["path"]), it["path"].lower(), it["sha256"])


def build_metadata(files: list, lib_items: list):
    """Returns metadata dict: records per item, conflicts, unmatched, schema_fields, warnings."""
    meta_files = [f for f in files if f["role"] == "metadata"]
    all_recs = []
    warnings = []
    for f in meta_files:
        recs, warn = parse_metadata_file(f)
        if warn:
            warnings.append(warn)
        all_recs.extend(recs)
    by_path = {it["path"]: it for it in lib_items}
    by_name = {}
    by_stem = {}
    for it in lib_items:
        by_name.setdefault(it["name"].lower(), []).append(it)
        by_stem.setdefault(item_stem(it["name"]).lower(), []).append(it)

    def resolve(ref: str):
        if not ref:
            return None
        ref_n = ref.strip().replace("\\", "/")
        if ref_n in by_path:
            return by_path[ref_n]
        base = Path(ref_n).name.lower()
        if base in by_name and len(by_name[base]) == 1:
            return by_name[base][0]
        if base in by_name:
            # choose exact-ish path suffix match
            for it in by_name[base]:
                if it["path"].lower().endswith(ref_n.lower()):
                    return it
            return by_name[base][0]
        stem = Path(base).stem.lower()
        if stem in by_stem and len(by_stem[stem]) == 1:
            return by_stem[stem][0]
        return None

    item_records = {}
    unmatched = []
    schema = set()
    for rec in all_recs:
        fields = rec["_fields"]
        ref = fields.get("path", "")
        it = resolve(ref)
        if it is None and not ref:
            # try to resolve by doc_id / title later; keep unmatched for now
            unmatched.append({"source": rec["_source"], "reason": "no path/file field", "raw": rec["_raw"]})
            continue
        if it is None:
            unmatched.append({"source": rec["_source"], "reason": f"path not found: {ref}", "raw": rec["_raw"]})
            continue
        item_records.setdefault(it["id"], []).append(rec)
        for k in fields:
            if k not in ("path", "doc_id"):
                schema.add(k)

    # in-document header extraction
    headers = {}
    for it in lib_items:
        if it.get("text") is None:
            continue
        found = {}
        lines = it["text"].splitlines()
        for ln_no, raw in enumerate(lines[:60], start=1):
            m = HEADER_RE.match(raw)
            if m:
                key = HEADER_LABELS.get(m.group(1).strip().lower())
                if key and key not in found:
                    found[key] = {"value": m.group(2).strip(), "line": ln_no, "quote": raw.strip()}
            if ln_no == 1 and raw.startswith("#"):
                title = raw.lstrip("#").strip()
                if title and "title" not in found:
                    found["title"] = {"value": title, "line": 1, "quote": raw.strip()}
            if "doi" not in found:
                dm = DOI_RE.search(raw)
                if dm:
                    found["doi"] = {"value": dm.group(1).rstrip(").,;"), "line": ln_no, "quote": raw.strip()}
        headers[it["id"]] = found
        for k in found:
            schema.add(k)

    records = {}
    conflicts = []
    for it in lib_items:
        fields = {}
        recs = item_records.get(it["id"], [])
        for rec in recs:
            for k, v in rec["_fields"].items():
                if k == "path":
                    continue
                if k not in fields:
                    fields[k] = {"value": v, "source": rec["_source"], "confidence": "high",
                                 "kind": "metadata_table"}
        # in-content header fill / conflict
        for k, h in headers.get(it["id"], {}).items():
            if k == "title" and k in fields and fields[k]["value"] == h["value"]:
                continue
            if k in fields:
                a = norm_ws(str(fields[k]["value"])).lower()
                b = norm_ws(str(h["value"])).lower()
                if a != b and not (k == "year" and a[:4] == b[:4]) and not (
                        k == "date" and a[:4] == b[:4] and len(a) <= 10 and len(b) <= 10 and (a in b or b in a)):
                    conflicts.append({
                        "item": it["id"], "path": it["path"], "field": k,
                        "values": [{"value": fields[k]["value"], "source": fields[k]["source"],
                                    "confidence": fields[k]["confidence"]},
                                   {"value": h["value"], "source": f"{it['path']}#L{h['line']}",
                                    "confidence": "medium", "quote": h["quote"]}],
                        "chosen": fields[k]["value"],
                        "rule": "metadata_table_over_in_document_header",
                    })
            else:
                fields[k] = {"value": h["value"], "source": f"{it['path']}#L{h['line']}",
                             "confidence": "medium", "kind": "in_document_header",
                             "quote": h["quote"]}
        # low-confidence fallbacks
        if "title" not in fields:
            first_heading = next((ln.lstrip("#").strip() for ln in (it.get("lines") or [])
                                  if ln.startswith("#") and ln.lstrip("#").strip()), "")
            if first_heading:
                fields["title"] = {"value": first_heading, "source": f"{it['path']}#heading",
                                   "confidence": "low", "kind": "first_heading",
                                   "quote": first_heading}
            else:
                fields["title"] = {"value": item_stem(it["name"]), "source": "filename",
                                   "confidence": "low", "kind": "filename"}
        doc_ids = [r["_fields"].get("doc_id") for r in recs if r["_fields"].get("doc_id")]
        records[it["id"]] = {
            "id": it["id"],
            "path": it["path"],
            "sha256": it["sha256"],
            "doc_id": doc_ids[0] if doc_ids else it["id"],
            "fields": fields,
            "missing_fields": [],
            "metadata_rows": [r["_source"] for r in recs],
        }
    # missing fields = schema minus filled (only for items with some metadata or header)
    for it in lib_items:
        rec = records[it["id"]]
        rec["missing_fields"] = sorted(k for k in schema if k not in rec["fields"] and k != "path")
    return {
        "records": records,
        "conflicts": conflicts,
        "unmatched_records": unmatched,
        "schema_fields": sorted(k for k in schema if k != "path"),
        "metadata_files": [f["path"] for f in meta_files],
        "warnings": warnings,
        "table_records": len(all_recs),
        "meta_paths": set(item_records.keys()),
    }


# ------------------------------------------------------- search / answers
def build_index(items: list):
    postings = {}
    docs = []
    df = {}
    for it in items:
        if it.get("text") is None:
            continue
        toks = it.get("tokens") or []
        if not toks:
            continue
        counts = {}
        for t in toks:
            counts[t] = counts.get(t, 0) + 1
        for t in counts:
            df[t] = df.get(t, 0) + 1
        docs.append({"id": it["id"], "path": it["path"], "sha256": it["sha256"],
                     "n_tokens": len(toks), "n_distinct": len(counts)})
        for t, c in counts.items():
            postings.setdefault(t, []).append([it["id"], c])
    # prune very common tokens to keep the index small but still useful
    N = len(docs)
    pruned = {}
    for t, pl in postings.items():
        if len(pl) > max(50, int(N * 0.9)):
            continue
        pruned[t] = pl
    return {"version": 1, "n_documents": N, "documents": docs,
            "postings": pruned,
            "idf_note": "idf = ln(1 + N / (1 + df)); scoring = sum(idf * (1 + ln tf))",
            "pruned_common_tokens": sorted(set(postings) - set(pruned))[:200]}


def score_query(qtokens, items):
    """Return ranked [(score, item_id)] using tf-idf over the given items."""
    N = max(1, sum(1 for it in items if it.get("text")))
    df = {}
    doc_counts = {}
    for it in items:
        if it.get("text") is None:
            continue
        c = {}
        for t in it.get("tokens") or []:
            c[t] = c.get(t, 0) + 1
        doc_counts[it["id"]] = c
        for t in c:
            df[t] = df.get(t, 0) + 1
    qset = []
    for t in qtokens:
        if t not in qset:
            qset.append(t)
    scored = []
    for it in items:
        c = doc_counts.get(it["id"])
        if not c:
            continue
        s = 0.0
        matched = []
        for t in qset:
            tf = c.get(t, 0)
            if tf:
                idf = math.log(1.0 + N / (1.0 + df.get(t, 0)))
                s += idf * (1.0 + math.log(tf))
                matched.append(t)
        if s > 0:
            scored.append((s, it["id"], matched))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return scored


def find_passages(it: dict, qset: set, top_k: int = 3):
    """Best 1-3 line windows in a text item. Returns [(score, line_start, line_end, quote, matched)]."""
    lines = it.get("lines") or []
    if not lines:
        return []
    line_tokens = [set(tokenize(ln)) for ln in lines]
    scored = []
    for i in range(len(lines)):
        win_tokens = set()
        for j in range(i, min(len(lines), i + 3)):
            win_tokens |= line_tokens[j]
            matched = qset & win_tokens
            if not matched:
                continue
            # prefer windows with matches spread across lines and higher distinct coverage
            score = len(matched) * 10 + sum(1 for jj in range(i, j + 1) if qset & line_tokens[jj])
            scored.append((score, i, j, matched))
    if not scored:
        return []
    scored.sort(key=lambda x: (-x[0], x[1], x[2]))
    out = []
    seen = set()
    for score, i, j, matched in scored:
        # trim to the minimal window covering the matches
        while i < j and not (qset & line_tokens[i]):
            i += 1
        while j > i and not (qset & line_tokens[j]):
            j -= 1
        key = (i, j)
        if key in seen:
            continue
        seen.add(key)
        quote = "\n".join(lines[i:j + 1])
        if len(quote) > 2400:
            quote = quote[:2400]
        out.append((score, i + 1, j + 1, quote, sorted(matched)))
        if len(out) >= top_k:
            break
    return out


def _norm_for_match(s: str) -> str:
    return unicodedata.normalize("NFKC", s).lower()


def resolve_targets(targets, lib_items):
    out = set()
    for t in targets or []:
        tn = str(t).strip().replace("\\", "/").lower()
        if not tn:
            continue
        for it in lib_items:
            if it["path"].lower() == tn or it["name"].lower() == tn or \
                    it["path"].lower().endswith("/" + tn) or \
                    Path(it["name"]).stem.lower() == Path(tn).stem.lower():
                out.add(it["id"])
    return out


def _items_mentioned(q_norm, lib_items, meta_records=None):
    ids = []
    meta_records = meta_records or {}

    def hit(token: str) -> bool:
        if len(token) < 4:
            return False
        start = 0
        while True:
            i = q_norm.find(token, start)
            if i < 0:
                return False
            after = q_norm[i + len(token):i + len(token) + 1]
            if not (after and (after.isalnum() or after == "_")):
                return True
            start = i + 1

    for it in lib_items:
        name = it["name"].lower()
        stem = Path(name).stem.lower()
        if hit(name) or hit(stem):
            ids.append(it["id"])
            continue
        rec = meta_records.get(it["id"])
        title = ((rec or {}).get("fields", {}).get("title") or {}).get("value", "") if rec else ""
        if title and hit(_norm_for_match(str(title))):
            ids.append(it["id"])
    if not ids:
        for it in lib_items:
            key = family_key_for_name(item_stem(it["name"]))
            if hit(key):
                ids.append(it["id"])
    return ids


def classify_intent(q: str, qtype: str = "") -> str:
    low = _norm_for_match(q)
    if qtype:
        t = _norm_for_match(qtype)
        for k, name in (("version", "version"), ("版本", "version"), ("duplicate", "duplicate"),
                        ("重复", "duplicate"), ("metadata", "metadata"), ("元数据", "metadata"),
                        ("count", "count"), ("数量", "count"), ("file", "files")):
            if k in t:
                return name
    if any(k in low for k in ("版本", "version", "最新", "latest", "current", "which version", "替代",
                              "supersed", "revision", "哪一版", "哪版")):
        return "version"
    if any(k in low for k in ("重复", "duplicate", "副本", "别名", "alias", "相同", "identical",
                              "same content", "一样")):
        return "duplicate"
    if any(k in low for k in ("作者", "author", "年份", "year", "doi", "期刊", "journal", "标题",
                              "title", "metadata", "元数据", "发表")):
        return "metadata"
    if any(k in low for k in ("多少", "几个", "how many", "总数", "count", "数量", "共有")):
        return "count"
    if any(k in low for k in ("哪些文件", "list files", "列出", "有哪些文件", "which files",
                              "文件名", "list all")):
        return "files"
    return "search"


def answer_questions(questions, analysis, lib_items):
    """Generate answers grounded in evidence."""
    by_id = index_by_id(lib_items)
    answers = []
    for q in questions:
        qtext = q["question"]
        intent = classify_intent(qtext, q.get("qtype", ""))
        qset = set(tokenize(qtext))
        restrict = resolve_targets(q.get("targets"), lib_items)
        scope = [it for it in lib_items if it["id"] in restrict] if restrict else lib_items
        ans = {"qid": q["qid"], "question": qtext, "intent": intent,
               "source": q["source"], "found": False, "answer": "", "structured": None,
               "evidence": [], "supporting": [], "confidence": "low", "notes": []}
        mentioned = _items_mentioned(_norm_for_match(qtext), lib_items,
                                     analysis["metadata"]["records"])

        def passages_for(items, k=3):
            out = []
            ranked = score_query(list(qset), items)
            for s, iid, matched in ranked[:k]:
                ps = find_passages(by_id[iid], qset, top_k=1)
                if ps:
                    sc, a, b, quote, mt = ps[0]
                    out.append({"kind": "passage", "file": by_id[iid]["path"],
                                "line_start": a, "line_end": b, "quote": quote,
                                "sha256": by_id[iid]["sha256"], "score": round(s, 4),
                                "matched_terms": sorted(set(mt) | qset & set(mt))[:20]})
                    break
            # add more docs as supporting
            for s, iid, matched in ranked[:6]:
                if out and iid == by_id_id_from_path(out[0]["file"], by_id):
                    continue
                ps = find_passages(by_id[iid], qset, top_k=1)
                if ps:
                    sc, a, b, quote, mt = ps[0]
                    out.append({"kind": "passage", "file": by_id[iid]["path"],
                                "line_start": a, "line_end": b, "quote": quote,
                                "sha256": by_id[iid]["sha256"], "score": round(s, 4),
                                "matched_terms": sorted(set(mt))[:20]})
                if len(out) >= k:
                    break
            return out

        def by_id_id_from_path(p, byid):
            for iid, it in byid.items():
                if it["path"] == p:
                    return iid
            return None

        if intent == "version":
            chains = analysis["version_chains"]["chains"]
            pick = []
            for ch in chains:
                fam_ids = set(ch["item_ids"])
                if mentioned and fam_ids & set(mentioned):
                    pick.append(ch)
            if not pick and mentioned:
                pick = [ch for ch in chains if set(ch["item_ids"]) & set(mentioned)]
            if not pick:
                pick = [ch for ch in chains if ch["n_versions"] >= 2] or chains
            if pick:
                parts, ev = [], []
                for ch in pick[:3]:
                    cur = by_id.get(ch["current"], {})
                    parts.append(
                        f"当前版本：{cur.get('path', '?')}（sha256 {ch['current_sha256'][:12]}…）；"
                        f"版本链（{ch['n_versions']} 版）：" + " → ".join(v["path"] for v in ch["versions"])
                        + (f"；依据：{ch['basis']}" if ch.get("basis") else ""))
                    for e in ch.get("evidence", []):
                        if e.get("quote"):
                            ev.append({"kind": "note_line", "file": e["file"], "line": e["line"],
                                       "quote": e["quote"], "why": "admin version note"})
                ans["found"] = True
                ans["answer"] = "；".join(parts)
                ans["structured"] = {"chains": [{k: ch[k] for k in
                                                 ("family", "current", "n_versions", "versions",
                                                  "basis", "evidence") if k in ch} for ch in pick[:3]]}
                ans["evidence"] = ev[:8]
                ans["confidence"] = "high" if any(ch.get("n_versions", 0) >= 2 for ch in pick[:3]) else "medium"
                pass
        elif intent == "duplicate":
            groups = analysis["duplicates"]["exact_groups"]
            aliases = analysis["aliases"]["alias_entries"]
            hit_groups = []
            for g in groups:
                ids = set(g["files"])
                if mentioned and ids & set(mentioned):
                    hit_groups.append(g)
            if not hit_groups and mentioned:
                for g in groups:
                    names = " ".join(by_id[i]["name"].lower() for i in g["files"] if i in by_id)
                    if any(Path(by_id[m]["name"]).stem.lower() in names for m in mentioned if m in by_id):
                        hit_groups.append(g)
            if not hit_groups:
                hit_groups = [g for g in groups if len(g["files"]) > 1][:5]
            hit_aliases = [a for a in aliases if (not mentioned or set(a.get("item_ids", [])) & set(mentioned))]
            if hit_groups:
                parts = []
                for g in hit_groups[:3]:
                    paths = [by_id[i]["path"] for i in g["files"] if i in by_id]
                    parts.append(f"内容完全相同（sha256 {g['sha256'][:12]}…）：" + "、".join(paths)
                                 + f"；canonical={by_id.get(g.get('canonical'), {}).get('path', '?')}")
                ans["found"] = True
                ans["answer"] = "；".join(parts)
                ans["structured"] = {"exact_groups": hit_groups[:5], "aliases": hit_aliases[:10]}
                ans["confidence"] = "high"
            elif hit_aliases:
                ans["found"] = True
                ans["answer"] = "；".join(f"别名 {a['alias']} → {a['canonical']}（{a['basis']}）"
                                          for a in hit_aliases[:5])
                ans["structured"] = {"aliases": hit_aliases[:10]}
                ans["confidence"] = "medium"
            if not ans["found"]:
                ans["notes"].append("未发现重复/别名关系")
        elif intent == "metadata":
            targets = [i for i in mentioned if i in analysis["metadata"]["records"]]
            if not targets and restrict:
                targets = list(restrict)
            pick = targets[:5] if targets else []
            field_terms = {"作者": "authors", "author": "authors", "年份": "year", "year": "year",
                           "doi": "doi", "期刊": "venue", "journal": "venue", "标题": "title",
                           "title": "title", "项目": "project", "project": "project",
                           "关键词": "keywords", "keywords": "keywords"}
            want = []
            lowq = _norm_for_match(qtext)
            for k, v in field_terms.items():
                if k in lowq:
                    want.append(v)
            parts, ev, confs = [], [], []
            for iid in pick:
                rec = analysis["metadata"]["records"][iid]
                fields = rec["fields"]
                keys = want or [k for k in ("title", "authors", "year", "doi", "venue", "project") if k in fields]
                bits = []
                for k in keys:
                    if k in fields:
                        fv = fields[k]
                        bits.append(f"{k}={fv['value']}")
                        if fv.get("kind") == "metadata_table":
                            ev.append({"kind": "metadata_field", "file": fv["source"].split("#")[0],
                                       "ref": fv["source"], "field": k, "value": fv["value"]})
                        elif fv.get("quote"):
                            ev.append({"kind": "passage", "file": by_id[iid]["path"],
                                       "line_start": int(fv["source"].split("#L")[1])
                                       if "#L" in fv["source"] and fv["source"].split("#L")[1].isdigit() else 1,
                                       "line_end": int(fv["source"].split("#L")[1])
                                       if "#L" in fv["source"] and fv["source"].split("#L")[1].isdigit() else 1,
                                       "quote": fv["quote"], "sha256": by_id[iid]["sha256"]})
                        confs.append(fv.get("confidence", "low"))
                if bits:
                    parts.append(f"{by_id[iid]['path']}：" + "；".join(bits))
                    ans["found"] = True
            if ans["found"]:
                ans["answer"] = "；".join(parts)
                ans["evidence"] = ev[:10]
                ans["confidence"] = "high" if "high" in confs else ("medium" if "medium" in confs else "low")
                ans["structured"] = {"records": {i: analysis["metadata"]["records"][i] for i in pick[:5]}}
            else:
                ans["notes"].append("未找到该文件的元数据字段")
        elif intent == "count":
            counts = analysis["summary"]["counts"]
            lowq = _norm_for_match(qtext)
            key_map = {"文档": "documents", "文件": "files_total", "重复": "exact_duplicate_groups",
                       "版本": "families_with_versions", "问题": "questions", "元数据": "metadata_records"}
            keys = [v for k, v in key_map.items() if k in lowq] or \
                ["files_total", "documents", "exact_duplicate_groups", "families", "questions"]
            ans["found"] = True
            ans["answer"] = "；".join(f"{k}={counts.get(k, 0)}" for k in keys)
            ans["structured"] = {k: counts.get(k, 0) for k in keys}
            ans["confidence"] = "high"
        else:
            pass

        if intent in ("search", "files") or (not ans["found"] and intent in ("metadata", "duplicate", "version")):
            pss = passages_for(scope, k=3 if intent == "search" else 2)
            if pss:
                ans["found"] = True
                ans["answer"] = pss[0]["quote"]
                ans["evidence"] = pss[:2]
                ans["supporting"] = pss[1:3]
                ans["confidence"] = "high" if len(pss[0].get("matched_terms", [])) >= 2 else "medium"
                if intent == "files":
                    files_hit = []
                    for p in pss:
                        if p["file"] not in files_hit:
                            files_hit.append(p["file"])
                    ans["structured"] = {"files": files_hit, "intent": "files"}
            elif not ans["found"]:
                ans["answer"] = "未在资料库中找到支持该问题的原文片段（no supporting passage found）"
                ans["notes"].append("no evidence: answer left empty-by-evidence instead of guessing")
                ans["confidence"] = "low"

        if not ans["answer"]:
            ans["answer"] = "未在资料库中找到支持该问题的原文片段（no supporting passage found）"
        # target resolution notes
        if q.get("targets") and not restrict:
            ans["notes"].append(f"target files not resolved: {q.get('targets')}")
        answers.append(ans)
    return answers


# ------------------------------------------------------------- main analysis
def analyze(input_root: Path, discovery: dict, work: Path):
    files = load_inputs(input_root, discovery)
    by_path = index_by_path(files)
    lib_items = [f for f in files if f["role"] in LIB_ROLES]
    note_files = [f for f in files if f["role"] == "version_note"]
    alias_files = [f for f in files if f["role"] == "alias"]
    question_files = [f for f in files if f["role"] == "questions"]
    meta_files = [f for f in files if f["role"] == "metadata"]

    # ---------------- metadata
    metadata = build_metadata(files, lib_items)
    meta_paths = metadata["meta_paths"]
    meta_records = metadata["records"]
    meta_by_item = metadata["records"]

    # ---------------- families via union-find
    uf = UnionFind()
    for it in lib_items:
        uf.find(it["id"])
    fam_key_map = {}
    for it in lib_items:
        key = family_key_for_name(item_stem(it["name"]))
        fam_key_map.setdefault(key, []).append(it["id"])
    for key, ids in fam_key_map.items():
        for i in ids[1:]:
            uf.union(ids[0], i)

    # identical bytes are the same content regardless of name -> same family (aliases)
    by_sha_lib = {}
    for it in lib_items:
        by_sha_lib.setdefault(it["sha256"], []).append(it["id"])
    for sha, ids in by_sha_lib.items():
        for i in ids[1:]:
            uf.union(ids[0], i)

    # near-duplicate content links
    text_items = [it for it in lib_items if it.get("text") and it.get("shingles")]
    sh_map = {}
    for it in text_items:
        for sh in it["shingles"]:
            sh_map.setdefault(sh, []).append(it["id"])
    pair_hits = {}
    for sh, ids in sh_map.items():
        if 2 <= len(ids) <= 40:
            ids = sorted(set(ids))
            for a in range(len(ids)):
                for b in range(a + 1, len(ids)):
                    pair_hits[(ids[a], ids[b])] = pair_hits.get((ids[a], ids[b]), 0) + 1
    near_pairs = []
    by_id = index_by_id(lib_items)
    for (a, b), shared in pair_hits.items():
        ia, ib = by_id[a], by_id[b]
        if ia["sha256"] == ib["sha256"]:
            continue
        sa, sb = ia["shingles"], ib["shingles"]
        if not sa or not sb:
            continue
        sim = shared / (len(sa) + len(sb) - shared)
        if sim >= 0.75:
            near_pairs.append((sim, a, b))
            uf.union(a, b)
    near_pairs.sort(key=lambda x: (-x[0], x[1], x[2]))

    # explicit alias table: union alias & canonical targets
    alias_entries = []
    alias_warn = []
    item_by_path_l = {it["path"].lower(): it for it in lib_items}
    item_by_name_l = {}
    for it in lib_items:
        item_by_name_l.setdefault(it["name"].lower(), []).append(it)

    def resolve_item(ref: str):
        r = str(ref).strip().replace("\\", "/")
        if not r:
            return None
        cands = []
        rl = r.lower()
        if rl in item_by_path_l:
            cands.append(item_by_path_l[rl])
        if Path(rl).name in item_by_name_l:
            cands += item_by_name_l[Path(rl).name]
        if not cands:
            for it in lib_items:
                if it["path"].lower().endswith(rl) or Path(it["name"]).stem.lower() == Path(rl).stem.lower():
                    cands.append(it)
        return cands[0] if cands else None

    for af in alias_files:
        entries = parse_alias_file(af)
        for e in entries:
            a_it = resolve_item(e["alias"])
            c_it = resolve_item(e["canonical"])
            ent = {"alias": e["alias"], "canonical": e["canonical"], "basis": "alias_table",
                   "source": e["source"],
                   "alias_item": a_it["id"] if a_it else None,
                   "canonical_item": c_it["id"] if c_it else None}
            alias_entries.append(ent)
            if a_it and c_it and a_it["id"] != c_it["id"]:
                uf.union(c_it["id"], a_it["id"])
            if not a_it or not c_it:
                alias_warn.append(f"alias entry unresolved: {e['source']} ({e['alias']} -> {e['canonical']})")

    # metadata doc_id groups
    doc_id_groups = {}
    for it in lib_items:
        rec = meta_by_item.get(it["id"])
        if rec and rec.get("doc_id") and rec["doc_id"] != it["id"]:
            doc_id_groups.setdefault(rec["doc_id"], []).append(it["id"])
    for g, ids in doc_id_groups.items():
        for i in ids[1:]:
            uf.union(ids[0], i)
    # metadata rows may list several files via doc_id even without matching records

    # version notes
    note_edges, current_marks, note_warn = parse_version_notes(note_files, lib_items)
    for e in note_edges:
        if e["older"] in by_id and e["newer"] in by_id:
            uf.union(e["older"], e["newer"])

    # ---------------- build families
    fams = []
    for ids in uf.groups():
        ids = [i for i in ids if i in by_id]
        if not ids:
            continue
        # sort items by version key
        ids.sort(key=lambda i: version_sort_key(item_stem(by_id[i]["name"]), by_id[i].get("mtime_epoch", 0)))
        fams.append(ids)
    fams.sort(key=lambda ids: by_id[ids[0]]["path"].lower())

    families = []
    version_chains = []
    alias_group_list = []
    for fi, ids in enumerate(fams, start=1):
        fam_id = f"fam-{fi:03d}"
        fam_items = [by_id[i] for i in ids]
        keys = {family_key_for_name(item_stem(it["name"])) for it in fam_items}
        fam_key = sorted(keys)[0] if keys else item_stem(fam_items[0]["name"]).lower()
        # edges restricted to this family
        fedges = [e for e in note_edges if e["older"] in ids and e["newer"] in ids]
        # topological order honoring admin edges; stable by version key for unconstrained
        preds = {i: set() for i in ids}
        succs = {i: set() for i in ids}
        for e in fedges:
            if e["newer"] in preds and e["older"] in preds and e["older"] != e["newer"]:
                if e["older"] not in preds[e["newer"]]:
                    preds[e["newer"]].add(e["older"])
                    succs[e["older"]].add(e["newer"])
        remaining = set(ids)
        ordered = []
        keyfn = lambda i: version_sort_key(item_stem(by_id[i]["name"]), by_id[i].get("mtime_epoch", 0))
        guard = 0
        while remaining and guard < 10000:
            guard += 1
            ready = [i for i in remaining if not (preds[i] & remaining)]
            if not ready:
                # cycle in admin notes: break by sort key, record conflict
                pick = min(remaining, key=keyfn)
                note_warn.append(f"version-note cycle detected in {fam_id}; breaking at {pick}")
            else:
                pick = min(ready, key=keyfn)
            ordered.append(pick)
            remaining.discard(pick)
        # group consecutive identical-content items
        groups = []
        for i in ordered:
            if groups and by_id[groups[-1][0]]["sha256"] == by_id[i]["sha256"]:
                groups[-1].append(i)
            else:
                groups.append([i])
        versions = []
        for gi, g in enumerate(groups):
            rep = min(g, key=lambda i: canonical_key(by_id[i], meta_paths))
            aliases_in = [i for i in g if i != rep]
            versions.append({
                "version_index": gi + 1,
                "path": by_id[rep]["path"],
                "item_id": rep,
                "sha256": by_id[rep]["sha256"],
                "size": by_id[rep]["size"],
                "mtime": by_id[rep].get("mtime"),
                "aliases": [{"item_id": i, "path": by_id[i]["path"], "sha256": by_id[i]["sha256"]}
                            for i in aliases_in],
                "evidence": [],
            })
        # annotate evidence for consecutive steps
        for gi in range(1, len(versions)):
            prev_ids = groups[gi - 1]
            cur_ids = groups[gi]
            ev = [e for e in fedges if e["older"] in prev_ids and e["newer"] in cur_ids]
            basis = []
            if ev:
                versions[gi]["evidence"] = [e["evidence"] for e in ev]
                basis.append("admin_note")
            else:
                # infer reason: version tokens / dates / mtime / content similarity
                a, b = by_id[versions[gi - 1]["item_id"]], by_id[versions[gi]["item_id"]]
                ha, hb = parse_version_hints(item_stem(a["name"])), parse_version_hints(item_stem(b["name"]))
                if hb["version"] and ha["version"] and hb["version"] != ha["version"]:
                    basis.append("version_token")
                elif hb["date"] and ha["date"] and hb["date"] != ha["date"]:
                    basis.append("date_token")
                elif b.get("mtime_epoch", 0) != a.get("mtime_epoch", 0):
                    basis.append("mtime")
                if a["sha256"] != b["sha256"]:
                    basis.append("content_changed")
            if versions[gi]["evidence"]:
                basis = ["admin_note"]
            # diff summary between consecutive reps
            a, b = by_id[versions[gi - 1]["item_id"]], by_id[versions[gi]["item_id"]]
            diff = diff_summary(a, b)
            versions[gi]["diff_from_previous"] = diff
            versions[gi]["basis"] = basis or ["content_changed"]
        # current marks
        cur_override = None
        for cm in current_marks:
            if cm["item"] in ids:
                cur_override = cm
        current = versions[-1]["item_id"]
        if cur_override and any(cur_override["item"] in g for g in groups):
            current = cur_override["item"]
            versions[-1]["current_marked_by"] = cur_override["evidence"]
        # basis of whole chain
        chain_basis = []
        for v in versions[1:]:
            for b in v.get("basis", []):
                if b not in chain_basis:
                    chain_basis.append(b)
        family = {
            "family_id": fam_id,
            "family_key": fam_key,
            "item_ids": ids,
            "n_items": len(ids),
            "n_versions": len(versions),
            "current": current,
            "current_path": by_id[current]["path"],
            "versions": versions,
            "basis": chain_basis or (["singleton"] if len(versions) == 1 else []),
            "superseded_paths": [v["path"] for v in versions[:-1]],
            "alias_paths": [a["path"] for v in versions for a in v["aliases"]],
        }
        families.append(family)
        version_chains.append({
            "family": fam_id,
            "family_key": fam_key,
            "item_ids": ids,
            "n_versions": len(versions),
            "current": current,
            "current_path": by_id[current]["path"],
            "current_sha256": by_id[current]["sha256"],
            "versions": versions,
            "basis": chain_basis or (["singleton"] if len(versions) == 1 else []),
            "evidence": [e for v in versions for e in v.get("evidence", [])],
            "supersedes_edges": [{"older": e["older"], "newer": e["newer"], "basis": e["basis"],
                                  "evidence": e["evidence"]} for e in fedges],
        })
        for v in versions:
            for a in v["aliases"]:
                alias_group_list.append({
                    "alias_item": a["item_id"], "alias_path": a["path"],
                    "canonical_item": v["item_id"], "canonical_path": v["path"],
                    "basis": "identical_content_same_family", "sha256": v["sha256"],
                })

    # ---------------- duplicates (exact across ALL files with hashes)
    exact = {}
    for f in files:
        if f.get("sha256") and f.get("readable", True):
            exact.setdefault(f["sha256"], []).append(f)
    exact_groups = []
    for sha, g in sorted(exact.items(), key=lambda kv: (-len(kv[1]), kv[1][0]["path"])):
        if len(g) < 2:
            continue
        lib_g = [f for f in g if f["role"] in LIB_ROLES]
        rep_pool = lib_g or g
        canonical = min(rep_pool, key=lambda it: canonical_key(it, meta_paths))
        exact_groups.append({
            "sha256": sha, "size": g[0]["size"], "files": [f["id"] for f in g],
            "paths": [f["path"] for f in g], "roles": [f["role"] for f in g],
            "canonical": canonical["id"], "canonical_path": canonical["path"],
            "keep_rule": "non-copy name > referenced by metadata > shallower path > lexicographic",
            "empty_file": g[0]["size"] == 0,
        })
    # near duplicate groups
    nuf = UnionFind()
    for sim, a, b in near_pairs:
        nuf.union(a, b)
    near_groups = []
    for ids in nuf.groups():
        if len(ids) < 2:
            continue
        ids = sorted(ids)
        sims = [s for s, a, b in near_pairs if a in ids and b in ids]
        near_groups.append({
            "files": ids, "paths": [by_id[i]["path"] for i in ids],
            "max_similarity": round(max(sims), 4) if sims else None,
            "min_similarity": round(min(sims), 4) if sims else None,
            "basis": "5-token shingle Jaccard >= 0.75 on normalized text",
        })
    near_groups.sort(key=lambda g: (-(g["max_similarity"] or 0), g["paths"][0]))

    # ---------------- inventory & manifest
    inventory = {
        "input_root": discovery.get("input_root", ""),
        "n_files": len(files),
        "n_library_items": len(lib_items),
        "roles": discovery.get("counts", {}),
        "files": [{
            "id": f["id"], "path": f["path"], "name": f["name"], "ext": f["ext"],
            "role": f["role"], "size": f.get("size"), "sha256": f.get("sha256"),
            "mtime": f.get("mtime"), "is_text": f.get("is_text", False),
            "encoding": f.get("encoding"), "lossy": f.get("lossy", False),
            "readable": f.get("readable", True), "error": f.get("error"),
            "symlink": f.get("symlink", False), "lines": len(f.get("lines") or []),
            "family": None, "n_versions": None, "version_index": None,
            "is_current": None, "duplicate_of": None,
        } for f in files],
        "unreadable": [f["path"] for f in files if f["role"] == "unreadable"],
        "binary": [f["path"] for f in files if f["role"] == "binary"],
        "oversize": [f["path"] for f in files if f["role"] == "oversize"],
        "warnings": discovery.get("warnings", []),
    }
    inv_by_id = {r["id"]: r for r in inventory["files"]}
    # family/version annotation
    for fam in families:
        for vi, v in enumerate(fam["versions"], start=1):
            for iid in [v["item_id"]] + [a["item_id"] for a in v["aliases"]]:
                if iid in inv_by_id:
                    inv_by_id[iid]["family"] = fam["family_id"]
                    inv_by_id[iid]["n_versions"] = fam["n_versions"]
                    inv_by_id[iid]["version_index"] = vi
                    inv_by_id[iid]["is_current"] = (iid == fam["current"] or
                                                    any(iid == a["item_id"] for a in v["aliases"])) and vi == fam["n_versions"]
                    if iid != v["item_id"]:
                        inv_by_id[iid]["duplicate_of"] = v["item_id"]
    for g in exact_groups:
        for iid in g["files"]:
            if iid in inv_by_id and inv_by_id[iid].get("duplicate_of") is None and iid != g["canonical"]:
                inv_by_id[iid]["duplicate_of"] = g["canonical"]

    manifest_rows = []
    for f in files:
        rec = meta_records.get(f["id"]) if f["role"] in LIB_ROLES else None
        fields = rec["fields"] if rec else {}
        inv = inv_by_id[f["id"]]
        manifest_rows.append({
            "id": f["id"], "path": f["path"], "role": f["role"], "size": f.get("size") or 0,
            "sha256": f.get("sha256") or "", "mtime": f.get("mtime") or "",
            "is_text": "true" if f.get("is_text") else "false",
            "family": inv["family"] or "", "version": inv["version_index"] or "",
            "of_versions": inv["n_versions"] or "", "is_current": ("true" if inv["is_current"] else
                                                                   ("false" if inv["is_current"] is not None else "")),
            "duplicate_of": inv["duplicate_of"] or "",
            "title": (fields.get("title") or {}).get("value", "") if fields else "",
            "authors": (fields.get("authors") or {}).get("value", "") if fields else "",
            "year": (fields.get("year") or {}).get("value", "") if fields else "",
            "doi": (fields.get("doi") or {}).get("value", "") if fields else "",
            "metadata_sources": ";".join(sorted({v["source"] for v in fields.values()})) if fields else "",
        })

    # ---------------- questions
    raw_questions = []
    for qf in question_files:
        raw_questions.extend(parse_question_file(qf))
    # case.json questions as fallback
    if not raw_questions:
        case = read_json(input_root / "case.json", default={}) or {}
        cq = case.get("questions") if isinstance(case, dict) else None
        if isinstance(cq, list):
            for i, q in enumerate(cq):
                if isinstance(q, str):
                    raw_questions.append({"qid": f"Q{i + 1}", "question": q, "targets": [],
                                          "source": "case.json#questions", "raw_line": None})
                elif isinstance(q, dict):
                    qtext = cell(q, QUESTION_KEYS)
                    if qtext:
                        raw_questions.append({"qid": cell(q, QID_KEYS) or f"Q{i + 1}", "question": qtext,
                                              "targets": [], "source": f"case.json#questions[{i}]",
                                              "raw_line": None})
    # stable question ids
    seen_qid = {}
    for i, q in enumerate(raw_questions, start=1):
        qid = str(q["qid"])
        if qid in seen_qid:
            qid = f"{qid}-{seen_qid[qid] + 1}"
        seen_qid[qid] = seen_qid.get(qid, 0) + 1
        q["qid"] = qid

    # ---------------- summary counts (needed by count intent)
    counts = {
        "files_total": len(files),
        "documents": len(lib_items),
        "text_documents": sum(1 for it in lib_items if it.get("text") is not None),
        "binary_documents": sum(1 for it in lib_items if it.get("text") is None),
        "metadata_files": len(meta_files),
        "version_note_files": len(note_files),
        "alias_files": len(alias_files),
        "question_files": len(question_files),
        "workorder_files": sum(1 for f in files if f["role"] == "workorder"),
        "questions": len(raw_questions),
        "exact_duplicate_groups": len(exact_groups),
        "near_duplicate_groups": len(near_groups),
        "alias_entries": len(alias_entries) + len(alias_group_list),
        "families": len(families),
        "families_with_versions": sum(1 for c in version_chains if c["n_versions"] > 1),
        "current_documents": sum(1 for f in lib_items if inv_by_id[f["id"]]["is_current"]),
        "superseded_documents": sum(1 for f in lib_items if inv_by_id[f["id"]]["is_current"] is False),
        "metadata_records": len(meta_records),
        "metadata_table_records": metadata["table_records"],
        "metadata_conflicts": len(metadata["conflicts"]),
        "unmatched_metadata_records": len(metadata["unmatched_records"]),
        "skipped_files": sum(1 for f in files if f["role"] in ("unreadable", "oversize")),
    }

    alias_doc = {
        "alias_entries": alias_entries,
        "content_alias_groups": alias_group_list,
        "exact_duplicates_within_family": [
            {"family": c["family"], "sha256": c["current_sha256"], "aliases": g}
            for c in version_chains for g in [c["versions"][-1]["aliases"]] if g],
        "warnings": alias_warn,
    }
    duplicates_doc = {
        "exact_groups": exact_groups,
        "near_groups": near_groups,
        "criteria": {"exact": "sha256 of raw bytes; identical bytes are the same content regardless of name",
                     "near": "5-token shingle Jaccard >= 0.75 on NFKC-lowercased whitespace-collapsed text",
                     "not_by_filename": "names are never used as duplicate evidence"},
    }
    version_doc = {
        "chains": version_chains,
        "order_basis_precedence": ["admin_note", "version_token/date_token", "mtime", "content_similarity"],
        "note_files": [f["path"] for f in note_files],
        "warnings": note_warn,
    }
    family_doc = {"families": families}

    # index
    idx = build_index(lib_items)

    analysis = {
        "files": files,
        "lib_items": lib_items,
        "families": families,
        "family_doc": family_doc,
        "version_chains": version_doc,
        "duplicates": duplicates_doc,
        "aliases": alias_doc,
        "metadata": metadata,
        "inventory": inventory,
        "manifest_rows": manifest_rows,
        "questions": raw_questions,
        "index": idx,
        "summary": {"counts": counts},
        "case": read_json(input_root / "case.json", default={}) or {},
        "discovery": discovery,
    }
    answers = answer_questions(raw_questions, analysis, lib_items)
    analysis["answers"] = answers
    counts["answers_found"] = sum(1 for a in answers if a["found"])
    counts["answers_not_found"] = sum(1 for a in answers if not a["found"])
    return analysis


def diff_summary(a: dict, b: dict):
    """Cheap deterministic diff summary between two versions."""
    if a.get("sha256") == b.get("sha256"):
        return {"identical_content": True, "added_lines": 0, "removed_lines": 0, "first_change_line": None}
    if a.get("text") is None or b.get("text") is None:
        return {"identical_content": False, "textual_diff": False, "note": "binary or non-text content"}
    al = (a.get("lines") or [])[:4000]
    bl = (b.get("lines") or [])[:4000]
    sm = difflib.SequenceMatcher(None, al, bl, autojunk=False)
    added = removed = 0
    first = None
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        if tag in ("replace", "delete"):
            removed += i2 - i1
        if tag in ("replace", "insert"):
            added += j2 - j1
        if first is None:
            first = {"line": i1 + 1, "change": tag,
                     "old": "\n".join(al[i1:min(i2, i1 + 3)])[:400],
                     "new": "\n".join(bl[j1:min(j2, j1 + 3)])[:400]}
    return {"identical_content": False, "textual_diff": True, "added_lines": added,
            "removed_lines": removed, "first_change": first,
            "similarity_ratio": round(sm.ratio(), 4) if al or bl else 1.0,
            "compared_lines": [len(al), len(bl)]}


def determine_ops(case: dict, workorder_text: str):
    """Which operations the case workorder asks for (all by default)."""
    text = (workorder_text or "")
    for k in ("task_instruction", "task", "instructions", "objective", "topic"):
        v = case.get(k) if isinstance(case, dict) else None
        if isinstance(v, str):
            text += "\n" + v
    for k in ("operations", "requests", "tasks", "workorder", "requested_operations"):
        v = case.get(k) if isinstance(case, dict) else None
        if isinstance(v, list):
            text += "\n" + " ".join(str(x) for x in v)
        elif isinstance(v, str):
            text += "\n" + v
    ops = {"inventory": True, "dedupe": True, "versions": True, "metadata": True,
           "index": True, "organize": True, "verify": True, "recover": False}
    if re.search(r"recover|restore|repair|恢复|修复|找回|补回", text, re.I):
        ops["recover"] = True
    return ops
