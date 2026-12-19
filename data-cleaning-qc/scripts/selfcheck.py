#!/usr/bin/env python3
"""End-to-end self-check on a synthetic, self-authored cleaning case.

Builds three fake aggregate tables with injected storage/encoding faults
(UTF-8 BOM + thousands separator/full-width digits; GB18030 + semicolons +
Chinese unmapped column; UTF-8 mojibake header), a data dictionary, per-metric
unit/QC rules and a workorder with "do not impute". Runs the pipeline, asserts
the outputs, checks determinism and runs negative tests against the verifier.

Optionally emits the synthetic case + text-only example output under ../examples/.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUTPUTS = HERE.parent
sys.path.insert(0, str(HERE))
from common import read_json, sha256_file, write_json, write_text  # noqa: E402

DICTIONARY = {
    "source": "SYN dictionary (fictional water/soil/air quality fields)",
    "fields": [
        {"name": "sample_id", "label": "Sample ID", "type": "string",
         "description": "Unique sample identifier", "required": True, "primary_key": True},
        {"name": "station", "type": "string", "description": "Sampling station",
         "allowed_values": ["A", "B", "C"], "synonyms": ["site", "站点"]},
        {"name": "collection_date", "type": "date", "description": "Collection date",
         "synonyms": ["date", "sample_date", "日期"]},
        {"name": "nitrate", "type": "number", "unit": "mg/L", "description": "Nitrate-N",
         "synonyms": ["NO3", "nitrate_mg_l"], "missing_codes": ["NA", "<LOD", "n.d.", "ND"],
         "range": [0, 100]},
        {"name": "phosphate", "type": "number", "unit": "mg/L", "description": "Phosphate-P",
         "synonyms": ["PO4", "phosphate_ug_ml"], "missing_codes": ["NA", "<LOD", "ND"]},
        {"name": "ph", "type": "number", "unit": "pH", "description": "pH value",
         "synonyms": ["pH"], "range": [0, 14]},
        {"name": "turbidity", "type": "number", "unit": "NTU", "description": "Turbidity",
         "synonyms": ["turbidity_ntu"]},
        {"name": "cod", "type": "number", "unit": "mg/L", "description": "Chemical oxygen demand",
         "synonyms": ["COD"]},
        {"name": "pm25", "type": "number", "unit": "µg/m3", "description": "PM2.5 mass concentration",
         "synonyms": ["pm2_5", "PM2.5", "pm2.5"], "range": [0, 500]},
    ],
}

RULES = {
    "canonical_units": {"nitrate": "mg/L", "phosphate": "mg/L", "cod": "mg/L", "pm25": "µg/m3"},
    "ranges": {"ph": {"min": 0, "max": 14}, "nitrate": {"min": 0, "max": 100},
               "pm25": {"min": 0, "max": 500}},
    "lod": {"nitrate": 0.05},
    "missing_codes": ["NA", "N/A", "-999", "-9999", "<LOD", "ND", "n.d.", "—", "未检出"],
    "dedupe": {"key": ["sample_id"], "keep": "most_complete"},
    "on_violation": {"range": "flag"},
    "no_imputation": True,
    "outputs": ["cleaned_tables", "missing_ledger", "cell_audit", "quality_report", "dedupe_log"],
}

WORKORDER = """# Cleaning workorder (synthetic example)

- Decode each table (GB18030, UTF-8 with a mojibake header) and output UTF-8 CSV files.
- Report all concentrations in mg/L (convert µg/mL 1:1 to mg/L); dates as ISO YYYY-MM-DD.
- Do not impute missing values and do not infer population statistics.
- Deduplicate by sample_id, keep the most complete row.
- Flag values outside the dictionary/QC ranges; record every change.
"""

WATER = """sample_id,site,sample_date,nitrate (mg/L),phosphate (µg/mL),ph,turbidity (NTU),COD (mg/L)
W-001, A ,2023/04/01,5.2,12.5 µg/mL,7.1,3.2,"1,234.5"
W-002,B,2023-04-02,-999,NA,15.2,<LOD,88
W-003,C,2023/04/03,0.03,ND,7.4,4.1,120
W-001,A,2023/04/01,5.2,12.5,7.1,,1234.5
W-004, b ,01/04/2023,7.8,<LOD,6.9,2.0,950
W-005,C,2023/13/40,8.1,3.4,7.0,2.2,1010
W-006,A,2023-04-06,120.0,2.1,7.2,1.8,700
W-007,B,2023.04.07,６.８,1.2,7.3,2.5,800
"""

SOIL = """sample_id;site;sample_date;nitrate (µg/mL);phosphate (mg/L);ph;turbidity;COD;备注
S-001;A;2024-05-01;3.0;0.8;7.5;2.1;600;正常
S-002;B;2024-05-02;-9999;0.9;7.6;2.4;650;缺硝酸盐
S-003;A;2024-05-03;4.5;12.0;7.3;1.9;580;正常
S-001;A;2024-05-01;3.0;0.8;7.5;2.1;600;正常
"""

AIR = """sample_id,station,date,pm2_5 (Âµg/m3)
A-001,A,2023-06-01,12.5
A-002,B,2023-06-02,<LOD
A-003,A,2023-06-03,１５.０
"""

CASE = {
    "case_id": "SYN-CLEAN-01",
    "topic": "科研数据清洗与处理（合成示例，非正式案例）",
    "task_instruction": "读取数据字典、指标级单位/QC 规则与清洗工作单，处理带存储/编码故障的汇总表；"
                        "不填补缺失、不推断总体统计，交付清洗表、缺失/审计台账、质量报告、重复处置记录与 result.json。",
    "output_contract": {
        "case_id": "原样保留",
        "cleaned_tables": "清洗后的表（UTF-8 CSV）",
        "missing_ledger": "缺失台账（逐单元格，不填补）",
        "quality_report": "质量报告（数字与结果表一致）",
        "dedupe_log": "重复记录处置记录",
    },
}


def build_case(input_dir: Path):
    if input_dir.exists():
        shutil.rmtree(input_dir)
    input_dir.mkdir(parents=True)
    write_json(input_dir / "case.json", CASE)
    write_text(input_dir / "task.md", "# SYN-CLEAN-01\n\nClean the tables; do not impute.\n")
    write_json(input_dir / "data_dictionary.json", DICTIONARY)
    write_json(input_dir / "qc_rules.json", RULES)
    write_text(input_dir / "cleaning_workorder.md", WORKORDER)
    (input_dir / "water_quality_2023.csv").write_bytes(("\ufeff" + WATER).encode("utf-8"))
    (input_dir / "soil_leachate_2024.csv").write_bytes(SOIL.encode("gb18030"))
    write_text(input_dir / "air_quality_2023.csv", AIR)


def run_pipeline(input_dir: Path, out_dir: Path, work: Path):
    if out_dir.exists():
        shutil.rmtree(out_dir)
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONPATH=str(HERE))
    r1 = subprocess.run([sys.executable, str(HERE / "discover.py"), "--input", str(input_dir),
                         "--work", str(work)], capture_output=True, text=True, env=env)
    r2 = subprocess.run([sys.executable, str(HERE / "clean_run.py"), "--input", str(input_dir),
                         "--work", str(work), "--out", str(out_dir)], capture_output=True, text=True, env=env)
    return r1, r2


class Checks:
    def __init__(self):
        self.rows = []

    def ok(self, name, cond, detail=""):
        self.rows.append((name, bool(cond), detail))
        if not cond:
            print(f"  FAIL {name}: {str(detail)[:400]}")

    def done(self):
        passed = sum(1 for _, ok, _ in self.rows if ok)
        return passed, len(self.rows)


def verify_expect(d: Path, input_dir: Path, code: str, checks: Checks, label: str):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONPATH=str(HERE))
    r = subprocess.run([sys.executable, str(HERE / "verify_outputs.py"), "--input", str(input_dir),
                        "--out", str(d), "--json-out", str(d / "validation.json")],
                       capture_output=True, text=True, env=env)
    out = (r.stdout or "") + (r.stderr or "")
    checks.ok(f"negative:{label}:{code}", code in out and r.returncode == 1,
              f"rc={r.returncode} expected {code}; out={out[:300]}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", default="work")
    ap.add_argument("--emit-examples", action="store_true")
    args = ap.parse_args()
    work = Path(args.work)
    if not work.is_absolute():
        work = Path.cwd() / work
    base = work / "_selfcheck"
    if base.exists():
        shutil.rmtree(base)
    base.mkdir(parents=True)
    input_dir = base / "run" / "input"
    out_dir = base / "run" / "output"
    run_work = base / "run" / "w"
    build_case(input_dir)

    r1, r2 = run_pipeline(input_dir, out_dir, run_work)
    checks = Checks()
    checks.ok("pipeline:discover_rc", r1.returncode == 0, r1.stderr[-400:])
    checks.ok("pipeline:clean_rc", r2.returncode == 0, f"{r2.stdout[-500:]} {r2.stderr[-400:]}")

    def load(name):
        return read_json(out_dir / name, default={}) or {}

    result = load("result.json")
    manifest = load("tables_manifest.json")
    report = load("quality_report.json")
    issues = load("issues.json")
    dedupe = load("dedupe_log.json")
    val = load("validation.json")
    inv = load("inventory.json")
    rules_doc = load("rules_applied.json")

    import csv as _csv
    import io as _io

    def read_csv(path):
        rows = list(_csv.reader(_io.StringIO(path.read_text(encoding="utf-8-sig"))))
        return rows[0], [dict(zip(rows[0], r)) for r in rows[1:]]

    wq_h, wq_rows = read_csv(out_dir / "cleaned_tables" / "water_quality_2023.csv")
    sl_h, sl_rows = read_csv(out_dir / "cleaned_tables" / "soil_leachate_2024.csv")
    air_h, air_rows = read_csv(out_dir / "cleaned_tables" / "air_quality_2023.csv")
    wq = {r["row_id"]: r for r in wq_rows}
    sl = {r["row_id"]: r for r in sl_rows}
    air = {r["row_id"]: r for r in air_rows}
    _, miss_rows = read_csv(out_dir / "missing_ledger.csv")
    _, aud_rows = read_csv(out_dir / "cell_audit.csv")
    miss = {(r["table"], r["row_id"], r["field"]): r for r in miss_rows}
    aud = {}
    for r in aud_rows:
        aud.setdefault((r["table"], r["row_id"], r["field"]), []).append(r)

    checks.ok("status:validation_pass", val.get("status") == "PASS", json.dumps(val.get("errors", [])[:3]))
    checks.ok("status:result_ok", result.get("status") == "ok", result.get("status"))
    checks.ok("inventory:coverage", inv.get("n_files") == 8, inv.get("n_files"))
    roles = inv.get("roles", {})
    checks.ok("inventory:roles", roles.get("table") == 3 and roles.get("dictionary") == 1 and
              roles.get("rules") == 1 and roles.get("workorder") == 1, roles)

    # manifest / shapes
    tables = {t["name"]: t for t in manifest.get("tables", [])}
    checks.ok("manifest:tables", sorted(tables) == ["air_quality_2023.csv", "soil_leachate_2024.csv",
                                                    "water_quality_2023.csv"], sorted(tables))
    checks.ok("manifest:rows", (manifest.get("n_tables") == 3 and sum(t["rows_in"] for t in tables.values()) == 15
                                and sum(t["rows_out"] for t in tables.values()) == 13), 
              {t["name"]: (t["rows_in"], t["rows_out"], t["rows_dropped"]) for t in tables.values()})
    checks.ok("cleaned:water_header", wq_h == ["row_id", "sample_id", "station", "collection_date", "nitrate",
                                               "phosphate", "ph", "turbidity", "cod", "qc_flags", "source_row"], wq_h)
    checks.ok("cleaned:soil_header", sl_h == ["row_id", "sample_id", "station", "collection_date", "nitrate",
                                              "phosphate", "ph", "turbidity", "cod", "备注", "qc_flags", "source_row"], sl_h)
    checks.ok("cleaned:air_header", air_h == ["row_id", "sample_id", "station", "collection_date", "pm25",
                                              "qc_flags", "source_row"], air_h)
    checks.ok("manifest:unmapped", tables["soil_leachate_2024.csv"]["unmapped_columns"] == ["备注"],
              tables["soil_leachate_2024.csv"]["unmapped_columns"])
    checks.ok("manifest:encodings", tables["soil_leachate_2024.csv"]["encoding"] == "gb18030" and
              tables["air_quality_2023.csv"]["encoding_repaired"] is True and
              tables["water_quality_2023.csv"]["encoding"] == "utf-8-sig",
              [(t["name"], t["encoding"], t["encoding_repaired"]) for t in tables.values()])

    # cell-level checks
    checks.ok("cell:convert_unit", wq["water_quality_2023:r1"]["phosphate"] == "12.5" and
              any(a["action"] == "convert_unit" and a["rule"] == "ug/ml->mg/l"
                  for a in aud.get(("water_quality_2023.csv", "water_quality_2023:r1", "phosphate"), [])),
              wq["water_quality_2023:r1"]["phosphate"])
    checks.ok("cell:thousands", wq["water_quality_2023:r1"]["cod"] == "1234.5" and
              any(a["action"] == "normalize_number" for a in aud.get(("water_quality_2023.csv",
                                                                      "water_quality_2023:r1", "cod"), [])))
    checks.ok("cell:fullwidth", wq["water_quality_2023:r8"]["nitrate"] == "6.8" and
              air["air_quality_2023:r3"]["pm25"] == "15", (wq["water_quality_2023:r8"]["nitrate"],
                                                           air["air_quality_2023:r3"]["pm25"]))
    checks.ok("cell:sentinel_missing", wq["water_quality_2023:r2"]["nitrate"] == "" and
              sl["soil_leachate_2024:r2"]["nitrate"] == "" and
              miss[("water_quality_2023.csv", "water_quality_2023:r2", "nitrate")]["status"] == "missing_sentinel" and
              miss[("soil_leachate_2024.csv", "soil_leachate_2024:r2", "nitrate")]["status"] == "missing_sentinel")
    checks.ok("cell:nd_missing", wq["water_quality_2023:r3"]["phosphate"] == "" and
              miss[("water_quality_2023.csv", "water_quality_2023:r3", "phosphate")]["status"] == "missing_not_detected")
    checks.ok("cell:below_lod", wq["water_quality_2023:r2"]["turbidity"] == "" and
              wq["water_quality_2023:r5"]["phosphate"] == "" and air["air_quality_2023:r2"]["pm25"] == "" and
              miss[("air_quality_2023.csv", "air_quality_2023:r2", "pm25")]["status"] == "below_lod")
    checks.ok("cell:rule_flag_range", wq["water_quality_2023:r2"]["ph"] == "15.2" and
              "out_of_range" in wq["water_quality_2023:r2"]["qc_flags"] and
              "out_of_range" in wq["water_quality_2023:r7"]["qc_flags"] and
              any(a["action"] == "flag_out_of_range" for a in aud.get(("water_quality_2023.csv",
                                                                      "water_quality_2023:r2", "ph"), [])))
    checks.ok("cell:lod_flag", "below_lod" in wq["water_quality_2023:r3"]["qc_flags"] and
              any(a["action"] == "flag_below_lod" for a in aud.get(("water_quality_2023.csv",
                                                                    "water_quality_2023:r3", "nitrate"), [])))
    checks.ok("cell:date_dmy_ambiguous", wq["water_quality_2023:r5"]["collection_date"] == "2023-04-01" and
              any(i["code"] == "date_ambiguous" for i in issues["issues"]))
    checks.ok("cell:date_bad_missing", wq["water_quality_2023:r6"]["collection_date"] == "" and
              miss[("water_quality_2023.csv", "water_quality_2023:r6", "collection_date")]["status"] == "missing_unparseable"
              and any(i["code"] == "date_unparseable" for i in issues["issues"]))
    checks.ok("cell:station_allowed", wq["water_quality_2023:r1"]["station"] == "A" and
              wq["water_quality_2023:r5"]["station"] == "B" and
              any(a["action"] == "case_normalize" for a in aud.get(("water_quality_2023.csv",
                                                                     "water_quality_2023:r5", "station"), [])))
    checks.ok("cell:mojibake_header", air_h[4] == "pm25" and
              any(i["code"] == "mojibake_repaired" for i in issues["issues"]))

    # dedupe
    dt = {t["table"]: t for t in dedupe["tables"]}
    checks.ok("dedupe:water_group", any(g["kept"]["row_id"] == "water_quality_2023:r1" and
                                        [d["row_id"] for d in g["dropped"]] == ["water_quality_2023:r4"]
                                        and g["dropped"][0]["differing_fields"] == ["turbidity"]
                                        for g in dt["water_quality_2023.csv"]["groups"]),
              dt["water_quality_2023.csv"]["groups"])
    checks.ok("dedupe:soil_exact", any(g["kept"]["row_id"] == "soil_leachate_2024:r1" and
                                       g["dropped"][0]["row_id"] == "soil_leachate_2024:r4" and
                                       g["dropped"][0]["reason"] == "duplicate_key_exact"
                                       for g in dt["soil_leachate_2024.csv"]["groups"]),
              dt["soil_leachate_2024.csv"]["groups"])
    checks.ok("dedupe:totals", dedupe["dropped_total"] == 2 and dedupe.get("policy") == "most_complete" and
              len(wq_rows) == 7 and len(sl_rows) == 3 and len(air_rows) == 3,
              (dedupe["dropped_total"], len(wq_rows), len(sl_rows), len(air_rows)))

    # report consistency expected values
    s = report["summary"]
    checks.ok("report:rows", (s["tables"], s["rows_in"], s["rows_out"], s["rows_dropped"]) == (3, 15, 13, 2),
              (s["tables"], s["rows_in"], s["rows_out"], s["rows_dropped"]))
    checks.ok("report:columns_cells", (s["columns_total"], s["cells_total"]) == (21, 95),
              (s["columns_total"], s["cells_total"]))
    checks.ok("report:missing", s["cells_missing"] == 8, s["cells_missing"])
    checks.ok("report:missing_semantics", report["missing_by_status"].get("below_lod") == 3 and
              report["missing_by_status"].get("missing_not_detected") == 1 and
              report["missing_by_status"].get("missing_sentinel") == 2 and
              report["missing_by_status"].get("missing_declared") == 1 and
              report["missing_by_status"].get("missing_unparseable") == 1,
              report["missing_by_status"])
    checks.ok("report:converted", s["cells_converted"] == 6, s["cells_converted"])
    checks.ok("report:dedupe", s["dedupe_groups"] == 2 and s["dup_dropped"] == 2,
              (s["dedupe_groups"], s["dup_dropped"]))
    checks.ok("report:no_impute_policy", result.get("no_imputation") is True and
              any(d["what"] == "imputation" and d["choice"] == "none" for d in load("change_log.json").get("decisions", [])))
    # missing ledger has exactly the kept missing cells + dropped-row entries flagged row_kept=false
    kept_missing = [m for m in miss_rows if m["row_kept"] == "true"]
    checks.ok("ledger:missing_kept", len(kept_missing) == 8, len(kept_missing))
    checks.ok("ledger:audit_consistent", all(m["row_kept"] in ("true", "false") for m in miss_rows) and
              all(a["row_kept"] in ("true", "false") for a in aud_rows))

    # determinism
    out2 = base / "run" / "output2"
    w2 = base / "run" / "w2"
    r3, r4 = run_pipeline(input_dir, out2, w2)
    diff_files = []
    if r3.returncode == 0 and r4.returncode == 0:
        for p in sorted(out_dir.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(out_dir).as_posix()
            q = out2 / rel
            if not q.exists() or p.read_bytes() != q.read_bytes():
                diff_files.append(rel)
        for q in sorted(out2.rglob("*")):
            if q.is_file() and not (out_dir / q.relative_to(out2)).exists():
                diff_files.append(q.relative_to(out2).as_posix())
    checks.ok("determinism:byte_identical", r3.returncode == 0 and r4.returncode == 0 and not diff_files, diff_files[:8])

    # ---------------- negative tests
    neg = base / "neg"

    def fresh_neg(name):
        d = neg / name
        if d.exists():
            shutil.rmtree(d)
        shutil.copytree(out_dir, d)
        return d

    d = fresh_neg("imputed_cell")
    rows = list(_csv.reader(_io.StringIO((d / "cleaned_tables/water_quality_2023.csv").read_text(encoding="utf-8"))))
    rows[2][4] = "5.0"  # W-002 nitrate was -999 (missing), now filled
    with open(d / "cleaned_tables/water_quality_2023.csv", "w", encoding="utf-8", newline="") as fh:
        _csv.writer(fh, lineterminator="\n").writerows(rows)
    verify_expect(d, input_dir, "E_NO_IMPUTATION", checks, "imputed_cell")

    d = fresh_neg("ledger_row_removed")
    tmp = (d / "missing_ledger.csv").read_text(encoding="utf-8").splitlines()
    (d / "missing_ledger.csv").write_text("\n".join(tmp[:-1]) + "\n", encoding="utf-8")
    verify_expect(d, input_dir, "E_NO_IMPUTATION", checks, "ledger_row_removed")

    d = fresh_neg("converted_value_tampered")
    rows = list(_csv.reader(_io.StringIO((d / "cleaned_tables/water_quality_2023.csv").read_text(encoding="utf-8"))))
    rows[1][5] = "99.9"  # W-001 phosphate converted 12.5, audit says 12.5
    with open(d / "cleaned_tables/water_quality_2023.csv", "w", encoding="utf-8", newline="") as fh:
        _csv.writer(fh, lineterminator="\n").writerows(rows)
    verify_expect(d, input_dir, "E_VALUE_TRACEABLE", checks, "converted_value_tampered")

    d = fresh_neg("report_counts")
    text = (d / "quality_report.md").read_text(encoding="utf-8").replace("cells_missing=8", "cells_missing=7")
    (d / "quality_report.md").write_text(text, encoding="utf-8")
    verify_expect(d, input_dir, "E_QC_MD_COUNTS", checks, "report_counts")

    d = fresh_neg("cleaned_row_removed")
    rows = list(_csv.reader(_io.StringIO((d / "cleaned_tables/water_quality_2023.csv").read_text(encoding="utf-8"))))
    with open(d / "cleaned_tables/water_quality_2023.csv", "w", encoding="utf-8", newline="") as fh:
        _csv.writer(fh, lineterminator="\n").writerows(rows[:-1])
    verify_expect(d, input_dir, "E_TABLE_SHAPE", checks, "cleaned_row_removed")

    d = fresh_neg("cleaned_file_missing")
    (d / "cleaned_tables/air_quality_2023.csv").unlink()
    verify_expect(d, input_dir, "E_TABLE_SHAPE", checks, "cleaned_file_missing")

    d = fresh_neg("wrong_case_id")
    r = read_json(d / "result.json")
    r["case_id"] = "WRONG"
    write_json(d / "result.json", r)
    verify_expect(d, input_dir, "E_CASE_ID", checks, "wrong_case_id")

    d = fresh_neg("missing_contract_key")
    r = read_json(d / "result.json")
    r.pop("quality_report", None)
    write_json(d / "result.json", r)
    verify_expect(d, input_dir, "E_CONTRACT_MISSING", checks, "missing_contract_key")

    d = fresh_neg("issues_total_tampered")
    r = read_json(d / "issues.json")
    r["total"] = 0
    write_json(d / "issues.json", r)
    verify_expect(d, input_dir, "E_ISSUES_COUNTS", checks, "issues_total_tampered")

    d = fresh_neg("manifest_dropped_tampered")
    r = read_json(d / "tables_manifest.json")
    for t in r["tables"]:
        if t["name"] == "water_quality_2023.csv":
            t["rows_dropped"] = 0
    write_json(d / "tables_manifest.json", r)
    verify_expect(d, input_dir, "E_DEDUPE_ARITHMETIC", checks, "manifest_dropped_tampered")

    d = fresh_neg("inventory_hash_tampered")
    r = read_json(d / "inventory.json")
    r["files"][0]["sha256"] = "0" * 64
    write_json(d / "inventory.json", r)
    verify_expect(d, input_dir, "E_INVENTORY_HASH", checks, "inventory_hash_tampered")

    d = fresh_neg("empty_result")
    (d / "result.json").write_text("", encoding="utf-8")
    verify_expect(d, input_dir, "E_OUTPUT_MISSING", checks, "empty_result")

    # ---------------- misc: binary + unreadable (work only, not emitted)
    misc = base / "misc"
    b_in, b_out, b_w = misc / "input", misc / "output", misc / "w"
    (b_in).mkdir(parents=True)
    write_json(b_in / "case.json", {"case_id": "SYN-CLEAN-MISC"})
    write_json(b_in / "dictionary.json", {"fields": [{"name": "id", "type": "string", "primary_key": True},
                                                     {"name": "value", "type": "number", "unit": "mg/L"}]})
    write_text(b_in / "table.csv", "id,value\nA1,1.5\nA2,-999\n")
    (b_in / "notes.xlsx").write_bytes(b"PK\x03\x04\x00\x00binary-spreadsheet")
    secret = b_in / "secret.csv"
    write_text(secret, "id,value\nB1,2.0\n")
    os.chmod(secret, 0)
    try:
        secret.read_bytes()
        unreadable = False
    except PermissionError:
        unreadable = True
    rb, ra = run_pipeline(b_in, b_out, b_w)
    os.chmod(secret, 0o644)
    binv = read_json(b_out / "inventory.json", default={}) or {}
    bval = read_json(b_out / "validation.json", default={}) or {}
    checks.ok("misc:pipeline_rc", ra.returncode == 0, f"{ra.stdout[-300:]} {ra.stderr[-300:]}")
    checks.ok("misc:binary_skipped", any(f["path"] == "notes.xlsx" and f["role"] == "binary"
                                         for f in binv.get("files", [])), binv.get("roles"))
    if unreadable:
        checks.ok("misc:unreadable_recorded", "secret.csv" in binv.get("unreadable", []) and
                  "secret.csv" in (read_json(b_out / "result.json", default={}) or {}).get("skipped", []) and
                  bval.get("status") == "PASS", (binv.get("unreadable"), bval.get("errors")))

    # ---------------- optional emission (text only)
    if args.emit_examples:
        ex = OUTPUTS / "examples"
        sc, eo = ex / "synthetic_case", ex / "example_output"
        if sc.exists():
            shutil.rmtree(sc)
        if eo.exists():
            shutil.rmtree(eo)
        shutil.copytree(input_dir, sc)
        shutil.copytree(out_dir, eo)
        for d in (sc, eo):
            for p in list(d.rglob("__pycache__")):
                shutil.rmtree(p)
        for p in eo.rglob("*"):
            if p.is_file() and p.suffix.lower() in (".json", ".md", ".csv", ".txt"):
                t = p.read_text(encoding="utf-8")
                t2 = t.replace(str(input_dir), "/input").replace(str(out_dir), "/app/output")
                if t2 != t:
                    p.write_text(t2, encoding="utf-8")
        write_text(ex / "README.md",
                   "# Examples (synthetic, self-authored)\n\n"
                   "`synthetic_case/` is a fictional cleaning case (three fake aggregate tables with injected\n"
                   "encoding/storage faults, a data dictionary, QC rules and a workorder). It is NOT one of the\n"
                   "official cases. `example_output/` is the text output of running the skill on it. Binaries are\n"
                   "never placed in the submission package.\n")
        bad = [p.as_posix() for p in ex.rglob("*") if p.is_file() and p.suffix.lower() in
               (".png", ".jpg", ".jpeg", ".pdf", ".docx", ".xlsx", ".zip", ".bin")]
        checks.ok("emit_examples:text_only", not bad, bad)

    passed, total = checks.done()
    print(f"RESULT: {'PASS' if passed == total else 'FAIL'} ({passed}/{total} checks)")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
