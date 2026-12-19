#!/usr/bin/env python3
"""Shared helpers for the research-materials management skill (stdlib only)."""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
import zipfile
import zlib
from pathlib import Path

TEXT_EXTS = {".md", ".markdown", ".txt", ".text", ".rst", ".html", ".htm", ".xml",
             ".json", ".jsonl", ".csv", ".tsv", ".yaml", ".yml", ".tex", ".bib", ".ris", ".log"}
DOC_EXTS = {".pdf", ".docx", ".doc", ".pptx", ".xlsx"}
IGNORE_NAMES = {".DS_Store", "Thumbs.db"}


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_json(path, default=None):
    p = Path(path)
    if not p.is_file():
        return default
    try:
        return json.loads(p.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return default


def write_json(path, obj):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return p


def write_text(path, text):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def normalize_text(text: str, *, lower: bool = True) -> str:
    if not text:
        return ""
    t = unicodedata.normalize("NFKC", str(text)).replace("\u00ad", "")
    for a, b in (("\u2018", "'"), ("\u2019", "'"), ("\u201c", '"'), ("\u201d", '"'),
                 ("\u2010", "-"), ("\u2011", "-"), ("\u2012", "-"), ("\u2013", "-"),
                 ("\u2014", "-"), ("\u2212", "-"), ("\u00a0", " "), ("\u202f", " "),
                 ("\u2009", " "), ("\u200b", ""), ("\ufeff", "")):
        t = t.replace(a, b)
    t = re.sub(r"\s+", " ", t).strip()
    return t.lower() if lower else t


def quote_in_text(quote: str, text: str) -> bool:
    q = normalize_text(quote)
    return bool(q) and len(q) >= 3 and q in normalize_text(text)


def line_of_quote(text: str, quote: str) -> int:
    """Best-effort 1-based line number of the first line containing the quote start."""
    q = normalize_text(quote)
    if not q:
        return 0
    for i, line in enumerate(text.splitlines(), start=1):
        if q[:24] in normalize_text(line):
            return i
    for i, line in enumerate(text.splitlines(), start=1):
        if q in normalize_text(line):
            return i
    return 0


def slug(s: str, n: int = 60) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "-", str(s)).strip("-").lower()
    return (s[:n].strip("-")) or "item"


def tokens(s: str) -> set[str]:
    return {t for t in re.findall(r"[a-zA-Z0-9_]{2,}", normalize_text(s)) if t not in {
        "the", "and", "for", "with", "from", "that", "this", "are", "was", "were", "has", "have",
        "not", "but", "into", "over", "under", "about", "which", "their", "they", "its", "our",
        "you", "your", "what", "when", "where", "why", "how", "does", "did", "can", "could",
        "should", "would", "请", "帮", "我", "的", "是", "在", "了", "和", "与", "对", "这", "那",
        "哪", "什么", "如何", "哪些", "最新", "版本", "文件", "资料", "一份", "一个"}}


def shingles(text: str, k: int = 5) -> set[str]:
    words = re.findall(r"[a-zA-Z0-9]+", normalize_text(text))
    if len(words) < k:
        return {" ".join(words)} if words else set()
    return {" ".join(words[i:i + k]) for i in range(len(words) - k + 1)}


def jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


# ----------------------------------------------------------------- text extraction
def _pdf_strs(content):
    out, i, n = [], 0, len(content)
    pending = []
    while i < n:
        c = content[i]
        if c == "(":
            depth, j, buf = 1, i + 1, []
            while j < n and depth:
                ch = content[j]
                if ch == "\\":
                    buf.append(ch)
                    if j + 1 < n:
                        buf.append(content[j + 1])
                    j += 2
                    continue
                if ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                    if depth == 0:
                        break
                buf.append(ch)
                j += 1
            raw = "".join(buf)
            raw = re.sub(r"\\([nrtbf(){}\[\]])", lambda m: {"n": "\n", "r": "\r", "t": "\t", "b": "\b", "f": "\f"}.get(m.group(1), m.group(1)), raw)
            raw = re.sub(r"\\([0-7]{1,3})", lambda m: chr(int(m.group(1), 8)), raw)
            pending.append(raw)
            i = j + 1
            continue
        if c.isalpha() or c in "*'\"":
            j = i
            while j < n and (content[j].isalpha() or content[j] in "*'\"0123456789"):
                j += 1
            op = content[i:j]
            if op in ("Tj", "TJ", "'", '"'):
                if pending:
                    out.append("".join(pending))
                if op in ("'", '"'):
                    out.append("\n")
                pending = []
            elif op in ("Td", "TD", "T*", "ET", "Tm"):
                if pending:
                    out.append("".join(pending))
                    pending = []
                out.append("\n")
            elif op in ("Tf", "Tc", "Tw", "Tz", "Ts", "TL", "Tr", "rg", "RG", "g", "G", "k", "K", "cm"):
                pending = []
            i = j
            continue
        i += 1
    if pending:
        out.append("".join(pending))
    return re.sub(r"\n{3,}", "\n\n", "".join(out)).strip()


def pdf_builtin(data: bytes) -> str:
    chunks = []
    for m in re.finditer(rb"stream\r?\n", data):
        start, end = m.end(), data.find(b"endstream", m.end())
        if end < 0:
            continue
        raw = data[start:end]
        if raw.endswith(b"\n"):
            raw = raw[:-1]
        if raw.endswith(b"\r"):
            raw = raw[:-1]
        try:
            content = zlib.decompress(raw).decode("latin-1", "replace")
        except Exception:
            content = raw.decode("latin-1", "replace")
        if "BT" in content and ("Tj" in content or "TJ" in content):
            t = _pdf_strs(content)
            if t:
                chunks.append(t)
    return "\n\n".join(chunks)


def extract_text(path: Path) -> tuple[str, str, str]:
    """Return (text, method, status) for any input file."""
    suf = path.suffix.lower()
    try:
        if suf == ".pdf":
            data = path.read_bytes()
            # try optional libs first
            try:
                from pypdf import PdfReader  # type: ignore
                t = "\n\n".join((pg.extract_text() or "") for pg in PdfReader(str(path)).pages)
                if t.strip():
                    return t, "pypdf", "ok"
            except Exception:
                pass
            try:
                import fitz  # type: ignore
                t = "\n\n".join(pg.get_text("text") for pg in fitz.open(str(path)))
                if t.strip():
                    return t, "fitz", "ok"
            except Exception:
                pass
            t = pdf_builtin(data)
            return t, "builtin", "ok" if t.strip() else "empty"
        if suf in (".docx",):
            try:
                import docx  # type: ignore
                d = docx.Document(str(path))
                t = "\n".join(p.text for p in d.paragraphs if p.text.strip())
                if t.strip():
                    return t, "python-docx", "ok"
            except Exception:
                pass
            with zipfile.ZipFile(str(path)) as z:
                xml = z.read("word/document.xml").decode("utf-8", "replace")
            paras = []
            for pm in re.finditer(r"<w:p[ >].*?</w:p>", xml, re.S):
                txt = "".join(re.findall(r"<w:t[^>]*>(.*?)</w:t>", pm.group(0), re.S))
                if txt.strip():
                    paras.append(txt)
            t = "\n".join(paras)
            return t, "builtin-docx", "ok" if t.strip() else "empty"
        if suf in TEXT_EXTS or suf in (".py", ".css", ".js", ".toml", ".ttl", ".n3"):
            raw = path.read_text(encoding="utf-8", errors="replace")
            if suf in (".html", ".htm", ".xml"):
                raw = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", raw)
                raw = re.sub(r"<[^>]+>", " ", raw)
            return raw, "text", "ok" if raw.strip() else "empty"
        # unknown extension: try decoding utf-8; otherwise mark unreadable/binary
        raw = path.read_bytes()
        try:
            t = raw.decode("utf-8")
            if "\x00" in t:
                return "", "binary", "binary"
            return t, "raw-bytes", "ok" if t.strip() else "empty"
        except Exception:
            return "", "binary", "binary"
    except Exception as e:  # noqa: BLE001
        return "", "error", f"error: {type(e).__name__}"


def guess_title(path: Path, text: str, meta: dict | None = None):
    if meta:
        for k in ("title", "name", "paper_title"):
            if str(meta.get(k) or "").strip():
                return str(meta[k]).strip()[:200]
    for line in (text or "").splitlines()[:8]:
        s = line.strip().lstrip("#").strip()
        if s:
            return s[:200]
    return path.stem.replace("_", " ").replace("-", " ")[:200]


def guess_year(path: Path, text: str, meta: dict | None = None):
    if meta:
        for k in ("year", "date", "publication_year", "pub_year"):
            v = str(meta.get(k) or "")
            m = re.search(r"(19|20)\d{2}", v)
            if m:
                return int(m.group(0))
    m = re.search(r"(19|20)\d{2}", path.name)
    if m:
        return int(m.group(0))
    m = re.search(r"\b(19[89]\d|20[0-3]\d)\b", (text or "")[:1500])
    if m:
        return int(m.group(1))
    return None
