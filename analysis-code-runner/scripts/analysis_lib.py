#!/usr/bin/env python3
"""Reusable analysis core for the research-analysis-code-runner skill.

Python 3 standard library only. Deterministic: no wall-clock timestamps and no
random numbers. All statistics are transparent formulas that ``verify_results.py``
recomputes independently from the raw inputs.
"""
from __future__ import annotations

import csv
import io
import json
import math
import re
import sqlite3
import unicodedata
from pathlib import Path

from common import decode_text, detect_delimiter, read_bytes, read_json

MISSING_TOKENS = {"", "na", "n/a", "nan", "null", "none", "?", "missing", "nd", "n.d.", "—", "-"}
RESERVED_COLS = {"row_id", "source_row"}


# --------------------------------------------------------------------- loading
def to_float(s, extra_missing=()):
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return float(s)
    t = str(s).strip()
    low = t.lower()
    if low in MISSING_TOKENS or low in extra_missing:
        return None
    try:
        return float(t.replace(",", ""))
    except ValueError:
        return None


def read_table(path: Path):
    data = read_bytes(path)
    info = decode_text(data)
    text = info["text"] if info["text"] is not None else ""
    text = text.lstrip("\ufeff")
    lines = [ln for ln in text.splitlines() if ln.strip()]
    delim = detect_delimiter(lines[0]) if lines else ","
    rows = [r for r in csv.reader(io.StringIO(text), delimiter=delim) if any(c.strip() for c in r)]
    if not rows:
        return [], [], {"encoding": info["encoding"], "delimiter": delim, "repaired": info.get("repaired", False)}
    header = [unicodedata.normalize("NFKC", c).strip() for c in rows[0]]
    body = []
    for r in rows[1:]:
        if len(r) < len(header):
            r = r + [""] * (len(header) - len(r))
        body.append({h: r[i] for i, h in enumerate(header)})
    meta = {"encoding": info["encoding"], "delimiter": delim, "repaired": info.get("repaired", False),
            "lossy": info.get("lossy", False)}
    return header, body, meta


def sqlite_tables(path: Path):
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    cur = con.cursor()
    tabs = [r[0] for r in cur.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()]
    out = {}
    for t in tabs:
        cols = cur.execute(f'PRAGMA table_info("{t}")').fetchall()
        n = cur.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
        out[t] = {"rows": n, "columns": [{"name": c[1], "type": c[2]} for c in cols]}
    con.close()
    return out


def load_dataset(ref: str, input_root: Path):
    """ref = 'rel/path.csv' or 'rel/path.sqlite::table'. Returns dataset dict."""
    input_root = Path(input_root)
    if "::" in ref:
        db_rel, table = ref.split("::", 1)
        db_path = input_root / db_rel
        if not db_path.exists():
            raise FileNotFoundError(f"database not found: {db_rel}")
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        cur = con.cursor()
        try:
            cur.execute(f'SELECT * FROM "{table}"')
        except sqlite3.Error as exc:
            con.close()
            raise ValueError(f"sqlite error for {ref}: {exc}") from exc
        cols = [d[0] for d in cur.description]
        raw = cur.fetchall()
        con.close()
        rows = [{c: ("" if v is None else v) for c, v in zip(cols, r)} for r in raw]
        return {"ref": ref, "kind": "sqlite", "columns": cols, "rows": rows, "n_rows": len(rows),
                "source": db_rel, "table": table}
    path = input_root / ref
    if not path.exists():
        raise FileNotFoundError(f"dataset not found: {ref}")
    header, rows, meta = read_table(path)
    return {"ref": ref, "kind": "csv", "columns": header, "rows": rows, "n_rows": len(rows),
            "source": ref, "table": None, "meta": meta}


def column_missing_codes(dictionary):
    codes = set()
    if dictionary:
        for spec in (dictionary.get("fields") or {}).values():
            for c in spec.get("missing_codes", []) or []:
                codes.add(str(c).strip().lower())
    return codes


def column_type(col, rows, dictionary):
    if dictionary and col in dictionary.get("fields", {}):
        t = dictionary["fields"][col].get("type")
        if t in ("number", "date", "string", "bool"):
            return t
    vals = [to_float(r.get(col)) for r in rows]
    nums = [v for v in vals if v is not None]
    if nums and len(nums) >= 0.9 * max(1, sum(1 for r in rows if str(r.get(col, "")).strip() != "")):
        return "number"
    return "categorical"


def numeric_columns(ds, dictionary, codes):
    return [c for c in ds["columns"] if column_type(c, ds["rows"], dictionary) == "number"]


def categorical_columns(ds, dictionary, codes):
    return [c for c in ds["columns"] if column_type(c, ds["rows"], dictionary) != "number"]


# ----------------------------------------------------------------------- stats
def fmt(x, nd=10):
    if x is None:
        return None
    if isinstance(x, float):
        if math.isnan(x) or math.isinf(x):
            return None
        return float(format(x, f".{nd}g"))
    return x


def mean(xs):
    return math.fsum(xs) / len(xs) if xs else None


def stdev(xs):
    if len(xs) < 2:
        return None
    m = mean(xs)
    return math.sqrt(math.fsum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def quantile(sorted_xs, q):
    """Linear-interpolation quantile (same convention as numpy default)."""
    if not sorted_xs:
        return None
    n = len(sorted_xs)
    if n == 1:
        return sorted_xs[0]
    pos = (n - 1) * q
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return sorted_xs[lo]
    return sorted_xs[lo] + (sorted_xs[hi] - sorted_xs[lo]) * (pos - lo)


def describe_numeric(vals):
    xs = sorted(vals)
    n = len(xs)
    return {"n_used": n, "mean": mean(xs), "median": quantile(xs, 0.5), "stdev": stdev(xs),
            "min": xs[0] if xs else None, "max": xs[-1] if xs else None,
            "q1": quantile(xs, 0.25), "q3": quantile(xs, 0.75), "sum": math.fsum(xs) if xs else None}


# incomplete beta / t / F (Numerical Recipes style, deterministic)
def _betacf(a, b, x, max_iter=300, eps=3e-12):
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < 1e-300:
        d = 1e-300
    d = 1.0 / d
    h = d
    for m in range(1, max_iter + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < 1e-300:
            d = 1e-300
        c = 1.0 + aa / c
        if abs(c) < 1e-300:
            c = 1e-300
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < 1e-300:
            d = 1e-300
        c = 1.0 + aa / c
        if abs(c) < 1e-300:
            c = 1e-300
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < eps:
            break
    return h


def betai(a, b, x):
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    bt = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(1.0 - x))
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def t_two_sided_p(t, df):
    if df is None or df <= 0 or t is None:
        return None
    x = df / (df + t * t)
    return betai(df / 2.0, 0.5, x)


def f_sf(F, d1, d2):
    if d1 is None or d2 is None or d1 <= 0 or d2 <= 0 or F is None:
        return None
    if F <= 0:
        return 1.0
    x = d2 / (d2 + d1 * F)
    return betai(d2 / 2.0, d1 / 2.0, x)


def welch_t_test(a, b):
    if len(a) < 2 or len(b) < 2:
        return {"skipped": True, "reason": "group size < 2 (cannot estimate variance)"}
    ma, mb = mean(a), mean(b)
    va, vb = stdev(a) ** 2, stdev(b) ** 2
    na, nb = len(a), len(b)
    se2 = va / na + vb / nb
    if se2 == 0:
        return {"skipped": True, "reason": "zero variance in both groups"}
    t = (ma - mb) / math.sqrt(se2)
    df = se2 ** 2 / ((va / na) ** 2 / (na - 1) + (vb / nb) ** 2 / (nb - 1))
    p = t_two_sided_p(t, df)
    return {"test": "welch_t", "t": t, "df": df, "p_value": p, "mean_a": ma, "mean_b": mb,
            "var_a": va, "var_b": vb, "n_a": na, "n_b": nb, "skipped": False}


def anova_oneway(groups):
    """groups: list of (label, [values]). Returns F, p, df, SS or skipped reason."""
    valid = [(label, vals) for label, vals in groups if len(vals) >= 2]
    if len(valid) < 2:
        return {"skipped": True, "reason": "fewer than two groups with n >= 2"}
    allv = [v for _, vals in valid for v in vals]
    grand = mean(allv)
    k = len(valid)
    N = len(allv)
    ss_between = math.fsum(len(vals) * (mean(vals) - grand) ** 2 for _, vals in valid)
    ss_within = math.fsum((len(vals) - 1) * stdev(vals) ** 2 for _, vals in valid)
    df1, df2 = k - 1, N - k
    if df2 <= 0 or ss_within == 0:
        return {"skipped": True, "reason": "no within-group variance (or too few observations)"}
    ms_b, ms_w = ss_between / df1, ss_within / df2
    F = ms_b / ms_w if ms_w else None
    p = f_sf(F, df1, df2)
    return {"test": "oneway_anova", "F": F, "df_between": df1, "df_within": df2, "p_value": p,
            "ss_between": ss_between, "ss_within": ss_within, "n_groups": k, "n_total": N,
            "skipped": False}


def pearson(xs, ys):
    n = len(xs)
    if n < 3:
        return None
    mx, my = mean(xs), mean(ys)
    sxy = math.fsum((x - mx) * (y - my) for x, y in zip(xs, ys))
    sxx = math.fsum((x - mx) ** 2 for x in xs)
    syy = math.fsum((y - my) ** 2 for y in ys)
    if sxx == 0 or syy == 0:
        return None
    r = sxy / math.sqrt(sxx * syy)
    if abs(r) >= 1.0:
        p = 0.0
    else:
        tstat = r * math.sqrt((n - 2) / (1.0 - r * r))
        p = t_two_sided_p(tstat, n - 2)
    return {"r": max(-1.0, min(1.0, r)), "p_value": p, "n": n}


def _ranks(vals):
    order = sorted(range(len(vals)), key=lambda i: vals[i])
    ranks = [0.0] * len(vals)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and vals[order[j + 1]] == vals[order[i]]:
            j += 1
        avg = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        i = j + 1
    return ranks


def spearman(xs, ys):
    if len(xs) < 3:
        return None
    return pearson(_ranks(xs), _ranks(ys))


def solve_linear(A, b):
    """Gaussian elimination with partial pivoting. Returns x or raises ValueError."""
    n = len(A)
    M = [row[:] + [b[i]] for i, row in enumerate(A)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(M[r][col]))
        if abs(M[piv][col]) < 1e-12:
            raise ValueError("rank_deficient")
        if piv != col:
            M[col], M[piv] = M[piv], M[col]
        pv = M[col][col]
        for r in range(col + 1, n):
            f = M[r][col] / pv
            if f == 0:
                continue
            for c in range(col, n + 1):
                M[r][c] -= f * M[col][c]
    x = [0.0] * n
    for i in range(n - 1, -1, -1):
        s = M[i][n] - sum(M[i][j] * x[j] for j in range(i + 1, n))
        x[i] = s / M[i][i]
    return x


def ols(rows, response, predictors):
    """rows: list of dicts; complete cases across response + predictors are used."""
    y, X = [], []
    for r in rows:
        yv = to_float(r.get(response))
        xv = [to_float(r.get(p)) for p in predictors]
        if yv is None or any(v is None for v in xv):
            continue
        y.append(yv)
        X.append([1.0] + xv)
    n = len(y)
    p = len(predictors) + 1
    if n <= p:
        raise ValueError(f"not enough complete observations: n={n}, params={p}")
    # normal equations
    XtX = [[math.fsum(X[i][a] * X[i][b] for i in range(n)) for b in range(p)] for a in range(p)]
    Xty = [math.fsum(X[i][a] * y[i] for i in range(n)) for a in range(p)]
    beta = solve_linear(XtX, Xty)
    yhat = [sum(beta[j] * X[i][j] for j in range(p)) for i in range(n)]
    resid = [y[i] - yhat[i] for i in range(n)]
    my = mean(y)
    sst = math.fsum((v - my) ** 2 for v in y)
    sse = math.fsum(r * r for r in resid)
    if sst == 0:
        raise ValueError("constant response: R^2 undefined")
    r2 = 1.0 - sse / sst
    adj = 1.0 - (1.0 - r2) * (n - 1) / (n - p)
    rmse = math.sqrt(sse / n)
    return {"response": response, "predictors": predictors, "intercept": beta[0],
            "coefficients": {name: beta[i + 1] for i, name in enumerate(predictors)},
            "r2": r2, "adj_r2": adj, "rmse": rmse, "n_used": n, "n_params": p,
            "n_total": len(rows), "n_dropped_missing": len(rows) - n,
            "residual_norm": math.sqrt(sse)}


# ------------------------------------------------------------------- requests
def parse_requests_from_text(text: str, dataset_names, datasets_by_name):
    """Best-effort parsing of free-text work order lines into requests."""
    reqs = []
    lines = [ln.strip(" -*\t") for ln in text.splitlines() if ln.strip()]
    for ln in lines:
        low = ln.lower()
        rid = f"AUTO{len(reqs) + 1}"
        if low.startswith("#") or low.startswith("sql:"):
            if low.startswith("sql:"):
                reqs.append({"id": rid, "type": "sql_query", "dataset": _guess_dataset(ln, dataset_names),
                             "sql": ln[4:].strip().strip("`")})
            continue
        if re.search(r"\bselect\b", low) and " from " in low:
            reqs.append({"id": rid, "type": "sql_query", "dataset": _guess_dataset(ln, dataset_names),
                         "sql": ln.strip("`")})
            continue
        m = re.search(r"regress(?:ion)?\s+(?:of\s+)?([a-z_][\w.]*)\s+(?:on|using|against)\s+([a-z_0-9 ,.]+)", low)
        if m:
            resp = m.group(1)
            preds = [p.strip() for p in re.split(r"[,\s]+and\s+|[,\s]+", m.group(2)) if p.strip() and p.strip() != "and"]
            reqs.append({"id": rid, "type": "regression", "dataset": _guess_dataset(ln, dataset_names),
                         "response": resp, "predictors": preds})
            continue
        m = re.search(r"correlat\w*\s+(?:between\s+)?([a-z_][\w.]*)\s+(?:and|with|x)\s+([a-z_][\w.]*)", low)
        if m:
            reqs.append({"id": rid, "type": "correlation", "dataset": _guess_dataset(ln, dataset_names),
                         "columns": [m.group(1), m.group(2)]})
            continue
        m = re.search(r"(t-?test|anova|compare|comparison|difference)\b.*?\b(?:of|in|for)\s+([a-z_][\w.]*)\s+"
                      r"(?:by|across|between|among|groups?)\s+([a-z_][\w.]*)", low)
        if m:
            method = "anova" if ("anova" in low or "across" in low or "among" in low) else "welch_t"
            reqs.append({"id": rid, "type": "group_compare", "dataset": _guess_dataset(ln, dataset_names),
                         "column": m.group(2), "group_by": m.group(3), "method": method})
            continue
        m = re.search(r"(mean|average|median|std|summary|summary statistics|describe|均值|平均|中位数)\b.*?"
                      r"\b(?:of|for)\s+([a-z_][\w.]*)", low)
        if m:
            g = re.search(r"\bby\s+([a-z_][\w.]*)", low)
            reqs.append({"id": rid, "type": "group_compare" if g else "numeric_profile",
                         "dataset": _guess_dataset(ln, dataset_names), "column": m.group(2),
                         **({"group_by": g.group(1), "method": "group_summary"} if g else {})})
            continue
        if re.search(r"missing|缺失|duplicate|重复", low):
            reqs.append({"id": rid, "type": "missing_report", "dataset": _guess_dataset(ln, dataset_names)})
            continue
        if re.search(r"tables?\b|schema|overview|shape|row count|rows\b|tables|表结构", low):
            reqs.append({"id": rid, "type": "sql_overview" if "sqlite" in low or ".db" in low or "table" in low
                         else "dataset_overview", "dataset": _guess_dataset(ln, dataset_names)})
            continue
    return reqs


def _guess_dataset(line, dataset_names):
    low = line.lower()
    for name in sorted(dataset_names, key=len, reverse=True):
        if name.lower() in low or Path(name).stem.lower() in low:
            return name
    return dataset_names[0] if dataset_names else ""


def build_default_plan(datasets, dictionary, codes):
    """Plan used when the case gives no explicit requests."""
    plan = []
    for ds in datasets:
        name = ds["name"]
        types = {c: column_type(c, ds["rows"], dictionary) for c in ds["columns"]}
        nums = [c for c in ds["columns"] if types[c] == "number"]
        cats = [c for c in ds["columns"] if types[c] != "number"]
        plan.append({"id": f"{name}::overview", "type": "dataset_overview", "dataset": name})
        plan.append({"id": f"{name}::missing", "type": "missing_report", "dataset": name})
        if nums:
            plan.append({"id": f"{name}::numeric", "type": "numeric_profile", "dataset": name, "columns": nums})
        for c in cats:
            vals = {str(r.get(c, "")).strip() for r in ds["rows"]}
            if 2 <= len(vals) <= 8:
                plan.append({"id": f"{name}::{c}::categorical", "type": "categorical_profile",
                             "dataset": name, "column": c})
                if nums:
                    plan.append({"id": f"{name}::{c}::groups", "type": "group_compare", "dataset": name,
                                 "column": nums[0], "group_by": c, "method": "auto"})
        if len(nums) >= 2:
            pairs = [[nums[i], nums[j]] for i in range(len(nums)) for j in range(i + 1, len(nums))]
            plan.append({"id": f"{name}::correlations", "type": "correlation", "dataset": name,
                         "columns": "all_numeric", "max_pairs": 10})
            plan.append({"id": f"{name}::regression", "type": "regression", "dataset": name,
                         "response": nums[-1], "predictors": nums[:-1]})
    return plan


# --------------------------------------------------------------- plan execution
def is_missing_value(v, codes=()):
    s = str(v if v is not None else "").strip()
    return s == "" or s.lower() in MISSING_TOKENS or s.lower() in codes


def _col_values(ds, col, codes):
    """Numeric values of a column and the count of values that cannot be used
    (missing tokens or non-numeric text in a numeric column)."""
    vals, missing = [], 0
    for r in ds["rows"]:
        v = to_float(r.get(col), codes)
        if v is None:
            missing += 1
        else:
            vals.append(v)
    return vals, missing


def _check_columns(ds, cols):
    missing = [c for c in cols if c not in ds["columns"]]
    if missing:
        raise KeyError(f"columns not found: {missing}; available: {ds['columns']}")


def execute_plan(plan, input_root, out_dir):
    """Run every request; per-request errors are recorded, never fatal."""
    input_root = Path(input_root)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    dictionary = plan.get("dictionary") or {}
    codes = {str(c).strip().lower() for c in (dictionary.get("missing_codes") or [])}
    results, errors = [], []
    cache = {}

    def get_ds(ref):
        if ref not in cache:
            cache[ref] = load_dataset(ref, input_root)
        return cache[ref]

    for req in plan.get("requests", []):
        rid = req.get("id") or f"R{len(results) + 1}"
        rtype = req.get("type", "")
        rec = {"id": rid, "type": rtype, "request": req}
        try:
            ds = None
            if rtype not in ("sql_query", "sql_overview"):
                ds = get_ds(req.get("dataset", ""))
                rec["dataset"] = ds["ref"]
                if rtype != "dataset_overview":
                    pass
            if rtype == "dataset_overview":
                _check_columns(ds, ds["columns"])
                cols = []
                for c in ds["columns"]:
                    t = column_type(c, ds["rows"], dictionary)
                    vals, miss = _col_values(ds, c, codes)
                    if t != "number":
                        miss = sum(1 for r in ds["rows"] if is_missing_value(r.get(c), codes))
                    entry = {"name": c, "inferred_type": t, "missing": miss,
                             "n_unique": len({str(r.get(c, "")).strip() for r in ds["rows"]})}
                    if t == "number":
                        entry["mean"] = fmt(mean(vals))
                    cols.append(entry)
                sigs = {}
                for r in ds["rows"]:
                    s = tuple(str(r.get(c, "")).strip() for c in ds["columns"])
                    sigs[s] = sigs.get(s, 0) + 1
                dup_rows = sum(n - 1 for n in sigs.values() if n > 1)
                rec["result"] = {"n_rows": ds["n_rows"], "n_columns": len(ds["columns"]),
                                 "kind": ds["kind"], "columns": cols,
                                 "duplicate_rows": dup_rows, "encoding": (ds.get("meta") or {}).get("encoding"),
                                 "delimiter": (ds.get("meta") or {}).get("delimiter")}
            elif rtype == "missing_report":
                _check_columns(ds, ds["columns"])
                per = []
                total_cells = ds["n_rows"] * len(ds["columns"])
                total_missing = 0
                for c in ds["columns"]:
                    miss = sum(1 for r in ds["rows"] if str(r.get(c, "")).strip().lower() in MISSING_TOKENS | codes
                               or str(r.get(c, "")).strip() == "")
                    total_missing += miss
                    per.append({"column": c, "missing": miss,
                                "missing_pct": round(100.0 * miss / ds["n_rows"], 4) if ds["n_rows"] else 0.0})
                sigs = {}
                for r in ds["rows"]:
                    s = tuple(str(r.get(c, "")).strip() for c in ds["columns"])
                    sigs[s] = sigs.get(s, 0) + 1
                rec["result"] = {"n_rows": ds["n_rows"], "n_columns": len(ds["columns"]),
                                 "total_cells": total_cells, "total_missing": total_missing,
                                 "missing_pct": round(100.0 * total_missing / total_cells, 4) if total_cells else 0.0,
                                 "duplicate_rows": sum(n - 1 for n in sigs.values() if n > 1),
                                 "columns": per,
                                 "policy": "missing cells are excluded from statistics, never replaced by zero"}
            elif rtype == "numeric_profile":
                cols = req.get("columns") or req.get("column")
                if isinstance(cols, str):
                    cols = [cols]
                if not cols:
                    cols = numeric_columns(ds, dictionary, codes)
                _check_columns(ds, cols)
                prof = {}
                for c in cols:
                    vals, miss = _col_values(ds, c, codes)
                    d = describe_numeric(vals)
                    d.update({"column": c, "n_total": ds["n_rows"], "n_missing": miss,
                              "n_zero": sum(1 for v in vals if v == 0.0)})
                    prof[c] = d
                rec["result"] = {"columns": prof, "n_rows": ds["n_rows"]}
            elif rtype == "categorical_profile":
                cols = req.get("columns") or req.get("column")
                if isinstance(cols, str):
                    cols = [cols]
                if not cols:
                    cols = categorical_columns(ds, dictionary, codes)
                _check_columns(ds, cols)
                prof = {}
                for c in cols:
                    counts = {}
                    for r in ds["rows"]:
                        k = str(r.get(c, "")).strip()
                        counts[k] = counts.get(k, 0) + 1
                    top = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:20]
                    prof[c] = {"n_unique": len(counts), "counts": [{"value": k, "n": n} for k, n in top],
                               "n_rows": ds["n_rows"]}
                rec["result"] = {"columns": prof}
            elif rtype == "group_compare":
                col = req.get("column")
                g = req.get("group_by")
                _check_columns(ds, [col, g])
                groups = {}
                for r in ds["rows"]:
                    gv = str(r.get(g, "")).strip()
                    if gv == "" or gv.lower() in MISSING_TOKENS:
                        continue
                    v = to_float(r.get(col), codes)
                    groups.setdefault(gv, [])
                    if v is not None:
                        groups[gv].append(v)
                wanted = req.get("groups")
                if wanted:
                    groups = {k: v for k, v in groups.items() if k in set(wanted)}
                labels = sorted(groups)
                summaries = []
                for k in labels:
                    d = describe_numeric(groups[k])
                    d.update({"group": k})
                    summaries.append(d)
                method = req.get("method", "auto")
                test = None
                if method in ("auto", "welch_t", "t_test", "anova"):
                    if method == "auto":
                        method = "welch_t" if len(labels) == 2 else "anova"
                    if method in ("welch_t", "t_test"):
                        if len(labels) != 2:
                            test = {"skipped": True, "reason": f"welch_t needs exactly 2 groups, got {len(labels)}"}
                        else:
                            test = welch_t_test(groups[labels[0]], groups[labels[1]])
                            if not test.get("skipped"):
                                test["groups"] = labels
                    elif method == "anova":
                        test = anova_oneway([(k, groups[k]) for k in labels])
                rec["result"] = {"column": col, "group_by": g, "groups": summaries, "test": test,
                                 "method": method, "n_groups": len(labels),
                                 "n_total": sum(len(v) for v in groups.values()),
                                 "group_counts_sum": sum(len(v) for v in groups.values())}
            elif rtype == "correlation":
                cols = req.get("columns") or req.get("column")
                pairs = []
                if cols == "all_numeric" or cols is None:
                    nums = numeric_columns(ds, dictionary, codes)
                    pairs = [[nums[i], nums[j]] for i in range(len(nums)) for j in range(i + 1, len(nums))]
                    max_pairs = int(req.get("max_pairs", 10))
                    computed = []
                    for a, b in pairs:
                        xs, ys = [], []
                        for r in ds["rows"]:
                            xv, yv = to_float(r.get(a), codes), to_float(r.get(b), codes)
                            if xv is not None and yv is not None:
                                xs.append(xv); ys.append(yv)
                        pr = pearson(xs, ys)
                        sp = spearman(xs, ys)
                        if pr:
                            computed.append({"x": a, "y": b, "pearson_r": fmt(pr["r"]), "p_value": fmt(pr["p_value"]),
                                             "n": pr["n"], "spearman_rho": fmt(sp["r"]) if sp else None,
                                             "spearman_p": fmt(sp["p_value"]) if sp else None})
                    computed.sort(key=lambda d: (-abs(d["pearson_r"] or 0.0), d["x"], d["y"]))
                    rec["result"] = {"pairs": computed[:max_pairs], "n_pairs_total": len(computed),
                                     "n_rows": ds["n_rows"]}
                else:
                    if isinstance(cols, str):
                        cols = [cols]
                    _check_columns(ds, cols)
                    out = []
                    for i in range(len(cols)):
                        for j in range(i + 1, len(cols)):
                            a, b = cols[i], cols[j]
                            xs, ys = [], []
                            for r in ds["rows"]:
                                xv, yv = to_float(r.get(a), codes), to_float(r.get(b), codes)
                                if xv is not None and yv is not None:
                                    xs.append(xv); ys.append(yv)
                            pr = pearson(xs, ys)
                            sp = spearman(xs, ys)
                            out.append({"x": a, "y": b, "pearson_r": fmt(pr["r"]) if pr else None,
                                        "p_value": fmt(pr["p_value"]) if pr else None,
                                        "n": pr["n"] if pr else len(xs),
                                        "spearman_rho": fmt(sp["r"]) if sp else None,
                                        "spearman_p": fmt(sp["p_value"]) if sp else None})
                    rec["result"] = {"pairs": out, "n_pairs_total": len(out), "n_rows": ds["n_rows"]}
            elif rtype == "regression":
                resp = req.get("response")
                preds = req.get("predictors") or []
                if isinstance(preds, str):
                    preds = [p.strip() for p in preds.split(",") if p.strip()]
                if not preds:
                    preds = [c for c in numeric_columns(ds, dictionary, codes) if c != resp]
                _check_columns(ds, [resp] + preds)
                fit = ols(ds["rows"], resp, preds)
                fit = {k: (fmt(v) if isinstance(v, float) else v) for k, v in fit.items()}
                fit["dataset"] = ds["ref"]
                fit["method"] = "OLS via normal equations (Gaussian elimination), complete cases only"
                rec["result"] = fit
            elif rtype == "sql_overview":
                db_rel = req.get("dataset") or req.get("database") or ""
                if "::" in db_rel:
                    db_rel = db_rel.split("::", 1)[0]
                db_path = input_root / db_rel
                if not db_path.exists():
                    raise FileNotFoundError(f"database not found: {db_rel}")
                tabs = sqlite_tables(db_path)
                rec["result"] = {"database": db_rel, "tables": [
                    {"table": t, "rows": v["rows"], "columns": v["columns"]} for t, v in tabs.items()]}
            elif rtype == "sql_query":
                db_rel = req.get("dataset")
                sql = (req.get("sql") or "").strip()
                if "::" in (db_rel or ""):
                    db_rel = db_rel.split("::", 1)[0]
                if not db_rel:
                    raise ValueError("sql_query requires dataset/database")
                db_path = input_root / db_rel
                if not db_path.exists():
                    raise FileNotFoundError(f"database not found: {db_rel}")
                if not re.match(r"^\s*(select|with)\b", sql, re.I):
                    raise ValueError("only read-only SELECT queries are allowed")
                if ";" in sql.rstrip(";"):
                    raise ValueError("multiple statements are not allowed")
                con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
                cur = con.cursor()
                try:
                    cur.execute(sql)
                    cols = [d[0] for d in cur.description]
                    rows = cur.fetchall()
                finally:
                    con.close()
                rec["result"] = {"database": db_rel, "sql": sql, "columns": cols,
                                 "n_rows": len(rows),
                                 "rows": [dict(zip(cols, [fmt(v) if isinstance(v, float) else v for v in r]))
                                          for r in rows[:200]]}
            else:
                raise ValueError(f"unsupported request type: {rtype!r}")
            rec["status"] = "ok"
            results.append(rec)
        except Exception as exc:  # noqa: BLE001
            err = {"id": rid, "type": rtype, "error": f"{exc.__class__.__name__}: {exc}",
                   "request": req}
            errors.append(err)
            results.append({**rec, "status": "error", "error": err["error"]})

    out = {
        "case_id": plan.get("case_id", ""),
        "plan_id": plan.get("plan_id", ""),
        "results": results,
        "errors": errors,
        "n_requests": len(plan.get("requests", [])),
        "n_ok": sum(1 for r in results if r.get("status") == "ok"),
        "n_error": len(errors),
        "deterministic": True,
        "seed": None,
        "method": "python3 standard library; complete-case analysis; missing values are never treated as zero",
    }
    (out_dir / "analysis_results.json").write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n",
                                                   encoding="utf-8")
    return out


def run_cli():
    import argparse
    ap = argparse.ArgumentParser(description="Generated analysis script (research-analysis-code-runner)")
    ap.add_argument("--plan", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    res = execute_plan(plan, args.data_dir, args.out)
    print(f"requests={res['n_requests']} ok={res['n_ok']} errors={res['n_error']}")


if __name__ == "__main__":
    run_cli()
