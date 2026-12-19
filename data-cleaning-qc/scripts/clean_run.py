#!/usr/bin/env python3
"""Run the dictionary-driven cleaning pipeline on /input and assemble /app/output.

Usage:
  python3 clean_run.py --input /input --work /app/work --out /app/output
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from common import (decode_text, read_bytes, read_json, safe_stem, write_json, write_text)  # noqa: E402
import cleaning_lib as CL  # noqa: E402
import verify_outputs  # noqa: E402

MISSING_STATUSES = ["missing_blank", "missing_not_detected", "below_lod", "missing_sentinel",
                    "missing_declared", "missing_unparseable", "missing_rule"]
AUDIT_COLUMNS = ["table", "row_id", "field", "raw", "cleaned", "action", "rule", "detail", "flags",
                 "row_kept"]
MISSING_COLUMNS = ["table", "row_id", "field", "raw", "status", "note", "row_kept"]


def clean_tables(files, dictionary, rules_info):
    rules = rules_info["rules"]
    date_format = rules.get("date_format")
    out_tables = []
    all_issues = []
    audit_all, missing_all = [], []
    for f in files:
        if f.get("role") != "table" or f.get("text") is None:
            continue
        res = CL.clean_table(f, dictionary, rules, date_format=date_format)
        meta = res["meta"]
        kept, dropped_count, dedupe_log = CL.dedupe_rows(res["rows"], res["key_fields"] or rules.get("dedupe_key", []),
                                                         rules["keep_rule"], res["date_fields"],
                                                         f["path"], res["issues"])
        kept_ids = {r["row_id"] for r in kept}
        meta["rows_out"] = len(kept)
        meta["dropped"] = dropped_count
        meta["key_fields"] = res["key_fields"] or rules.get("dedupe_key", [])
        meta["field_types"] = res["field_types"]
        for a in res["audit"]:
            a["row_kept"] = "true" if a["row_id"] in kept_ids else "false"
        for m in res["missing"]:
            m["row_kept"] = "true" if m["row_id"] in kept_ids else "false"
        audit_all.extend(res["audit"])
        missing_all.extend(res["missing"])
        all_issues.extend(res["issues"])
        out_tables.append({"file": f, "clean": res, "kept": kept, "dedupe": dedupe_log, "meta": meta})
    return out_tables, all_issues, audit_all, missing_all


def write_cleaned_csv(path: Path, columns, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["row_id"] + columns + ["qc_flags", "source_row"])
        for r in rows:
            vals = [r["row_id"]] + [r["cells"].get(c, {}).get("cleaned", "") for c in columns]
            vals += [";".join(r.get("qc_flags", [])), str(r["source_row"])]
            w.writerow(vals)


def write_ledger_csv(path: Path, columns, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in columns})


def compute_report(out_tables, issues, audit_all, missing_all):
    tables = []
    tot = {"tables": 0, "rows_in": 0, "rows_out": 0, "rows_dropped": 0, "columns_total": 0,
           "cells_total": 0, "cells_missing": 0, "cells_audited": 0, "cells_converted": 0,
           "cells_flagged": 0, "dedupe_groups": 0, "dup_dropped": 0, "issues_total": 0}
    missing_by_status = {k: 0 for k in MISSING_STATUSES}
    missing_by_status["other"] = 0
    flag_counts = {}
    action_counts = {}
    converted_units = {}
    for t in out_tables:
        meta = t["meta"]
        cols = meta["columns_canonical"]
        kept = t["kept"]
        kept_ids = {r["row_id"] for r in kept}
        cells = len(cols) * len(kept)
        empties = sum(1 for r in kept for c in cols if r["cells"].get(c, {}).get("status") == "missing")
        flagged = sum(1 for r in kept if r.get("qc_flags"))
        t_missing = [m for m in missing_all if m["table"] == meta["name"] and m.get("row_kept") == "true"]
        t_audit = [a for a in audit_all if a["table"] == meta["name"] and a.get("row_kept") == "true"]
        t_conv = sum(1 for a in t_audit if a["action"] == "convert_unit")
        for m in t_missing:
            missing_by_status[m["status"] if m["status"] in missing_by_status else "other"] += 1
        for a in t_audit:
            action_counts[a["action"]] = action_counts.get(a["action"], 0) + 1
            if a["action"] == "convert_unit":
                converted_units[a["rule"]] = converted_units.get(a["rule"], 0) + 1
        for r in kept:
            for fl in r.get("qc_flags", []):
                flag_counts[fl] = flag_counts.get(fl, 0) + 1
        tot["tables"] += 1
        tot["rows_in"] += meta["rows_in"]
        tot["rows_out"] += len(kept)
        tot["rows_dropped"] += meta["dropped"]
        tot["columns_total"] += len(cols)
        tot["cells_total"] += cells
        tot["cells_missing"] += empties
        tot["cells_audited"] += len(t_audit)
        tot["cells_converted"] += t_conv
        tot["cells_flagged"] += flagged
        tot["dedupe_groups"] += len(t["dedupe"].get("groups", []))
        tot["dup_dropped"] += meta["dropped"]
        tables.append({"table": meta["name"], "clean_table": meta["clean_table"],
                       "rows_in": meta["rows_in"], "rows_out": len(kept), "rows_dropped": meta["dropped"],
                       "columns": len(cols), "cells": cells, "cells_missing": empties,
                       "missing_rate": round(empties / cells, 6) if cells else 0.0,
                       "cells_audited": len(t_audit), "cells_converted": t_conv,
                       "cells_flagged": flagged, "encoding": meta["encoding"],
                       "encoding_repaired": meta["encoding_repaired"],
                       "dedupe_groups": len(t["dedupe"].get("groups", [])),
                       "unmapped_columns": meta["unmapped_columns"],
                       "missing_columns": meta["missing_columns"]})
    by_code, by_sev = {}, {}
    for i in issues:
        by_code[i["code"]] = by_code.get(i["code"], 0) + 1
        by_sev[i["severity"]] = by_sev.get(i["severity"], 0) + 1
    tot["issues_total"] = len(issues)
    report = {
        "summary": tot,
        "missing_by_status": missing_by_status,
        "flag_counts": flag_counts,
        "action_counts": action_counts,
        "unit_conversions": converted_units,
        "issues_by_code": by_code,
        "issues_by_severity": by_sev,
        "tables": tables,
        "no_imputation": True,
        "consistency_rule": "every count in this report is recomputed from cleaned_tables/*.csv, "
                            "missing_ledger.csv and cell_audit.csv by verify_outputs.py",
    }
    return report


def qc_counts_line(report):
    s = report["summary"]
    m = report["missing_by_status"]
    return ("QC_COUNTS: " + "; ".join([
        f"tables={s['tables']}", f"rows_in={s['rows_in']}", f"rows_out={s['rows_out']}",
        f"rows_dropped={s['rows_dropped']}", f"columns_total={s['columns_total']}",
        f"cells_total={s['cells_total']}", f"cells_missing={s['cells_missing']}",
        f"cells_audited={s['cells_audited']}", f"cells_converted={s['cells_converted']}",
        f"cells_flagged={s['cells_flagged']}", f"dedupe_groups={s['dedupe_groups']}",
        f"dup_dropped={s['dup_dropped']}", f"issues_total={s['issues_total']}",
        f"missing_blank={m.get('missing_blank', 0)}",
        f"missing_not_detected={m.get('missing_not_detected', 0)}",
        f"below_lod={m.get('below_lod', 0)}", f"missing_sentinel={m.get('missing_sentinel', 0)}",
        f"missing_declared={m.get('missing_declared', 0)}",
        f"missing_unparseable={m.get('missing_unparseable', 0)}",
        f"missing_rule={m.get('missing_rule', 0)}",
    ]))


def build_quality_md(report, rules, dictionary, audit_all, dedupe_logs):
    s = report["summary"]
    L = []
    L.append("# 科研数据清洗质量报告（quality & QC report）")
    L.append("")
    L.append("- 清洗口径：字典驱动字段映射；缺失/未检出/低于检出限/哨兵值一律记为缺失并留痕，**不填补、不推断总体统计量**；"
             "单位按规则换算到规范单位（无因子时不换算并标注）；越界/不允许值默认标注（按规则可置缺失或盖帽）；"
             "重复按真实主键或整行内容判定，保留一条并记录依据。")
    L.append("")
    L.append("## 1. 总览")
    L.append("")
    L.append(f"- 表：{s['tables']}；行：输入 {s['rows_in']} → 输出 {s['rows_out']}（重复丢弃 {s['rows_dropped']}）；"
             f"列：{s['columns_total']}；单元格：{s['cells_total']}；缺失：{s['cells_missing']}"
             f"（缺失率 {round(s['cells_missing'] / s['cells_total'] * 100, 2) if s['cells_total'] else 0}%）")
    L.append(f"- 审计单元格（值被规范化/换算/标注）：{s['cells_audited']}（其中单位换算 {s['cells_converted']}）；"
             f"带 QC 标记的行：{s['cells_flagged']}；问题条目：{s['issues_total']}")
    L.append(f"- 重复：分组 {s['dedupe_groups']}，丢弃 {s['dup_dropped']}；保留规则 "
             f"`{rules['keep_rule']}`，主键由字典 primary_key / 规则 dedupe.key 推导")
    L.append("")
    L.append("## 2. 分表")
    L.append("")
    L.append("| 表 | 输入行 | 输出行 | 丢弃 | 列 | 缺失 | 缺失率 | 审计 | 换算 | 标记行 | 输入编码 | 编码修复 |")
    L.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|")
    for t in report["tables"]:
        L.append(f"| {t['table']} | {t['rows_in']} | {t['rows_out']} | {t['rows_dropped']} | {t['columns']} | "
                 f"{t['cells_missing']} | {t['missing_rate']} | {t['cells_audited']} | {t['cells_converted']} | "
                 f"{t['cells_flagged']} | {t['encoding']} | {'yes' if t['encoding_repaired'] else 'no'} |")
    L.append("")
    L.append("## 3. 缺失与异常（按语义分类，全部保留在 missing_ledger.csv / issues.json）")
    L.append("")
    L.append("| 缺失类型 | 数量 | 含义 |")
    L.append("|---|---:|---|")
    meanings = {
        "missing_blank": "空白或 NA/—/缺失 等空标记",
        "missing_not_detected": "未检出（ND / n.d. / 未检出）",
        "below_lod": "低于检出限（<LOD / BDL / <检出限）；数值低于 LOD 规则值也会标注",
        "missing_sentinel": "数值哨兵（-999 / -9999 等，来自字典/规则或默认哨兵表）",
        "missing_declared": "规则/字典显式声明的缺失码",
        "missing_unparseable": "格式无法解析（非数值/日期无法识别），原值保留在台账，未猜值",
        "missing_rule": "按 QC 规则置为缺失（如越界/不允许值设置为缺失）",
        "other": "其他",
    }
    for k, v in report["missing_by_status"].items():
        L.append(f"| {k} | {v} | {meanings.get(k, '')} |")
    L.append("")
    L.append("## 4. 单位换算与规范化")
    L.append("")
    if report["unit_conversions"]:
        for k, v in sorted(report["unit_conversions"].items()):
            L.append(f"- `{k}`：{v} 个单元格")
    else:
        L.append("- 本次没有发生单位换算（没有需要换算的字段，或没有可用的换算因子）。")
    L.append("")
    L.append("## 5. 重复记录处置")
    L.append("")
    for log in dedupe_logs:
        if not log.get("groups"):
            continue
        L.append(f"- 主键 `{', '.join(log.get('key_fields') or []) or '整行内容'}`，保留规则 `{log['keep_rule']}`：")
        for g in log["groups"]:
            k = g.get("key_values") or {}
            desc = ", ".join(f"{kk}={vv}" for kk, vv in k.items()) or "identical content"
            L.append(f"  - 组 {g['group']}（{desc}）：保留 `{g['kept']['row_id']}`（{g['resolution']}）；丢弃 "
                     + "、".join(f"`{d['row_id']}`" for d in g["dropped"])
                     + (f"；差异字段：{', '.join(g['differing_fields'])}" if g.get("differing_fields") else ""))
    L.append("")
    L.append("## 6. 规则与字典摘要")
    L.append("")
    L.append(f"- 字段：{len(dictionary.get('fields', {}))}（规范名 → 类型/单位/缺失码/范围/允许值）；"
             f"主键：{', '.join(dictionary.get('key_fields') or []) or '—'}")
    L.append(f"- 规范单位：{json.dumps(rules.get('canonical_units', {}), ensure_ascii=False)}")
    L.append(f"- 缺失码：{', '.join(rules.get('missing_codes', [])) or '—'}；数值哨兵：{', '.join(rules.get('sentinel_values', []))[:160]}")
    L.append(f"- QC 动作：越界 `{rules['on_violation'].get('range')}`、不允许值 `{rules['on_violation'].get('allowed')}`、"
             f"低于 LOD `{rules['on_violation'].get('lod')}`；不填补 = {rules.get('no_imputation')}")
    L.append("")
    L.append("## 7. 一致性与局限")
    L.append("")
    L.append("- 本报告所有计数由 `verify_outputs.py` 从 `cleaned_tables/*.csv`、`missing_ledger.csv`、"
             "`cell_audit.csv` 独立重算核对（见 `validation.json`）；报告与结果表数字一致。")
    L.append("- 未做的事：不填补缺失、不推断总体统计、不猜单位因子、不删除原始行（重复行保留在 `dedupe_log.json`）。")
    L.append("- 局限：损坏到无法解码的字节无法还原；无因子的单位不换算；日期日月顺序不明确时按规则/默认（日-月-年）解析并标注 `date_ambiguous`；"
             "字典未列出的列保留为规范名并标 `unmapped_column`。")
    L.append("")
    L.append(qc_counts_line(report))
    return "\n".join(L) + "\n"


def contract_value(key, desc, ctx):
    kl = key.lower()
    dl = (desc or "").lower()
    if kl in ("case_id", "id"):
        return ctx["case_id"]
    if "cleaned" in kl or "clean_table" in kl or "clean_data" in kl or "清洗后" in dl or "清洗表" in dl:
        return "cleaned_tables/"
    if "quality" in kl or "qc_report" in kl or "report" in kl or "报告" in dl or "质量" in dl:
        return "quality_report.md"
    if "missing" in kl or "缺失" in dl:
        return "missing_ledger.csv"
    if "dedup" in kl or "duplicate" in kl or "重复" in dl:
        return "dedupe_log.json"
    if "issue" in kl or "problem" in kl or "anomal" in kl or "异常" in dl or "问题" in dl:
        return "issues.json"
    if "dictionary" in kl or "codebook" in kl or "字典" in dl:
        return "dictionary_resolved.json"
    if "rule" in kl or "qc_rule" in kl or "规则" in dl:
        return "rules_applied.json"
    if "audit" in kl or "cell" in kl or "变更" in dl:
        return "cell_audit.csv"
    if "manifest" in kl or "tables" == kl or "清单" in dl:
        return "tables_manifest.json"
    if "log" in kl or "operation" in kl or "日志" in dl:
        return "operation_log.json"
    if "summary" in kl or "统计" in dl:
        return "result.json#summary"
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

    # load files (decode text)
    files = []
    for rec in discovery["files"]:
        f = dict(rec)
        f["_abs"] = str(input_root / f["path"])
        f["text"] = None
        f["decode"] = None
        if f.get("readable", True) and f.get("is_text", False):
            try:
                data = read_bytes(Path(f["_abs"]))
                info = decode_text(data)
                f["text"] = info["text"]
                f["decode"] = info
                f["encoding"] = info["encoding"]
                f["repaired"] = info["repaired"]
                f["lossy"] = info["lossy"]
            except OSError:
                f["readable"] = False
                f["role"] = "unreadable"
        files.append(f)
    by_role = {}
    for f in files:
        by_role.setdefault(f["role"], []).append(f)
    case = read_json(input_root / "case.json", default={}) or {}
    case_id = str(case.get("case_id") or case.get("id") or discovery.get("case_id", ""))

    dictionary = CL.parse_dictionary(by_role.get("dictionary", []))
    workorder_text = "\n".join(f.get("text") or "" for f in by_role.get("workorder", []) + by_role.get("task", []))
    for k in ("task_instruction", "instruction", "task", "objective", "notes", "requirements"):
        v = case.get(k) if isinstance(case, dict) else None
        if isinstance(v, str):
            workorder_text += "\n" + v
    rules_info = CL.parse_rules(by_role.get("rules", []), case, workorder_text, dictionary)
    rules = rules_info["rules"]

    out_tables, issues, audit_all, missing_all = clean_tables(
        [f for f in files if f.get("role") == "table" and f.get("text") is not None], dictionary, rules_info)

    # input inventory snapshot (hash of every input file, role/encoding, readable flags)
    inv_roles = {}
    for f in files:
        inv_roles[f["role"]] = inv_roles.get(f["role"], 0) + 1
    write_json(out_dir / "inventory.json", {
        "input_root": str(input_root), "n_files": len(files), "roles": inv_roles,
        "files": [{"path": f["path"], "role": f["role"], "size": f.get("size"),
                   "sha256": f.get("sha256"), "encoding": f.get("encoding"),
                   "encoding_repaired": f.get("repaired"), "lossy": f.get("lossy"),
                   "readable": f.get("readable", True), "is_text": f.get("is_text"),
                   "symlink": f.get("symlink"), "error": f.get("error")} for f in files],
        "unreadable": [f["path"] for f in files if f["role"] == "unreadable"],
        "binary": [f["path"] for f in files if f["role"] == "binary"],
        "oversize": [f["path"] for f in files if f["role"] == "oversize"],
        "warnings": discovery.get("warnings", []),
    })

    # write dictionaries / rules
    write_json(out_dir / "dictionary_resolved.json", {
        "fields": dictionary["fields"], "order": dictionary["order"],
        "aliases": dictionary["aliases"], "key_fields": dictionary["key_fields"],
        "missing_codes": dictionary["missing_codes"], "sources": dictionary["sources"],
        "warnings": dictionary["warnings"],
        "rules": {"field_name": "canonical snake_case; header aliases from synonyms/aliases",
                  "type": "number|date|string|bool inferred from dictionary or sampled values",
                  "missing": "missing codes recorded per field and merged into rules"},
    })
    applied_factors = {}
    for a in audit_all:
        if a.get("action") == "convert_unit":
            applied_factors[a.get("rule")] = applied_factors.get(a.get("rule"), 0) + 1
    write_json(out_dir / "rules_applied.json", {
        "rules": rules, "sources": sorted(set(rules_info["sources"])),
        "notes": rules_info["notes"] + dictionary["warnings"], "hints_from_workorder": rules_info["hints"],
        "applied": {"canonical_units": rules["canonical_units"],
                    "ranges": rules["ranges"], "allowed_values": rules["allowed_values"],
                    "lod": rules["lod"], "dedupe_key": rules["dedupe_key"],
                    "keep_rule": rules["keep_rule"], "on_violation": rules["on_violation"],
                    "unit_conversion_cells": applied_factors},
        "missing_policy": "missing values are recorded with a semantic subtype, left empty in the "
                          "cleaned table and never imputed",
    })

    # write cleaned tables + manifest
    ct_dir = out_dir / "cleaned_tables"
    if ct_dir.exists():
        for p in ct_dir.glob("*"):
            p.unlink()
    manifest_tables = []
    dedupe_all = []
    for t in out_tables:
        meta = t["meta"]
        cols = meta["columns_canonical"]
        fname = f"{safe_stem(meta['clean_table'])}.csv"
        write_cleaned_csv(ct_dir / fname, cols, t["kept"])
        t["dedupe"]["table"] = meta["name"]
        dedupe_all.append(t["dedupe"])
        manifest_tables.append({
            "name": meta["name"], "clean_table": f"cleaned_tables/{fname}",
            "sha256": meta["sha256"], "encoding": meta["encoding"],
            "encoding_repaired": meta["encoding_repaired"], "lossy_decode": meta["lossy"],
            "delimiter": meta["delimiter"], "rows_in": meta["rows_in"], "rows_out": meta["rows_out"],
            "rows_dropped": meta["dropped"], "columns_raw": meta["columns_raw"],
            "columns_canonical": cols, "unmapped_columns": meta["unmapped_columns"],
            "missing_columns": meta["missing_columns"], "field_types": meta["field_types"],
            "key_fields": meta["key_fields"], "column_map": [
                {"index": c["index"], "raw": c["raw"], "canonical": c["canonical"],
                 "mapped": c["mapped"], "header_unit": c["header_unit"]} for c in t["clean"]["columns"].values()],
            "column_map_order": [c["raw"] for c in t["clean"]["columns"].values()],
            "qc_flag_counts": {fl: sum(1 for r in t["kept"] if fl in r.get("qc_flags", []))
                               for fl in sorted({fl for r in t["kept"] for fl in r.get("qc_flags", [])})},
            "empty_rows_skipped": meta["empty_rows_skipped"],
        })
    write_json(out_dir / "tables_manifest.json", {
        "tables": manifest_tables,
        "n_tables": len(manifest_tables),
        "note": "cleaned_tables/*.csv carry row_id + canonical columns + qc_flags + source_row; "
                "source_row is the 0-based row index in the input csv.reader stream (header = 0)",
    })

    # ledgers
    write_ledger_csv(out_dir / "cell_audit.csv", AUDIT_COLUMNS, audit_all)
    write_ledger_csv(out_dir / "missing_ledger.csv", MISSING_COLUMNS, missing_all)
    write_json(out_dir / "dedupe_log.json", {"tables": dedupe_all,
                                             "policy": rules["keep_rule"],
                                             "dropped_total": sum(d["dropped_total"] for d in dedupe_all)})

    # issues
    for f in files:
        if f.get("role") in ("dictionary", "rules", "workorder", "case", "task"):
            if f.get("repaired"):
                issues.append({"level": "file", "code": "mojibake_repaired", "severity": "info",
                               "table": f["path"], "detail": (f.get("decode") or {}).get("reason", "")})
            if f.get("lossy"):
                issues.append({"level": "file", "code": "lossy_decode", "severity": "warning",
                               "table": f["path"], "detail": (f.get("decode") or {}).get("reason", "")})
        if f["role"] in ("unreadable", "oversize", "binary"):
            issues.append({"level": "file", "code": f"skipped_{f['role']}", "severity": "warning",
                           "table": f["path"], "detail": f.get("error") or f.get("binary_reason") or f["role"]})
    for w in dictionary["warnings"] + rules_info["notes"]:
        issues.append({"level": "global", "code": "config_warning", "severity": "warning",
                       "table": "dictionary/rules", "detail": w})
    for i, it in enumerate(issues, start=1):
        it["id"] = f"ISS-{i:04d}"
    by_code, by_sev = {}, {}
    for it in issues:
        by_code[it["code"]] = by_code.get(it["code"], 0) + 1
        by_sev[it["severity"]] = by_sev.get(it["severity"], 0) + 1
    write_json(out_dir / "issues.json", {"issues": issues, "by_code": by_code,
                                         "by_severity": by_sev, "total": len(issues),
                                         "note": "cell-level warnings are also in cell_audit.csv / "
                                                 "missing_ledger.csv; every issue keeps the raw value and the rule"})

    # report
    report = compute_report(out_tables, issues, audit_all, missing_all)
    write_json(out_dir / "quality_report.json", report)
    write_text(out_dir / "quality_report.md",
               build_quality_md(report, rules, dictionary, audit_all, dedupe_all))

    # operation log
    ops = [
        {"seq": 1, "op": "discover", "detail": f"{len(files)} input files classified",
         "outputs": ["work/discovery.json"]},
        {"seq": 2, "op": "parse_dictionary", "detail": f"{len(dictionary['fields'])} fields",
         "outputs": ["dictionary_resolved.json"]},
        {"seq": 3, "op": "parse_rules", "detail": f"rules from {len(rules_info['sources'])} sources; "
                                                  f"no_imputation={rules['no_imputation']}",
         "outputs": ["rules_applied.json"]},
    ]
    seq = 4
    for t in out_tables:
        meta = t["meta"]
        ops.append({"seq": seq, "op": "clean_table", "table": meta["name"],
                    "detail": f"encoding={meta['encoding']} repaired={meta['encoding_repaired']} "
                              f"delimiter={meta['delimiter']!r} rows_in={meta['rows_in']} rows_out={meta['rows_out']}",
                    "outputs": [f"cleaned_tables/{safe_stem(meta['clean_table'])}.csv"]})
        seq += 1
        if t["dedupe"].get("groups"):
            ops.append({"seq": seq, "op": "dedupe", "table": meta["name"],
                        "detail": f"groups={len(t['dedupe']['groups'])} dropped={meta['dropped']} "
                                  f"key={t['dedupe']['key_fields']} keep={rules['keep_rule']}",
                        "outputs": ["dedupe_log.json"]})
            seq += 1
    ops.append({"seq": seq, "op": "assemble", "detail": f"tables={report['summary']['tables']} "
               f"rows={report['summary']['rows_out']} issues={len(issues)}",
               "outputs": ["quality_report.md", "quality_report.json", "issues.json",
                           "missing_ledger.csv", "cell_audit.csv", "result.json"]})
    write_json(out_dir / "operation_log.json", {"operations": ops, "n_operations": len(ops),
                                                "deterministic": True,
                                                "policy": "no wall-clock timestamps; same input => same outputs"})

    # change log
    write_json(out_dir / "change_log.json", {
        "case_id": case_id,
        "decisions": [
            {"what": "imputation", "choice": "none", "why": "workorder/dictionary policy: missing and invalid values are recorded, never filled or inferred"},
            {"what": "encoding", "choice": "decode utf-8/utf-8-sig/gb18030/big5/cp1252 and repair latin1->utf8 mojibake; output UTF-8",
             "why": "storage/encoding faults are injected; decoding choice is logged per file"},
            {"what": "headers", "choice": "map to canonical dictionary names via synonyms/aliases; keep unmapped columns as normalized names",
             "why": "never drop a column silently"},
            {"what": "units", "choice": "convert to canonical unit only when a factor is known (rule factor or unit table); otherwise flag and keep source unit value",
             "why": "wrong conversion is worse than a visible flag"},
            {"what": "QC violations", "choice": rules["on_violation"],
             "why": "rule action from dictionary/rules; default flag and keep"},
            {"what": "dedupe", "choice": f"key={rules['dedupe_key'] or 'dictionary primary_key/整行内容'}, keep={rules['keep_rule']}",
             "why": "keep one row with a recorded reason, keep the rest in dedupe_log.json"},
            {"what": "missing semantics", "choice": "blank / not_detected / below_lod / sentinel / declared / unparseable / rule",
             "why": "'not detected' and 'zero' are different; each subtype is counted"},
        ],
        "warnings": dictionary["warnings"] + rules_info["notes"] + discovery.get("warnings", []),
        "skipped": [f["path"] for f in files if f["role"] in ("unreadable", "oversize", "binary", "other")],
        "limitations": [
            "binary spreadsheets are not parsed by the standard-library pipeline (recorded as skipped)",
            "units without a known conversion factor are flagged, not converted",
            "ambiguous day/month dates are resolved by rules or default day-first and flagged",
            "QC default action is flag-and-keep unless the rules say otherwise",
        ],
        "unresolved": [i["code"] + ":" + str(i.get("table", "")) for i in issues
                       if i.get("severity") == "error"][:20],
        "generated_by": "clean_run.py",
    })

    # result.json
    files_changed = sorted(p.relative_to(out_dir).as_posix() for p in out_dir.rglob("*")
                           if p.is_file() and p.name not in ("result.json", "validation.json"))
    contract = case.get("output_contract") if isinstance(case, dict) else {}
    contract = contract if isinstance(contract, dict) else {}
    ctx = {"case_id": case_id}
    contract_fields = {str(k): contract_value(str(k), str(v), ctx) for k, v in contract.items()}
    deliverables = {
        "cleaned_tables/": "每张输入表一份 UTF-8 清洗后 CSV（row_id + 规范列 + qc_flags + source_row）",
        "tables_manifest.json": "输入表→清洗表、编码/分隔符/行列数/列映射/字段类型/主键/QC 标记统计",
        "dictionary_resolved.json": "解析后的数据字典（字段、类型、单位、缺失码、范围、允许值、别名、主键）",
        "rules_applied.json": "解析并应用的指标级单位/QC 规则、来源与决策",
        "issues.json": "问题清单（文件级/单元格级/行级），含原始值、规则与严重度",
        "missing_ledger.csv": "每个缺失单元格：表、行、字段、原始值、缺失语义、说明（不填补）",
        "cell_audit.csv": "每个被规范化/换算/标注/置缺失的单元格：原值→清洗值、动作、规则、标记",
        "dedupe_log.json": "重复组：主键值、保留行、丢弃行、原因、差异字段",
        "quality_report.md": "给人看的质量报告（含 QC_COUNTS 行）",
        "quality_report.json": "机器可读质量报告（与结果表一致）",
        "operation_log.json": "处理步骤日志",
        "change_log.json": "决策、告警、跳过、未解决项、局限",
        "validation.json": "独立复核结果",
        "result.json": "case_id + output_contract 每个键 + summary + 产物路径",
    }
    summary_keys = ["tables", "rows_in", "rows_out", "rows_dropped", "columns_total", "cells_total",
                    "cells_missing", "cells_audited", "cells_converted", "cells_flagged",
                    "dedupe_groups", "dup_dropped", "issues_total"]
    result = {
        "case_id": case_id,
        "status": "ok",
        "topic": "科研数据清洗与处理：给出结果，也保留计算依据",
        "summary": {k: report["summary"][k] for k in summary_keys},
        "missing_by_status": report["missing_by_status"],
        "no_imputation": True,
        "tables": "tables_manifest.json",
        "cleaned_tables": "cleaned_tables/",
        "dictionary": "dictionary_resolved.json",
        "rules": "rules_applied.json",
        "issues": "issues.json",
        "missing_ledger": "missing_ledger.csv",
        "cell_audit": "cell_audit.csv",
        "dedupe_log": "dedupe_log.json",
        "quality_report": "quality_report.md",
        "quality_report_json": "quality_report.json",
        "operation_log": "operation_log.json",
        "change_log": "change_log.json",
        "validation": "validation.json",
        "output_contract": contract,
        "contract_fields": contract_fields,
        "deliverables": deliverables,
        "files": sorted(files_changed + ["validation.json", "result.json"]),
        "sources": {"input_root": str(input_root), "case_json": "case.json", "task_md": "task.md",
                    "dictionary_files": dictionary["sources"], "rules_files": rules_info["sources"],
                    "tables": [t["meta"]["name"] for t in out_tables]},
        "uncertainty": [f"unmapped column: {c}" for t in out_tables for c in t["meta"]["unmapped_columns"]][:10]
                       + [f"unmapped column kept: {c}" for t in out_tables for c in t["meta"]["unmapped_columns"]][:0]
                       + [f"missing required column: {c}" for t in out_tables for c in t["meta"]["missing_columns"]][:10]
                       + [f"unit_incompatible: {a['table']}:{a['row_id']}:{a['field']}" for a in audit_all
                          if a["action"] == "flag_unit_incompatible"][:10],
        "limitations": [
            "no imputation and no population inference: missing cells stay empty and are counted by subtype",
            "units are converted only when a factor is known; otherwise the value is flagged and kept in its source unit",
            "binary spreadsheets are not parsed (standard-library pipeline); they are recorded as skipped",
            "QC default action is flag-and-keep unless rules specify set_missing/cap/drop",
            "cleaned tables exclude duplicate rows that were dropped; dropped rows remain in dedupe_log.json and ledgers",
        ],
        "skipped": [f["path"] for f in files if f["role"] in ("unreadable", "oversize", "binary", "other")],
    }
    result["inventory"] = "inventory.json"
    for key, val in contract_fields.items():
        if key not in result:
            result[key] = val
    write_json(out_dir / "result.json", result)

    if args.skip_verify:
        print(f"CLEAN done (verify skipped): tables={report['summary']['tables']} rows={report['summary']['rows_out']}")
        return 0
    val = verify_outputs.run_verify(out_dir, input_root)
    write_json(out_dir / "validation.json", val)
    result["status"] = "ok" if val["status"] == "PASS" else "partial"
    result["validation_status"] = val["status"]
    write_json(out_dir / "result.json", result)
    print(f"CLEAN {val['status']}: tables={report['summary']['tables']} rows_in={report['summary']['rows_in']} "
          f"rows_out={report['summary']['rows_out']} dropped={report['summary']['rows_dropped']} "
          f"missing={report['summary']['cells_missing']} converted={report['summary']['cells_converted']} "
          f"issues={report['summary']['issues_total']}")
    for e in val["errors"][:20]:
        print("  ERR", e["code"], e["detail"])
    return 0 if val["status"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
