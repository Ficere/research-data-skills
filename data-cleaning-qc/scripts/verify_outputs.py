#!/usr/bin/env python3
"""Independent verifier for the cleaning outputs.

Re-reads /input and recomputes everything from the cleaned tables and ledgers:
missing cells vs missing_ledger, changed cells vs cell_audit, report counts vs
data, dedupe arithmetic, and the "no imputation" invariant.

Exit 0 = PASS, 1 = FAIL, 2 = crash.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from common import (classify_missing, decode_text, detect_delimiter, read_bytes, read_json)  # noqa: E402

REQUIRED = ["result.json", "tables_manifest.json", "dictionary_resolved.json", "rules_applied.json",
            "issues.json", "missing_ledger.csv", "cell_audit.csv", "dedupe_log.json",
            "quality_report.md", "quality_report.json", "operation_log.json", "change_log.json"]
MISSING_STATUSES = {"missing_blank", "missing_not_detected", "below_lod", "missing_sentinel",
                    "missing_declared", "missing_unparseable", "missing_rule"}
SKIP_DIRS = {"__pycache__", ".git"}


def load_json(p: Path, errors):
    if not p.exists():
        errors.append({"code": "E_OUTPUT_MISSING", "detail": f"missing {p.name}"})
        return None
    txt = p.read_text(encoding="utf-8-sig")
    if not txt.strip():
        errors.append({"code": "E_EMPTY_OUTPUT", "detail": f"{p.name} empty"})
        return None
    try:
        return json.loads(txt)
    except Exception as exc:  # noqa: BLE001
        errors.append({"code": "E_JSON_PARSE", "detail": f"{p.name}: {exc}"})
        return None


def read_csv_plain(p: Path):
    if not p.exists():
        return None, None
    text = p.read_text(encoding="utf-8-sig")
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return [], []
    return rows[0], rows[1:]


def parse_input_table(input_root: Path, table_name: str, delim: str):
    data = read_bytes(input_root / table_name)
    info = decode_text(data)
    text = info["text"] if info["text"] is not None else ""
    text = text.lstrip("\ufeff")
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    raw_rows = [row for row in reader]
    nonempty = [(i, r) for i, r in enumerate(raw_rows) if any(c.strip() for c in r)]
    if not nonempty:
        return {}, info
    header_idx, header = nonempty[0]
    body = nonempty[1:]
    return {i: r for i, r in body}, info


def walk_input(root: Path):
    out = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for fn in sorted(filenames):
            p = Path(dirpath) / fn
            rp = p.relative_to(root).as_posix()
            try:
                out[rp] = p.read_bytes()
            except OSError:
                out[rp] = None
    return out


def run_verify(out_dir: Path, input_root: Path):
    errors, checks = [], []
    info = {}

    def chk(code, ok, detail=""):
        checks.append({"code": code, "ok": bool(ok), "detail": detail})
        if not ok:
            errors.append({"code": code, "detail": detail})

    for name in REQUIRED:
        p = out_dir / name
        if not p.exists() or p.stat().st_size == 0:
            chk("E_OUTPUT_MISSING", False, f"missing/empty {name}")

    result = load_json(out_dir / "result.json", errors) or {}
    manifest = load_json(out_dir / "tables_manifest.json", errors) or {}
    dictionary = load_json(out_dir / "dictionary_resolved.json", errors) or {}
    rules_doc = load_json(out_dir / "rules_applied.json", errors) or {}
    issues_doc = load_json(out_dir / "issues.json", errors) or {}
    dedupe_doc = load_json(out_dir / "dedupe_log.json", errors) or {}
    report = load_json(out_dir / "quality_report.json", errors) or {}
    change_log = load_json(out_dir / "change_log.json", errors) or {}
    case = read_json(input_root / "case.json", default={}) or {}
    rules = rules_doc.get("rules") or {}

    # ---- case id + contract
    want_case = case.get("case_id") or case.get("id") or ""
    if want_case:
        chk("E_CASE_ID", str(result.get("case_id", "")) == str(want_case),
            f"result.case_id={result.get('case_id')!r} case={want_case!r}")
    contract = case.get("output_contract") or {}
    if isinstance(contract, dict):
        missing_keys = [k for k in contract if k not in result]
        chk("E_CONTRACT_MISSING", not missing_keys, f"contract keys missing: {missing_keys}")
    chk("E_RESULT_STATUS", result.get("status") in ("ok", "partial"), f"status={result.get('status')!r}")
    chk("E_RESULT_FILES", isinstance(result.get("files"), list) and bool(result.get("files")),
        "result.files must list deliverables")

    # ---- input inventory coverage (every input file hashed and classified)
    inv = load_json(out_dir / "inventory.json", errors) or {}
    actual = walk_input(input_root)
    inv_by_path = {f["path"]: f for f in inv.get("files", [])}
    missing_inv = sorted(set(actual) - set(inv_by_path))
    chk("E_INVENTORY_COVERAGE", not missing_inv, f"input files missing from inventory.json: {missing_inv[:8]}")
    import hashlib
    bad_hash = []
    for p, meta in inv_by_path.items():
        data = actual.get(p)
        if data is None:
            if meta.get("readable", True) and meta.get("role") not in ("unreadable",):
                bad_hash.append(f"{p}: unreadable at source but marked readable")
            continue
        if hashlib.sha256(data).hexdigest() != meta.get("sha256"):
            bad_hash.append(p)
    chk("E_INVENTORY_HASH", not bad_hash, f"inventory sha256 mismatch: {bad_hash[:8]}")

    # ---- tables manifest vs inputs
    tables = manifest.get("tables", [])
    inv_tables = sorted(f["path"] for f in inv.get("files", []) if f.get("role") == "table")
    chk("E_TABLE_COVERAGE", sorted(t["name"] for t in tables) == inv_tables,
        f"manifest tables={sorted(t['name'] for t in tables)} input tables={inv_tables}")

    missing_ledger = []
    mp = out_dir / "missing_ledger.csv"
    if mp.exists():
        _, rows = read_csv_plain(mp)
        missing_ledger = rows or []
    audit_rows = []
    ap = out_dir / "cell_audit.csv"
    if ap.exists():
        _, rows = read_csv_plain(ap)
        audit_rows = rows or []
    miss_by_key = {}
    for r in missing_ledger:
        r = dict(zip(["table", "row_id", "field", "raw", "status", "note", "row_kept"], r + [""] * 7))
        miss_by_key[(r["table"], r["row_id"], r["field"])] = r
    audit_by_key = {}
    for r in audit_rows:
        r = dict(zip(["table", "row_id", "field", "raw", "cleaned", "action", "rule", "detail", "flags",
                      "row_kept"], r + [""] * 10))
        audit_by_key.setdefault((r["table"], r["row_id"], r["field"]), []).append(r)

    chk("E_MISSING_SEMANTICS", all(r["status"] in MISSING_STATUSES for r in miss_by_key.values()),
        f"unknown missing statuses: {sorted({r['status'] for r in miss_by_key.values()} - MISSING_STATUSES)}")

    # ---- per table recompute
    tot = {"tables": 0, "rows_in": 0, "rows_out": 0, "rows_dropped": 0, "columns_total": 0,
           "cells_total": 0, "cells_missing": 0, "cells_audited": 0, "cells_converted": 0,
           "cells_flagged": 0, "dedupe_groups": 0, "dup_dropped": 0, "issues_total": 0}
    miss_counts = {}
    flag_counts = {}
    action_counts = {}
    shape_ok = True
    shape_detail = []
    trace_ok = True
    trace_detail = []
    noimp_ok = True
    noimp_detail = []
    dedupe_ok = True
    dedupe_detail = []
    ledger_ok = True
    ledger_detail = []
    encoding_ok = True
    for t in tables:
        name = t["name"]
        cf = out_dir / t["clean_table"]
        if not cf.exists():
            shape_ok = False
            shape_detail.append(f"{t['clean_table']}: missing cleaned file")
            continue
        header, rows = read_csv_plain(cf)
        cols = t.get("columns_canonical", [])
        expect_header = ["row_id"] + cols + ["qc_flags", "source_row"]
        if header != expect_header:
            shape_ok = False
            shape_detail.append(f"{t['clean_table']}: header mismatch")
        if len(rows) != t.get("rows_out"):
            shape_ok = False
            shape_detail.append(f"{t['clean_table']}: rows {len(rows)} != manifest rows_out {t.get('rows_out')}")
        # encodings logged
        if "encoding" not in t or "encoding_repaired" not in t:
            encoding_ok = False
        tot["tables"] += 1
        tot["rows_in"] += int(t.get("rows_in", 0))
        tot["rows_out"] += len(rows)
        tot["rows_dropped"] += int(t.get("rows_dropped", 0))
        tot["columns_total"] += len(cols)
        tot["cells_total"] += len(cols) * len(rows)
        kept_ids = set()
        for r in rows:
            if len(r) != len(expect_header):
                shape_ok = False
                shape_detail.append(f"{t['clean_table']}: ragged row {r[:2]}")
                continue
            rec = dict(zip(header, r))
            rid = rec["row_id"]
            kept_ids.add(rid)
            flags = [x for x in rec.get("qc_flags", "").split(";") if x]
            if flags:
                tot["cells_flagged"] += 1
                for f in flags:
                    flag_counts[f] = flag_counts.get(f, 0) + 1
            for c in cols:
                val = rec.get(c, "")
                key = (name, rid, c)
                if val == "":
                    tot["cells_missing"] += 1
                    if key not in miss_by_key:
                        noimp_ok = False
                        noimp_detail.append(f"{name}:{rid}:{c} empty in cleaned but no missing_ledger row")
                    else:
                        st = miss_by_key[key]["status"]
                        miss_counts[st] = miss_counts.get(st, 0) + 1
                else:
                    if key in miss_by_key and miss_by_key[key]["raw"].strip() != "":
                        # value present in cleaned although ledger flags it missing: allowed only if raw missing classification says so
                        pass
        # dedupe: manifest dropped rows must be in dedupe log and not in cleaned; kept rows sum
        dedupe_ok = dedupe_ok and (len(rows) == int(t.get("rows_in", 0)) - int(t.get("rows_dropped", 0)))
        if len(rows) != int(t.get("rows_in", 0)) - int(t.get("rows_dropped", 0)):
            dedupe_detail.append(f"{name}: rows_out != rows_in - rows_dropped")
        # raw comparison: no imputation + traceability
        raw_rows, info = parse_input_table(input_root, name, t.get("delimiter") or ",")
        colmap = t.get("column_map") or []
        missing_codes = set(str(x).strip().lower() for x in (rules.get("missing_codes") or []))
        sentinels = set(str(x) for x in (rules.get("sentinel_values") or []))
        raw_by_id = {}
        for (idx, raw) in raw_rows.items():
            rid = f"{Path(t['clean_table']).stem}:r{idx}"
            cells = {}
            for cm in colmap:
                i = int(cm["index"])
                cells[cm["canonical"]] = raw[i] if i < len(raw) else ""
            raw_by_id[rid] = cells
        # actual cleaned rows
        for r in rows:
            if len(r) != len(expect_header):
                continue
            rec = dict(zip(header, r))
            rid = rec["row_id"]
            raw_cells = raw_by_id.get(rid)
            for c in cols:
                val = rec.get(c, "")
                key = (name, rid, c)
                raw = raw_cells.get(c) if raw_cells is not None else None
                if raw is not None:
                    is_miss, _sub, _note = classify_missing(raw, missing_codes, sentinels or None)
                    if is_miss and val != "":
                        noimp_ok = False
                        noimp_detail.append(f"{name}:{rid}:{c} raw {raw!r} is missing but cleaned={val!r} (imputed)")
                    if (not is_miss) and val != "" and raw.strip() != val and key not in audit_by_key:
                        trace_ok = False
                        trace_detail.append(f"{name}:{rid}:{c} changed {raw!r}->{val!r} without cell_audit row")
                    if is_miss and val == "" and key not in miss_by_key:
                        noimp_ok = False
                        noimp_detail.append(f"{name}:{rid}:{c} raw {raw!r} is missing but no ledger row")
        # audit rows for kept rows must match cleaned table; counts
        cleaned_lookup = {}
        for r in rows:
            if len(r) == len(expect_header):
                rec = dict(zip(header, r))
                cleaned_lookup[(name, rec["row_id"])] = rec
        for key, alist in audit_by_key.items():
            if key[0] != name:
                continue
            for a in alist:
                if a.get("row_kept") == "true":
                    tot["cells_audited"] += 1
                    action_counts[a["action"]] = action_counts.get(a["action"], 0) + 1
                    if a["action"] == "convert_unit":
                        tot["cells_converted"] += 1
                    rec = cleaned_lookup.get((name, a["row_id"]))
                    if rec is None:
                        ledger_ok = False
                        ledger_detail.append(f"{name}:{a['row_id']} audit row for absent row")
                    elif rec.get(a["field"], "") != a["cleaned"]:
                        trace_ok = False
                        trace_detail.append(f"{name}:{a['row_id']}:{a['field']} audit cleaned={a['cleaned']!r} but table has {rec.get(a['field'])!r}")
    chk("E_TABLE_SHAPE", shape_ok, "; ".join(shape_detail[:6]))
    chk("E_ENCODING_LOGGED", encoding_ok, "every table manifest entry needs encoding + encoding_repaired")
    chk("E_NO_IMPUTATION", noimp_ok, "; ".join(noimp_detail[:8]))
    chk("E_VALUE_TRACEABLE", trace_ok, "; ".join(trace_detail[:8]))
    chk("E_LEDGER_CONSISTENT", ledger_ok, "; ".join(ledger_detail[:8]))
    chk("E_DEDUPE_ARITHMETIC", dedupe_ok, "; ".join(dedupe_detail[:8]))

    # dedupe log vs manifest
    dsum = 0
    for d in dedupe_doc.get("tables", []):
        dsum += sum(len(g.get("dropped", [])) for g in d.get("groups", []))
    chk("E_DEDUPE_TOTAL", dsum == tot["rows_dropped"] and dedupe_doc.get("dropped_total") == dsum,
        f"dedupe dropped={dsum} manifest dropped={tot['rows_dropped']}")

    # ---- issues counts
    issues = issues_doc.get("issues", [])
    by_code = {}
    by_sev = {}
    for it in issues:
        by_code[it.get("code")] = by_code.get(it.get("code"), 0) + 1
        by_sev[it.get("severity")] = by_sev.get(it.get("severity"), 0) + 1
    chk("E_ISSUES_COUNTS", issues_doc.get("total") == len(issues) and issues_doc.get("by_code") == by_code
        and issues_doc.get("by_severity") == by_sev,
        f"issues total={len(issues)} declared={issues_doc.get('total')}")
    tot["issues_total"] = len(issues)
    # dedupe groups
    for d in dedupe_doc.get("tables", []):
        tot["dedupe_groups"] += len(d.get("groups", []))
    tot["dup_dropped"] = tot["rows_dropped"]

    # ---- report consistency
    rep_sum = report.get("summary") or {}
    bad = {}
    for k, v in tot.items():
        if rep_sum.get(k) != v:
            bad[k] = (rep_sum.get(k), v)
    chk("E_REPORT_CONSISTENCY", not bad, f"quality_report.json summary vs recomputed: {bad}")
    rep_missing = report.get("missing_by_status") or {}
    bad_m = {k: (rep_missing.get(k, 0), v) for k, v in miss_counts.items() if rep_missing.get(k, 0) != v}
    chk("E_REPORT_MISSING", not bad_m, f"missing_by_status mismatch: {bad_m}")
    # QC_COUNTS line in md
    md = (out_dir / "quality_report.md").read_text(encoding="utf-8") if (out_dir / "quality_report.md").exists() else ""
    m = re.search(r"^QC_COUNTS:\s*(.+)$", md, re.M)
    md_counts = {}
    if m:
        for part in m.group(1).split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                try:
                    md_counts[k.strip()] = int(v.strip())
                except ValueError:
                    pass
    want_md = {
        "tables": tot["tables"], "rows_in": tot["rows_in"], "rows_out": tot["rows_out"],
        "rows_dropped": tot["rows_dropped"], "columns_total": tot["columns_total"],
        "cells_total": tot["cells_total"], "cells_missing": tot["cells_missing"],
        "cells_audited": tot["cells_audited"], "cells_converted": tot["cells_converted"],
        "cells_flagged": tot["cells_flagged"], "dedupe_groups": tot["dedupe_groups"],
        "dup_dropped": tot["dup_dropped"], "issues_total": tot["issues_total"],
    }
    for k, v in miss_counts.items():
        want_md[k] = v
    bad_md = {k: (md_counts.get(k), v) for k, v in want_md.items() if md_counts.get(k) != v}
    chk("E_QC_MD_COUNTS", bool(md_counts) and not bad_md, f"quality_report.md QC_COUNTS mismatch: {bad_md}")

    # ---- result summary
    res_sum = result.get("summary") or {}
    bad_res = {k: (res_sum.get(k), tot[k]) for k in tot if k in res_sum and res_sum.get(k) != tot[k]}
    chk("E_RESULT_SUMMARY", not bad_res, f"result.summary mismatch: {bad_res}")
    chk("E_NO_IMPUTATION_POLICY", result.get("no_imputation") is True and
        (rules_doc.get("missing_policy") or "").lower().find("never imputed") >= 0 or
        result.get("no_imputation") is True,
        "result.no_imputation must be true")
    dec = change_log.get("decisions") or []
    chk("E_CHANGE_LOG", any(d.get("what") == "imputation" and d.get("choice") == "none" for d in dec),
        "change_log must record the no-imputation decision")

    # ---- dictionary sanity
    fields = dictionary.get("fields") or {}
    chk("E_DICTIONARY", isinstance(fields, dict), "dictionary_resolved.fields must be an object")
    # required fields present
    req_missing = []
    for t in tables:
        for n, spec in fields.items():
            if spec.get("required") and n not in t.get("columns_canonical", []):
                # allowed only if flagged as missing_required_column issue
                if not any(i.get("code") == "missing_required_column" and i.get("table") == t["name"] and i.get("field") == n
                           for i in issues):
                    req_missing.append(f"{t['name']}:{n}")
    chk("E_REQUIRED_COLUMNS", not req_missing, f"required columns missing silently: {req_missing}")

    info = {"n_checks": len(checks), "failed": len(errors), "counts": tot,
            "missing_by_status": miss_counts}
    return {"status": "PASS" if not errors else "FAIL", "errors": errors, "checks": checks, **info}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="/input")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--json-out", default="")
    args = ap.parse_args()
    out_dir = Path(args.out)
    input_root = Path(args.input).resolve()
    try:
        res = run_verify(out_dir, input_root)
    except Exception as exc:  # noqa: BLE001
        print(f"VERIFY CRASH: {exc.__class__.__name__}: {exc}")
        return 2
    vp = Path(args.json_out) if args.json_out else out_dir / "validation.json"
    vp.write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"VERIFY {res['status']}: {res['n_checks']} checks, {res['failed']} failed")
    for e in res["errors"][:25]:
        print(f"  [{e['code']}] {e['detail']}")
    return 0 if res["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
