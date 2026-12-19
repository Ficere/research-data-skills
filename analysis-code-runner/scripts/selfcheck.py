#!/usr/bin/env python3
"""End-to-end self-check on self-authored synthetic datasets.

Builds deterministic fake Iris(150 x 5), Wine(178 x 14), Concrete(1030 x 9)
tables plus SQLite databases, a data dictionary and explicit analysis requests;
runs the full pipeline (plan -> generated code -> subprocess execution ->
independent verification -> artifact validation), asserts the results, checks
determinism, and runs negative tests + error-handling/default-plan mini cases.

Optionally emits text-only examples under ../examples/.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import random
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUTPUTS = HERE.parent
sys.path.insert(0, str(HERE))
from common import read_json, write_json, write_text  # noqa: E402


def gen_iris(rng):
    rows = []
    specs = {"setosa": (5.0, 3.4, 1.5, 0.25), "versicolor": (5.9, 2.8, 4.2, 1.3),
             "virginica": (6.5, 3.0, 5.5, 2.0)}
    for sp, (sl, sw, pl, pw) in specs.items():
        for i in range(50):
            rows.append({"sample_id": f"iris-{sp[:3]}-{i + 1:02d}", "sepal_length": f"{sl + rng.gauss(0, 0.3):.3f}",
                         "sepal_width": f"{sw + rng.gauss(0, 0.2):.3f}",
                         "petal_length": f"{pl + rng.gauss(0, 0.25):.3f}",
                         "petal_width": f"{max(0.05, pw + rng.gauss(0, 0.08)):.3f}", "species": sp})
    # two missing sepal_width values (empty cells) to exercise "missing is not zero"
    rows[3]["sepal_width"] = ""
    rows[77]["sepal_width"] = ""
    return rows


def gen_wine(rng):
    rows = []
    counts = {1: 59, 2: 71, 3: 48}
    for cv, n in counts.items():
        for i in range(n):
            flav = rng.gauss(2.5 if cv == 1 else 2.0 if cv == 2 else 1.6, 0.5)
            proline = rng.gauss(600 if cv == 2 else 500, 100)
            alcohol = 10 + 1.2 * flav + 0.002 * proline + rng.gauss(0, 0.4)
            rows.append({
                "alcohol": f"{alcohol:.3f}", "malic_acid": f"{rng.gauss(2.0, 0.8):.3f}",
                "ash": f"{rng.gauss(2.4, 0.3):.3f}", "alcalinity_of_ash": f"{rng.gauss(20, 3):.3f}",
                "magnesium": f"{rng.gauss(100, 15):.3f}", "total_phenols": f"{rng.gauss(2.3, 0.5):.3f}",
                "flavanoids": f"{flav:.3f}", "nonflavanoid_phenols": f"{rng.gauss(0.36, 0.08):.3f}",
                "proanthocyanins": f"{rng.gauss(1.6, 0.4):.3f}", "color_intensity": f"{rng.gauss(5.0, 2.0):.3f}",
                "hue": f"{rng.gauss(1.0, 0.2):.3f}", "od280_od315": f"{rng.gauss(2.6, 0.4):.3f}",
                "proline": f"{proline:.3f}", "cultivar": str(cv)})
    return rows


def gen_concrete(rng):
    rows = []
    for i in range(1030):
        cement = rng.uniform(100, 540)
        slag = rng.uniform(0, 200)
        fly_ash = rng.uniform(0, 200)
        water = rng.uniform(120, 230)
        superpl = rng.uniform(0, 25)
        coarse = rng.uniform(800, 1150)
        fine = rng.uniform(600, 950)
        age = rng.choice([1, 3, 7, 14, 28, 56, 90, 180, 270, 365])
        strength = (2.2 * cement + 1.0 * slag + 0.8 * fly_ash - 1.4 * water + 0.6 * superpl +
                    0.3 * coarse + 0.2 * fine + 0.15 * age + 10 + rng.gauss(0, 4))
        rows.append({"cement": f"{cement:.3f}", "slag": f"{slag:.3f}", "fly_ash": f"{fly_ash:.3f}",
                     "water": f"{water:.3f}", "superplasticizer": f"{superpl:.3f}",
                     "coarse_aggregate": f"{coarse:.3f}", "fine_aggregate": f"{fine:.3f}",
                     "age": str(age), "compressive_strength": f"{strength:.3f}"})
    return rows


def write_csv(path: Path, rows):
    header = list(rows[0].keys())
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=header, lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def make_sqlite(path: Path, table: str, rows):
    if path.exists():
        path.unlink()
    con = sqlite3.connect(str(path))
    header = list(rows[0].keys())
    types = []
    for h in header:
        vals = [r[h] for r in rows if str(r[h]) != ""]
        try:
            [float(v) for v in vals]
            types.append("REAL")
        except ValueError:
            types.append("TEXT")
    cols = ", ".join(f'"{h}" {t}' for h, t in zip(header, types))
    con.execute(f'CREATE TABLE "{table}" ({cols})')
    ph = ",".join("?" for _ in header)
    vals = []
    for r in rows:
        row = []
        for h, t in zip(header, types):
            v = r[h]
            if v == "":
                row.append(None)
            elif t == "REAL":
                row.append(float(v))
            else:
                row.append(v)
        vals.append(row)
    con.executemany(f'INSERT INTO "{table}" VALUES ({ph})', vals)
    con.commit()
    con.close()


DICTIONARY = {
    "fields": [
        {"name": "sepal_length", "type": "float", "unit": "cm", "description": "Iris sepal length"},
        {"name": "sepal_width", "type": "float", "unit": "cm", "description": "Iris sepal width"},
        {"name": "petal_length", "type": "float", "unit": "cm", "description": "Iris petal length"},
        {"name": "petal_width", "type": "float", "unit": "cm", "description": "Iris petal width"},
        {"name": "species", "type": "string", "description": "Iris species (bezdek source variant)",
         "role": "target"},
        {"name": "alcohol", "type": "float", "description": "Wine alcohol"},
        {"name": "flavanoids", "type": "float", "description": "Wine flavanoids"},
        {"name": "proline", "type": "float", "description": "Wine proline"},
        {"name": "cultivar", "type": "int", "description": "Wine cultivar class", "role": "target"},
        {"name": "cement", "type": "float", "description": "Concrete cement ingredient"},
        {"name": "compressive_strength", "type": "float", "description": "Concrete compressive strength",
         "role": "target"},
        {"name": "sample_id", "type": "string", "description": "Sensor sample id"},
        {"name": "temperature", "type": "float", "unit": "C", "description": "Sensor temperature",
         "missing_codes": ["", "NA", "?"]},
        {"name": "pressure", "type": "float", "unit": "kPa", "description": "Sensor pressure",
         "missing_codes": ["", "NA", "?"]},
    ]
}

REQUESTS = {"requests": [
    {"id": "R1", "type": "numeric_profile", "dataset": "iris.csv",
     "columns": ["sepal_length", "sepal_width", "petal_width"]},
    {"id": "R2", "type": "group_compare", "dataset": "iris.csv", "column": "petal_length",
     "group_by": "species", "method": "anova"},
    {"id": "R3", "type": "correlation", "dataset": "iris.csv", "columns": ["sepal_length", "petal_width"]},
    {"id": "R4", "type": "regression", "dataset": "concrete.csv", "response": "compressive_strength",
     "predictors": ["cement", "slag", "fly_ash", "water", "superplasticizer", "coarse_aggregate",
                    "fine_aggregate", "age"]},
    {"id": "R5", "type": "regression", "dataset": "wine.csv", "response": "alcohol",
     "predictors": ["flavanoids", "proline"]},
    {"id": "R6", "type": "group_compare", "dataset": "iris.csv", "column": "petal_width",
     "group_by": "species", "groups": ["setosa", "versicolor"], "method": "welch_t"},
    {"id": "R7", "type": "missing_report", "dataset": "lab.db::sensors"},
    {"id": "R8", "type": "sql_query", "dataset": "wine.sqlite",
     "sql": "SELECT cultivar, COUNT(*) AS n FROM wine GROUP BY cultivar ORDER BY cultivar"},
    {"id": "R9", "type": "categorical_profile", "dataset": "iris.csv", "column": "species"},
    {"id": "R10", "type": "dataset_overview", "dataset": "wine.csv"},
    {"id": "R11", "type": "correlation", "dataset": "wine.csv",
     "columns": ["alcohol", "proline", "flavanoids"]},
    {"id": "R12", "type": "sql_overview", "dataset": "wine.sqlite"},
]}

CASE = {
    "case_id": "SYN-ANALYSIS-01",
    "topic": "科研代码生成与执行（合成示例，非正式案例）",
    "task_instruction": "Read the data dictionary and analysis requests; generate and run analysis code on the CSV "
                        "snapshots and SQLite databases; verify the numbers against the raw data; leave the "
                        "generated code, execution log, verification and result.json.",
    "output_contract": {
        "case_id": "原样保留",
        "code": "生成的分析代码",
        "results": "分析结果（逐请求）",
        "verification": "独立重算验证",
        "report": "分析报告",
        "execution_log": "执行日志",
    },
}

TASK_MD = """# SYN-ANALYSIS-01

Generate, run and verify analysis code for the three CSV snapshots and the two SQLite databases.
Do not fill missing values; report n_used / n_missing for every statistic.
"""


def build_case(input_dir: Path, with_db=True):
    if input_dir.exists():
        shutil.rmtree(input_dir)
    input_dir.mkdir(parents=True)
    rng = random.Random(20261219)
    iris, wine, concrete = gen_iris(rng), gen_wine(rng), gen_concrete(rng)
    write_csv(input_dir / "iris.csv", iris)
    write_csv(input_dir / "wine.csv", wine)
    write_csv(input_dir / "concrete.csv", concrete)
    sensors = [
        {"sample_id": "S1", "temperature": "21.5", "pressure": "101.2"},
        {"sample_id": "S2", "temperature": "", "pressure": "100.8"},
        {"sample_id": "S3", "temperature": "22.0", "pressure": "101.0"},
        {"sample_id": "S4", "temperature": "21.8", "pressure": ""},
        {"sample_id": "S1", "temperature": "21.5", "pressure": "101.2"},
        {"sample_id": "S5", "temperature": "20.9", "pressure": "100.5"},
    ]
    write_json(input_dir / "case.json", CASE)
    write_text(input_dir / "task.md", TASK_MD)
    write_json(input_dir / "data_dictionary.json", DICTIONARY)
    write_json(input_dir / "analysis_requests.json", REQUESTS)
    if with_db:
        make_sqlite(input_dir / "wine.sqlite", "wine", wine)
        make_sqlite(input_dir / "lab.db", "sensors", sensors)
    return {"iris": iris, "wine": wine, "concrete": concrete, "sensors": sensors}


def run_pipeline(input_dir: Path, out_dir: Path, work: Path):
    if out_dir.exists():
        shutil.rmtree(out_dir)
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONPATH=str(HERE))
    r1 = subprocess.run([sys.executable, str(HERE / "discover.py"), "--input", str(input_dir),
                         "--work", str(work)], capture_output=True, text=True, env=env)
    r2 = subprocess.run([sys.executable, str(HERE / "run_analysis.py"), "--input", str(input_dir),
                         "--work", str(work), "--out", str(out_dir)], capture_output=True, text=True, env=env)
    return r1, r2


class Checks:
    def __init__(self):
        self.rows = []

    def ok(self, name, cond, detail=""):
        self.rows.append((name, bool(cond), detail))
        if not cond:
            print(f"  FAIL {name}: {str(detail)[:500]}")

    def done(self):
        passed = sum(1 for _, ok, _ in self.rows if ok)
        return passed, len(self.rows)


def verify_cmd(script, d, input_dir, checks, code, label):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONPATH=str(HERE))
    r = subprocess.run([sys.executable, str(HERE / script), "--input", str(input_dir), "--out", str(d)],
                       capture_output=True, text=True, env=env)
    out = (r.stdout or "") + (r.stderr or "")
    checks.ok(f"negative:{label}:{code}", code in out and r.returncode == 1,
              f"rc={r.returncode} expected {code}; out={out[:400]}")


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
    data = build_case(input_dir)

    r1, r2 = run_pipeline(input_dir, out_dir, run_work)
    checks = Checks()
    checks.ok("pipeline:discover_rc", r1.returncode == 0, r1.stderr[-400:])
    checks.ok("pipeline:run_rc", r2.returncode == 0, f"{r2.stdout[-600:]} {r2.stderr[-400:]}")

    def load(name):
        return read_json(out_dir / name, default={}) or {}

    result = load("result.json")
    plan = load("analysis_plan.json")
    results = load("results/analysis_results.json")
    ver = load("verification.json")
    val = load("validation.json")
    exec_log = load("execution_log.json")
    schema = load("schema.json")
    sqlite_doc = load("sqlite_report.json")
    change = load("change_log.json")

    checks.ok("status:validation_pass", val.get("status") == "PASS", json.dumps(val.get("errors", [])[:3]))
    checks.ok("status:result_ok", result.get("status") == "ok", result.get("status"))
    checks.ok("plan:mode", plan.get("mode") == "explicit_requests", plan.get("mode"))
    checks.ok("plan:requests", len(plan.get("requests", [])) == 12 and results.get("n_requests") == 12,
              (len(plan.get("requests", [])), results.get("n_requests")))
    checks.ok("results:all_ok", results.get("n_ok") == 12 and results.get("n_error") == 0,
              (results.get("n_ok"), results.get("n_error")))
    checks.ok("verification:pass", ver.get("status") == "PASS" and ver.get("failed") == 0,
              (ver.get("status"), ver.get("failed"), ver.get("errors", [])[:2]))
    checks.ok("schema:datasets", len(schema.get("datasets", [])) == 5 and len(schema.get("databases", [])) == 2,
              ([d["name"] for d in schema.get("datasets", [])], schema.get("databases")))
    checks.ok("schema:iris_rows", next(d for d in schema["datasets"] if d["name"] == "iris.csv")["n_rows"] == 150)
    checks.ok("schema:wine_rows", next(d for d in schema["datasets"] if d["name"] == "wine.csv")["n_rows"] == 178)
    checks.ok("schema:concrete_rows", next(d for d in schema["datasets"] if d["name"] == "concrete.csv")["n_rows"] == 1030)
    checks.ok("schema:sensors_dupes", next(d for d in schema["datasets"] if d["name"] == "lab.db::sensors")["duplicate_rows"] == 1)

    by_id = {r["id"]: r for r in results["results"]}
    # numeric profile with missing (missing excluded, not zero)
    r1res = by_id["R1"]["result"]["columns"]
    checks.ok("R1:missing_excluded", r1res["sepal_width"]["n_total"] == 150 and r1res["sepal_width"]["n_missing"] == 2
              and r1res["sepal_width"]["n_used"] == 148 and r1res["sepal_length"]["n_missing"] == 0,
              {k: (v["n_total"], v["n_used"], v["n_missing"]) for k, v in r1res.items()})
    # ANOVA
    r2res = by_id["R2"]["result"]
    checks.ok("R2:anova", r2res["n_groups"] == 3 and r2res["test"]["test"] == "oneway_anova"
              and 0.0 <= r2res["test"]["p_value"] <= 1.0 and r2res["test"]["p_value"] < 1e-6
              and r2res["group_counts_sum"] == 150, r2res.get("test"))
    # correlation
    r3res = by_id["R3"]["result"]["pairs"][0]
    checks.ok("R3:correlation", r3res["x"] == "sepal_length" and r3res["y"] == "petal_width"
              and r3res["n"] == 150 and abs(r3res["pearson_r"]) <= 1.0, r3res)
    # regression concrete
    r4 = by_id["R4"]["result"]
    checks.ok("R4:regression", r4["n_used"] == 1030 and len(r4["coefficients"]) == 8 and 0.8 < r4["r2"] <= 1.0,
              (r4["n_used"], r4["r2"], list(r4["coefficients"])[:3]))
    # regression wine
    r5 = by_id["R5"]["result"]
    checks.ok("R5:regression", r5["n_used"] == 178 and set(r5["coefficients"]) == {"flavanoids", "proline"}
              and r5["r2"] > 0.5, (r5["n_used"], r5["r2"]))
    # welch t between two groups
    r6 = by_id["R6"]["result"]
    checks.ok("R6:welch", r6["n_groups"] == 2 and r6["test"]["test"] == "welch_t"
              and r6["test"]["n_a"] == 50 and r6["test"]["n_b"] == 50 and r6["test"]["p_value"] < 1e-6,
              r6.get("test"))
    # missing report for sqlite table
    r7 = by_id["R7"]["result"]
    checks.ok("R7:sqlite_missing", r7["n_rows"] == 6 and r7["total_missing"] == 2 and r7["duplicate_rows"] == 1
              and {c["column"]: c["missing"] for c in r7["columns"]} == {"sample_id": 0, "temperature": 1, "pressure": 1},
              r7)
    # SQL query
    r8 = by_id["R8"]["result"]
    checks.ok("R8:sql_query", r8["n_rows"] == 3 and r8["rows"][0] == {"cultivar": 1, "n": 59}
              and r8["rows"][1]["n"] == 71 and r8["rows"][2]["n"] == 48, r8.get("rows"))
    # categorical
    r9 = by_id["R9"]["result"]["columns"]["species"]
    checks.ok("R9:categorical", r9["n_unique"] == 3 and {x["value"]: x["n"] for x in r9["counts"]} ==
              {"setosa": 50, "versicolor": 50, "virginica": 50}, r9)
    # overview
    r10 = by_id["R10"]["result"]
    checks.ok("R10:overview", r10["n_rows"] == 178 and r10["n_columns"] == 14 and r10["duplicate_rows"] == 0, r10)
    # sql overview
    r12 = by_id["R12"]["result"]
    checks.ok("R12:sql_overview", len(r12["tables"]) == 1 and r12["tables"][0]["table"] == "wine"
              and r12["tables"][0]["rows"] == 178, r12)
    # sqlite vs csv crosscheck
    cc = sqlite_doc.get("crosschecks", [])
    checks.ok("sqlite:crosscheck", len(cc) == 1 and cc[0]["rows_equal"] and cc[0]["sums_equal"]
              and cc[0]["database_table"] == "wine.sqlite::wine" and cc[0]["csv"] == "wine.csv", cc)
    # execution log
    checks.ok("exec:log", exec_log.get("exit_code") == 0 and exec_log.get("status") == "ok"
              and exec_log["code"]["plan_sha256"] == val_plan_sha(out_dir)
              and exec_log["environment"]["deterministic"] is True
              and exec_log["command"][1] == "generated/analysis.py", exec_log.get("code"))
    checks.ok("exec:generated_files", all((out_dir / p).exists() for p in (
        "generated/analysis.py", "generated/lib/analysis_lib.py", "generated/lib/common.py",
        "generated/requirements.txt", "generated/README.md", "results/analysis_results.json")))
    checks.ok("changelog:decisions", any(d["what"] == "missing values" for d in change.get("decisions", []))
              and any(d["what"] == "verification" for d in change.get("decisions", [])))
    checks.ok("result:contract_fields", result.get("contract_fields", {}).get("code") == "generated/analysis.py"
              and result.get("contract_fields", {}).get("results") == "results/analysis_results.json",
              result.get("contract_fields"))

    # determinism: rerun everything
    out2, w2 = base / "run" / "output2", base / "run" / "w2"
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

    d = fresh_neg("mean_tampered")
    rd = read_json(d / "results/analysis_results.json")
    for r in rd["results"]:
        if r["id"] == "R1":
            r["result"]["columns"]["sepal_length"]["mean"] += 1.0
    write_json(d / "results/analysis_results.json", rd)
    verify_cmd("verify_results.py", d, input_dir, checks, "E_NUMERIC_PROFILE", "mean_tampered")

    d = fresh_neg("regression_tampered")
    rd = read_json(d / "results/analysis_results.json")
    for r in rd["results"]:
        if r["id"] == "R5":
            r["result"]["coefficients"]["flavanoids"] += 0.5
    write_json(d / "results/analysis_results.json", rd)
    verify_cmd("verify_results.py", d, input_dir, checks, "E_REG_NORMAL_EQUATIONS", "regression_tampered")

    d = fresh_neg("generated_missing")
    (d / "generated/analysis.py").unlink()
    verify_cmd("verify_outputs.py", d, input_dir, checks, "E_OUTPUT_MISSING", "generated_missing")

    d = fresh_neg("results_tampered")
    rd = read_json(d / "results/analysis_results.json")
    for r in rd["results"]:
        if r["id"] == "R1":
            r["result"]["columns"]["sepal_length"]["mean"] += 1.0
    write_json(d / "results/analysis_results.json", rd)
    verify_cmd("verify_outputs.py", d, input_dir, checks, "E_REPRODUCIBLE", "results_tampered")

    d = fresh_neg("verification_tampered")
    vd = read_json(d / "verification.json")
    vd["status"] = "FAIL"
    vd["failed"] = 1
    write_json(d / "verification.json", vd)
    verify_cmd("verify_outputs.py", d, input_dir, checks, "E_VERIFICATION_PASS", "verification_tampered")

    d = fresh_neg("wrong_case_id")
    r = read_json(d / "result.json")
    r["case_id"] = "WRONG"
    write_json(d / "result.json", r)
    verify_cmd("verify_outputs.py", d, input_dir, checks, "E_CASE_ID", "wrong_case_id")

    d = fresh_neg("missing_contract_key")
    r = read_json(d / "result.json")
    r.pop("report", None)
    write_json(d / "result.json", r)
    verify_cmd("verify_outputs.py", d, input_dir, checks, "E_CONTRACT_MISSING", "missing_contract_key")

    d = fresh_neg("exit_code_tampered")
    e = read_json(d / "execution_log.json")
    e["exit_code"] = 1
    write_json(d / "execution_log.json", e)
    verify_cmd("verify_outputs.py", d, input_dir, checks, "E_EXECUTION", "exit_code_tampered")

    d = fresh_neg("report_counts_tampered")
    rp = d / "report.md"
    rp.write_text(rp.read_text(encoding="utf-8").replace("requests=12", "requests=11"), encoding="utf-8")
    verify_cmd("verify_outputs.py", d, input_dir, checks, "E_REPORT_COUNTS", "report_counts_tampered")

    d = fresh_neg("code_hash_tampered")
    e = read_json(d / "execution_log.json")
    e["code"]["analysis_lib_sha256"] = "0" * 64
    write_json(d / "execution_log.json", e)
    verify_cmd("verify_outputs.py", d, input_dir, checks, "E_CODE_HASH", "code_hash_tampered")

    d = fresh_neg("summary_tampered")
    r = read_json(d / "result.json")
    r["summary"]["ok"] = 11
    write_json(d / "result.json", r)
    verify_cmd("verify_outputs.py", d, input_dir, checks, "E_RESULT_SUMMARY", "summary_tampered")

    d = fresh_neg("empty_result")
    (d / "result.json").write_text("", encoding="utf-8")
    verify_cmd("verify_outputs.py", d, input_dir, checks, "E_OUTPUT_MISSING", "empty_result")

    # ---------------- error-handling mini case (bad column request -> partial, error recorded)
    err_in = base / "err" / "input"
    err_out = base / "err" / "output"
    err_w = base / "err" / "w"
    build_case(err_in, with_db=False)
    # remove DB-dependent requests
    reqs = {"requests": [
        {"id": "E1", "type": "numeric_profile", "dataset": "iris.csv", "column": "no_such_column"},
        {"id": "E2", "type": "numeric_profile", "dataset": "iris.csv", "column": "petal_width"},
    ]}
    write_json(err_in / "analysis_requests.json", reqs)
    re1, re2 = run_pipeline(err_in, err_out, err_w)
    eres = read_json(err_out / "result.json", default={}) or {}
    erd = read_json(err_out / "results" / "analysis_results.json", default={}) or {}
    eval_ = read_json(err_out / "validation.json", default={}) or {}
    checks.ok("errorcase:rc", re2.returncode == 0, f"{re2.stdout[-400:]} {re2.stderr[-300:]}")
    checks.ok("errorcase:partial_with_error", eres.get("status") == "partial" and eres.get("summary", {}).get("errors") == 1
              and eres.get("summary", {}).get("ok") == 1 and erd.get("n_error") == 1
              and "no_such_column" in json.dumps(erd.get("errors", [])), (eres.get("status"), eres.get("summary")))
    checks.ok("errorcase:validation_pass", eval_.get("status") == "PASS", eval_.get("errors", [])[:2])

    # ---------------- default-plan mini case (no explicit requests)
    def_in = base / "default" / "input"
    def_out = base / "default" / "output"
    def_w = base / "default" / "w"
    build_case(def_in, with_db=False)
    (def_in / "analysis_requests.json").unlink()
    rd1, rd2 = run_pipeline(def_in, def_out, def_w)
    dres = read_json(def_out / "result.json", default={}) or {}
    dplan = read_json(def_out / "analysis_plan.json", default={}) or {}
    dval = read_json(def_out / "validation.json", default={}) or {}
    dver = read_json(def_out / "verification.json", default={}) or {}
    types = {r["type"] for r in dplan.get("requests", [])}
    checks.ok("defaultcase:plan", dplan.get("mode") == "default_plan" and
              {"dataset_overview", "missing_report", "numeric_profile", "categorical_profile",
               "group_compare", "correlation", "regression"} <= types, (dplan.get("mode"), sorted(types)))
    checks.ok("defaultcase:pass", rd2.returncode == 0 and dres.get("status") == "ok" and
              dval.get("status") == "PASS" and dver.get("status") == "PASS",
              (dres.get("status"), dval.get("errors", [])[:2], dver.get("errors", [])[:2]))

    # ---------------- optional example emission (text only; DBs are generated at runtime)
    if args.emit_examples:
        ex = OUTPUTS / "examples"
        sc, eo = ex / "synthetic_case", ex / "example_output"
        if sc.exists():
            shutil.rmtree(sc)
        if eo.exists():
            shutil.rmtree(eo)
        shutil.copytree(input_dir, sc)
        shutil.copytree(out_dir, eo)
        # SQLite databases are binaries: regenerate them at selfcheck time, never ship them
        for pat in ("*.sqlite", "*.db", "*.sqlite3"):
            for p in list(sc.glob(pat)):
                p.unlink()
        for d in (sc, eo):
            for p in list(d.rglob("__pycache__")):
                shutil.rmtree(p)
        for p in eo.rglob("*"):
            if p.is_file() and p.suffix.lower() in (".json", ".md", ".csv", ".txt"):
                t = p.read_text(encoding="utf-8")
                t2 = t.replace(str(input_dir), "/input").replace(str(out_dir), "/app/output")
                t2 = t2.replace(sys.executable, "/usr/bin/python3").replace("/Users/dp", "/home/runner")
                if t2 != t:
                    p.write_text(t2, encoding="utf-8")
        write_text(ex / "README.md",
                   "# Examples (synthetic, self-authored)\n\n"
                   "`synthetic_case/` holds fictional CSV snapshots (iris/wine/concrete shapes), a data dictionary\n"
                   "and analysis requests. It is NOT one of the official cases. SQLite databases (`wine.sqlite`,\n"
                   "`lab.db`) are binaries and are therefore generated at runtime by `scripts/selfcheck.py` (not\n"
                   "shipped in the text-only examples). `example_output/` is the text output of running the skill\n"
                   "on it (generated code, execution log, verification, report, result.json).\n")
        bad = [p.as_posix() for p in ex.rglob("*") if p.is_file() and
               p.suffix.lower() in (".png", ".jpg", ".jpeg", ".pdf", ".docx", ".xlsx", ".zip", ".sqlite", ".db", ".bin")]
        checks.ok("emit_examples:text_only", not bad, bad)

    passed, total = checks.done()
    print(f"RESULT: {'PASS' if passed == total else 'FAIL'} ({passed}/{total} checks)")
    return 0 if passed == total else 1


def val_plan_sha(out_dir):
    import hashlib
    return hashlib.sha256((out_dir / "analysis_plan.json").read_bytes()).hexdigest()


if __name__ == "__main__":
    raise SystemExit(main())
