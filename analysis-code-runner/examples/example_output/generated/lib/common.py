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


# =============================================================== cleaning utils
# Units: each dimension maps unit token -> factor to the dimension's canonical base.
UNIT_FACTORS = {
    "mass_conc": {  # base mg/L
        "ng/l": 1e-6, "ug/l": 1e-3, "mg/l": 1.0, "g/l": 1000.0, "kg/l": 1e6,
        "ug/ml": 1.0, "ng/ml": 1e-3, "mg/ml": 1000.0, "g/ml": 1e6,
        "mg/dl": 10.0, "ug/dl": 0.01, "g/dl": 10000.0, "ppm": 1.0, "ppb": 1e-3,
        "ppt": 1e-6, "mg/m3": 1e-3, "ug/m3": 1e-6, "g/m3": 1.0, "ng/m3": 1e-9,
        "meq/l": None,
    },
    "mass_ratio": {  # base mg/kg
        "ng/g": 1e-6, "ug/kg": 1e-3, "ug/g": 1.0, "mg/kg": 1.0, "g/kg": 1000.0,
        "mg/g": 1000.0, "kg/kg": 1e6, "mg/100g": 10.0, "g/100g": 10000.0,
        "%": 10000.0, "percent": 10000.0, "ppm": 1.0, "ppb": 1e-3, "ppt": 1e-6,
        "wt%": 10000.0, "mass%": 10000.0,
    },
    "molar_conc": {  # base umol/L
        "nmol/l": 1e-3, "umol/l": 1.0, "mmol/l": 1000.0, "mol/l": 1e6,
        "nm": 1e-3, "um": 1.0, "mm": 1000.0, "m": 1e6,
    },
    "length": {"nm": 1e-9, "um": 1e-6, "mm": 1e-3, "cm": 1e-2, "m": 1.0, "km": 1000.0},
    "area": {"mm2": 1e-6, "cm2": 1e-4, "m2": 1.0, "km2": 1e6, "ha": 1e4},
    "volume": {"ul": 1e-6, "ml": 1e-3, "dl": 0.1, "l": 1.0, "m3": 1000.0, "ml/l": 1e-3},
    "mass": {"ng": 1e-9, "ug": 1e-6, "mg": 1e-3, "g": 1.0, "kg": 1000.0, "t": 1e6},
    "time": {"ms": 1e-3, "s": 1.0, "sec": 1.0, "min": 60.0, "h": 3600.0, "hr": 3600.0,
             "d": 86400.0, "day": 86400.0},
    "pressure": {"pa": 1e-3, "kpa": 1.0, "mpa": 1000.0, "bar": 100.0, "atm": 101.325,
                 "mmhg": 0.133322, "psi": 6.894757},
    "energy": {"j": 1e-3, "kj": 1.0, "mj": 1000.0, "cal": 4.184e-3, "kcal": 4.184},
    "temp": {"c": 1.0, "k": 1.0, "f": 1.0},
    "percent": {"%": 1.0, "percent": 1.0},
}
UNIT_ALIASES = {
    "mg/liter": "mg/l", "mgl-1": "mg/l", "mg·l-1": "mg/l", "mg.l-1": "mg/l", "mgperl": "mg/l",
    "mgl": "mg/l", "milligramsperliter": "mg/l", "ug/liter": "ug/l", "ugl-1": "ug/l",
    "ug·l-1": "ug/l", "g/liter": "g/l", "gl-1": "g/l",
    "ug/ml": "ug/ml", "ugml-1": "ug/ml", "ug·ml-1": "ug/ml", "ug/milliliter": "ug/ml",
    "mg/kg": "mg/kg", "mgkg-1": "mg/kg", "mg·kg-1": "mg/kg", "mgperkg": "mg/kg", "mgkg": "mg/kg",
    "ug/kg": "ug/kg", "ugg-1": "ug/kg", "g/kg": "g/kg", "gkg-1": "g/kg",
    "mg/l": "mg/l", "mg l-1": "mg/l", "mg·l⁻¹": "mg/l",
    "microgram/ml": "ug/ml", "micrograms/ml": "ug/ml", "micrograms per ml": "ug/ml",
    "microg/l": "ug/l", "microgram/l": "ug/l",
    "c": "c", "celsius": "c", "degc": "c", "°c": "c", "degrees c": "c",
    "k": "k", "kelvin": "k", "f": "f", "fahrenheit": "f", "°f": "f",
    "m3": "m3", "m^3": "m3", "l": "l", "liter": "l", "litre": "l", "ml": "ml",
    "ntu": "ntu", "ph": "ph", "us/cm": "us/cm", "ms/cm": "ms/cm", "uS/cm": "us/cm",
    "mg/m3": "mg/m3", "ug/m3": "ug/m3", "ppm": "ppm", "ppb": "ppb", "%": "%",
}
MISSING_BLANK = {"", "-", "--", "---", "—", "–", "/", "na", "n/a", "nan", "null", "none", "nil",
                 "missing", "缺失", "未测", "无", "空", "unknown", "not available", "not measured",
                 "未测量", "未记录"}
MISSING_ND = {"nd", "n.d.", "n.d", "not detected", "notdetected", "未检出", "未检测到", "未检出物",
              "non-detect", "non detect", "nondetect", "absent"}
MISSING_LOD = {"<lod", "< lod", "<loq", "<loq", "bdl", "below detection", "below detection limit",
               "below lod", "below loq", "<检出限", "<dl", "<dl*", "<mdl", "mdl", "loq", "lod",
               "below limit of detection", "<limit of detection", "未检出(<lod)"}
DEFAULT_SENTINELS = {"-999", "-9999", "-999.0", "-9999.0", "9999", "99999", "-99999"}


def repair_mojibake(text: str):
    """Try to repair UTF-8 text that was decoded as latin-1/cp1252 (e.g. 'Ã©', 'Âµ')."""
    if not text:
        return text, False
    marks = ("Ã", "Â", "â€", "â€™", "â€œ", "â€\x9d", "Âµ", "Â°", "Ã©", "Ã¨", "Ã¼", "Ã¶", "Ã¤")
    hits = sum(text.count(m) for m in marks)
    if hits == 0:
        return text, False
    repaired = False
    out_lines = []
    for line in text.split("\n"):
        if sum(line.count(m) for m in marks) == 0:
            out_lines.append(line)
            continue
        fixed_line = line
        for enc in ("latin-1", "cp1252"):
            try:
                cand = line.encode(enc).decode("utf-8")
            except (UnicodeEncodeError, UnicodeDecodeError):
                continue
            if sum(cand.count(m) for m in marks) < sum(line.count(m) for m in marks):
                fixed_line = cand
                repaired = True
                break
        out_lines.append(fixed_line)
    return "\n".join(out_lines), repaired


def decode_text(data: bytes):
    """Return dict(text, encoding, repaired, lossy, reason)."""
    info = {"text": None, "encoding": None, "repaired": False, "lossy": False, "reason": ""}
    if data.startswith(b"\xef\xbb\xbf"):
        try:
            t = data.decode("utf-8-sig")
            info.update(text=t, encoding="utf-8-sig")
            return info
        except UnicodeDecodeError:
            pass
    if data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        try:
            t = data.decode("utf-16")
            info.update(text=t, encoding="utf-16")
            return info
        except UnicodeDecodeError:
            pass
    if looks_binary(data):
        info.update(lossy=True, reason="binary-bytes")
        return info
    for enc in ("utf-8", "gb18030", "big5", "shift_jis"):
        try:
            t = data.decode(enc)
            info.update(text=t, encoding=enc)
            if enc == "utf-8":
                fixed, rep = repair_mojibake(t)
                if rep:
                    info.update(text=fixed, repaired=True, reason="mojibake(latin1->utf8)")
            return info
        except UnicodeDecodeError:
            continue
    for enc in ("cp1252", "latin-1"):
        try:
            t = data.decode(enc)
            fixed, rep = repair_mojibake(t)
            info.update(text=fixed, encoding=enc, repaired=rep, lossy=True,
                        reason="fallback-encoding" + ("+mojibake(latin1->utf8)" if rep else ""))
            return info
        except UnicodeDecodeError:
            continue
    info.update(lossy=True, reason="decode-failed")
    return info


def clean_unit_token(u):
    if u is None:
        return None
    s = unicodedata.normalize("NFKC", str(u)).strip().lower()
    s = s.replace("µ", "u").replace("μ", "u").replace("μ", "u")
    s = s.replace("⁻", "-").replace("³", "3").replace("²", "2").replace("·", "").replace("⋅", "")
    s = s.replace("·", "")
    s = re.sub(r"\s+", " ", s).strip()
    s = s.replace("per ", "/").replace(" per ", "/").replace(" ", "")
    s = s.replace("_", "/").replace("-1", "-1")
    s = s.replace("l-1", "/l").replace("kg-1", "/kg").replace("m-1", "/m").replace("ml-1", "/ml")
    s = s.replace("g-1", "/g").replace("cm-1", "/cm").replace("m3", "m3")
    s = s.replace("^", "").replace("(ug/l)", "ug/l").strip("()")
    s = re.sub(r"^(mg|ug|g|kg|ng)(l|kg|g|m3)$", r"\1/\2", s)
    s = s.replace("°", "")
    if s in UNIT_ALIASES:
        return UNIT_ALIASES[s]
    if s in ("celsius", "centigrade"):
        return "c"
    return s


def unit_dimension_and_factor(unit):
    """Return (dimension, base_factor) or (None, None)."""
    u = clean_unit_token(unit)
    if not u:
        return None, None
    if u == "percent" or u == "%":
        return "percent", 1.0
    for dim, table in UNIT_FACTORS.items():
        if u in table and table[u] is not None:
            return dim, table[u]
    # try to split a composite unit like 'mg/l' or 'ug/kg' further
    return None, None


def convert_unit(value, from_unit, to_unit):
    """Convert numeric value between units. Returns (new_value, factor, note) or (None, None, reason)."""
    fu = clean_unit_token(from_unit)
    tu = clean_unit_token(to_unit)
    if not fu or not tu:
        return None, None, "unit-missing"
    if fu == tu:
        return value, 1.0, ""
    if fu in ("c", "k", "f") and tu in ("c", "k", "f"):
        if fu == "f":
            c = (value - 32.0) * 5.0 / 9.0
        elif fu == "k":
            c = value - 273.15
        else:
            c = value
        out = c if tu == "c" else (c + 273.15 if tu == "k" else c * 9.0 / 5.0 + 32.0)
        return out, None, ""
    fd, ff = unit_dimension_and_factor(fu)
    td, tf = unit_dimension_and_factor(tu)
    if fd is None or td is None or fd != td or not tf:
        return None, None, f"incompatible-units({fu}->{tu})"
    factor = ff / tf
    return value * factor, factor, ""


NUM_RE = re.compile(r"^[+-]?(?:\d[\d,.]*|[.,]\d[\d,.]*)(?:[eE][+-]?\d+)?$")


def parse_number(raw):
    """Parse a numeric string with common storage faults. Returns (value|None, detail dict)."""
    detail = {"thousands": False, "comma_decimal": False, "fullwidth": False}
    if raw is None:
        return None, detail
    s = str(raw).strip()
    if not s:
        return None, detail
    if any("\uff10" <= ch <= "\uff19" for ch in s):
        s = unicodedata.normalize("NFKC", s)
        detail["fullwidth"] = True
    s = s.replace("\u2212", "-").replace("−", "-").replace("–", "-").replace("—", "-")
    s = s.replace(" ", "").replace("\u00a0", "").replace("_", "")
    # trailing percent sign is handled as unit by caller; keep here if bare
    if s.endswith("%"):
        s = s[:-1]
        detail["percent"] = True
    if s.endswith("."):
        s = s[:-1]
    if not NUM_RE.match(s):
        return None, detail
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
            detail["thousands"] = True
            detail["comma_decimal"] = True
        else:
            s = s.replace(",", "")
            detail["thousands"] = True
    elif "," in s:
        parts = s.split(",")
        if len(parts) == 2 and re.fullmatch(r"[+-]?\d{1,3}", parts[0]) and re.fullmatch(r"\d{3}", parts[1]):
            s = s.replace(",", "")
            detail["thousands"] = True
        else:
            s = s.replace(",", ".")
            detail["comma_decimal"] = True
    try:
        return float(s), detail
    except ValueError:
        return None, detail


def format_number(x: float) -> str:
    if x is None:
        return ""
    if abs(x - round(x)) < 1e-9 and abs(x) < 1e15:
        return str(int(round(x)))
    s = format(x, ".10g")
    if "e" in s or "E" in s:
        # keep scientific notation but normalise exponent case
        return s.replace("E", "e")
    return s


DATE_FMTS = ["%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y%m%d", "%Y-%m-%d %H:%M:%S",
             "%Y/%m/%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M",
             "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%m/%d/%Y", "%d %b %Y", "%b %d, %Y",
             "%Y-%m", "%Y年%m月%d日", "%Y年%m月"]


def normalize_date(raw, prefer=None):
    """Return (iso_date|None, detail dict) where detail may flag ambiguity."""
    detail = {"format": None, "ambiguous": False, "excel_serial": False}
    if raw is None:
        return None, detail
    s = unicodedata.normalize("NFKC", str(raw)).strip()
    if not s:
        return None, detail
    s = s.replace("T", " ").replace("Z", "").strip()
    # Excel / spreadsheet serial date (days since 1899-12-30) for date fields
    try:
        f = float(s)
        if 20000 <= f <= 80000:
            import datetime
            d = datetime.datetime(1899, 12, 30) + datetime.timedelta(days=f)
            detail.update(format="excel-serial", excel_serial=True)
            return d.strftime("%Y-%m-%d"), detail
    except (TypeError, ValueError):
        pass
    # ISO-ish with time: keep date part
    m = re.match(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?:[ T].*)?$", s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            import datetime
            return datetime.date(y, mo, d).isoformat(), {**detail, "format": "ymd"}
        except ValueError:
            return None, detail
    m = re.match(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})(?:[ T].*)?$", s)
    if m:
        a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        import datetime
        prefer_dmy = prefer in ("dmy", "dd/mm/yyyy", "day-first") or prefer is None
        if a > 12:
            d, mo, amb = a, b, False
        elif b > 12:
            mo, d, amb = a, b, False
        else:
            amb = True
            if prefer_dmy:
                d, mo = a, b
            else:
                mo, d = a, b
        try:
            return datetime.date(y, mo, d).isoformat(), {**detail, "format": "dmy" if prefer_dmy else "mdy",
                                                          "ambiguous": amb}
        except ValueError:
            return None, detail
    m = re.match(r"^(\d{4})年(\d{1,2})月(?:(\d{1,2})日)?$", s)
    if m:
        y = int(m.group(1)); mo = int(m.group(2)); d = int(m.group(3) or 1)
        import datetime
        try:
            return datetime.date(y, mo, d).isoformat(), {**detail, "format": "cjk-ymd"}
        except ValueError:
            return None, detail
    for fmt in ("%d %b %Y", "%b %d, %Y", "%Y-%m", "%B %d, %Y", "%d %B %Y"):
        import datetime
        try:
            return datetime.datetime.strptime(s, fmt).date().isoformat(), {**detail, "format": fmt}
        except ValueError:
            continue
    return None, detail


def classify_missing(raw, missing_strings=None, sentinel_strings=None):
    """Return (is_missing: bool, subtype: str|None, note: str)."""
    if raw is None:
        return True, "missing_blank", "empty cell"
    s = unicodedata.normalize("NFKC", str(raw)).strip()
    low = s.lower()
    if s == "":
        return True, "missing_blank", ""
    if low in MISSING_ND:
        return True, "missing_not_detected", f"not detected {raw!r}"
    if low in MISSING_LOD or (low.startswith("<") and any(k in low for k in ("lod", "loq", "dl", "mdl", "检出"))):
        return True, "below_lod", f"below detection {raw!r}"
    sent = sentinel_strings if sentinel_strings is not None else DEFAULT_SENTINELS
    if low in sent:
        return True, "missing_sentinel", f"numeric sentinel {raw!r}"
    try:
        v = float(low)
        if sent and any(abs(v - float(x)) < 1e-9 for x in sent if _is_float(x)):
            return True, "missing_sentinel", f"numeric sentinel {raw!r}"
    except (TypeError, ValueError):
        pass
    if missing_strings and low in missing_strings:
        if any(k in low for k in ("<", "bdl", "lod", "loq", "detection", "检出限")):
            return True, "below_lod", f"missing code {raw!r}"
        if any(k in low for k in ("nd", "not detected", "未检出", "non-detect", "nondetect")):
            return True, "missing_not_detected", f"missing code {raw!r}"
        return True, "missing_declared", f"missing code {raw!r}"
    if low in MISSING_BLANK:
        return True, "missing_blank", f"blank marker {raw!r}"
    return False, None, ""


def _is_float(s):
    try:
        float(s)
        return True
    except (TypeError, ValueError):
        return False


def normalize_whitespace(s: str) -> str:
    if s is None:
        return ""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(s)).replace("\u00a0", " ")).strip()
