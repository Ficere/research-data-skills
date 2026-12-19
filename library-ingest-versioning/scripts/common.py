#!/usr/bin/env python3
"""Shared helpers for the research-library skill (Python 3 standard library only).

Deterministic: no wall-clock timestamps are written into deliverables. File times
come from the input stat() values; provenance comes from the input paths.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import unicodedata
from pathlib import Path

TEXT_EXT = {".txt", ".md", ".markdown", ".rst", ".csv", ".tsv", ".json", ".jsonl", ".yaml",
            ".yml", ".xml", ".html", ".htm", ".xml", ".bib", ".tex", ".log", ".ini", ".cfg",
            ".toml", ".sql", ".py", ".r", ".sas", ".do", ".readme", ""}
BINARY_EXT = {".pdf", ".docx", ".doc", ".xlsx", ".xls", ".pptx", ".ppt", ".png", ".jpg",
              ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".zip", ".gz", ".tar", ".bz2",
              ".7z", ".db", ".sqlite", ".sqlite3", ".npy", ".npz", ".parquet", ".h5",
              ".hdf5", ".mat", ".dcm", ".mzml", ".fasta", ".fq", ".bam", ".woff", ".ttf"}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def read_bytes(path: Path) -> bytes:
    with open(path, "rb") as fh:
        return fh.read()


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def read_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except Exception:
        return default


def iso_from_mtime(ts: float) -> str:
    import datetime
    return datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def rel_posix(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except Exception:
        return path.as_posix()


def looks_binary(data: bytes) -> bool:
    if not data:
        return False
    head = data[:8192]
    if b"\x00" in head:
        return True
    bad = sum(1 for b in head if b < 9 or (13 < b < 32))
    return bad / max(1, len(head)) > 0.05


def decode_bytes(data: bytes):
    """Best-effort text decode. Returns (text|None, encoding, lossy, reason)."""
    if data.startswith(b"\xef\xbb\xbf"):
        try:
            return data.decode("utf-8-sig"), "utf-8-sig", False, ""
        except UnicodeDecodeError:
            pass
    if data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        try:
            return data.decode("utf-16"), "utf-16", False, ""
        except UnicodeDecodeError:
            pass
    if looks_binary(data):
        return None, None, True, "binary-bytes"
    for enc in ("utf-8", "gb18030", "big5", "shift_jis"):
        try:
            return data.decode(enc), enc, False, ""
        except UnicodeDecodeError:
            continue
    try:
        text = data.decode("cp1252")
        return text, "cp1252", True, "fallback-encoding"
    except UnicodeDecodeError:
        text = data.decode("latin-1")
        return text, "latin-1", True, "fallback-encoding"


def norm_text(text: str) -> str:
    """Normalization for duplicate detection: NFKC, lowercase, collapse whitespace."""
    t = unicodedata.normalize("NFKC", text).lower()
    t = re.sub(r"\s+", " ", t).strip()
    return t


def norm_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def line_spans(text: str):
    """[(line_no, line_text)] with line numbers starting at 1."""
    return list(enumerate(text.splitlines(), start=1))


def detect_delimiter(first_line: str) -> str:
    counts = {d: first_line.count(d) for d in (",", ";", "\t", "|")}
    best = max(counts, key=lambda d: counts[d])
    return best if counts[best] > 0 else ","


def parse_table(text: str):
    text = text.lstrip("\ufeff")
    lines = text.splitlines()
    first = next((ln for ln in lines if ln.strip()), "")
    delim = detect_delimiter(first)
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    rows = [row for row in reader if any(c.strip() for c in row)]
    if not rows:
        return [], []
    header = [c.strip() for c in rows[0]]
    body = []
    for row in rows[1:]:
        row = [c.strip() for c in row]
        if len(row) < len(header):
            row += [""] * (len(header) - len(row))
        body.append(dict(zip(header, row)))
    return header, body


def cell(row: dict, names) -> str:
    for n in names:
        for k in row:
            if k.lower() == n.lower() and str(row.get(k, "")).strip() != "":
                return str(row[k]).strip()
    return ""


# ---------------------------------------------------------------- tokenization
STOP_EN = set("""a an the of and or to in on for with by from as is are was were be been being
this that these those it its at which what who whom how many does do did can could should would will
not no nor but if then than into about over under between among per vs via we you they he she i
me my our your their them his her there here when where why all any each some such only own same
so too very just also more most other please list find give show tell according""".split())
STOP_CJK = {"的", "了", "是", "在", "和", "与", "及", "或", "中", "对", "等", "为", "将", "由", "以",
            "其", "该", "这", "那", "哪些", "什么", "多少", "如何", "怎么", "是否", "有", "无", "请",
            "问", "找出", "列出", "说明", "一下", "一个", "这个", "那个", "可以", "需要", "根据",
            "文件", "资料", "记录", "信息", "内容", "里", "中", "上", "下", "吗", "呢", "啊"}
CJK_RUN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
WORD_RE = re.compile(r"[a-z0-9][a-z0-9._\-]*")


def tokenize(text: str):
    """Lowercase ASCII words (len>=2) + CJK bigrams (unigram for single chars)."""
    out = []
    low = unicodedata.normalize("NFKC", text).lower()
    for m in WORD_RE.finditer(low):
        w = m.group(0).strip("._-")
        if len(w) >= 2 and w not in STOP_EN:
            out.append(w)
    for m in CJK_RUN.finditer(low):
        run = m.group(0)
        if len(run) == 1:
            if run not in STOP_CJK:
                out.append(run)
            continue
        for i in range(len(run) - 1):
            bg = run[i:i + 2]
            if bg not in STOP_CJK:
                out.append(bg)
    return out


def jaccard(a: set, b: set) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def shingles(tokens, k: int = 5) -> set:
    t = [x for x in tokens if x]
    if len(t) < k:
        return {" ".join(t)} if t else set()
    return {" ".join(t[i:i + k]) for i in range(len(t) - k + 1)}


# -------------------------------------------------------------- version parsing
CORE_VERSION_RE = re.compile(r"(?<![a-z0-9])(?:v|ver|version|rev|r)[._-]?(\d+(?:[._]\d+)*)(?![a-z0-9])", re.I)
DATE_TOKEN_RE = re.compile(r"(?<!\d)(20\d{2})[-_.]?(\d{2})[-_.]?(\d{2})(?!\d)")
PAREN_NUM_RE = re.compile(r"[ _-]*[\(\uff08](\d+)[\)\uff09]\s*$")
STAGE_WORDS = {"draft": 0, "初稿": 0, "草稿": 0, "review": 1, "审稿": 1, "rc": 1,
               "final": 2, "终稿": 2, "最终版": 2, "最终": 2, "定稿": 2, "终版": 2,
               "published": 3, "accepted": 3, "发表": 3, "正式版": 3, "已发表": 3}
COPY_WORDS = {"copy", "backup", "bak", "old", "new", "duplicate", "dup", "副本", "备份", "旧版",
              "新版", "拷贝", "复制", "copy1", "copy2"}
VERSIONISH_RE = re.compile(
    r"(?<![a-z0-9])(?:v|ver|version|rev)[._-]?\d+(?:[._]\d+)*(?![a-z0-9])"
    r"|[ _-]*[\(\uff08](?:\d+|copy|backup|副本|备份|旧版|新版)[\)\uff09]"
    r"|(?<=[a-z0-9\u4e00-\u9fff])[._ -](?:copy|backup|bak|old|new|duplicate|dup|副本|备份|旧版|新版)"
    r"$", re.I)


def strip_version_markers(stem: str) -> str:
    s = stem
    prev = None
    while s != prev:
        prev = s
        s = VERSIONISH_RE.sub("", s)
        s = DATE_TOKEN_RE.sub("", s)
        s = re.sub(r"[\s._-]+$", "", s)
    return s or stem


def family_key_for_name(stem: str) -> str:
    base = strip_version_markers(stem)
    base = unicodedata.normalize("NFKC", base).lower()
    base = re.sub(r"[\s._-]+", "_", base).strip("_")
    return base or stem.lower()


def parse_version_hints(stem: str):
    """Return dict(version_tuple, stage_rank, date, raw_tokens)."""
    low = unicodedata.normalize("NFKC", stem).lower()
    m = CORE_VERSION_RE.search(low)
    vt = tuple(int(x) for x in re.split(r"[._]", m.group(1))) if m else ()
    stage = None
    for w, rank in STAGE_WORDS.items():
        if w in low:
            stage = rank if stage is None else max(stage, rank)
    dates = []
    for dm in DATE_TOKEN_RE.finditer(low):
        y, mo, d = (int(dm.group(1)), int(dm.group(2)), int(dm.group(3)))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            dates.append(y * 10000 + mo * 100 + d)
    paren = PAREN_NUM_RE.search(stem)
    paren_n = int(paren.group(1)) if paren else 0
    return {"version": vt, "stage": stage, "date": max(dates) if dates else 0,
            "paren": paren_n, "has_token": bool(vt or stage is not None or dates or paren)}


def version_sort_key(stem: str, mtime: float):
    h = parse_version_hints(stem)
    vt = h["version"] + (0,) * (4 - len(h["version"])) if h["version"] else (0, 0, 0, 0)
    return (h["date"], vt, h["stage"] if h["stage"] is not None else -1, h["paren"], mtime, stem.lower())


def safe_stem(name: str) -> str:
    base = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff._-]+", "_", name).strip("._") or "file"
    return base[:120]
