#!/usr/bin/env python3
"""Generate, run and verify research data-analysis code on the given inputs.

Pipeline:
  discover -> parse dictionary + requests -> analysis_plan.json -> generate
  generated/analysis.py (+ lib) -> run it in a subprocess with a logged command,
  environment and exit code -> verify_results.py (independent recomputation) ->
  verify_outputs.py (artifact contract) -> result.json

Usage:
  python3 run_analysis.py --input /input --work /app/work --out /app/output
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import platform
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from common import (decode_text, parse_table, read_bytes, read_json, sha256_bytes, sha256_file,
                    write_json, write_text)  # noqa: E402
import analysis_lib as AL  # noqa: E402
import verify_results as VR  # noqa: E402
import verify_outputs as VO  # noqa: E402

GEN_SCRIPT = '''#!/usr/bin/env python3
"""Generated analysis code (research-analysis-code-runner).

Regenerate with run_analysis.py from analysis_plan.json. The plan and library
hashes are recorded in execution_log.json. Rerun with:

    python3 generated/analysis.py --plan analysis_plan.json --data-dir /input --out results

No wall-clock timestamps, no randomness: the same inputs give the same results.
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "lib"))
import analysis_lib  # noqa: E402

PLAN_SHA_PLACEHOLDER = "{plan_sha}"
LIB_SHA_PLACEHOLDER = "{lib_sha}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True)
    ap.add_argument("--data-dir", default="/input")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    with open(args.plan, encoding="utf-8") as fh:
        plan = json.load(fh)
    res = analysis_lib.execute_plan(plan, args.data_dir, args.out)
    print("requests=%d ok=%d errors=%d" % (res["n_requests"], res["n_ok"], res["n_error"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''

GEN_README = """# Generated analysis code

- `analysis.py` — driver generated from `../analysis_plan.json`; rerun:
  `python3 generated/analysis.py --plan analysis_plan.json --data-dir /input --out results`
- `lib/analysis_lib.py`, `lib/common.py` — pinned copies of the skill library used by this run
  (sha256 recorded in `../execution_log.json`).
- `requirements.txt` — Python 3 standard library only (no third-party packages).
- Plan hash and library hashes are embedded in `analysis.py` and `execution_log.json` so a rerun
  can be checked against the code that produced the results.
"""


def parse_dictionary(files):
    fields, aliases, order, sources = {}, {}, [], []
    for f in files:
        if f.get("text") is None:
            continue
        text = f["text"].lstrip("\ufeff")
        try:
            if f["ext"] == ".json":
                obj = json.loads(text)
                specs = []
                if isinstance(obj, dict):
                    for k in ("fields", "columns", "variables", "dictionary"):
                        if isinstance(obj.get(k), (list, dict)):
                            obj = obj[k]
                            break
                    if isinstance(obj, dict):
                        for k, v in obj.items():
                            d = dict(v) if isinstance(v, dict) else {"description": str(v)}
                            d.setdefault("field", k)
                            specs.append(d)
                    elif isinstance(obj, list):
                        specs = [d if isinstance(d, dict) else {"field": str(d)} for d in obj]
                elif isinstance(obj, list):
                    specs = [d if isinstance(d, dict) else {"field": str(d)} for d in obj]
                for d in specs:
                    name = d.get("field") or d.get("name") or d.get("column") or d.get("variable")
                    if not name:
                        continue
                    name = str(name).strip()
                    raw_type = str(d.get("type") or d.get("dtype") or "").lower()
                    if any(k in raw_type for k in ("int", "float", "num", "double", "decimal", "real")):
                        t = "number"
                    elif any(k in raw_type for k in ("date", "time")):
                        t = "date"
                    else:
                        t = "string"
                    spec = {"name": name, "type": t, "description": str(d.get("description") or d.get("desc") or ""),
                            "unit": d.get("unit") or d.get("units"),
                            "missing_codes": [str(x).strip() for x in (d.get("missing_codes") or d.get("missing_values") or [])]
                            if isinstance(d.get("missing_codes") or d.get("missing_values"), (list, tuple)) else [],
                            "synonyms": [str(x).strip() for x in (d.get("synonyms") or d.get("aliases") or [])]
                            if isinstance(d.get("synonyms") or d.get("aliases"), (list, tuple)) else [],
                            "role": d.get("role") or ("target" if d.get("target") or d.get("is_target") else "")}
                    if name not in fields:
                        fields[name] = spec
                        order.append(name)
                    aliases[name] = name
                    for s in spec["synonyms"]:
                        aliases[s.lower()] = name
            elif f["ext"] in (".csv", ".tsv"):
                header, rows = parse_table(text)
                for row in rows:
                    name = row.get("field") or row.get("name") or row.get("column") or row.get("variable")
                    if not name:
                        continue
                    raw_type = str(row.get("type") or "").lower()
                    t = "number" if any(k in raw_type for k in ("int", "float", "num", "double", "real")) else (
                        "date" if "date" in raw_type or "time" in raw_type else "string")
                    if name not in fields:
                        fields[name] = {"name": name, "type": t,
                                        "description": row.get("description") or row.get("desc") or "",
                                        "unit": row.get("unit") or row.get("units"),
                                        "missing_codes": [x.strip() for x in str(row.get("missing_codes") or "").replace(";", ",").split(",") if x.strip()],
                                        "synonyms": [], "role": row.get("role") or ""}
                        order.append(name)
                    aliases[name] = name
            else:
                # markdown table / key: value
                lines = [ln for ln in text.splitlines() if ln.strip()]
                table = [ln for ln in lines if ln.strip().startswith("|") and ln.count("|") >= 2]
                if len(table) >= 2:
                    header = [c.strip() for c in table[0].strip().strip("|").split("|")]
                    for ln in table[2:]:
                        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
                        cells += [""] * (len(header) - len(cells))
                        row = dict(zip(header, cells))
                        name = next((row[k] for k in row if k.lower() in ("field", "name", "column", "variable")), "")
                        if name:
                            if name not in fields:
                                fields[name] = {"name": name, "type": "string",
                                                "description": next((row[k] for k in row if "desc" in k.lower()), ""),
                                                "unit": next((row[k] for k in row if "unit" in k.lower()), None),
                                                "missing_codes": [], "synonyms": [], "role": ""}
                                order.append(name)
                            aliases[name] = name
            sources.append(f["path"])
        except Exception as exc:  # noqa: BLE001
            print(f"WARN dictionary parse failed for {f['path']}: {exc.__class__.__name__}")
    missing_codes = sorted({c for s in fields.values() for c in s.get("missing_codes", [])})
    return {"fields": fields, "order": order, "aliases": aliases, "missing_codes": missing_codes,
            "sources": sources}


def norm_request(d, idx):
    if isinstance(d, str):
        return {"id": f"R{idx}", "type": "text", "text": d}
    if not isinstance(d, dict):
        return None
    r = dict(d)
    r.setdefault("id", f"R{idx}")
    t = str(r.get("type") or r.get("kind") or r.get("analysis") or "").strip().lower()
    alias = {"describe": "numeric_profile", "summary": "numeric_profile", "stats": "numeric_profile",
             "mean": "numeric_profile", "median": "numeric_profile", "t_test": "group_compare",
             "ttest": "group_compare", "welch": "group_compare", "anova": "group_compare",
             "compare": "group_compare", "corr": "correlation", "correlations": "correlation",
             "regress": "regression", "ols": "regression", "linear_regression": "regression",
             "query": "sql_query", "sql": "sql_query", "sqlite": "sql_overview",
             "overview": "dataset_overview", "missing": "missing_report", "missingness": "missing_report",
             "categorical": "categorical_profile", "distribution": "categorical_profile",
             "group_summary": "group_compare", "group": "group_compare"}
    r["type"] = alias.get(t, t or "dataset_overview")
    # normalise column naming variants
    for k in ("column", "metric", "variable"):
        if r.get(k) and not r.get("column"):
            r["column"] = r[k]
    for k in ("group", "by", "groupby"):
        if r.get(k) and not r.get("group_by"):
            r["group_by"] = r[k]
    if r.get("x") and r.get("y") and r["type"] == "correlation" and not r.get("columns"):
        r["columns"] = [r["x"], r["y"]]
    if r.get("predictors") and isinstance(r["predictors"], str):
        r["predictors"] = [p.strip() for p in r["predictors"].split(",") if p.strip()]
    if r.get("target") and not r.get("response"):
        r["response"] = r["target"]
    return r


def collect_requests(case, req_files, text_files, dataset_names, datasets_by_name, dictionary):
    raw = []
    sources = []
    for k in ("requests", "analysis_requests", "analyses", "questions", "tasks"):
        v = case.get(k) if isinstance(case, dict) else None
        if isinstance(v, list):
            raw.extend(v)
            sources.append(f"case.json#{k}")
        elif isinstance(v, dict):
            raw.extend([{"id": kk, **vv} if isinstance(vv, dict) else {"id": kk, "text": str(vv)}
                        for kk, vv in v.items()])
            sources.append(f"case.json#{k}")
    for f in req_files:
        if f.get("text") is None:
            continue
        text = f["text"].lstrip("\ufeff")
        try:
            if f["ext"] == ".json":
                obj = json.loads(text)
                if isinstance(obj, dict):
                    lst = None
                    for k in ("requests", "questions", "tasks", "queries", "analyses", "analysis_requests"):
                        if isinstance(obj.get(k), list):
                            lst = obj[k]
                            break
                    if lst is None:
                        lst = [obj]
                elif isinstance(obj, list):
                    lst = obj
                else:
                    lst = []
                raw.extend(lst)
                sources.append(f["path"])
            elif f["ext"] in (".csv", ".tsv"):
                header, rows = parse_table(text)
                for row in rows:
                    if any(str(v).strip() for v in row.values()):
                        raw.append(row)
                sources.append(f["path"])
            else:
                parsed = AL.parse_requests_from_text(text, dataset_names, datasets_by_name)
                raw.extend(parsed)
                sources.append(f["path"])
        except Exception as exc:  # noqa: BLE001
            print(f"WARN request parse failed for {f['path']}: {exc.__class__.__name__}")
    for f in text_files:
        if f.get("text") is None or f["path"] in ("task.md",):
            continue
        low = f["text"].lower()
        if any(k in low for k in ("regress", "correlat", "t-test", "anova", "compute the mean", "sql:", "select ")):
            parsed = AL.parse_requests_from_text(f["text"], dataset_names, datasets_by_name)
            if parsed:
                raw.extend(parsed)
                sources.append(f["path"])
    reqs = []
    for i, d in enumerate(raw, start=1):
        r = norm_request(d, i)
        if r is None:
            continue
        if r.get("type") == "text":
            parsed = AL.parse_requests_from_text(r.get("text", ""), dataset_names, datasets_by_name)
            for j, p in enumerate(parsed, start=1):
                p["id"] = f"{r['id']}.{j}"
                reqs.append(p)
            if not parsed:
                reqs.append({"id": r["id"], "type": "dataset_overview",
                             "dataset": dataset_names[0] if dataset_names else "",
                             "interpretation": "unparsed_request_fallback_overview", "text": r.get("text", "")})
            continue
        reqs.append(r)
    # normalise ids unique
    seen = {}
    for r in reqs:
        rid = str(r.get("id") or "")
        if not rid or rid in seen:
            rid = f"R{len(seen) + 1}"
            while rid in seen:
                rid = f"R{len(seen) + 1}x"
        seen[rid] = True
        r["id"] = rid
    # resolve dataset names with aliases (stem / basename / sqlite table)
    for r in reqs:
        ds = r.get("dataset") or r.get("datasets") or r.get("data")
        if isinstance(ds, list):
            ds = ds[0] if ds else ""
        if ds:
            if ds not in dataset_names:
                cand = None
                for n in dataset_names:
                    if n == ds or Path(n).stem == ds or Path(n).stem == Path(ds).stem or n.lower() == str(ds).lower():
                        cand = n
                        break
                if cand:
                    r["dataset"] = cand
                elif "::" not in str(ds):
                    r["dataset"] = str(ds)
        else:
            # infer dataset by column names if possible
            cols = []
            for k in ("column", "columns", "response", "predictors", "group_by"):
                v = r.get(k)
                if isinstance(v, str) and v != "all_numeric":
                    cols.append(v)
                elif isinstance(v, list):
                    cols.extend(v)
            for n in dataset_names:
                d = datasets_by_name.get(n, {})
                if cols and all(c in d.get("columns", []) for c in cols):
                    r["dataset"] = n
                    break
    return reqs, sources


def build_report(case_id, plan, results_doc, verification, exec_log, catalog, sqlite_cross):
    L = []
    L.append("# 科研数据分析报告（analysis report）")
    L.append("")
    L.append(f"- case_id：`{case_id}`；分析脚本：`generated/analysis.py`（plan sha256 `{exec_log['code'].get('plan_sha256', '')[:12]}…`，"
             f"lib sha256 `{exec_log['code'].get('analysis_lib_sha256', '')[:12]}…`）")
    L.append(f"- 执行：退出码 {exec_log['exit_code']}；请求 {results_doc['n_requests']} 个，成功 {results_doc['n_ok']}，错误 {results_doc['n_error']}；"
             f"Python {exec_log['environment']['python']}；依赖：仅标准库；随机种子：无（确定性）")
    L.append("- 口径：缺失值按缺失排除（不当作 0、不填补）；回归用完整案例（listwise）；显著性检验为 Welch t（两组）或单因素 ANOVA（多组）；"
             "相关为 Pearson（附 Spearman）；全部数值可由 `verify_results.py` 从原始输入重算。")
    L.append("")
    L.append("## 1. 数据集")
    L.append("")
    L.append("| 数据集 | 类型 | 行 | 列 | 缺失格 | 重复行 |")
    L.append("|---|---|---:|---:|---:|---:|")
    for ds in catalog:
        L.append(f"| {ds['name']} | {ds['kind']} | {ds['n_rows']} | {len(ds['columns'])} | {ds.get('missing_cells', 0)} | {ds.get('duplicate_rows', 0)} |")
    L.append("")
    if sqlite_cross:
        L.append("## 2. SQLite 与 CSV 快照交叉核对")
        L.append("")
        for c in sqlite_cross:
            L.append(f"- `{c['database_table']}` 与 `{c['csv']}`：行数一致={str(c['rows_equal']).lower()}，"
                     f"数值列和一致={str(c['sums_equal']).lower()}" +
                     (f"，差异：{c['mismatches'][:5]}" if c.get("mismatches") else ""))
        L.append("")
    L.append("## 3. 分析结果（逐请求）")
    L.append("")
    for r in results_doc["results"]:
        rid, rtype, ds = r.get("id"), r.get("type"), r.get("dataset", "")
        if r.get("status") == "error":
            L.append(f"### {rid} [{rtype}] {ds} — 失败")
            L.append("")
            L.append(f"- 错误：`{r.get('error')}`（请求保留在 `analysis_results.json.errors`，未用猜测值替代）")
            L.append("")
            continue
        res = r.get("result") or {}
        L.append(f"### {rid} [{rtype}] {ds}")
        L.append("")
        if rtype == "dataset_overview":
            L.append(f"- 行数 {res['n_rows']}，列数 {res['n_columns']}，重复行 {res['duplicate_rows']}；"
                     f"列类型：" + "、".join(f"{c['name']}({c['inferred_type']})" for c in res["columns"]))
        elif rtype == "missing_report":
            L.append(f"- 缺失格 {res['total_missing']}/{res['total_cells']}（{res['missing_pct']}%）；重复行 {res['duplicate_rows']}；"
                     "缺失不当作 0、不填补")
            for c in res["columns"]:
                if c["missing"]:
                    L.append(f"  - {c['column']}: {c['missing']}（{c['missing_pct']}%）")
        elif rtype == "numeric_profile":
            L.append("| 列 | n | 缺失 | 均值 | 中位数 | 标准差 | 最小 | 最大 |")
            L.append("|---|---:|---:|---:|---:|---:|---:|---:|")
            for c, d in res["columns"].items():
                L.append(f"| {c} | {d['n_used']} | {d['n_missing']} | {d['mean']} | {d['median']} | {d['stdev']} | {d['min']} | {d['max']} |")
        elif rtype == "categorical_profile":
            for c, d in res["columns"].items():
                top = "、".join(f"{x['value']}={x['n']}" for x in d["counts"][:8])
                L.append(f"- {c}（{d['n_unique']} 类）：{top}")
        elif rtype == "group_compare":
            L.append(f"- 指标 `{res['column']}` 按 `{res['group_by']}` 分组（{res['n_groups']} 组，n={res['n_total']}）")
            for g in res["groups"]:
                L.append(f"  - {g['group']}: n={g['n_used']}, mean={g['mean']}, median={g['median']}, stdev={g['stdev']}")
            t = res.get("test")
            if t and not t.get("skipped"):
                if t.get("test") == "welch_t":
                    L.append(f"  - Welch t={t['t']}（df={t['df']}），p={t['p_value']}（{', '.join(t.get('groups', []))}）")
                elif t.get("test") == "oneway_anova":
                    L.append(f"  - 单因素 ANOVA F={t['F']}（df={t['df_between']},{t['df_within']}），p={t['p_value']}")
            elif t and t.get("skipped"):
                L.append(f"  - 检验跳过：{t.get('reason')}")
        elif rtype == "correlation":
            L.append("| x | y | Pearson r | p | n | Spearman rho |")
            L.append("|---|---|---:|---:|---:|---:|")
            for p in res["pairs"]:
                L.append(f"| {p['x']} | {p['y']} | {p['pearson_r']} | {p['p_value']} | {p['n']} | {p['spearman_rho']} |")
        elif rtype == "regression":
            L.append(f"- 响应 `{res['response']}` ~ {' + '.join(res['predictors'])}；n={res['n_used']}（缺失丢弃 {res['n_dropped_missing']}）；"
                     f"R²={res['r2']}，adj-R²={res['adj_r2']}，RMSE={res['rmse']}；intercept={res['intercept']}")
            for k, v in res["coefficients"].items():
                L.append(f"  - {k}: {v}")
        elif rtype == "sql_overview":
            for t in res["tables"]:
                L.append(f"- 表 `{t['table']}`：{t['rows']} 行，列 " + "、".join(f"{c['name']}({c['type']})" for c in t["columns"]))
        elif rtype == "sql_query":
            L.append(f"- SQL：`{res['sql']}`；返回 {res['n_rows']} 行；列：{res['columns']}")
            for row in res["rows"][:10]:
                L.append(f"  - {row}")
        L.append("")
    L.append("## 4. 验证与失败处理")
    L.append("")
    L.append(f"- `verify_results.py`：{verification['status']}（{verification.get('n_checks', 0)} 项检查，失败 {verification.get('failed', 0)}，"
             f"跳过请求 {len(verification.get('skipped_requests', []))}）")
    L.append(f"- 执行日志 `execution_log.json`：命令、退出码 {exec_log['exit_code']}、环境、代码哈希；逐请求错误隔离，失败不吞、不猜值。")
    L.append("- 限制：完整案例回归会丢弃含缺失的行；相关/差异仅说明统计关联，不做因果解释；SQLite 只读查询；"
             "分布假设（ANOVA/ t 检验）未做正态性/方差齐性检验，p 值仅供参考。")
    L.append("")
    L.append(f"SUMMARY_COUNTS: requests={results_doc['n_requests']}; ok={results_doc['n_ok']}; errors={results_doc['n_error']}; "
             f"datasets={len(catalog)}; checks={verification.get('n_checks', 0)}; failed={verification.get('failed', 0)}")
    return "\n".join(L) + "\n"


def contract_value(key, desc, ctx):
    kl = key.lower()
    dl = (desc or "").lower()
    if kl in ("case_id", "id"):
        return ctx["case_id"]
    if any(w in kl for w in ("code", "script", "generated", "program")) or "代码" in dl or "脚本" in dl:
        return "generated/analysis.py"
    if "plan" in kl or "计划" in dl:
        return "analysis_plan.json"
    if "result" in kl or "结果" in dl:
        return "results/analysis_results.json"
    if "verif" in kl or "验证" in dl or "校验" in dl:
        return "verification.json"
    if any(w in kl for w in ("log", "execution", "command", "日志")):
        return "execution_log.json"
    if "env" in kl or "环境" in dl:
        return "environment.json"
    if "report" in kl or "报告" in dl or "结论" in dl:
        return "report.md"
    if any(w in kl for w in ("schema", "dictionary", "column", "字段", "schema")):
        return "schema.json"
    if "sql" in kl or "database" in kl or "query" in kl:
        return "sqlite_report.json"
    return {"note": "no direct artifact mapping; see deliverables", "contract_description": desc}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="/input")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--skip-verify", action="store_true")
    args = ap.parse_args()
    input_root = Path(args.input).resolve()
    work = Path(args.work)
    out_dir = Path(args.out)
    work.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    if not (work / "discovery.json").exists():
        subprocess.run([sys.executable, str(HERE / "discover.py"), "--input", str(input_root),
                        "--work", str(work)], check=True)
    discovery = read_json(work / "discovery.json", default=None)
    if discovery is None:
        print("ERROR: discovery.json missing or invalid", file=sys.stderr)
        return 2

    # load text for text-ish files
    files = []
    for rec in discovery["files"]:
        f = dict(rec)
        f["_abs"] = str(input_root / f["path"])
        f["text"] = None
        if f.get("readable", True) and f.get("is_text", False) and f["role"] not in ("database",):
            try:
                info = decode_text(read_bytes(Path(f["_abs"])))
                f["text"] = info["text"]
            except OSError:
                f["readable"] = False
        files.append(f)
    by_role = {}
    for f in files:
        by_role.setdefault(f["role"], []).append(f)
    case = read_json(input_root / "case.json", default={}) or {}
    case_id = str(case.get("case_id") or case.get("id") or discovery.get("case_id", ""))

    dictionary = parse_dictionary(by_role.get("dictionary", []))
    codes = {c.lower() for c in dictionary.get("missing_codes", [])}

    # dataset catalog (CSV snapshots + SQLite tables)
    datasets, databases, catalog = [], [], []
    for f in by_role.get("database", []):
        databases.append(f["path"])
        tabs = (f.get("sqlite") or {}).get("tables", {})
        for t in tabs:
            name = f"{f['path']}::{t}"
            try:
                ds = AL.load_dataset(name, input_root)
            except Exception as exc:  # noqa: BLE001
                print(f"WARN cannot load {name}: {exc}")
                continue
            ds["name"] = name
            datasets.append(ds)
    for f in by_role.get("dataset", []):
        if f.get("text") is None:
            continue
        try:
            ds = AL.load_dataset(f["path"], input_root)
        except Exception as exc:  # noqa: BLE001
            print(f"WARN cannot load {f['path']}: {exc}")
            continue
        ds["name"] = f["path"]
        datasets.append(ds)
    datasets_by_name = {d["name"]: d for d in datasets}
    dataset_names = [d["name"] for d in datasets]
    for d in datasets:
        miss_cells = 0
        for r in d["rows"]:
            for c in d["columns"]:
                if str(r.get(c, "")).strip() == "" or str(r.get(c, "")).strip().lower() in AL.MISSING_TOKENS | codes:
                    miss_cells += 1
        sigs = {}
        for r in d["rows"]:
            s = tuple(str(r.get(c, "")).strip() for c in d["columns"])
            sigs[s] = sigs.get(s, 0) + 1
        dup_rows = sum(n - 1 for n in sigs.values() if n > 1)
        catalog.append({"name": d["name"], "kind": d["kind"], "n_rows": d["n_rows"],
                        "columns": d["columns"], "missing_cells": miss_cells, "duplicate_rows": dup_rows,
                        "source": d["source"], "table": d.get("table")})

    # requests
    req_files = by_role.get("requests", [])
    text_files = [f for f in files if f["role"] in ("workorder", "other") and f.get("text")]
    if not req_files:
        # a markdown workorder may be classified as other; consider all text files for parsing
        text_files = [f for f in files if f.get("text") and f["role"] not in ("case", "task", "dictionary")]
    reqs, req_sources = collect_requests(case, req_files, text_files, dataset_names, datasets_by_name, dictionary)
    plan_mode = "explicit_requests"
    if not reqs:
        plan_mode = "default_plan"
        reqs = AL.build_default_plan(datasets, dictionary, codes)

    plan = {
        "case_id": case_id,
        "plan_id": f"{case_id}-plan-v1",
        "mode": plan_mode,
        "dictionary": {"fields": {k: {kk: vv for kk, vv in v.items()} for k, v in dictionary["fields"].items()},
                       "missing_codes": dictionary["missing_codes"], "order": dictionary["order"]},
        "requests": reqs,
        "datasets": dataset_names,
        "databases": databases,
        "request_sources": req_sources,
        "notes": [
            "missing values are excluded (never treated as zero, never imputed)",
            "regression uses complete cases across response and predictors",
            "per-request errors are recorded in results/analysis_results.json.errors and the run continues",
        ],
    }
    write_json(out_dir / "analysis_plan.json", plan)
    write_json(out_dir / "schema.json", {
        "dictionary": dictionary, "datasets": catalog, "databases": databases,
        "inferred_columns": {d["name"]: {c: AL.column_type(c, d["rows"], dictionary) for c in d["columns"]}
                             for d in datasets},
        "missing_policy": "missing cells are counted and excluded; never replaced by zero",
    })

    # SQLite vs CSV snapshot cross-check
    sqlite_cross = []
    for d in datasets:
        if d["kind"] != "sqlite":
            continue
        table = d["table"]
        cand = None
        for ds2 in datasets:
            if ds2["kind"] != "csv":
                continue
            stem = Path(ds2["name"]).stem
            if stem == table or stem.lower() == table.lower() or stem.lower().startswith(table.lower()):
                cand = ds2
                break
        if cand is None:
            continue
        rows_equal = d["n_rows"] == cand["n_rows"]
        mismatches = []
        sums_equal = True
        for c in d["columns"]:
            if c not in cand["columns"]:
                continue
            vt = AL.column_type(c, d["rows"], dictionary)
            if vt != "number":
                continue
            a = [AL.to_float(r.get(c)) for r in d["rows"]]
            b = [AL.to_float(r.get(c)) for r in cand["rows"]]
            sa = sum(x for x in a if x is not None)
            sb = sum(x for x in b if x is not None)
            if not math_close(sa, sb):
                sums_equal = False
                mismatches.append({"column": c, "sqlite_sum": sa, "csv_sum": sb})
            na = sum(1 for x in a if x is None)
            nb = sum(1 for x in b if x is None)
            if na != nb:
                sums_equal = False
                mismatches.append({"column": c, "sqlite_missing": na, "csv_missing": nb})
        sqlite_cross.append({"database_table": d["name"], "csv": cand["name"], "rows_equal": rows_equal,
                             "sums_equal": sums_equal, "mismatches": mismatches})
    write_json(out_dir / "sqlite_report.json", {
        "databases": [{"path": p, "tables": (next((f.get("sqlite") for f in files if f["path"] == p), {}) or {}).get("tables", {})}
                      for p in databases],
        "crosschecks": sqlite_cross,
        "policy": "SQLite opened read-only; only SELECT queries are allowed; row counts and numeric sums are compared with CSV snapshots when both exist",
    })

    # ---------------- generate code
    gen_dir = out_dir / "generated"
    lib_dir = gen_dir / "lib"
    lib_dir.mkdir(parents=True, exist_ok=True)
    plan_sha = sha256_file(out_dir / "analysis_plan.json")
    lib_src = HERE / "analysis_lib.py"
    com_src = HERE / "common.py"
    (lib_dir / "analysis_lib.py").write_bytes(lib_src.read_bytes())
    (lib_dir / "common.py").write_bytes(com_src.read_bytes())
    lib_sha = sha256_file(lib_dir / "analysis_lib.py")
    script = GEN_SCRIPT.replace("{plan_sha}", plan_sha).replace("{lib_sha}", lib_sha)
    write_text(gen_dir / "analysis.py", script)
    write_text(gen_dir / "requirements.txt", "# Python 3 standard library only; no third-party packages\n")
    write_text(gen_dir / "README.md", GEN_README)

    # ---------------- execute generated code in a subprocess
    results_dir = out_dir / "results"
    results_dir.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, str(gen_dir / "analysis.py"), "--plan", str(out_dir / "analysis_plan.json"),
           "--data-dir", str(input_root), "--out", str(results_dir)]
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONHASHSEED="0")
    proc = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=str(out_dir), timeout=900)
    results_path = results_dir / "analysis_results.json"
    results_doc = read_json(results_path, default=None)
    if results_doc is None:
        results_doc = {"case_id": case_id, "plan_id": plan["plan_id"], "results": [],
                       "errors": [{"id": "EXEC", "type": "execution", "error": f"generated script failed: rc={proc.returncode}"}],
                       "n_requests": len(reqs), "n_ok": 0, "n_error": 1, "deterministic": True, "seed": None}
        write_json(results_path, results_doc)
    environment = {
        "python": platform.python_version(),
        "python_implementation": platform.python_implementation(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "executable": sys.executable,
        "packages": "standard library only (no third-party dependencies)",
        "seed": None,
        "deterministic": True,
        "pythonhashseed": "0",
        "subset_of_requests": len(reqs),
        "randomised": False,
    }
    exec_log = {
        "command": ["python3", "generated/analysis.py", "--plan", "analysis_plan.json",
                    "--data-dir", "/input", "--out", "results"],
        "command_argv_template": ["<python3>", "generated/analysis.py", "--plan", "analysis_plan.json",
                                  "--data-dir", "<input>", "--out", "results"],
        "cwd": "/app/output",
        "exit_code": proc.returncode,
        "stdout": proc.stdout.strip(),
        "stderr": proc.stderr.strip()[-4000:],
        "status": "ok" if proc.returncode == 0 and results_doc.get("n_error", 0) == 0 else (
            "partial" if proc.returncode == 0 else "execution_failed"),
        "environment": environment,
        "code": {
            "generated_script": "generated/analysis.py",
            "generated_script_sha256": sha256_file(gen_dir / "analysis.py"),
            "analysis_lib": "generated/lib/analysis_lib.py",
            "analysis_lib_sha256": lib_sha,
            "common_lib": "generated/lib/common.py",
            "common_lib_sha256": sha256_file(lib_dir / "common.py"),
            "plan_sha256": plan_sha,
            "requirements": "generated/requirements.txt",
            "entrypoint": "python3 generated/analysis.py --plan analysis_plan.json --data-dir <input> --out results",
        },
        "plan_mode": plan_mode,
        "n_requests": results_doc.get("n_requests", len(reqs)),
        "n_ok": results_doc.get("n_ok", 0),
        "n_error": results_doc.get("n_error", 0),
    }
    write_json(out_dir / "execution_log.json", exec_log)
    write_json(out_dir / "environment.json", environment)

    # ---------------- verification
    verification = VR.run_verify(input_root, out_dir)
    write_json(out_dir / "verification.json", verification)

    # ---------------- report + change log + result
    report = build_report(case_id, plan, results_doc, verification, exec_log, catalog, sqlite_cross)
    write_text(out_dir / "report.md", report)
    errors = results_doc.get("errors", [])
    write_json(out_dir / "change_log.json", {
        "case_id": case_id,
        "decisions": [
            {"what": "missing values", "choice": "excluded from statistics and complete-case analysis; never replaced by zero or imputed",
             "why": "avoid silent bias; each result reports n_used and n_missing"},
            {"what": "code generation", "choice": "declarative analysis_plan.json -> generated/analysis.py + pinned lib copies",
             "why": "runnable, hash-pinned, rerunnable without the skill directory"},
            {"what": "execution", "choice": "subprocess with captured command, exit code, stdout/stderr, environment; per-request errors isolated",
             "why": "failures stay visible; one bad request does not discard the others"},
            {"what": "verification", "choice": "independent recomputation from raw inputs (means, medians, sums, group counts, t/F from summaries, correlation, regression normal equations, SQL re-run, SQLite vs CSV cross-check)",
             "why": "catch 'ran but computed wrong' silent errors"},
            {"what": "default plan", "choice": "when no requests are given: overview, missing report, numeric/categorical profiles, group comparison for small categoricals, top correlations, regression of the last numeric column on the other numeric columns",
             "why": "deterministic sensible baseline; requests from case/workorder override it"},
            {"what": "randomness", "choice": "none (deterministic statistics, seed=None, PYTHONHASHSEED=0)",
             "why": "same input -> same output"},
        ],
        "warnings": discovery.get("warnings", []) + [f"request error: {e['id']}: {e['error']}" for e in errors],
        "errors": errors,
        "skipped": [f["path"] for f in files if f["role"] in ("unreadable", "oversize", "binary", "other")],
        "limitations": [
            "complete-case regression drops rows with missing response/predictors (n_dropped_missing reported)",
            "no normality/variance-homogeneity tests before t/ANOVA; p-values are indicative",
            "no causal claims: correlations/group differences are statistical associations only",
            "SQLite is opened read-only and only SELECT/WITH statements are allowed",
        ],
        "generated_by": "run_analysis.py",
    })

    contract = case.get("output_contract") if isinstance(case, dict) else {}
    contract = contract if isinstance(contract, dict) else {}
    contract_fields = {str(k): contract_value(str(k), str(v), {"case_id": case_id}) for k, v in contract.items()}
    deliverables = {
        "analysis_plan.json": "分析计划：请求清单（id/type/dataset/参数）、字典与缺失码、口径说明",
        "generated/analysis.py": "生成的分析脚本（可执行、可复跑；内嵌 plan/lib 哈希）",
        "generated/lib/analysis_lib.py": "本次运行固定的分析核心库副本",
        "generated/lib/common.py": "解码/解析工具库副本",
        "generated/requirements.txt": "依赖声明（仅 Python 3 标准库）",
        "generated/README.md": "复跑命令与产物说明",
        "results/analysis_results.json": "逐请求结果（含 status/error），以及 errors/skipped 记录",
        "execution_log.json": "执行日志：命令、退出码、stdout/stderr、环境、代码哈希",
        "environment.json": "运行环境（Python 版本/平台/依赖/种子/确定性）",
        "verification.json": "独立重算验证：逐项检查、失败/跳过项",
        "schema.json": "数据字典解析 + 数据集/表结构、类型推断、缺失/重复统计",
        "sqlite_report.json": "SQLite 表结构与 CSV 快照交叉核对",
        "report.md": "分析报告（数据/结果/验证/限制 + SUMMARY_COUNTS 行）",
        "change_log.json": "决策、告警、错误、跳过、限制",
        "validation.json": "产物契约与一致性校验",
        "result.json": "case_id + output_contract 每个键 + summary + 产物路径",
    }
    all_files = sorted(p.relative_to(out_dir).as_posix() for p in out_dir.rglob("*") if p.is_file()
                       and p.name not in ("result.json", "validation.json"))
    summary = {
        "datasets": len(datasets), "databases": len(databases), "requests": results_doc.get("n_requests", 0),
        "ok": results_doc.get("n_ok", 0), "errors": results_doc.get("n_error", 0),
        "verification_status": verification.get("status"),
        "verification_checks": verification.get("n_checks", 0),
        "verification_failed": verification.get("failed", 0),
        "exit_code": proc.returncode,
        "plan_mode": plan_mode,
    }
    result = {
        "case_id": case_id,
        "status": "ok",
        "topic": "科研代码生成与执行：科研数据分析：给出结果，也保留计算依据",
        "summary": summary,
        "analysis_plan": "analysis_plan.json",
        "generated_code": "generated/analysis.py",
        "generated_lib": "generated/lib/analysis_lib.py",
        "results": "results/analysis_results.json",
        "execution_log": "execution_log.json",
        "environment": "environment.json",
        "verification": "verification.json",
        "schema": "schema.json",
        "sqlite_report": "sqlite_report.json",
        "report": "report.md",
        "change_log": "change_log.json",
        "validation": "validation.json",
        "output_contract": contract,
        "contract_fields": contract_fields,
        "deliverables": deliverables,
        "files": sorted(all_files + ["validation.json", "result.json"]),
        "sources": {"input_root": str(input_root), "case_json": "case.json", "task_md": "task.md",
                    "datasets": dataset_names, "databases": databases,
                    "dictionary_files": dictionary["sources"], "request_sources": req_sources},
        "uncertainty": [f"{e['id']}: {e['error']}" for e in errors][:20]
                       + [f"request interpreted as fallback overview: {r.get('id')} ({r.get('text', '')[:80]})"
                          for r in reqs if r.get("interpretation")],
        "limitations": [
            "missing values are excluded (complete-case); never treated as zero or imputed",
            "no normality/homogeneity checks before t/ANOVA; p-values indicative only",
            "no causal inference",
            "SQLite read-only; only SELECT/WITH allowed; binary tables are not parsed",
            "requests that fail are recorded in results/analysis_results.json.errors and in result.uncertainty",
        ],
        "skipped": [f["path"] for f in files if f["role"] in ("unreadable", "oversize", "binary", "other")],
    }
    for key, val in contract_fields.items():
        if key not in result:
            result[key] = val
    # status before artifact validation: ok only if every request ran without error
    result["status"] = "ok" if results_doc.get("n_error", 0) == 0 else "partial"
    write_json(out_dir / "result.json", result)

    if args.skip_verify:
        print(f"ANALYSIS done (verify skipped): requests={summary['requests']} ok={summary['ok']} errors={summary['errors']}")
        return 0
    val = VO.run_verify(out_dir, input_root)
    write_json(out_dir / "validation.json", val)
    final_status = "ok" if (val["status"] == "PASS" and results_doc.get("n_error", 0) == 0) else "partial"
    result["status"] = final_status
    result["validation_status"] = val["status"]
    write_json(out_dir / "result.json", result)
    print(f"ANALYSIS {val['status']}: datasets={summary['datasets']} requests={summary['requests']} "
          f"ok={summary['ok']} errors={summary['errors']} verification={summary['verification_status']} "
          f"checks={summary['verification_checks']} exit={proc.returncode}")
    for e in val["errors"][:20]:
        print("  ERR", e["code"], e["detail"])
    return 0 if val["status"] == "PASS" else 2


def math_close(a, b, rel=1e-6, abs_=1e-9):
    if a is None or b is None:
        return a is b
    return abs(a - b) <= max(abs_, rel * max(abs(a), abs(b)))


if __name__ == "__main__":
    raise SystemExit(main())
