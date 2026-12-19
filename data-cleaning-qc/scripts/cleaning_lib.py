#!/usr/bin/env python3
"""Dictionary-driven cleaning engine for research tables with injected
storage/encoding faults.

Core rules (see reference/rules.md):
  * never impute a missing/invalid value; record what was missing and why
  * units are converted to the canonical unit only when a factor is known
  * every change to a cell is written to cell_audit.csv; every empty cell has a
    missing_ledger.csv row; nothing is silently modified
  * duplicates are found by the real key (or identical full content), one row
    is kept with a recorded reason, the rest stay in dedupe_log.json
"""
from __future__ import annotations

import csv
import io
import json
import re
import unicodedata
from pathlib import Path

from common import (DEFAULT_SENTINELS, MISSING_BLANK, MISSING_LOD, MISSING_ND, classify_missing,
                    clean_unit_token, convert_unit, decode_text, detect_delimiter,
                    format_number, normalize_date, normalize_whitespace, parse_number,
                    parse_table, read_bytes, repair_mojibake, tokenize, unit_dimension_and_factor,
                    write_json, write_text)

# ----------------------------------------------------------------- field specs
FIELD_NAME_KEYS = ["field", "name", "column", "variable", "field_name", "字段", "列名", "变量"]
DESC_KEYS = ["description", "desc", "definition", "meaning", "note", "notes", "说明", "描述", "含义"]
TYPE_KEYS = ["type", "dtype", "data_type", "value_type", "类型"]
UNIT_KEYS = ["unit", "units", "canonical_unit", "unit_canonical", "measurement_unit", "单位"]
ALIAS_KEYS = ["synonyms", "aliases", "alias", "aka", "alternate_names", "header_aliases", "同义词",
              "别名", "col_aliases"]
MISS_KEYS = ["missing_codes", "missing_values", "missing", "na_values", "null_values", "sentinel_values",
             "sentinels", "缺失码", "缺失值"]
MIN_KEYS = ["min", "minimum", "low", "lower", "valid_min", "最小值", "下限"]
MAX_KEYS = ["max", "maximum", "high", "upper", "valid_max", "最大值", "上限"]
RANGE_KEYS = ["range", "valid_range", "allowed_range", "bounds", "limits", "范围"]
ALLOWED_KEYS = ["allowed_values", "allowed", "enum", "values", "categories", "levels", "取值", "允许值"]
LOD_KEYS = ["lod", "loq", "detection_limit", "limit_of_detection", "mdl", "检出限"]
PK_KEYS = ["primary_key", "is_primary_key", "key", "is_key", "unique", "主键"]
REQ_KEYS = ["required", "mandatory", "necessity", "必填"]
DATE_HINT = re.compile(r"(date|time|日期|时间|日期时间|timestamp|day|month|year)", re.I)
NUM_HINT = re.compile(r"(number|numeric|float|double|int|integer|decimal|real|数值|数字|浮点|整数)", re.I)
DATE_TYPE = re.compile(r"(date|datetime|timestamp|日期|时间)", re.I)
CAT_TYPE = re.compile(r"(categor|enum|string|text|bool|factor|字符|分类|文本)", re.I)


def _norm_key(s: str) -> str:
    s = unicodedata.normalize("NFKC", str(s)).strip().lower()
    s = re.sub(r"[\s\-/]+", "_", s)
    s = re.sub(r"[^a-z0-9_\u4e00-\u9fff]+", "", s)
    s = re.sub(r"_+", "_", s).strip("_")
    return s


def _first(d: dict, keys):
    for k in keys:
        for kk in d:
            if str(kk).strip().lower() == k.lower():
                v = d[kk]
                if v is not None and str(v).strip() != "":
                    return v
    return None


def _as_list(v):
    if v is None:
        return []
    if isinstance(v, list):
        return [str(x).strip() for x in v if str(x).strip() != ""]
    if isinstance(v, str):
        parts = re.split(r"[;,|，；]", v)
        return [p.strip() for p in parts if p.strip()]
    return [str(v)]


def _as_float(v):
    if v is None:
        return None
    num, _ = parse_number(str(v))
    return num


def normalize_field_spec(d: dict, source: str):
    name = _first(d, FIELD_NAME_KEYS)
    if name is None:
        return None
    name = str(name).strip()
    canon = _norm_key(name)
    raw_type = str(_first(d, TYPE_KEYS) or "").strip()
    tl = raw_type.lower()
    if DATE_TYPE.search(raw_type):
        ftype = "date"
    elif NUM_HINT.search(raw_type) or tl in ("int", "integer", "float", "double", "number", "decimal"):
        ftype = "number"
    elif tl in ("bool", "boolean"):
        ftype = "bool"
    else:
        ftype = "string"
    spec = {
        "name": canon,
        "label": name,
        "description": str(_first(d, DESC_KEYS) or "").strip(),
        "type": ftype,
        "unit": clean_unit_token(_first(d, UNIT_KEYS)) if _first(d, UNIT_KEYS) else None,
        "synonyms": _as_list(_first(d, ALIAS_KEYS)),
        "missing_codes": _as_list(_first(d, MISS_KEYS)),
        "allowed_values": _as_list(_first(d, ALLOWED_KEYS)),
        "primary_key": str(_first(d, PK_KEYS) or "").strip().lower() in ("true", "yes", "1", "y", "是", "主键"),
        "required": str(_first(d, REQ_KEYS) or "").strip().lower() in ("true", "yes", "1", "y", "是"),
        "min": _as_float(_first(d, MIN_KEYS)),
        "max": _as_float(_first(d, MAX_KEYS)),
        "lod": _as_float(_first(d, LOD_KEYS)),
        "source": source,
    }
    rng = _first(d, RANGE_KEYS)
    if rng is not None and (spec["min"] is None or spec["max"] is None):
        if isinstance(rng, (list, tuple)) and len(rng) == 2:
            spec["min"] = _as_float(rng[0]) if spec["min"] is None else spec["min"]
            spec["max"] = _as_float(rng[1]) if spec["max"] is None else spec["max"]
        elif isinstance(rng, str):
            m = re.match(r"^\s*\[?\s*([+-]?[\d.]+)\s*[,~–-]\s*([+-]?[\d.]+)\s*\]?\s*$", rng)
            if m:
                spec["min"] = _as_float(m.group(1)) if spec["min"] is None else spec["min"]
                spec["max"] = _as_float(m.group(2)) if spec["max"] is None else spec["max"]
    return spec


def _parse_dict_obj(obj, source):
    specs = []
    if isinstance(obj, dict):
        for k in ("fields", "columns", "variables", "dictionary", "data_dictionary", "schema"):
            if isinstance(obj.get(k), (list, dict)):
                obj = obj[k]
                break
        if isinstance(obj, dict):
            if len(obj) and all(isinstance(v, dict) for v in obj.values()) and not (
                    set(_norm_key(k) for k in obj) & {"fields", "columns"}):
                for k, v in obj.items():
                    d = dict(v)
                    if not (set(_norm_key(x) for x in d) & set(FIELD_NAME_KEYS)):
                        d["field"] = k
                    specs.append(normalize_field_spec(d, f"{source}#{k}"))
                return [s for s in specs if s]
        if isinstance(obj, dict):
            s = normalize_field_spec(obj, source)
            return [s] if s else []
    if isinstance(obj, list):
        for i, d in enumerate(obj):
            if isinstance(d, dict):
                s = normalize_field_spec(d, f"{source}#[{i}]")
                if s:
                    specs.append(s)
            elif isinstance(d, str):
                s = normalize_field_spec({"field": d}, f"{source}#[{i}]")
                if s:
                    specs.append(s)
    return specs


def parse_dictionary(files):
    fields = {}
    order = []
    sources = []
    warnings = []
    for f in files:
        if f.get("text") is None:
            warnings.append(f"dictionary not decodable: {f['path']}")
            continue
        text = f["text"].lstrip("\ufeff")
        path = f["path"]
        specs = []
        ext = f["ext"]
        try:
            if ext == ".json":
                obj = json.loads(text)
                specs = _parse_dict_obj(obj, path)
            elif ext in (".csv", ".tsv"):
                header, rows = parse_table(text)
                for i, row in enumerate(rows):
                    specs.append(normalize_field_spec(row, f"{path}#row{i + 1}"))
                specs = [s for s in specs if s]
            else:
                lines = [ln for ln in text.splitlines() if ln.strip()]
                table = [ln for ln in lines if ln.strip().startswith("|") and ln.count("|") >= 2]
                if len(table) >= 2:
                    header = [c.strip() for c in table[0].strip().strip("|").split("|")]
                    for i, ln in enumerate(table[1:]):
                        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
                        cells += [""] * (len(header) - len(cells))
                        d = {h: c for h, c in zip(header, cells) if c}
                        s = normalize_field_spec(d, f"{path}#row{i + 1}")
                        if s:
                            specs.append(s)
                if not specs:
                    # key: value blocks
                    for bi, block in enumerate(re.split(r"\n\s*\n|\n---+\s*\n", text)):
                        d = {}
                        for ln in block.splitlines():
                            m = re.match(r"^\s*(?:[-*]\s+)?([^\s:：][^:：]{0,40})\s*[:：]\s*(.+?)\s*$", ln)
                            if m:
                                d[m.group(1).strip()] = m.group(2).strip()
                        if d:
                            s = normalize_field_spec(d, f"{path}#block{bi + 1}")
                            if s:
                                specs.append(s)
                        sub = []
                        for ln in block.splitlines():
                            m = re.match(r"^\s*[-*]\s*([A-Za-z_][\w]*)\s*[:：]\s*(.+)$", ln)
                            if m:
                                sub.append({"field": m.group(1), "description": m.group(2)})
                        if sub:
                            specs.extend([x for x in (normalize_field_spec(x, f"{path}#block{bi + 1}") for x in sub) if x])
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"dictionary parse failed for {path}: {exc.__class__.__name__}")
            continue
        sources.append(path)
        for s in specs:
            if not s or not s["name"]:
                continue
            key = s["name"]
            if key in fields:
                old = fields[key]
                for k in ("description", "unit", "min", "max", "lod"):
                    if (old.get(k) in (None, "")) and s.get(k) not in (None, ""):
                        old[k] = s[k]
                for k in ("synonyms", "missing_codes", "allowed_values"):
                    old[k] = sorted(set(old.get(k, [])) | set(s.get(k, [])))
                old["primary_key"] = old.get("primary_key") or s.get("primary_key")
                old["required"] = old.get("required") or s.get("required")
                if old.get("type") == "string" and s.get("type") != "string":
                    old["type"] = s["type"]
            else:
                fields[key] = s
                order.append(key)
    aliases = {}
    for name, spec in fields.items():
        aliases[name] = name
        aliases[_norm_key(spec.get("label") or name)] = name
        for syn in spec.get("synonyms", []):
            aliases[_norm_key(syn)] = name
            aliases[clean_unit_token(syn) or _norm_key(syn)] = name
    missing_codes = sorted({c for s in fields.values() for c in s.get("missing_codes", [])})
    return {
        "fields": fields,
        "order": order,
        "aliases": aliases,
        "missing_codes": missing_codes,
        "key_fields": [n for n in order if fields[n].get("primary_key")],
        "sources": sources,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------- rules
RULE_LIST_KEYS = ["metric_rules", "field_rules", "rules", "checks", "metrics", "constraints",
                  "per_metric", "qc_rules", "quality_rules"]


def _rule_from_row(row: dict, source: str):
    metric = _first(row, ["metric", "field", "variable", "name", "column", "指标", "字段", "变量"])
    if metric is None:
        return None
    r = {
        "metric": str(metric).strip(),
        "canonical_unit": clean_unit_token(_first(row, UNIT_KEYS)) if _first(row, UNIT_KEYS) else None,
        "min": _as_float(_first(row, MIN_KEYS)),
        "max": _as_float(_first(row, MAX_KEYS)),
        "lod": _as_float(_first(row, LOD_KEYS)),
        "allowed": _as_list(_first(row, ALLOWED_KEYS)),
        "from_unit": clean_unit_token(_first(row, ["from_unit", "from", "source_unit"])) or None,
        "to_unit": clean_unit_token(_first(row, ["to_unit", "to", "target_unit"])) or None,
        "factor": _as_float(_first(row, ["factor", "multiplier", "scale", "换算系数", "系数"])),
        "action": str(_first(row, ["action", "on_violation", "violation_action", "处置"]) or "").strip().lower() or None,
        "keep": str(_first(row, ["keep", "keep_rule", "保留"]) or "").strip().lower() or None,
        "missing_codes": _as_list(_first(row, MISS_KEYS)),
        "synonyms": _as_list(_first(row, ALIAS_KEYS)),
        "source": source,
    }
    rng = _first(row, RANGE_KEYS)
    if rng is not None and (r["min"] is None or r["max"] is None):
        if isinstance(rng, (list, tuple)) and len(rng) == 2:
            r["min"] = r["min"] if r["min"] is not None else _as_float(rng[0])
            r["max"] = r["max"] if r["max"] is not None else _as_float(rng[1])
        elif isinstance(rng, str):
            m = re.match(r"^\s*\[?\s*([+-]?[\d.]+)\s*[,~–-]\s*([+-]?[\d.]+)\s*\]?\s*$", rng)
            if m:
                r["min"] = r["min"] if r["min"] is not None else _as_float(m.group(1))
                r["max"] = r["max"] if r["max"] is not None else _as_float(m.group(2))
    return r


def _rule_from_mapping(metric, spec: dict, source: str):
    if not isinstance(spec, dict):
        if isinstance(spec, (list, tuple)) and len(spec) == 2:
            return {"metric": metric, "min": _as_float(spec[0]), "max": _as_float(spec[1]),
                    "canonical_unit": None, "lod": None, "allowed": [], "source": source}
        return None
    d = dict(spec)
    d.setdefault("metric", metric)
    return _rule_from_row(d, source)


def _extract_rules_obj(obj, source, out):
    """Recursively pull rule structures out of a JSON/YAML-like object."""
    if isinstance(obj, dict):
        keys = {str(k).strip().lower(): k for k in obj}
        for k in ("canonical_units", "canonical_unit", "canonical_units_map", "target_units", "units"):
            if k in keys and isinstance(obj[keys[k]], dict):
                for m, u in obj[keys[k]].items():
                    if isinstance(u, str):
                        out["canonical_units"][str(m)] = clean_unit_token(u)
                    elif isinstance(u, dict):
                        out["canonical_units"][str(m)] = clean_unit_token(u.get("unit") or u.get("canonical_unit") or u.get("to"))
                        if u.get("min") is not None or u.get("max") is not None:
                            out["rows"].append({"metric": str(m), "min": u.get("min"), "max": u.get("max"),
                                                "source": f"{source}#{k}.{m}"})
        for k in ("unit_conversions", "conversions", "unit_conversion", "unit_factors"):
            if k in keys and obj[keys[k]]:
                cv = obj[keys[k]]
                if isinstance(cv, list):
                    for i, d in enumerate(cv):
                        if isinstance(d, dict):
                            r = _rule_from_row(d, f"{source}#{k}[{i}]")
                            if r:
                                out["rows"].append(r)
                elif isinstance(cv, dict):
                    # either {field: [{from,to,factor}]} or {from_unit: {to, factor}} or {field: {from_unit: factor}}
                    for kk, vv in cv.items():
                        if isinstance(vv, list):
                            for i, d in enumerate(vv):
                                if isinstance(d, dict):
                                    d = dict(d)
                                    d.setdefault("metric", kk)
                                    r = _rule_from_row(d, f"{source}#{k}.{kk}[{i}]")
                                    if r:
                                        out["rows"].append(r)
                        elif isinstance(vv, dict) and ({"to", "to_unit", "target_unit", "factor"} & set(
                                _norm_key(x) for x in vv)):
                            r = {"metric": kk, "from_unit": clean_unit_token(vv.get("from_unit") or vv.get("from")),
                                 "to_unit": clean_unit_token(vv.get("to_unit") or vv.get("to")),
                                 "factor": _as_float(vv.get("factor") or vv.get("multiplier")),
                                 "source": f"{source}#{k}.{kk}"}
                            if r["to_unit"] is None and isinstance(vv.get("from") or vv.get("from_unit"), str):
                                pass
                            out["rows"].append(r)
                        elif isinstance(vv, dict):
                            for u2, f2 in vv.items():
                                out["rows"].append({"metric": kk, "from_unit": clean_unit_token(u2),
                                                    "factor": _as_float(f2),
                                                    "source": f"{source}#{k}.{kk}.{u2}"})
                        else:
                            out["rows"].append({"metric": kk, "factor": _as_float(vv),
                                                "source": f"{source}#{k}.{kk}"})
        for k in ("ranges", "valid_ranges", "bounds", "limits"):
            if k in keys and isinstance(obj[keys[k]], dict):
                for m, v in obj[keys[k]].items():
                    out["rows"].append(_rule_from_mapping(str(m), v, f"{source}#{k}.{m}"))
        for k in ("allowed_values", "allowed", "enums", "categories"):
            if k in keys and isinstance(obj[keys[k]], dict):
                for m, v in obj[keys[k]].items():
                    out["allowed"][str(m)] = _as_list(v)
        for k in ("lod", "loq", "lods", "detection_limits"):
            if k in keys and isinstance(obj[keys[k]], dict):
                for m, v in obj[keys[k]].items():
                    out["rows"].append({"metric": str(m), "lod": _as_float(v), "source": f"{source}#{k}.{m}"})
        for k in ("missing_codes", "missing_values", "missing", "sentinels", "sentinel_values",
                  "na_values", "null_values"):
            if k in keys:
                for v in _as_list(obj[keys[k]]):
                    out["missing"].append(str(v))
        for k in ("dedupe", "deduplication", "duplicates"):
            if k in keys and isinstance(obj[keys[k]], dict):
                d = obj[keys[k]]
                key = _first(d, ["key", "keys", "primary_key", "fields", "by", "主键"])
                keep = _first(d, ["keep", "keep_rule", "prefer", "rule", "保留"])
                if key is not None:
                    out["dedupe"]["key"] = _as_list(key)
                if keep is not None:
                    out["dedupe"]["keep"] = str(keep).strip().lower()
        for k in ("key", "keys", "primary_key", "dedupe_key"):
            if k in keys and isinstance(obj[keys[k]], (list, str)):
                out["dedupe"].setdefault("key", _as_list(obj[keys[k]]))
        for k in ("keep", "keep_rule"):
            if k in keys and isinstance(obj[keys[k]], str):
                out["dedupe"].setdefault("keep", obj[keys[k]].strip().lower())
        for k in ("on_violation", "violation_action", "actions", "default_action"):
            if k in keys:
                v = obj[keys[k]]
                if isinstance(v, str):
                    out["on_violation"].setdefault("default", v.strip().lower())
                elif isinstance(v, dict):
                    for kk, vv in v.items():
                        out["on_violation"][str(kk).strip().lower()] = str(vv).strip().lower()
        for k in ("date_format", "preferred_date_format", "date_order", "dayfirst"):
            if k in keys:
                v = obj[keys[k]]
                out["date_format"] = str(v).strip().lower()
                break
        for k in ("no_imputation", "impute", "imputation", "allow_imputation"):
            if k in keys:
                v = obj[keys[k]]
                if isinstance(v, bool):
                    out["no_imputation"] = (not v) if k == "impute" else bool(v)
        if "decimal_comma" in keys:
            out["decimal_comma"] = bool(obj[keys["decimal_comma"]])
        for k in RULE_LIST_KEYS:
            if k in keys and isinstance(obj[keys[k]], (list, dict)):
                rv = obj[keys[k]]
                if isinstance(rv, list):
                    for i, d in enumerate(rv):
                        if isinstance(d, dict):
                            r = _rule_from_row(d, f"{source}#{k}[{i}]")
                            if r:
                                out["rows"].append(r)
                elif isinstance(rv, dict):
                    for m, v in rv.items():
                        r = _rule_from_mapping(str(m), v, f"{source}#{k}.{m}")
                        if r:
                            out["rows"].append(r)
        # recurse into nested dicts not consumed above (e.g. {"metrics": {"nitrate": {...}}})
        for k, v in obj.items():
            if isinstance(v, dict) and str(k).strip().lower() not in (
                    "canonical_units", "unit_conversions", "conversions", "ranges", "allowed_values",
                    "lod", "dedupe", "deduplication", "duplicates", "on_violation", "actions",
                    "missing_codes", "missing_values", "metrics", "rules", "checks", "field_rules",
                    "metric_rules", "constraints"):
                _extract_rules_obj(v, f"{source}#{k}", out)


def _parse_rules_text(text: str, ext: str, source: str, out: dict):
    text = text.lstrip("\ufeff")
    if ext == ".json":
        obj = json.loads(text)
        _extract_rules_obj(obj, source, out)
        return
    if ext in (".csv", ".tsv"):
        header, rows = parse_table(text)
        for i, row in enumerate(rows):
            r = _rule_from_row(row, f"{source}#row{i + 1}")
            if not r:
                continue
            # a CSV row may carry a conversion (from_unit + to_unit/factor) instead of a metric rule
            if r.get("from_unit") or r.get("factor") is not None or r.get("to_unit"):
                out["rows"].append(r)
            else:
                out["rows"].append(r)
            for mc in r.get("missing_codes", []):
                out["missing"].append(mc)
        return
    # yaml-ish / markdown: tables + key: value
    lines = text.splitlines()
    table = [ln for ln in lines if ln.strip().startswith("|") and ln.count("|") >= 2]
    if len(table) >= 2:
        header = [c.strip() for c in table[0].strip().strip("|").split("|")]
        for i, ln in enumerate(table[1:]):
            cells = [c.strip() for c in ln.strip().strip("|").split("|")]
            cells += [""] * (len(header) - len(cells))
            d = {h: c for h, c in zip(header, cells) if c}
            r = _rule_from_row(d, f"{source}#row{i + 1}")
            if r:
                out["rows"].append(r)
        return
    # key: value pairs / blocks
    blocks = re.split(r"\n\s*\n|\n---+\s*\n", text)
    for bi, block in enumerate(blocks):
        d = {}
        for ln in block.splitlines():
            m = re.match(r"^\s*(?:[-*]\s+)?([^\s:：][^:：]{0,40})\s*[:：]\s*(.+?)\s*$", ln)
            if m:
                d[m.group(1).strip()] = m.group(2).strip()
        if d:
            _extract_rules_obj(d, f"{source}#block{bi + 1}", out)
            r = _rule_from_row(d, f"{source}#block{bi + 1}")
            if r and (r.get("min") is not None or r.get("max") is not None or r.get("lod") is not None
                      or r.get("canonical_unit") or r.get("allowed")):
                out["rows"].append(r)


def _hint_from_text(text: str):
    """Extract workorder-level hints (canonical units, dedupe key/keep, no-imputation)."""
    hints = {"canonical_units": {}, "dedupe_key": None, "keep": None, "no_imputation": False,
             "notes": []}
    low = text or ""
    if re.search(r"do\s+not\s+impute|no\s+imputation|never\s+impute|do\s+not\s+fill|不填补|不插补|不得填补|"
                 r"不得插补|不要填补|不推断|not\s+infer\s+missing", low, re.I):
        hints["no_imputation"] = True
        hints["notes"].append("workorder forbids imputation")
    if re.search(r"do\s+not\s+infer\s+population|不得推断总体|不推断总体|population\s+statistic", low, re.I):
        hints["notes"].append("workorder forbids inferring population statistics")
    # canonical units: "report ... in mg/L", "convert ... to mg/L", "单位统一为 mg/L"
    unit_tokens = ("mg/L", "ug/mL", "µg/mL", "μg/mL", "mg/kg", "ug/kg", "g/L", "ug/L", "mg/m3",
                   "ug/m3", "°C", "percent", "%", "m", "cm", "mm", "mL", "L", "h", "min", "s")
    for m in re.finditer(r"(?:report|convert|express|canonical|统一|换算|转换|单位(?:统一)?为|以)\s*[^.\n;；]{0,80}?"
                         r"\b(mg/L|mg/kg|ug/mL|µg/mL|μg/mL|ug/kg|g/L|ug/L|mg/m3|ug/m3|°C|%|mL|L|h|min|s)\b",
                         low, re.I):
        unit = clean_unit_token(m.group(1))
        # try to find a nearby field token before the unit phrase
        seg = low[max(0, m.start() - 80):m.start()]
        toks = re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", seg)
        for t in reversed(toks):
            if t.lower() not in ("all", "the", "and", "report", "convert", "express", "units", "unit",
                                 "values", "value", "should", "must", "be", "in", "to", "into", "canonical"):
                hints["canonical_units"].setdefault(_norm_key(t), unit)
                break
    m = re.search(r"(?:dedup\w*|de-dup\w*|unique\w*|去重)[^.\n]{0,40}?(?:by|key|on|主键|按|依据)\s*[:\s]?\s*"
                  r"([A-Za-z_][A-Za-z0-9_ ,，、/]*?)(?:[.;；\n]|$)", low, re.I)
    if m:
        hints["dedupe_key"] = _as_list(m.group(1))
    m = re.search(r"\bkeep\s+(?:the\s+)?(most\s+complete|latest|most\s+recent|first|last|newest|oldest)\b|"
                  r"(?:保留)\s*(最完整|最新|第一条|最后一条|最后)", low, re.I)
    if m:
        keep = (m.group(1) or m.group(2) or "").strip().lower()
        keep = "most_complete" if "complete" in keep or "完整" in keep else (
            "latest" if keep in ("latest", "most recent", "newest", "最新") else (
                "first" if keep in ("first", "第一条") else "last"))
        hints["keep"] = keep
    return hints


def parse_rules(files, case, workorder_text, dictionary):
    out = {"canonical_units": {}, "rows": [], "allowed": {}, "missing": [],
           "dedupe": {}, "on_violation": {}, "date_format": None, "no_imputation": None,
           "decimal_comma": None, "sources": [], "notes": []}
    for f in files:
        if f.get("text") is None:
            continue
        try:
            _parse_rules_text(f["text"], f["ext"], f["path"], out)
            out["sources"].append(f["path"])
        except Exception as exc:  # noqa: BLE001
            out["notes"].append(f"rules parse failed for {f['path']}: {exc.__class__.__name__}")
    # case.json may carry a rules object directly
    if isinstance(case, dict):
        for k in ("rules", "qc_rules", "quality_rules", "unit_rules", "cleaning_rules", "cleaning"):
            if isinstance(case.get(k), (dict, list)):
                try:
                    if isinstance(case[k], list):
                        for i, d in enumerate(case[k]):
                            if isinstance(d, dict):
                                r = _rule_from_row(d, f"case.json#{k}[{i}]")
                                if r:
                                    out["rows"].append(r)
                    else:
                        _extract_rules_obj(case[k], f"case.json#{k}", out)
                    out["sources"].append(f"case.json#{k}")
                except Exception:  # noqa: BLE001
                    pass
        if isinstance(case.get("dedupe"), dict):
            _extract_rules_obj({"dedupe": case["dedupe"]}, "case.json", out)
        if isinstance(case.get("output_contract"), dict):
            pass
    # workorder text hints
    hints = _hint_from_text(workorder_text)
    out["notes"].extend(hints["notes"])
    for m, u in hints["canonical_units"].items():
        out["canonical_units"].setdefault(m, u)

    # dictionary defaults
    dict_alias = dictionary.get("aliases", {})
    dict_fields = dictionary.get("fields", {})

    def canon(m):
        m = str(m).strip()
        return dict_alias.get(_norm_key(m), _norm_key(m))

    canonical_units, ranges, allowed, lod = {}, {}, {}, {}
    conversion_factors = {}
    action_default = out["on_violation"].get("default", "flag")
    action_range = out["on_violation"].get("range", action_default)
    action_allowed = out["on_violation"].get("allowed", action_default)
    action_lod = out["on_violation"].get("lod", "flag")
    for name, spec in dict_fields.items():
        if spec.get("unit"):
            canonical_units.setdefault(name, spec["unit"])
        if spec.get("min") is not None or spec.get("max") is not None:
            ranges[name] = {"min": spec.get("min"), "max": spec.get("max"), "action": action_range,
                            "source": spec.get("source")}
        if spec.get("allowed_values"):
            allowed[name] = {"values": spec["allowed_values"], "action": action_allowed,
                             "source": spec.get("source")}
        if spec.get("lod") is not None:
            lod[name] = {"value": spec["lod"], "action": action_lod, "source": spec.get("source")}
        if spec.get("missing_codes"):
            out["missing"].extend(spec["missing_codes"])
    for m, u in out["canonical_units"].items():
        if u:
            canonical_units[canon(m)] = u
    for m, v in out["allowed"].items():
        allowed[canon(m)] = {"values": v, "action": action_allowed, "source": "rules"}
    for r in out["rows"]:
        if not isinstance(r, dict):
            continue
        metric = canon(r.get("metric", ""))
        if not metric:
            continue
        if r.get("canonical_unit"):
            canonical_units[metric] = r["canonical_unit"]
        if r.get("min") is not None or r.get("max") is not None:
            cur = ranges.get(metric, {})
            ranges[metric] = {"min": r.get("min") if r.get("min") is not None else cur.get("min"),
                              "max": r.get("max") if r.get("max") is not None else cur.get("max"),
                              "action": r.get("action") or cur.get("action", action_range),
                              "source": r.get("source")}
        if r.get("lod") is not None:
            lod[metric] = {"value": r["lod"], "action": r.get("action") or action_lod,
                           "source": r.get("source")}
        if r.get("allowed"):
            allowed[metric] = {"values": r["allowed"], "action": r.get("action") or action_allowed,
                               "source": r.get("source")}
        if r.get("factor") is not None or r.get("from_unit") or (r.get("to_unit") and r.get("factor") is not None):
            conv = conversion_factors.setdefault(metric, [])
            conv.append({"from_unit": r.get("from_unit"), "to_unit": r.get("to_unit"),
                         "factor": r.get("factor"), "source": r.get("source")})
    # dedupe
    dedupe_key = None
    if out["dedupe"].get("key"):
        dedupe_key = [canon(k) for k in out["dedupe"]["key"]]
    elif hints.get("dedupe_key"):
        dedupe_key = [canon(k) for k in hints["dedupe_key"]]
    elif dictionary.get("key_fields"):
        dedupe_key = dictionary["key_fields"]
    keep_rule = out["dedupe"].get("keep") or hints.get("keep") or "most_complete"
    if keep_rule in ("most complete", "most_complete", "complete"):
        keep_rule = "most_complete"
    missing_codes = {str(x).strip().lower() for x in out["missing"]}
    missing_codes |= {str(x).strip().lower() for x in dictionary.get("missing_codes", [])}
    # numeric sentinels: numeric strings among missing codes; if none declared, defaults are still used
    sentinels = {c for c in missing_codes if re.match(r"^-?\d+(\.\d+)?$", c)} | DEFAULT_SENTINELS
    no_impute = out["no_imputation"]
    if no_impute is None:
        no_impute = True
    rules = {
        "canonical_units": canonical_units,
        "conversion_factors": conversion_factors,
        "ranges": ranges,
        "allowed_values": allowed,
        "lod": lod,
        "dedupe_key": dedupe_key or [],
        "keep_rule": keep_rule,
        "on_violation": {"default": action_default, "range": action_range, "allowed": action_allowed,
                         "lod": action_lod},
        "missing_codes": sorted(missing_codes),
        "sentinel_values": sorted(sentinels),
        "no_imputation": bool(no_impute),
        "date_format": out["date_format"],
        "decimal_comma": out["decimal_comma"],
    }
    return {"rules": rules, "sources": out["sources"], "notes": out["notes"],
            "hints": hints, "raw_rows": out["rows"]}


# ------------------------------------------------------------- table cleaning
SEP_UNIT_RE = re.compile(r"[\(\[\（]\s*([^()\[\]（）]{1,24}?)\s*[\)\]\）]\s*$")


def split_header_unit(header: str):
    """'nitrate (mg/L)' -> ('nitrate', 'mg/L'); 'nitrate_mg_L' -> ('nitrate_mg_L', None) unless known."""
    h = unicodedata.normalize("NFKC", header).strip()
    m = SEP_UNIT_RE.search(h)
    if m:
        return h[:m.start()].strip(), clean_unit_token(m.group(1))
    low = h.lower()
    for u in ("mg/l", "ug/ml", "µg/ml", "mg/kg", "ug/kg", "g/l", "ug/l", "mg/m3", "ug/m3", "ntu",
              "ph", "us/cm", "ms/cm", "mg/liter", "mg_per_l"):
        if low.endswith("_" + u.replace("/", "_")) or low.endswith(" " + u) or low.endswith("_" + u):
            return h[: -len(u) - 1].strip(), clean_unit_token(u)
    m = re.search(r"(?:^|[_\s\-])(mg|ug|ng|g|kg)[_\-/](l|ml|m3|kg|g|m3)$", low)
    if m:
        unit = clean_unit_token(m.group(0).strip("_-"))
        return h[:m.start()].strip() or h, unit
    return h, None


def map_columns(header, dictionary, rules):
    aliases = dictionary.get("aliases", {})
    fields = dictionary.get("fields", {})
    out = []
    used = set()
    for idx, raw_h in enumerate(header):
        h = unicodedata.normalize("NFKC", str(raw_h)).strip()
        h = re.sub(r"\s+", " ", h)
        name_part, unit_part = split_header_unit(h)
        norm = _norm_key(name_part)
        canon = None
        if norm in aliases:
            canon = aliases[norm]
        else:
            stripped = re.sub(r"(_?(value|measured|measurement|conc|concentration|result|reading|level|"
                              r"total|mean|avg|average|value|in|as|of))+$", "", norm)
            if stripped in aliases:
                canon = aliases[stripped]
            elif _norm_key(h) in aliases:
                canon = aliases[_norm_key(h)]
            else:
                for fname in fields:
                    if _norm_key(fname) == norm or _norm_key(fname) == stripped:
                        canon = fname
                        break
        if canon and canon in used:
            # duplicate header mapping: keep second as renamed column
            canon = None
        if canon:
            used.add(canon)
            out.append({"index": idx, "raw": h, "canonical": canon, "mapped": True,
                        "header_unit": unit_part, "note": "dictionary alias" if canon != _norm_key(h) else ""})
        else:
            newname = _norm_key(name_part) or f"col{idx + 1}"
            base = newname
            n = 2
            while newname in used or any(o["canonical"] == newname for o in out):
                newname = f"{base}_{n}"
                n += 1
            used.add(newname)
            out.append({"index": idx, "raw": h, "canonical": newname, "mapped": False,
                        "header_unit": unit_part, "note": "unmapped column kept with normalized name"})
    return out


VALUE_UNIT_RE = re.compile(r"^\s*([+-]?(?:\d[\d,.\s]*?|\.[\d]+)(?:[eE][+-]?\d+)?)\s*"
                           r"([A-Za-zµμ°%][A-Za-z0-9µμ°%/·^\-\.\s]{0,15}?)\s*$")


def split_value_unit(raw: str):
    s = unicodedata.normalize("NFKC", str(raw)).strip()
    m = VALUE_UNIT_RE.match(s)
    if not m:
        return s, None
    num_part, unit_part = m.group(1).strip(), clean_unit_token(m.group(2))
    if unit_part is None or not re.match(r"^[a-z%/°µμ][a-z0-9µμ°%/·^\-]*$", unit_part):
        return s, None
    val, _ = parse_number(num_part)
    if val is None:
        return s, None
    return num_part, unit_part


def clean_table(f, dictionary, rules, date_format=None):
    """Clean one table. Returns a dict with rows, audit/missing entries, issues, meta."""
    path = f["path"]
    table_name = Path(path).stem
    text = f["text"]
    info = decode_text(read_bytes(f["_abs"])) if f.get("_abs") else decode_text(text.encode("utf-8"))
    text = text.lstrip("\ufeff")
    lines = text.splitlines()
    first = next((ln for ln in lines if ln.strip()), "")
    delim = detect_delimiter(first)
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    raw_rows = [row for row in reader]
    # drop completely empty rows but remember them
    empty_rows = [i for i, r in enumerate(raw_rows) if not any(c.strip() for c in r)]
    raw_rows = [(i, r) for i, r in enumerate(raw_rows) if any(c.strip() for c in r)]
    issues = []
    meta = {"name": path, "clean_table": table_name, "delimiter": delim, "encoding": info["encoding"],
            "encoding_repaired": bool(info["repaired"]), "lossy": bool(info["lossy"]),
            "sha256": f.get("sha256"), "rows_in": 0, "rows_out": 0, "dropped": 0,
            "columns_raw": [], "columns_canonical": [], "unmapped_columns": [],
            "empty_rows_skipped": len(empty_rows)}
    if info["repaired"]:
        issues.append({"level": "file", "code": "mojibake_repaired", "severity": "info", "table": path,
                       "detail": f"text repaired via {info['reason']}"})
    if info["lossy"]:
        issues.append({"level": "file", "code": "lossy_decode", "severity": "warning", "table": path,
                       "detail": info["reason"]})
    if info["encoding"] not in (None, "utf-8", "utf-8-sig"):
        issues.append({"level": "file", "code": "encoding_normalized", "severity": "info", "table": path,
                       "detail": f"input decoded as {info['encoding']}; output written as UTF-8"})
    if not raw_rows:
        issues.append({"level": "file", "code": "empty_table", "severity": "error", "table": path,
                       "detail": "no non-empty rows"})
        meta.update(rows_in=0, rows_out=0)
        return {"meta": meta, "rows": [], "audit": [], "missing": [], "issues": issues,
                "field_types": {}, "columns": {}, "headers": []}
    header_idx, header_cells = raw_rows[0]
    header_cells = [unicodedata.normalize("NFKC", str(c)).strip() for c in header_cells]
    body = raw_rows[1:]
    cols = map_columns(header_cells, dictionary, rules)
    meta["columns_raw"] = header_cells
    meta["columns_canonical"] = [c["canonical"] for c in cols]
    meta["unmapped_columns"] = [c["canonical"] for c in cols if not c["mapped"]]
    for c in cols:
        if not c["mapped"]:
            issues.append({"level": "file", "code": "unmapped_column", "severity": "warning",
                           "table": path, "field": c["raw"],
                           "detail": f"column not in dictionary; kept as {c['canonical']}"})
        elif c["raw"] != c["canonical"]:
            issues.append({"level": "file", "code": "header_normalized", "severity": "info",
                           "table": path, "field": c["canonical"],
                           "detail": f"header {c['raw']!r} -> {c['canonical']!r}"})
    fields = dictionary.get("fields", {})
    missing_required = [n for n, s in fields.items() if s.get("required") and n not in meta["columns_canonical"]]
    meta["missing_columns"] = missing_required
    for n in missing_required:
        issues.append({"level": "file", "code": "missing_required_column", "severity": "error",
                       "table": path, "field": n, "detail": "dictionary-required column absent"})

    key_fields = [k for k in rules.get("dedupe_key", []) if k in meta["columns_canonical"]]
    if not key_fields and not dictionary.get("key_fields"):
        # fall back to the first canonical column
        key_fields = [meta["columns_canonical"][0]] if meta["columns_canonical"] else []
    date_fields = {n for n, s in fields.items() if s.get("type") == "date"}

    def field_type(canon):
        spec = fields.get(canon)
        if spec:
            return spec["type"]
        return None

    def is_date_field(canon):
        spec = fields.get(canon)
        if spec and spec["type"] == "date":
            return True
        return bool(DATE_HINT.search(canon)) and field_type(canon) in (None, "string")

    # infer types for unmapped fields by sampling
    inferred = {}
    for col in cols:
        canon = col["canonical"]
        if field_type(canon):
            inferred[canon] = field_type(canon)
            continue
        if is_date_field(canon):
            inferred[canon] = "date"
            continue
        sample = []
        for _, r in body:
            if col["index"] < len(r):
                cell = r[col["index"]].strip()
                if cell and not classify_missing(cell, rules["missing_codes"], rules["sentinel_values"])[0]:
                    sample.append(cell)
            if len(sample) >= 30:
                break
        nums = sum(1 for s in sample if _numeric_like(s))
        if sample and nums / len(sample) >= 0.6:
            inferred[canon] = "number"
        else:
            inferred[canon] = "string"

    rows = []
    audit = []
    missing = []
    for ri, (src_idx, raw_cells) in enumerate(body, start=1):
        source_row = src_idx  # 0-based index in the csv.reader stream including header
        row_id = f"{table_name}:r{source_row}"
        if len(raw_cells) > len(header_cells):
            issues.append({"level": "row", "code": "extra_cells", "severity": "warning", "table": path,
                           "row_id": row_id, "detail": f"{len(raw_cells)} cells > {len(header_cells)} header columns; extras ignored"})
        cells = {}
        row_flags = []
        for col in cols:
            canon = col["canonical"]
            raw = raw_cells[col["index"]] if col["index"] < len(raw_cells) else ""
            raw_s = str(raw)
            ftype = inferred.get(canon, "string")
            cell = clean_cell(raw_s, canon, col, ftype, fields.get(canon), rules, dictionary,
                              date_format, path, row_id, audit, missing, issues)
            cells[canon] = cell
            if cell["flags"]:
                row_flags.extend(cell["flags"])
        rows.append({"row_id": row_id, "source_row": source_row, "cells": cells,
                     "qc_flags": sorted(set(row_flags))})

    meta["rows_in"] = len(body)
    return {"meta": meta, "rows": rows, "audit": audit, "missing": missing, "issues": issues,
            "field_types": inferred, "columns": {c["canonical"]: c for c in cols},
            "headers": header_cells, "key_fields": key_fields, "date_fields": date_fields}


def _numeric_like(s: str) -> bool:
    if parse_number(s)[0] is not None:
        return True
    n, _u = split_value_unit(s)
    return parse_number(n)[0] is not None


def clean_cell(raw_s, canon, col, ftype, spec, rules, dictionary, date_format, table_path,
               row_id, audit, missing, issues):
    raw = raw_s
    s = raw.strip()
    cell = {"raw": raw, "cleaned": "", "value": None, "status": "ok", "missing_status": None,
            "flags": [], "action": "unchanged"}
    sent = rules.get("sentinel_values") or sorted(DEFAULT_SENTINELS)
    is_miss, subtype, note = classify_missing(raw_s, rules["missing_codes"], sent)
    if is_miss:
        cell.update(cleaned="", value=None, status="missing", missing_status=subtype, action="missing")
        missing.append({"table": table_path, "row_id": row_id, "field": canon, "raw": raw,
                        "status": subtype, "note": note})
        return cell

    # whitespace / full-width normalisation
    s_norm = normalize_whitespace(s)
    if s_norm != raw:
        cell["flags"].append("text_normalized")
    def add_audit(action, cleaned, rule, detail, flags=None):
        nonlocal s_norm
        audit.append({"table": table_path, "row_id": row_id, "field": canon, "raw": raw,
                      "cleaned": cleaned, "action": action, "rule": rule, "detail": detail,
                      "flags": ";".join(flags or [])})

    if ftype == "number":
        num_part, embedded_unit = split_value_unit(s_norm)
        value, ndetail = parse_number(num_part)
        if value is None:
            # might be a range or text -> unparseable, keep raw in issue, do not impute
            cell.update(cleaned="", value=None, status="missing", missing_status="missing_unparseable",
                        flags=cell["flags"] + ["non_numeric"], action="missing_unparseable")
            missing.append({"table": table_path, "row_id": row_id, "field": canon, "raw": raw,
                            "status": "missing_unparseable", "note": "not a number; original kept in ledger"})
            issues.append({"level": "cell", "code": "non_numeric", "severity": "warning",
                           "table": table_path, "row_id": row_id, "field": canon, "raw": raw,
                           "detail": f"expected number, got {raw!r}; left empty with missing_unparseable"})
            return cell
        col_unit = col.get("header_unit")
        target_unit = rules["canonical_units"].get(canon) or (spec or {}).get("unit")
        source_unit = embedded_unit or col_unit or target_unit
        converted = False
        if target_unit and source_unit and clean_unit_token(source_unit) != clean_unit_token(target_unit):
            factor_override = None
            for cv in rules.get("conversion_factors", {}).get(canon, []):
                if cv.get("from_unit") and clean_unit_token(cv["from_unit"]) == clean_unit_token(source_unit):
                    if cv.get("to_unit") is None or clean_unit_token(cv["to_unit"]) == clean_unit_token(target_unit):
                        factor_override = cv.get("factor")
            if factor_override is not None:
                new_value, factor, fail = value * factor_override, factor_override, ""
            else:
                new_value, factor, fail = convert_unit(value, source_unit, target_unit)
            if new_value is None:
                cell["flags"].append("unit_incompatible")
                cell.update(cleaned=format_number(value), value=value, action="flag_unit_incompatible")
                add_audit("flag_unit_incompatible", format_number(value), canon,
                          f"cannot convert {source_unit}->{target_unit}: {fail}", cell["flags"])
                issues.append({"level": "cell", "code": "unit_incompatible", "severity": "warning",
                               "table": table_path, "row_id": row_id, "field": canon, "raw": raw,
                               "detail": f"{source_unit} -> {target_unit}: {fail}; value kept in source unit"})
            else:
                value = new_value
                converted = True
                cell["flags"].append("unit_converted")
                add_audit("convert_unit", format_number(value), f"{source_unit}->{target_unit}",
                          f"factor={factor if factor is not None else 'formula'}", cell["flags"])
        cleaned_num = format_number(value)
        if not converted and cleaned_num != raw.strip():
            add_audit("normalize_number", cleaned_num, canon,
                      "NFKC/whitespace/thousands/decimal/comma/fullwidth normalisation", cell["flags"])
            cell["flags"].append("number_normalized")
        # QC: range
        rng = rules["ranges"].get(canon)
        if rng:
            lo, hi = rng.get("min"), rng.get("max")
            if (lo is not None and value < lo) or (hi is not None and value > hi):
                action = (rng.get("action") or "flag").lower()
                detail = f"value {cleaned_num} outside [{lo}, {hi}]"
                if action in ("set_missing", "set-to-missing", "missing", "null"):
                    cell.update(cleaned="", value=None, status="missing", missing_status="missing_rule",
                                action="set_missing_rule", flags=cell["flags"] + ["out_of_range"])
                    missing.append({"table": table_path, "row_id": row_id, "field": canon, "raw": raw,
                                    "status": "missing_rule", "note": detail})
                    add_audit("set_missing_rule", "", canon, detail, cell["flags"])
                elif action in ("cap", "clamp", "winsorize"):
                    lo2 = lo if (lo is not None and value < lo) else value
                    hi2 = hi if (hi is not None and value > hi) else value
                    capped = min(max(value, lo if lo is not None else value), hi if hi is not None else value)
                    cell.update(cleaned=format_number(capped), value=capped, action="cap_value",
                                flags=cell["flags"] + ["out_of_range", "capped"])
                    add_audit("cap_value", format_number(capped), canon, detail, cell["flags"])
                elif action in ("drop", "drop_row"):
                    cell.update(cleaned=format_number(value), value=value, action="flag_out_of_range",
                                flags=cell["flags"] + ["out_of_range", "drop_row"])
                    add_audit("flag_out_of_range", format_number(value), canon, detail, cell["flags"])
                    issues.append({"level": "cell", "code": "row_flagged_for_drop", "severity": "error",
                                   "table": table_path, "row_id": row_id, "field": canon, "raw": raw,
                                   "detail": detail})
                else:
                    cell.update(cleaned=format_number(value), value=value, action="flag_out_of_range",
                                flags=cell["flags"] + ["out_of_range"])
                    add_audit("flag_out_of_range", format_number(value), canon, detail, cell["flags"])
                    issues.append({"level": "cell", "code": "out_of_range", "severity": "warning",
                                   "table": table_path, "row_id": row_id, "field": canon, "raw": raw,
                                   "detail": detail})
        # QC: LOD
        lr = rules["lod"].get(canon)
        if lr and lr.get("value") is not None and value < float(lr["value"]):
            action = (lr.get("action") or "flag").lower()
            detail = f"value {cleaned_num} below LOD {lr['value']}"
            if action in ("set_missing", "missing", "null"):
                cell.update(cleaned="", value=None, status="missing", missing_status="below_lod",
                            action="set_missing_lod", flags=cell["flags"] + ["below_lod"])
                missing.append({"table": table_path, "row_id": row_id, "field": canon, "raw": raw,
                                "status": "below_lod", "note": detail})
                add_audit("set_missing_lod", "", canon, detail, cell["flags"])
            else:
                cell["flags"].append("below_lod")
                add_audit("flag_below_lod", format_number(value), canon, detail, cell["flags"])
                issues.append({"level": "cell", "code": "below_lod", "severity": "info",
                               "table": table_path, "row_id": row_id, "field": canon, "raw": raw,
                               "detail": detail})
        if cell["status"] == "missing":
            return cell
        cell.update(cleaned=format_number(value), value=value)
        if cell["action"] == "unchanged":
            cell["action"] = "ok"
        return cell

    if ftype == "date":
        iso, dinfo = normalize_date(s_norm, date_format)
        if iso is None:
            cell.update(cleaned="", value=None, status="missing", missing_status="missing_unparseable",
                        flags=cell["flags"] + ["date_unparseable"], action="missing_unparseable")
            missing.append({"table": table_path, "row_id": row_id, "field": canon, "raw": raw,
                            "status": "missing_unparseable", "note": "date format not recognised"})
            issues.append({"level": "cell", "code": "date_unparseable", "severity": "warning",
                           "table": table_path, "row_id": row_id, "field": canon, "raw": raw,
                           "detail": "date not recognised; left empty"})
            return cell
        if iso != s_norm or dinfo.get("ambiguous") or dinfo.get("excel_serial"):
            flags = list(cell["flags"])
            if dinfo.get("ambiguous"):
                flags.append("date_ambiguous")
            if dinfo.get("excel_serial"):
                flags.append("excel_serial_date")
            cell["flags"] = flags
            cell.update(cleaned=iso, value=iso, action="normalize_date")
            add_audit("normalize_date", iso, f"format={dinfo.get('format')}",
                      "ambiguous" if dinfo.get("ambiguous") else "", flags)
            if dinfo.get("ambiguous"):
                issues.append({"level": "cell", "code": "date_ambiguous", "severity": "info",
                               "table": table_path, "row_id": row_id, "field": canon, "raw": raw,
                               "detail": f"day/month ambiguous; interpreted as {dinfo.get('format')}"})
        else:
            cell.update(cleaned=iso, value=iso, action="ok")
        return cell

    # string / categorical
    cleaned = s_norm
    av = rules["allowed_values"].get(canon)
    if av:
        allowed = av.get("values", [])
        lookup = {str(v).strip().lower(): str(v).strip() for v in allowed}
        if cleaned.lower() in lookup:
            if cleaned != lookup[cleaned.lower()]:
                add_audit("case_normalize", lookup[cleaned.lower()], canon, "matched allowed value", cell["flags"])
                cleaned = lookup[cleaned.lower()]
            cell.update(cleaned=cleaned, value=cleaned)
        else:
            cell["flags"].append("not_allowed")
            action = (av.get("action") or "flag").lower()
            detail = f"value {cleaned!r} not in allowed {allowed}"
            if action in ("set_missing", "missing", "null"):
                cell.update(cleaned="", value=None, status="missing", missing_status="missing_rule",
                            action="set_missing_rule", flags=cell["flags"])
                missing.append({"table": table_path, "row_id": row_id, "field": canon, "raw": raw,
                                "status": "missing_rule", "note": detail})
                add_audit("set_missing_rule", "", canon, detail, cell["flags"])
                return cell
            cell.update(cleaned=cleaned, value=cleaned, action="flag_not_allowed")
            add_audit("flag_not_allowed", cleaned, canon, detail, cell["flags"])
            issues.append({"level": "cell", "code": "not_allowed", "severity": "warning",
                           "table": table_path, "row_id": row_id, "field": canon, "raw": raw,
                           "detail": detail})
            return cell
    if cleaned != raw:
        cell["flags"].append("text_normalized")
        add_audit("normalize_text", cleaned, canon, "trim/NBSP/fullwidth/whitespace normalisation", cell["flags"])
        cell["action"] = "normalize_text"
    else:
        cell["action"] = "ok"
    cell.update(cleaned=cleaned, value=cleaned)
    return cell


# ------------------------------------------------------------------- dedupe
def norm_key_value(v: str) -> str:
    s = unicodedata.normalize("NFKC", str(v or "")).strip()
    s = re.sub(r"\s+", " ", s)
    num, _ = parse_number(s)
    if num is not None:
        return format_number(num)
    return s.casefold()


def dedupe_rows(rows, key_fields, keep_rule, date_fields, table_path, issues):
    """Return (kept_rows, dropped_rows, log)."""
    def sig(row):
        return tuple((c["cleaned"], c["status"]) for _, c in sorted(row["cells"].items()))

    def completeness(row):
        return sum(1 for c in row["cells"].values() if c["status"] == "ok" and str(c["cleaned"]).strip() != "")

    def latest_date(row):
        best = ""
        for f in date_fields or []:
            c = row["cells"].get(f)
            if c and c.get("cleaned"):
                best = max(best, str(c["cleaned"]))
        return best

    dropped_ids = set()
    groups = []

    def choose(group, reason):
        def keyfn(r):
            comp = completeness(r)
            date = latest_date(r)
            if keep_rule == "latest" or keep_rule in ("newest", "most_recent"):
                return (date, comp, r["source_row"])
            if keep_rule in ("first",):
                return (-r["source_row"],)
            if keep_rule in ("last",):
                return (r["source_row"],)
            return (comp, date, r["source_row"])  # most_complete, then latest date, then last row
        ranked = sorted(group, key=keyfn, reverse=True)
        return ranked[0]

    group_index = 0
    if key_fields:
        by_key = {}
        for r in rows:
            kvals = tuple(norm_key_value(r["cells"].get(k, {}).get("raw", "")) for k in key_fields)
            if all(v == "" for v in kvals):
                continue
            by_key.setdefault(kvals, []).append(r)
        for kvals, group in sorted(by_key.items(), key=lambda kv: kv[0]):
            if len(group) < 2:
                continue
            group_index += 1
            sigs = {sig(r) for r in group}
            kept = group[0] if len(sigs) == 1 else choose(group, "key_conflict")
            dropped = []
            for r in group:
                if r is kept:
                    continue
                differing = []
                if sig(r) != sig(kept):
                    for f in sorted(r["cells"]):
                        a = r["cells"][f]["cleaned"]
                        b = kept["cells"][f]["cleaned"]
                        if a != b:
                            differing.append(f)
                dropped.append({"row_id": r["row_id"], "source_row": r["source_row"],
                                "reason": "duplicate_key_exact" if sig(r) == sig(kept) else "duplicate_key_conflict",
                                "differing_fields": differing})
                dropped_ids.add(r["row_id"])
            groups.append({"group": group_index, "key_fields": key_fields,
                           "key_values": dict(zip(key_fields, kvals)),
                           "kept": {"row_id": kept["row_id"], "source_row": kept["source_row"]},
                           "dropped": dropped,
                           "resolution": "identical_rows" if len(sigs) == 1 else f"conflict_kept_{keep_rule}",
                           "differing_fields": sorted({f for d in dropped for f in d["differing_fields"]})})
    # content duplicates across different keys / keyless rows
    by_sig = {}
    for r in rows:
        if r["row_id"] in dropped_ids:
            continue
        by_sig.setdefault(sig(r), []).append(r)
    for s, group in by_sig.items():
        if len(group) < 2:
            continue
        group_index += 1
        kept = min(group, key=lambda r: r["source_row"])
        dropped = [{"row_id": r["row_id"], "source_row": r["source_row"],
                    "reason": "duplicate_content", "differing_fields": []}
                   for r in group if r is not kept]
        for d in dropped:
            dropped_ids.add(d["row_id"])
        groups.append({"group": group_index, "key_fields": [],
                       "key_values": {"content_signature": "identical full row"},
                       "kept": {"row_id": kept["row_id"], "source_row": kept["source_row"]},
                       "dropped": dropped, "resolution": "identical_rows",
                       "differing_fields": []})
    for g in groups:
        for d in g["dropped"]:
            issues.append({"level": "row", "code": "duplicate_dropped", "severity": "info",
                           "table": table_path, "row_id": d["row_id"],
                           "detail": f"{d['reason']}; kept {g['kept']['row_id']} ({g['resolution']})"
                                     + (f"; differing: {d['differing_fields']}" if d["differing_fields"] else "")})
    kept_rows = [r for r in rows if r["row_id"] not in dropped_ids]
    log = {"key_fields": key_fields, "keep_rule": keep_rule, "groups": groups,
           "dropped_total": len(dropped_ids),
           "tie_break": "most_complete > latest date > later source row (keep_rule=most_complete); "
                        "identical rows keep the first occurrence; duplicates are logged, not silently deleted"}
    return kept_rows, len(dropped_ids), log
