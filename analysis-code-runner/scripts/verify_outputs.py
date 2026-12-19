#!/usr/bin/env python3
"""Artifact-level verification for the analysis runner outputs.

Checks required artifacts, case id / output contract, execution log and code
hashes, that the generated script can be RE-RUN from the plan with identical
results, that verification.json passed, and that report/summary counts match.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from common import read_json, sha256_file, write_json  # noqa: E402

REQUIRED = ["result.json", "analysis_plan.json", "generated/analysis.py",
            "generated/lib/analysis_lib.py", "generated/requirements.txt",
            "results/analysis_results.json", "execution_log.json", "environment.json",
            "verification.json", "schema.json", "sqlite_report.json", "report.md",
            "change_log.json"]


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


def run_verify(out_dir: Path, input_root: Path):
    errors, checks = [], []

    def chk(code, ok, detail=""):
        checks.append({"code": code, "ok": bool(ok), "detail": detail})
        if not ok:
            errors.append({"code": code, "detail": detail})

    for name in REQUIRED:
        p = out_dir / name
        if not p.exists() or p.stat().st_size == 0:
            chk("E_OUTPUT_MISSING", False, f"missing/empty {name}")
    result = load_json(out_dir / "result.json", errors) or {}
    plan = load_json(out_dir / "analysis_plan.json", errors) or {}
    results = load_json(out_dir / "results" / "analysis_results.json", errors) or {}
    exec_log = load_json(out_dir / "execution_log.json", errors) or {}
    env = load_json(out_dir / "environment.json", errors) or {}
    verification = load_json(out_dir / "verification.json", errors) or {}
    schema = load_json(out_dir / "schema.json", errors) or {}
    change_log = load_json(out_dir / "change_log.json", errors) or {}
    case = read_json(input_root / "case.json", default={}) or {}

    want_case = case.get("case_id") or case.get("id") or ""
    if want_case:
        chk("E_CASE_ID", str(result.get("case_id", "")) == str(want_case),
            f"result.case_id={result.get('case_id')!r} case={want_case!r}")
    contract = case.get("output_contract") or {}
    if isinstance(contract, dict):
        missing = [k for k in contract if k not in result]
        chk("E_CONTRACT_MISSING", not missing, f"contract keys missing: {missing}")
    chk("E_RESULT_FILES", isinstance(result.get("files"), list) and bool(result.get("files")),
        "result.files must list deliverables")

    # ---- code hashes
    code = exec_log.get("code") or {}
    gen_sha = sha256_file(out_dir / "generated" / "analysis.py") if (out_dir / "generated" / "analysis.py").exists() else ""
    lib_sha = sha256_file(out_dir / "generated" / "lib" / "analysis_lib.py") if (out_dir / "generated" / "lib" / "analysis_lib.py").exists() else ""
    plan_sha = sha256_file(out_dir / "analysis_plan.json") if (out_dir / "analysis_plan.json").exists() else ""
    chk("E_CODE_HASH", code.get("generated_script_sha256") == gen_sha and
        code.get("analysis_lib_sha256") == lib_sha and code.get("plan_sha256") == plan_sha,
        "generated code / library / plan hashes in execution_log must match the files")

    # ---- execution
    chk("E_EXECUTION", exec_log.get("exit_code") == 0 and exec_log.get("status") in ("ok", "partial"),
        f"exit_code={exec_log.get('exit_code')} status={exec_log.get('status')}")
    chk("E_ENVIRONMENT", bool((exec_log.get("environment") or {}).get("python")) and
        bool(env.get("python")) and env.get("deterministic") is True,
        "environment must record python version and determinism")

    # ---- plan vs results
    preqs = plan.get("requests") or []
    rres = results.get("results") or []
    chk("E_PLAN_REQUESTS", len(preqs) == len(rres) and results.get("n_requests") == len(preqs),
        f"plan requests {len(preqs)} vs results {len(rres)} vs n_requests {results.get('n_requests')}")
    chk("E_REQUEST_IDS", all(r.get("id") for r in preqs) and len({r.get("id") for r in preqs}) == len(preqs),
        "request ids must be present and unique")
    errs = results.get("errors") or []
    chk("E_ERRORS_LISTED", len(errs) == sum(1 for r in rres if r.get("status") == "error") and
        results.get("n_error") == len(errs),
        f"errors[] {len(errs)} vs error results {sum(1 for r in rres if r.get('status') == 'error')}")

    # ---- verification
    chk("E_VERIFICATION_PASS", verification.get("status") == "PASS" and verification.get("failed") == 0,
        f"verification status={verification.get('status')} failed={verification.get('failed')}")
    chk("E_VERIFICATION_SHAPE", isinstance(verification.get("checks"), list) and
        verification.get("n_checks") == len(verification.get("checks", [])),
        "verification checks list / n_checks mismatch")

    # ---- re-run generated code and compare results
    try:
        tmp = Path(tempfile.mkdtemp(prefix="rerun_analysis_"))
        cmd = [sys.executable, str(out_dir / "generated" / "analysis.py"),
               "--plan", str(out_dir / "analysis_plan.json"), "--data-dir", str(input_root),
               "--out", str(tmp)]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600,
                              env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONHASHSEED="0"))
        rerun_path = tmp / "analysis_results.json"
        same = False
        detail = f"rc={proc.returncode}"
        if proc.returncode == 0 and rerun_path.exists():
            same = json.loads(rerun_path.read_text(encoding="utf-8")) == json.loads(
                (out_dir / "results" / "analysis_results.json").read_text(encoding="utf-8"))
            detail = "identical" if same else "results differ on rerun"
        chk("E_REPRODUCIBLE", same, detail)
        shutil.rmtree(tmp, ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        chk("E_REPRODUCIBLE", False, f"rerun failed: {exc.__class__.__name__}: {exc}")

    # ---- summary counts
    summ = result.get("summary") or {}
    want = {
        "datasets": len(schema.get("datasets") or []),
        "requests": results.get("n_requests"),
        "ok": results.get("n_ok"),
        "errors": results.get("n_error"),
        "verification_status": verification.get("status"),
        "verification_checks": verification.get("n_checks"),
        "verification_failed": verification.get("failed"),
        "exit_code": exec_log.get("exit_code"),
    }
    bad = {k: (summ.get(k), v) for k, v in want.items() if summ.get(k) != v}
    chk("E_RESULT_SUMMARY", not bad, f"result.summary mismatch: {bad}")
    chk("E_RESULT_STATUS", result.get("status") in ("ok", "partial") and
        (result.get("status") == "ok") == ((summ.get("errors") or 0) == 0 and verification.get("status") == "PASS"),
        f"result.status={result.get('status')} errors={summ.get('errors')} verification={verification.get('status')}")

    # ---- report counts
    report = (out_dir / "report.md").read_text(encoding="utf-8") if (out_dir / "report.md").exists() else ""
    m = re.search(r"^SUMMARY_COUNTS:\s*(.+)$", report, re.M)
    rc = {}
    if m:
        for part in m.group(1).split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                try:
                    rc[k.strip()] = int(v.strip())
                except ValueError:
                    pass
    want_rc = {"requests": results.get("n_requests"), "ok": results.get("n_ok"),
               "errors": results.get("n_error"), "datasets": len(schema.get("datasets") or []),
               "checks": verification.get("n_checks"), "failed": verification.get("failed")}
    bad_rc = {k: (rc.get(k), v) for k, v in want_rc.items() if rc.get(k) != v}
    chk("E_REPORT_COUNTS", bool(rc) and not bad_rc, f"report SUMMARY_COUNTS mismatch: {bad_rc}")
    chk("E_REPORT_NONEMPTY", len(report) > 200 and "# " in report, "report.md too short")

    # ---- change log
    dec = change_log.get("decisions") or []
    chk("E_CHANGE_LOG", any(d.get("what") == "missing values" for d in dec) and
        any(d.get("what") == "execution" for d in dec), "change_log must record missing/execution decisions")

    # ---- result paths exist
    missing_paths = []
    for key in ("analysis_plan", "generated_code", "generated_lib", "results", "execution_log",
                "environment", "verification", "schema", "sqlite_report", "report", "change_log"):
        v = result.get(key)
        if v and not (out_dir / v).exists():
            missing_paths.append(f"{key}={v}")
    chk("E_RESULT_PATHS", not missing_paths, f"result paths missing: {missing_paths}")

    return {"status": "PASS" if not errors else "FAIL", "errors": errors, "checks": checks,
            "n_checks": len(checks), "failed": len(errors)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="/input")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--json-out", default="")
    args = ap.parse_args()
    out_dir = Path(args.out)
    res = run_verify(out_dir, Path(args.input).resolve())
    vp = Path(args.json_out) if args.json_out else out_dir / "validation.json"
    write_json(vp, res)
    print(f"VERIFY {res['status']}: {res['n_checks']} checks, {res['failed']} failed")
    for e in res["errors"][:25]:
        print(f"  [{e['code']}] {e['detail']}")
    return 0 if res["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
