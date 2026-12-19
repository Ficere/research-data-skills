#!/usr/bin/env python3
"""Index every input file: hash, role, extracted text, metadata, aliases, version notes.

Writes <work>/library.json with one record per file:
  file_id, path, name, sha256, bytes, mtime, ext, kind, extract_method/status,
  role, title, year, authors, identifiers, aliases, notes, supersedes/behind,
  text_chars, text_excerpt, blocks (paragraphs with line refs; work-only).

Metadata sources (all optional, any shape): case.json `metadata` (list/dict),
metadata CSV/JSON files keyed by filename, filename/year/title guesses, and
mentions/notes found inside administrative documents.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import mllib as L  # noqa: E402

ADMIN_HINTS = ("admin", "version", "notes", "changelog", "changes", "readme", "history", "manifest", "catalog", "alias", "aliases", "workorder", "work_order", "brief")
META_HINTS = ("metadata", "catalog", "manifest", "index", "inventory")
VERSION_RE = re.compile(r"(?i)(?:^|[^a-z0-9])(v(?:ersion)?[ _\-]?(\d+(?:\.\d+)?)|draft|revised|revision|final|accepted|published|submitted|proof|corrected|updated|preprint)(?:[^a-z0-9]|$)")
DATE_RE = re.compile(r"(20\d{2})[-_.]?(\d{2})[-_.]?(\d{2})?")
STATE_SCORE = {"draft": 1, "preprint": 1, "submitted": 2, "revised": 2, "revision": 2, "corrected": 3,
               "updated": 3, "accepted": 4, "final": 5, "proof": 5, "published": 6}


def classify_role(path: str):
    low = path.lower()
    name = Path(low).name
    if low == "task.md":
        return "task"
    if name in ("case.json", "input.json", "metadata.json") or name.startswith("case"):
        return "case_meta"
    if any(h in name for h in ("workorder", "work_order", "brief", "instructions")):
        return "workorder"
    if any(h in name for h in ("alias",)):
        return "alias_table"
    if any(h in name for h in ("metadata", "catalog", "manifest", "inventory")):
        return "metadata"
    if any(h in name for h in ("admin", "version", "notes", "changelog", "changes", "readme", "history", "revision")):
        return "admin_note"
    return "document"


def kind_of(path: str):
    ext = Path(path).suffix.lower().lstrip(".")
    return ext or "none"


def parse_version(text: str):
    m = VERSION_RE.search(text or "")
    if not m:
        return "", None
    tok = m.group(1).lower().replace(" ", "_").replace("-", "_")
    if tok.startswith("v"):
        try:
            return "v" + m.group(2).replace(".", "_"), float(m.group(2))
        except Exception:
            return tok, None
    return tok, float(STATE_SCORE.get(tok, 0))


def parse_date(text: str):
    m = DATE_RE.search(text or "")
    if not m:
        return ""
    y, mo, d = m.group(1), m.group(2), m.group(3) or "01"
    return f"{y}-{mo}-{d}"


def collect_metadata_sources(inp: Path, files: list[dict], case: dict) -> list[dict]:
    """Return list of metadata dicts (each may contain filename/title/...)."""
    out = []
    for key in ("metadata", "catalog", "file_metadata", "documents"):
        v = case.get(key)
        if isinstance(v, list):
            for x in v:
                if isinstance(x, dict):
                    out.append(x)
        elif isinstance(v, dict):
            for name, val in v.items():
                if isinstance(val, dict):
                    out.append({"file": name, **val})
    for f in files:
        if f["ext"] == ".csv":
            p = inp / f["path"]
            try:
                rows = list(csv.DictReader(io.StringIO(p.read_text(encoding="utf-8", errors="replace"))))
            except Exception:
                continue
            if not rows:
                continue
            keys = {k.lower().strip() for k in rows[0].keys() if k}
            if keys & {"file", "filename", "path", "name"} and keys & {"title", "year", "authors", "author", "doi", "version", "date", "alias", "aliases"}:
                for r in rows:
                    out.append({str(k).lower().strip(): v for k, v in r.items() if k})
        elif f["ext"] in (".json", ".jsonl") and f["ext"] == ".json":
            d = L.read_json(inp / f["path"])
            if isinstance(d, list) and d and all(isinstance(x, dict) for x in d):
                if any(any(k in x for k in ("title", "year", "authors", "doi", "version")) for x in d):
                    for x in d:
                        out.append(x)
            elif isinstance(d, dict):
                for k, v in d.items():
                    if isinstance(v, list):
                        for x in v:
                            if isinstance(x, dict) and any(kk in x for kk in ("title", "year", "authors", "doi", "version")):
                                out.append(x)
    return out


def match_meta(rec: dict, metas: list[dict]):
    cands = {rec["path"], Path(rec["path"]).name, rec["file_id"]}
    hit = None
    for m in metas:
        for k in ("file", "filename", "path", "name", "file_id"):
            if str(m.get(k) or "").strip() in cands:
                hit = m
                break
        if hit:
            break
    return hit or {}


def parse_case_notes(case: dict):
    """Extract explicit alias/version relations from case.json."""
    notes = []
    for key in ("version_notes", "administrative_notes", "admin_notes", "version_history", "supersedes", "notes"):
        v = case.get(key)
        if isinstance(v, list):
            for x in v:
                if isinstance(x, dict):
                    notes.append(x)
                elif isinstance(x, str) and x.strip():
                    notes.append({"text": x})
        elif isinstance(v, str) and v.strip():
            notes.append({"text": v})
        elif isinstance(v, dict):
            for k, val in v.items():
                if isinstance(val, dict):
                    notes.append({"from": k, **val})
                else:
                    notes.append({"from": k, "to": val})
    return notes


def parse_alias_map(case: dict):
    """{alias_name -> canonical_name} entries from case.json and alias files."""
    out = []
    for key in ("aliases", "alias_map", "file_aliases", "renames", "renamed"):
        v = case.get(key)
        if isinstance(v, dict):
            for a, b in v.items():
                if isinstance(b, list):
                    for x in b:
                        out.append({"alias": str(x), "canonical": str(a)})
                else:
                    out.append({"alias": str(a), "canonical": str(b)})
        elif isinstance(v, list):
            for x in v:
                if isinstance(x, dict):
                    out.append({"alias": str(x.get("alias") or x.get("from") or ""), "canonical": str(x.get("canonical") or x.get("to") or x.get("target") or "")})
                elif isinstance(x, str) and "->" in x:
                    a, b = x.split("->", 1)
                    out.append({"alias": a.strip(), "canonical": b.strip()})
    return [x for x in out if x["alias"] and x["canonical"]]


def scan_note_mentions(records: list[dict]):
    """Scan admin/notes files for mentions of other files; extract supersedes/alias lines."""
    docs = [r for r in records if r["role"] in ("admin_note", "case_meta", "metadata", "alias_table", "workorder", "task")]
    names = [(r["file_id"], r["path"], r["name"]) for r in records]
    edges, aliases, lines_out = [], [], []
    for d in docs:
        text = d.get("text") or d.get("_text") or ""
        for line in text.splitlines():
            s = line.strip()
            if not s:
                continue
            low = s.lower()
            mentioned = [(fid, p, n) for fid, p, n in names if fid != d["file_id"] and (n in s or p in s)]
            if not mentioned:
                continue
            if any(k in low for k in ("supersed", "replace", "no longer", "obsolete", "deprecat", "instead of", "older", "previous", "earlier")):
                if len(mentioned) >= 2:
                    a, b = mentioned[0], mentioned[1]
                    # direction: "A supersedes B" -> A newer; "B is superseded by A" -> A newer
                    if re.search(r"superseded\s+by", low) or re.search(r"replaced\s+by", low):
                        newer, older = a, b
                    else:
                        newer, older = a, b
                    edges.append({"newer": newer[0], "older": older[0], "text": s, "source": d["file_id"]})
                elif len(mentioned) == 1:
                    f = mentioned[0]
                    lines_out.append({"file_id": f[0], "text": s, "source": d["file_id"], "kind": "note"})
            if any(k in low for k in ("alias", "also known as", "a.k.a", "renamed", "duplicate", "copy of", "same as")):
                if len(mentioned) >= 2:
                    a, b = mentioned[0], mentioned[1]
                    aliases.append({"alias": b[1], "canonical": a[1], "text": s, "source": d["file_id"]})
                elif len(mentioned) == 1:
                    aliases.append({"alias": mentioned[0][2], "canonical": "", "text": s, "source": d["file_id"]})
            if any(k in low for k in ("version", "supersed", "draft", "final", "alias", "duplicate")):
                for fid, p, n in mentioned:
                    lines_out.append({"file_id": fid, "text": s, "source": d["file_id"], "kind": "note"})
    return edges, aliases, lines_out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="/input")
    ap.add_argument("--work", default="/app/work")
    a = ap.parse_args()
    inp, work = Path(a.input), Path(a.work)
    manifest = L.read_json(work / "input_manifest.json", {}) or {}
    files = manifest.get("files") or []
    case_info = L.read_json(work / "case_info.json", {}) or {}
    case = case_info.get("case") or {}
    metas = collect_metadata_sources(inp, files, case)
    records = []
    for i, f in enumerate(files, start=1):
        p = inp / f["path"]
        text, method, status = L.extract_text(p)
        role = classify_role(f["path"])
        m = match_meta({**f, "file_id": f"F{i:02d}"}, metas)
        rec = {
            "file_id": f"F{i:02d}", "path": f["path"], "name": p.name,
            "sha256": f["sha256"], "bytes": f["bytes"], "mtime": f["mtime"], "ext": f["ext"],
            "kind": kind_of(f["path"]),
            "role": role,
            "readable": status == "ok",
            "extract_method": method, "extract_status": status,
            "text_chars": len(text),
            "text_excerpt": text[:6000],
            "title": L.guess_title(p, text, m),
            "year": L.guess_year(p, text, m),
            "authors": str(m.get("authors") or m.get("author") or "").strip(),
            "identifiers": {k: str(m.get(k)) for k in ("doi", "arxiv", "pmid", "isbn") if str(m.get(k) or "").strip()},
            "aliases": [],
            "notes": [],
            "meta_version": str(m.get("version") or "").strip(),
            "meta_date": str(m.get("date") or "").strip(),
        }
        # identifiers from text
        if not rec["identifiers"].get("doi"):
            dm = re.search(r"10\.\d{4,9}/[^\s,;)\]]+", text or "")
            if dm:
                rec["identifiers"]["doi"] = dm.group(0).rstrip(".")
        vtok, vscore = parse_version(rec["name"] + " " + rec["meta_version"])
        rec["version_token"] = vtok or (rec["meta_version"] or "")
        rec["version_score"] = vscore if vscore is not None else None
        rec["date_token"] = parse_date(rec["name"]) or parse_date(rec["meta_date"]) or ""
        records.append(rec)
        records[-1]["_text"] = text  # work-only, stripped before writing public index
    # explicit case aliases + notes
    alias_entries = parse_alias_map(case) + parse_case_notes(case)
    # scan note mentions
    edges, scanned_aliases, lines_out = scan_note_mentions(records)
    alias_entries += [{"alias": x["alias"], "canonical": x["canonical"]} for x in scanned_aliases if x.get("canonical")]
    # attach aliases: entries whose alias matches a record name/path -> alias field
    name_to_id = {}
    for r in records:
        name_to_id[r["name"]] = r["file_id"]
        name_to_id[r["path"]] = r["file_id"]
        name_to_id[r["file_id"]] = r["file_id"]
    canonical_aliases = []
    for e in alias_entries:
        a_id = name_to_id.get(str(e.get("alias")))
        c_id = name_to_id.get(str(e.get("canonical"))) if e.get("canonical") else None
        alias_str = str(e.get("alias") or "")
        if a_id and alias_str:
            r = next(x for x in records if x["file_id"] == a_id)
            if c_id and c_id != a_id:
                r["aliases"].append({"alias_of": c_id, "type": "alias", "source": "case"})
                canonical_aliases.append({"alias": alias_str, "alias_id": a_id, "canonical": e.get("canonical"), "canonical_id": c_id})
            elif not c_id:
                r["notes"].append({"type": "alias_note", "text": alias_str})
    # supersedes edges from case notes/dicts
    for n in parse_case_notes(case):
        newer = n.get("newer") or n.get("supersedes") or n.get("from") or n.get("new") or ""
        older = n.get("older") or n.get("superseded") or n.get("to") or n.get("old") or ""
        if newer and older:
            nid, oid = name_to_id.get(str(newer)), name_to_id.get(str(older))
            if nid and oid and nid != oid:
                edges.append({"newer": nid, "older": oid, "text": n.get("text") or f"{newer} supersedes {older}", "source": "case"})
    # supersedes/replaces patterns inside free-text case notes
    for n in parse_case_notes(case):
        txt = str(n.get("text") or "")
        if not txt:
            continue
        for m in re.finditer(r"([^\s;,\"']+\.[A-Za-z0-9]+)\s+(?:supersedes|replaces)\s+([^\s;,\"']+\.[A-Za-z0-9]+)", txt, re.I):
            nid, oid = name_to_id.get(m.group(1)), name_to_id.get(m.group(2))
            if nid and oid and nid != oid:
                edges.append({"newer": nid, "older": oid, "text": txt, "source": "case"})
        for m in re.finditer(r"([^\s;,\"']+\.[A-Za-z0-9]+)\s+(?:is\s+)?superseded\s+by\s+([^\s;,\"']+\.[A-Za-z0-9]+)", txt, re.I):
            oid, nid = name_to_id.get(m.group(1)), name_to_id.get(m.group(2))
            if nid and oid and nid != oid:
                edges.append({"newer": nid, "older": oid, "text": txt, "source": "case"})
    # attach notes (mention lines) to files
    for ln in lines_out:
        for r in records:
            if r["file_id"] == ln["file_id"]:
                r["notes"].append({"type": ln["kind"], "text": ln["text"], "source": ln["source"]})
    # case-level notes mentioning files
    for n in parse_case_notes(case):
        txt = n.get("text") or json.dumps(n, ensure_ascii=False)
        for r in records:
            if r["name"] in txt and r["role"] not in ("task", "case_meta"):
                r["notes"].append({"type": "admin_note", "text": txt[:400], "source": "case"})
    # write work library (with _text)
    work_records = [{**r, "text": r.pop("_text")} for r in records]
    for r in work_records:
        r["blocks"] = []
        for bi, para in enumerate([p.strip() for p in re.split(r"\n\s*\n", r["text"]) if p.strip()], start=1):
            r["blocks"].append({"block_id": f"{r['file_id']}.B{bi:03d}", "text": para})
    L.write_json(work / "library.json", {
        "input": str(inp), "case_id": case_info.get("case_id"),
        "records": work_records,
        "supersedes_edges": edges,
        "alias_entries": canonical_aliases,
        "metadata_sources": len(metas),
        "counts": {"files": len(work_records), "readable": sum(1 for r in work_records if r["readable"]),
                   "unique_sha": len({r["sha256"] for r in work_records})},
    })
    print(f"files={len(records)} readable={sum(1 for r in records if r['readable'])} "
          f"unique_sha={len({r['sha256'] for r in records})} metas={len(metas)} "
          f"supersedes_edges={len(edges)} alias_entries={len(canonical_aliases)}")
    for r in records:
        print(f"  {r['file_id']} {r['path']} role={r['role']} status={r['extract_status']} "
              f"title={r['title'][:40]!r} year={r['year']} v={r['version_token']} edges={len(r['notes'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
