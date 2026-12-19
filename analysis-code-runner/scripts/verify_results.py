#!/usr/bin/env python3
"""Independent verification of analysis results.

Re-reads the raw inputs and recomputes every reported number (means, medians,
sums, group counts, t/F from the reported summaries and from raw groups,
Pearson/Spearman, regression residuals and normal-equation gradients, SQL
queries, SQLite-vs-CSV cross-checks). Writes verification.json.

Exit 0 = PASS, 1 = FAIL, 2 = crash.
"""
from __future__ import annotations

import argparse
import json
import math
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import analysis_lib as AL  # noqa: E402
from common import read_json, write_json  # noqa: E402


def close(a, b, rel=1e-7, abs_=1e-9):
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    return abs(a - b) <= max(abs_, rel * max(1.0, abs(a), abs(b)))


def run_verify(input_root, out_dir):
    input_root = Path(input_root)
    out_dir = Path(out_dir)
    errors, checks = [], []

    def chk(code, ok, detail=""):
        checks.append({"code": code, "ok": bool(ok), "detail": detail})
        if not ok:
            errors.append({"code": code, "detail": detail})

    plan = read_json(out_dir / "analysis_plan.json", default=None)
    res_doc = read_json(out_dir / "results" / "analysis_results.json", default=None)
    if plan is None or res_doc is None:
        return {"status": "FAIL", "errors": [{"code": "E_MISSING", "detail": "plan or results missing"}],
                "checks": [], "n_checks": 0, "failed": 1, "skipped_requests": []}
    dictionary = plan.get("dictionary") or {}
    codes = {str(c).strip().lower() for c in (dictionary.get("missing_codes") or [])}
    cache = {}

    def get_ds(ref):
        if ref not in cache:
            cache[ref] = AL.load_dataset(ref, input_root)
        return cache[ref]

    skipped_requests = [e.get("id") for e in res_doc.get("errors", [])]
    err_results = [r for r in res_doc.get("results", []) if r.get("status") == "error"]
    chk("E_ERRORS_LISTED", len(err_results) == len(res_doc.get("errors", [])),
        f"{len(err_results)} error results vs {len(res_doc.get('errors', []))} entries in errors[]")
    chk("E_REQUEST_COUNT", res_doc.get("n_requests") == len(res_doc.get("results", [])),
        f"n_requests={res_doc.get('n_requests')} results={len(res_doc.get('results', []))}")
    chk("E_OK_COUNT", res_doc.get("n_ok") == sum(1 for r in res_doc.get("results", []) if r.get("status") == "ok"),
        "n_ok mismatch")
    chk("E_DETERMINISM_FLAG", res_doc.get("deterministic") is True and res_doc.get("seed") is None,
        "results must be flagged deterministic with no random seed")

    n_checked = 0
    for r in res_doc.get("results", []):
        rid, rtype = r.get("id"), r.get("type")
        if r.get("status") == "error":
            # an error must carry an explanation and must not carry fabricated results
            chk("E_ERROR_RECORDED", bool(r.get("error")) and "result" not in r,
                f"{rid}: error result must have error text and no result")
            continue
        try:
            ds = None
            if rtype not in ("sql_query", "sql_overview"):
                ds = get_ds(r.get("dataset", ""))
            res = r.get("result") or {}
            if rtype == "dataset_overview":
                chk("E_OVERVIEW_ROWS", res.get("n_rows") == ds["n_rows"],
                    f"{rid}: rows {res.get('n_rows')} != {ds['n_rows']}")
                chk("E_OVERVIEW_COLS", res.get("n_columns") == len(ds["columns"]),
                    f"{rid}: cols mismatch")
                sigs = {}
                for row in ds["rows"]:
                    s = tuple(str(row.get(c, "")).strip() for c in ds["columns"])
                    sigs[s] = sigs.get(s, 0) + 1
                dups = sum(n - 1 for n in sigs.values() if n > 1)
                chk("E_OVERVIEW_DUPES", res.get("duplicate_rows") == dups,
                    f"{rid}: duplicate_rows {res.get('duplicate_rows')} != {dups}")
                miss_bad = []
                for c in res.get("columns", []):
                    spec = (dictionary.get("fields") or {}).get(c["name"]) or {}
                    is_num = spec.get("type") == "number" or c.get("inferred_type") == "number"
                    if is_num:
                        m = sum(1 for row in ds["rows"] if AL.to_float(row.get(c["name"]), codes) is None)
                    else:
                        m = sum(1 for row in ds["rows"] if AL.is_missing_value(row.get(c["name"]), codes))
                    if m != c.get("missing"):
                        miss_bad.append(f"{c['name']}: {c.get('missing')} != {m}")
                chk("E_OVERVIEW_MISSING", not miss_bad, f"{rid}: {miss_bad[:5]}")
                n_checked += 1
            elif rtype == "missing_report":
                per = {c["column"]: c["missing"] for c in res.get("columns", [])}
                bad = []
                total = 0
                for c in ds["columns"]:
                    m = sum(1 for row in ds["rows"] if AL.is_missing_value(row.get(c), codes))
                    total += m
                    if per.get(c) != m:
                        bad.append(f"{c}: {per.get(c)} != {m}")
                chk("E_MISSING_COUNTS", not bad, f"{rid}: {bad[:6]}")
                chk("E_MISSING_TOTAL", res.get("total_missing") == total and res.get("total_cells") == ds["n_rows"] * len(ds["columns"]),
                    f"{rid}: total_missing {res.get('total_missing')} != {total}")
                n_checked += 1
            elif rtype == "numeric_profile":
                bad = []
                for c, d in (res.get("columns") or {}).items():
                    vals = [AL.to_float(row.get(c), codes) for row in ds["rows"]]
                    xs = sorted(v for v in vals if v is not None)
                    miss = len(vals) - len(xs)
                    exp = AL.describe_numeric(xs)
                    if d.get("n_total") != ds["n_rows"] or d.get("n_used") != len(xs) or d.get("n_missing") != miss:
                        bad.append(f"{c}: counts")
                        continue
                    if not (close(d.get("mean"), exp["mean"]) and close(d.get("median"), exp["median"])
                            and close(d.get("stdev"), exp["stdev"]) and close(d.get("sum"), exp["sum"])
                            and close(d.get("min"), exp["min"]) and close(d.get("max"), exp["max"])
                            and close(d.get("q1"), exp["q1"]) and close(d.get("q3"), exp["q3"])):
                        bad.append(f"{c}: stat mismatch")
                chk("E_NUMERIC_PROFILE", not bad, f"{rid}: {bad[:6]}")
                # missing-zero guard: if the mean were computed with missing as zero, it would
                # differ whenever the used mean is non-zero; the reported mean must equal the
                # mean of the non-missing values.
                guard_bad = []
                for c, d in (res.get("columns") or {}).items():
                    vals = [AL.to_float(row.get(c), codes) for row in ds["rows"]]
                    xs = [v for v in vals if v is not None]
                    if len(xs) and len(xs) < len(vals):
                        mean_excl = math.fsum(xs) / len(xs)
                        mean_with_zero = math.fsum(xs) / len(vals)
                        if not close(d.get("mean"), mean_excl):
                            guard_bad.append(f"{c}: mean != mean of non-missing")
                        if mean_excl != 0 and close(mean_excl, mean_with_zero):
                            pass
                chk("E_MISSING_ZERO_GUARD", not guard_bad, f"{rid}: {guard_bad[:6]}")
                n_checked += 1
            elif rtype == "categorical_profile":
                bad = []
                for c, d in (res.get("columns") or {}).items():
                    counts = {}
                    for row in ds["rows"]:
                        k = str(row.get(c, "")).strip()
                        counts[k] = counts.get(k, 0) + 1
                    if d.get("n_unique") != len(counts) or sum(x["n"] for x in d.get("counts", [])) > ds["n_rows"]:
                        bad.append(c)
                    for x in d.get("counts", []):
                        if counts.get(x["value"]) != x["n"]:
                            bad.append(f"{c}:{x['value']}")
                chk("E_CATEGORICAL_PROFILE", not bad, f"{rid}: {bad[:6]}")
                n_checked += 1
            elif rtype == "group_compare":
                col, g = res.get("column"), res.get("group_by")
                groups = {}
                for row in ds["rows"]:
                    gv = str(row.get(g, "")).strip()
                    if gv == "" or gv.lower() in AL.MISSING_TOKENS:
                        continue
                    v = AL.to_float(row.get(col), codes)
                    groups.setdefault(gv, [])
                    if v is not None:
                        groups[gv].append(v)
                wanted = (r.get("request") or {}).get("groups")
                if wanted:
                    groups = {k: v for k, v in groups.items() if k in set(wanted)}
                rep = {x["group"]: x for x in res.get("groups", [])}
                chk("E_GROUP_SET", set(rep) == set(groups), f"{rid}: groups {sorted(rep)} != {sorted(groups)}")
                bad = []
                for k, vals in groups.items():
                    d = rep.get(k)
                    if not d or d.get("n_used") != len(vals) or not close(d.get("mean"), AL.mean(vals) if vals else None):
                        bad.append(k)
                chk("E_GROUP_STATS", not bad, f"{rid}: {bad[:6]}")
                chk("E_GROUP_COUNTS_SUM", res.get("group_counts_sum") == sum(len(v) for v in groups.values()),
                    f"{rid}: group counts sum mismatch")
                # weighted mean of group means must equal overall mean of used values
                allv = [v for vals in groups.values() for v in vals]
                wmean = sum(len(vals) * (AL.mean(vals) if vals else 0.0) for vals in groups.values())
                if allv:
                    wmean /= len(allv)
                    chk("E_GROUP_WEIGHTED_MEAN", close(wmean, AL.mean(allv)), f"{rid}: weighted mean mismatch")
                t = res.get("test")
                if t and not t.get("skipped"):
                    labels = sorted(groups)
                    if t.get("test") == "welch_t":
                        a, b = groups[labels[0]], groups[labels[1]]
                        exp = AL.welch_t_test(a, b)
                        if exp.get("skipped"):
                            chk("E_TEST_RECOMPUTE", False, f"{rid}: recomputation says skipped: {exp.get('reason')}")
                        else:
                            ok = close(t.get("t"), exp["t"], 1e-5) and close(t.get("p_value"), exp["p_value"], 1e-5)
                            chk("E_TEST_RECOMPUTE", ok, f"{rid}: welch t {t.get('t')} vs {exp['t']}, p {t.get('p_value')} vs {exp['p_value']}")
                            chk("E_TEST_RANGE", 0.0 <= float(t.get("p_value")) <= 1.0, f"{rid}: p out of [0,1]")
                    elif t.get("test") == "oneway_anova":
                        exp = AL.anova_oneway([(k, groups[k]) for k in labels])
                        if exp.get("skipped"):
                            chk("E_TEST_RECOMPUTE", False, f"{rid}: recomputation says skipped: {exp.get('reason')}")
                        else:
                            ok = close(t.get("F"), exp["F"], 1e-5) and close(t.get("p_value"), exp["p_value"], 1e-5)
                            chk("E_TEST_RECOMPUTE", ok, f"{rid}: anova F {t.get('F')} vs {exp['F']}, p {t.get('p_value')} vs {exp['p_value']}")
                            chk("E_TEST_RANGE", 0.0 <= float(t.get("p_value")) <= 1.0, f"{rid}: p out of [0,1]")
                elif t and t.get("skipped"):
                    chk("E_SKIPPED_REASON", bool(t.get("reason")), f"{rid}: skipped test must state a reason")
                n_checked += 1
            elif rtype == "correlation":
                bad = []
                for p in res.get("pairs", []):
                    a, b = p["x"], p["y"]
                    xs, ys = [], []
                    for row in ds["rows"]:
                        xv, yv = AL.to_float(row.get(a), codes), AL.to_float(row.get(b), codes)
                        if xv is not None and yv is not None:
                            xs.append(xv); ys.append(yv)
                    pr = AL.pearson(xs, ys)
                    sp = AL.spearman(xs, ys)
                    if pr is None:
                        if p.get("pearson_r") is not None:
                            bad.append(f"{a},{b}: expected null r")
                        continue
                    if not (close(p.get("pearson_r"), pr["r"], 1e-6) and close(p.get("p_value"), pr["p_value"], 1e-5)
                            and p.get("n") == pr["n"]):
                        bad.append(f"{a},{b}: pearson mismatch")
                    if sp is not None and not close(p.get("spearman_rho"), sp["r"], 1e-6):
                        bad.append(f"{a},{b}: spearman mismatch")
                    if p.get("p_value") is not None and not (0.0 <= float(p["p_value"]) <= 1.0):
                        bad.append(f"{a},{b}: p out of range")
                chk("E_CORRELATION_RECOMPUTE", not bad, f"{rid}: {bad[:6]}")
                n_checked += 1
            elif rtype == "regression":
                resp, preds = res.get("response"), res.get("predictors")
                rows_complete = []
                for row in ds["rows"]:
                    yv = AL.to_float(row.get(resp), codes)
                    xv = [AL.to_float(row.get(pn), codes) for pn in preds]
                    if yv is None or any(v is None for v in xv):
                        continue
                    rows_complete.append((yv, xv))
                chk("E_REG_N", res.get("n_used") == len(rows_complete), f"{rid}: n_used {res.get('n_used')} != {len(rows_complete)}")
                if len(rows_complete) > len(preds) + 1:
                    beta = [res.get("intercept")] + [res.get("coefficients", {}).get(pn) for pn in preds]
                    # predictions and residuals from reported coefficients
                    resid = [yv - (beta[0] + sum(beta[j + 1] * xv[j] for j in range(len(preds)))) for yv, xv in rows_complete]
                    sse = math.fsum(r * r for r in resid)
                    my = AL.mean([yv for yv, _ in rows_complete])
                    sst = math.fsum((yv - my) ** 2 for yv, _ in rows_complete)
                    r2 = 1.0 - sse / sst if sst else None
                    chk("E_REG_R2", close(res.get("r2"), r2, 1e-5), f"{rid}: r2 {res.get('r2')} vs {r2}")
                    rmse = math.sqrt(sse / len(resid))
                    chk("E_REG_RMSE", close(res.get("rmse"), rmse, 1e-5), f"{rid}: rmse {res.get('rmse')} vs {rmse}")
                    # normal-equation gradient: X^T r must be ~0
                    grads = [math.fsum(resid)] + [math.fsum(resid[i] * rows_complete[i][1][j] for i in range(len(resid)))
                                                  for j in range(len(preds))]
                    scale = sum(abs(yv) for yv, _ in rows_complete) + 1.0
                    worst = max(abs(g) for g in grads)
                    chk("E_REG_NORMAL_EQUATIONS", worst <= 1e-4 * scale, f"{rid}: worst gradient {worst} (scale {scale})")
                    if r2 is not None:
                        chk("E_REG_R2_RANGE", -1e-9 <= r2 <= 1.0 + 1e-9, f"{rid}: r2 out of range")
                n_checked += 1
            elif rtype == "sql_overview":
                db_rel = res.get("database")
                tabs = AL.sqlite_tables(input_root / db_rel)
                bad = []
                for t in res.get("tables", []):
                    if t["table"] not in tabs or tabs[t["table"]]["rows"] != t["rows"]:
                        bad.append(t["table"])
                chk("E_SQL_OVERVIEW", not bad, f"{rid}: {bad[:6]}")
                n_checked += 1
            elif rtype == "sql_query":
                db_rel = res.get("database")
                con = sqlite3.connect(f"file:{input_root / db_rel}?mode=ro", uri=True)
                cur = con.cursor()
                try:
                    cur.execute(res.get("sql"))
                    cols = [d[0] for d in cur.description]
                    raw = cur.fetchall()
                finally:
                    con.close()
                ok = res.get("n_rows") == len(raw) and res.get("columns") == cols
                detail = f"{rid}: rows {res.get('n_rows')} vs {len(raw)}"
                if ok:
                    for i, row in enumerate(raw[:200]):
                        rep = res.get("rows", [])
                        if i < len(rep):
                            for c, v in zip(cols, row):
                                rv = rep[i].get(c)
                                if isinstance(v, (int, float)) and not isinstance(v, bool):
                                    if not close(rv, float(v), 1e-9):
                                        ok = False
                                        detail = f"{rid}: row {i} col {c} {rv} != {v}"
                                        break
                                elif str(rv) != str(v):
                                    ok = False
                                    detail = f"{rid}: row {i} col {c} {rv!r} != {v!r}"
                                    break
                        if not ok:
                            break
                chk("E_SQL_QUERY", ok, detail)
                n_checked += 1
        except Exception as exc:  # noqa: BLE001
            chk("E_RESULT_UNVERIFIABLE", False, f"{rid}: {exc.__class__.__name__}: {exc}")

    # SQLite vs CSV snapshot cross-check
    datasets = plan.get("datasets") or []
    cross = []
    for name in datasets:
        if "::" not in name:
            continue
        db_rel, table = name.split("::", 1)
        try:
            ds = get_ds(name)
        except Exception:  # noqa: BLE001
            continue
        cand = None
        for n2 in datasets:
            if "::" in n2:
                continue
            stem = Path(n2).stem
            if stem == table or stem.lower() == table.lower():
                cand = n2
                break
        if cand is None:
            continue
        try:
            ds2 = get_ds(cand)
        except Exception:  # noqa: BLE001
            continue
        rows_eq = ds["n_rows"] == ds2["n_rows"]
        sums_eq = True
        det = []
        for c in ds["columns"]:
            if c not in ds2["columns"] or AL.column_type(c, ds["rows"], dictionary) != "number":
                continue
            sa = math.fsum(x for x in (AL.to_float(r.get(c)) for r in ds["rows"]) if x is not None)
            sb = math.fsum(x for x in (AL.to_float(r.get(c)) for r in ds2["rows"]) if x is not None)
            if not close(sa, sb, 1e-9):
                sums_eq = False
                det.append(f"{c}: {sa} vs {sb}")
        cross.append({"database_table": name, "csv": cand, "rows_equal": rows_eq, "sums_equal": sums_eq})
        chk("E_SQLITE_CSV_CROSSCHECK", rows_eq and sums_eq,
            f"{name} vs {cand}: rows_equal={rows_eq} sums_equal={sums_eq} {det[:4]}")
        n_checked += 1

    status = "PASS" if not errors else "FAIL"
    return {"status": status, "errors": errors, "checks": checks, "n_checks": len(checks),
            "failed": len(errors), "skipped_requests": skipped_requests, "n_results_checked": n_checked,
            "crosschecks": cross, "verified_against": "raw inputs re-read from /input"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="/input")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--json-out", default="")
    args = ap.parse_args()
    out_dir = Path(args.out)
    res = run_verify(Path(args.input).resolve(), out_dir)
    vp = Path(args.json_out) if args.json_out else out_dir / "verification.json"
    write_json(vp, res)
    print(f"VERIFICATION {res['status']}: {res['n_checks']} checks, {res['failed']} failed")
    for e in res["errors"][:25]:
        print(f"  [{e['code']}] {e['detail']}")
    return 0 if res["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
