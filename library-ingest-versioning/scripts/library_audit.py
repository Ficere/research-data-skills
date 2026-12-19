#!/usr/bin/env python3
"""Research library audit / repair / versioning / retrieval handover.

Reads /input, writes the full evidence bundle under /app/output:
  inventory.json, manifest.csv, duplicates.json, aliases.json, version_chains.json,
  metadata.json, search_answers.json, index.json, recovery_plan.json,
  operation_log.json, library/ (text-only copies of the input files), audit_report.md,
  validation.json, change_log.json, result.json

Usage:
  python3 library_audit.py --input /input --work /app/work --out /app/output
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
from common import (decode_bytes, read_json, rel_posix, safe_stem, sha256_bytes, sha256_file,
                    write_json, write_text)  # noqa: E402
import librarylib as LL  # noqa: E402
import verify_outputs  # noqa: E402

REQUIRED_OUT = ["result.json", "inventory.json", "manifest.csv", "duplicates.json", "aliases.json",
                "version_chains.json", "metadata.json", "search_answers.json", "index.json",
                "operation_log.json", "recovery_plan.json", "audit_report.md", "change_log.json",
                "validation.json"]


def safe_name(name: str) -> str:
    name = name.replace("/", "_").replace("\\", "_").replace("\x00", "")
    base = name.strip() or "file"
    if len(base) > 120:
        stem, ext = os.path.splitext(base)
        base = stem[:110] + ext[:9]
    return base


def write_manifest(path: Path, rows, fieldnames):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def organize(analysis, input_root: Path, out_dir: Path):
    files = analysis["files"]
    by_id = {f["id"]: f for f in files}
    families = analysis["families"]
    targets = {}
    for fam in families:
        versions = fam["versions"]
        for vi, v in enumerate(versions):
            last = vi == len(versions) - 1
            for iid, alias in [(v["item_id"], None)] + [(a["item_id"], a) for a in v["aliases"]]:
                name = safe_name(by_id[iid]["name"])
                if last and alias is None:
                    rel = f"library/current/{name}"
                elif alias is not None:
                    rel = f"library/aliases/{fam['family_key']}/{name}"
                else:
                    rel = f"library/superseded/{fam['family_key']}/{name}"
                targets[iid] = rel
    for f in files:
        if f["id"] not in targets:
            targets[f["id"]] = f"library/_admin/{f['role']}/{safe_name(f['name'])}"

    ops = []
    seq = 0
    used = {}
    lib_root = out_dir / "library"
    for f in files:
        rel_target = targets.get(f["id"])
        if not rel_target:
            continue
        if not f.get("readable", True) or not f.get("sha256"):
            seq += 1
            ops.append({"seq": seq, "op": "copy", "source": f["path"], "target": rel_target,
                        "role": f["role"], "sha256_source": f.get("sha256"),
                        "sha256_target": None, "bytes": f.get("size") or 0,
                        "status": "skipped", "note": "source unreadable; recorded, not copied"})
            continue
        conflict = False
        if rel_target in used and used[rel_target] != f["sha256"]:
            stem, ext = os.path.splitext(rel_target)
            n = 2
            while f"{stem}__{n}{ext}" in used and used[f"{stem}__{n}{ext}"] != f["sha256"]:
                n += 1
            rel_target = f"{stem}__{n}{ext}"
            conflict = True
        used[rel_target] = f["sha256"]
        dst = out_dir / rel_target
        dst.parent.mkdir(parents=True, exist_ok=True)
        src = input_root / f["path"]
        try:
            data = src.read_bytes()
            dst.write_bytes(data)
            sha_after = sha256_bytes(data)
            status = "ok" if sha_after == f["sha256"] else "hash_mismatch"
            note = "conflict renamed (never overwrite)" if conflict else ""
            if status != "ok":
                note = "copy hash differs from inventory sha"
        except OSError as exc:
            sha_after = None
            status = "failed"
            note = f"copy failed: {exc.__class__.__name__}"
        seq += 1
        ops.append({"seq": seq, "op": "copy", "source": f["path"], "target": rel_target,
                    "role": f["role"], "sha256_source": f["sha256"], "sha256_target": sha_after,
                    "bytes": len(data) if sha_after else 0, "status": status, "note": note})
    return ops, targets


MANIFEST_NAMES = re.compile(r"(manifest|index|catalog|catalogue|inventory)", re.I)


def plan_recovery(analysis, input_root: Path, out_dir: Path, ops, ops_requested: bool):
    files = analysis["files"]
    lib_items = analysis["lib_items"]
    by_path = {f["path"]: f for f in files}
    by_name = {}
    for it in lib_items:
        by_name.setdefault(it["name"].lower(), []).append(it)
    by_sha = {}
    for it in lib_items:
        by_sha.setdefault(it["sha256"], []).append(it)

    missing = []
    recovered = []
    needs_review = []

    # 1) metadata rows referencing files that are absent
    for rec in analysis["metadata"].get("unmatched_records", []):
        raw = rec.get("raw", {})
        ref = ""
        for k, v in raw.items():
            if LL.norm_field(k) == "path":
                ref = str(v)
                break
        cand = None
        if ref:
            stem = Path(ref).stem.lower()
            key = LL.family_key_for_name(stem)
            for it in lib_items:
                if LL.family_key_for_name(Path(it["name"]).stem) == key:
                    cand = it
                    break
            if cand is None and stem in by_name:
                cand = by_name[stem][0]
            ent = {"ref": ref, "source": rec.get("source"), "status": "candidate_found" if cand else "unresolved",
                   "candidate": cand["path"] if cand else None,
                   "candidate_sha256": cand["sha256"] if cand else None}
        else:
            ent = {"ref": ref, "source": rec.get("source"), "status": "no_reference",
                   "candidate": None, "candidate_sha256": None}
        (missing if ent["status"] != "candidate_found" else needs_review).append(ent)

    # 2) manifest-like inputs that list expected files
    for f in files:
        if f.get("text") is None:
            continue
        if not (f["role"] == "recovery" or MANIFEST_NAMES.search(Path(f["name"]).stem)):
            continue
        if f["path"] in ("case.json", "task.md"):
            continue
        entries = []
        if f["ext"] == ".csv":
            header, rows = LL.parse_table(f["text"])
            for i, row in enumerate(rows):
                p = LL.cell(row, ["path", "file", "filename", "路径", "文件"])
                sha = LL.cell(row, ["sha256", "hash", "sha", "校验"])
                if p:
                    entries.append((p, sha, f"{f['path']}#row{i + 1}"))
        elif f["ext"] == ".json":
            try:
                obj = json.loads(f["text"])
            except Exception:
                obj = None
            lst = obj if isinstance(obj, list) else None
            if isinstance(obj, dict):
                for k in ("files", "entries", "items", "manifest", "records"):
                    if isinstance(obj.get(k), list):
                        lst = obj[k]
                        break
            for i, d in enumerate(lst or []):
                if isinstance(d, dict):
                    p = LL.cell(d, ["path", "file", "filename", "路径", "文件"])
                    sha = LL.cell(d, ["sha256", "hash", "sha"])
                    if p:
                        entries.append((p, sha, f"{f['path']}#[{i}]"))
        for ref, sha, src in entries:
            if ref in by_path:
                continue
            cand = None
            basis = None
            if sha and sha in by_sha and len(by_sha[sha]) == 1:
                cand = by_sha[sha][0]
                basis = "sha256_match"
            elif Path(ref).name.lower() in by_name and len(by_name[Path(ref).name.lower()]) == 1:
                cand = by_name[Path(ref).name.lower()][0]
                basis = "basename_match"
            ent = {"ref": ref, "source": src, "expected_sha256": sha or None,
                   "status": "recoverable" if cand else "unresolved",
                   "candidate": cand["path"] if cand else None,
                   "candidate_sha256": cand["sha256"] if cand else None,
                   "basis": basis}
            if cand:
                recovered.append(ent) if ops_requested else needs_review.append(ent)
            else:
                missing.append(ent)

    zero = [f["path"] for f in files if f.get("size") == 0]
    for p in zero:
        needs_review.append({"ref": p, "source": "inventory", "status": "zero_byte_file",
                             "candidate": None, "candidate_sha256": None,
                             "note": "empty file; flagged for human review, not dropped"})

    if ops_requested:
        seq = max([o["seq"] for o in ops], default=0)
        for ent in recovered:
            if ent.get("status") != "recoverable" or not ent.get("candidate"):
                continue
            src_rel = ent["candidate"]
            rel_target = "library/recovered/" + ent["ref"].replace("\\", "/").lstrip("/")
            if ".." in rel_target.split("/"):
                rel_target = "library/recovered/" + safe_name(Path(ent["ref"]).name)
            dst = out_dir / rel_target
            dst.parent.mkdir(parents=True, exist_ok=True)
            data = (input_root / src_rel).read_bytes()
            dst.write_bytes(data)
            sha_after = sha256_bytes(data)
            seq += 1
            ops.append({"seq": seq, "op": "recover", "source": src_rel, "target": rel_target,
                        "role": "recovered", "sha256_source": by_path[src_rel]["sha256"],
                        "sha256_target": sha_after, "bytes": len(data),
                        "status": "ok" if sha_after == by_path[src_rel]["sha256"] else "hash_mismatch",
                        "note": f"recovered {ent['ref']} via {ent.get('basis')} ({ent.get('source')})"})
            ent["status"] = "recovered"
            ent["target"] = rel_target
    plan = {
        "recover_requested": bool(ops_requested),
        "missing_references": missing,
        "recovered": recovered,
        "needs_review": needs_review,
        "zero_byte_files": zero,
        "policy": "only content-identical (sha256) or uniquely-named candidates are recovered; "
                  "missing references without a candidate stay in missing_references and are never fabricated; "
                  "nothing is deleted, conflicting targets are renamed, every action is logged",
    }
    return plan


def contract_value(key: str, desc: str, ctx: dict):
    kl = key.lower()
    dl = (desc or "").lower()
    if kl in ("case_id", "id"):
        return ctx["case_id"]
    if "metadata" in kl or "元数据" in dl:
        return "metadata.json"
    if "duplicate" in kl or "dedup" in kl or "重复" in dl:
        return "duplicates.json"
    if "alias" in kl or "别名" in dl:
        return "aliases.json"
    if "version" in kl or "版本" in dl or "链" in dl:
        return "version_chains.json"
    if any(w in kl for w in ("answer", "search", "question", "query", "qa")) or \
            any(w in dl for w in ("answer", "search", "question", "检索", "问答")):
        return "search_answers.json"
    if "index" in kl or "索引" in dl:
        return "index.json"
    if any(w in kl for w in ("log", "operation", "action", "history")) or "日志" in dl:
        return "operation_log.json"
    if "recover" in kl or "恢复" in dl or "修复" in dl:
        return "recovery_plan.json"
    if any(w in kl for w in ("report", "audit")) or "报告" in dl:
        return "audit_report.md"
    if any(w in kl for w in ("library", "archive", "directory", "tree")) or "目录" in dl or "归档" in dl:
        return "library/"
    if "change" in kl or "变更" in dl:
        return "change_log.json"
    if "inventory" in kl or "盘点" in dl:
        return "inventory.json"
    if any(w in kl for w in ("manifest", "catalog", "catalogue", "file_list", "filelist")) or \
            "清单" in dl:
        return "manifest.csv"
    return {"note": "no direct artifact mapping; see deliverables", "contract_description": desc}


def build_audit_report(analysis, ops, lib_files, recovery_plan, validation):
    s = analysis["summary"]["counts"]
    by_id = {f["id"]: f for f in analysis["files"]}
    L = []
    L.append("# 资料库审计与交接报告（audit / handover report）")
    L.append("")
    L.append(f"- case_id：`{analysis['case'].get('case_id', '')}`")
    L.append(f"- 输入根：`{analysis['discovery'].get('input_root', '')}`；共 {s['files_total']} 个文件"
             f"（资料项 {s['documents']}，文本 {s['text_documents']}，二进制 {s['binary_documents']}）")
    L.append("- 判断口径：重复按内容 sha256 / 文本相似度判断，版本按管理版本说明 > 版本号/日期标记 > 修改时间 > 内容相似度排序；"
             "元数据逐字段带出处；检索答案逐条给可回查的原文片段；未完成/未找到如实列出。")
    L.append("")
    L.append("## 1. 盘点与角色")
    L.append("")
    L.append("| 角色 | 文件数 |")
    L.append("|---|---:|")
    for k, v in sorted(analysis["discovery"].get("counts", {}).items()):
        L.append(f"| {k} | {v} |")
    if s["skipped_files"]:
        L.append("")
        L.append(f"跳过/不可读/超大：{s['skipped_files']} 个（见 inventory.json 的 unreadable/oversize/binary）。")
    L.append("")
    L.append("## 2. 重复与别名（按内容，不按文件名）")
    L.append("")
    L.append(f"- 完全相同（sha256）组：{s['exact_duplicate_groups']}；近似重复组（5-token shingle Jaccard ≥ 0.75）：{s['near_duplicate_groups']}；"
             f"别名条目：{s['alias_entries']}")
    for g in analysis["duplicates"]["exact_groups"][:10]:
        L.append(f"  - sha256 `{g['sha256'][:12]}…`（{g['size']} B）：" + "、".join(g["paths"])
                 + f"；保留 `{g['canonical_path']}`")
    for g in analysis["duplicates"]["near_groups"][:10]:
        L.append(f"  - 近似组（sim={g['max_similarity']}）：" + "、".join(g["paths"]))
    L.append("")
    L.append("## 3. 版本链")
    L.append("")
    L.append(f"- 家族数：{s['families']}；含多版本的链条：{s['families_with_versions']}；当前版本 {s['current_documents']} 个，"
             f"被替代版本 {s['superseded_documents']} 个")
    for ch in analysis["version_chains"]["chains"]:
        if ch["n_versions"] > 1:
            L.append(f"- `{ch['family']}`（{ch['n_versions']} 版，依据 {', '.join(ch['basis'])}）："
                     + " → ".join(f"`{v['path']}`" for v in ch["versions"])
                     + f"；当前 `{ch['current_path']}`")
    L.append("")
    L.append("## 4. 元数据")
    L.append("")
    L.append(f"- 元数据表记录：{s['metadata_table_records']}；覆盖资料项：{s['metadata_records']}；"
             f"字段冲突：{s['metadata_conflicts']}；未匹配记录：{s['unmatched_metadata_records']}")
    L.append("- 每字段值为 `{value, source, confidence, kind}`：元数据表（high）> 正文题头/DOI（medium）> 标题/文件名（low）。")
    for c in analysis["metadata"]["conflicts"][:8]:
        L.append(f"  - 冲突 {c['path']} `{c['field']}`：{c['values'][0]['value']!r} ({c['values'][0]['source']}) "
                 f"vs {c['values'][1]['value']!r} ({c['values'][1]['source']}) → 取前者（{c['rule']}）")
    L.append("")
    L.append("## 5. 检索与问答")
    L.append("")
    L.append(f"- 问题数：{s['questions']}（有依据 {s['answers_found']}，未找到 {s['answers_not_found']}）；"
             "每个答案给出 intent、可回查证据（文件+行号+原文）、置信度与限制。")
    for a in analysis["answers"][:12]:
        first = (a["answer"] or "").replace("\n", " ")
        L.append(f"- `{a['qid']}` [{a['intent']}] {first[:160]}{'…' if len(first) > 160 else ''} "
                 f"（found={str(a['found']).lower()}, confidence={a['confidence']}）")
    L.append("")
    L.append("## 6. 索引、归档与操作记录")
    L.append("")
    L.append(f"- 输出归档 `library/`：{len(lib_files)} 个文件（current / superseded / aliases / _admin / recovered）；"
             f"操作 {len(ops)} 条，全部记录前后 sha256，不覆盖同名不同内容的文件（改名为 `__N`）。")
    L.append(f"- 索引 `index.json`：{len(analysis['index']['documents'])} 篇文档，token→文档 postings。")
    L.append(f"- 恢复计划：missing={len(recovery_plan['missing_references'])}，"
             f"recovered={sum(1 for x in recovery_plan['recovered'] if x.get('status') == 'recovered')}，"
             f"needs_review={len(recovery_plan['needs_review'])}，zero_byte={len(recovery_plan['zero_byte_files'])}")
    L.append("")
    L.append("## 7. 校验与限制")
    L.append("")
    L.append(f"- 自检：{validation.get('status')}（{validation.get('checks', 0)} 项检查，失败 {validation.get('failed', 0)}）；"
             "详见 validation.json。")
    L.append("- 未做的事：不修改 /input 原文件；不臆造缺失字段/文件；不把未找到的检索问题写成有依据；"
             "二进制文件仅做哈希/重复/版本（按字节与文件名、mtime），不做正文解析。")
    L.append("")
    counts_line = {
        "files_total": s["files_total"], "documents": s["documents"],
        "exact_duplicate_groups": s["exact_duplicate_groups"],
        "near_duplicate_groups": s["near_duplicate_groups"], "families": s["families"],
        "version_chains": s["families_with_versions"], "metadata_records": s["metadata_records"],
        "questions": s["questions"], "answers_found": s["answers_found"],
        "library_files": len(lib_files), "operations": len(ops),
    }
    L.append("COUNTS: " + "; ".join(f"{k}={v}" for k, v in counts_line.items()))
    return "\n".join(L) + "\n"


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

    disc_path = work / "discovery.json"
    if not disc_path.exists():
        subprocess.run([sys.executable, str(HERE / "discover.py"), "--input", str(input_root),
                        "--work", str(work)], check=True)
    discovery = read_json(disc_path, default=None)
    if discovery is None:
        print("ERROR: discovery.json missing or invalid", file=sys.stderr)
        return 2

    analysis = LL.analyze(input_root, discovery, work)
    case = analysis["case"]
    case_id = str(case.get("case_id") or case.get("id") or "")
    summary = analysis["summary"]["counts"]

    # workorder / case operations
    wo_text = "\n".join(f["text"] for f in analysis["files"]
                        if f["role"] in ("workorder", "task") and f.get("text"))
    ops_flags = LL.determine_ops(case, wo_text)

    # ---- write core artifacts
    write_json(out_dir / "inventory.json", analysis["inventory"])
    write_manifest(out_dir / "manifest.csv", analysis["manifest_rows"],
                   ["id", "path", "role", "size", "sha256", "mtime", "is_text", "family", "version",
                    "of_versions", "is_current", "duplicate_of", "title", "authors", "year", "doi",
                    "metadata_sources"])
    write_json(out_dir / "duplicates.json", analysis["duplicates"])
    write_json(out_dir / "aliases.json", analysis["aliases"])
    write_json(out_dir / "version_chains.json", analysis["version_chains"])
    write_json(out_dir / "families.json", analysis["family_doc"])
    md = analysis["metadata"]
    write_json(out_dir / "metadata.json", {
        "records": md["records"], "conflicts": md["conflicts"],
        "unmatched_records": md["unmatched_records"], "schema_fields": md["schema_fields"],
        "metadata_files": md["metadata_files"], "warnings": md["warnings"],
        "table_records": md["table_records"],
        "rules": {
            "field_value": "value + source + confidence + kind; never guessed without provenance",
            "precedence": "metadata_table(high) > in_document_header(medium) > first_heading/filename(low)",
            "conflict": "metadata table wins; both values kept in conflicts[] with sources",
            "missing": "absent fields are listed in missing_fields, not invented",
        },
    })
    write_json(out_dir / "search_answers.json", {
        "n_questions": len(analysis["answers"]),
        "question_files": [f["path"] for f in analysis["files"] if f["role"] == "questions"],
        "answers": analysis["answers"],
        "method": "intent routing (version/duplicate/metadata/count/files/search) + tf-idf passage "
                  "window search; every passage is a verbatim substring with file+line range; "
                  "no supporting passage => found=false, empty evidence, no guess",
        "idf_note": "idf = ln(1 + N/(1+df)); score = sum idf*(1+ln tf); 1-3 line windows",
    })
    write_json(out_dir / "index.json", analysis["index"])

    # ---- organize library + recovery
    ops, targets = organize(analysis, input_root, out_dir)
    recovery_plan = plan_recovery(analysis, input_root, out_dir, ops, ops_flags.get("recover", False))
    write_json(out_dir / "recovery_plan.json", recovery_plan)
    write_json(out_dir / "operation_log.json", {
        "n_operations": len(ops),
        "operations": ops,
        "policy": {
            "source_untouched": "input files are only read; all writes go to the output tree",
            "conflict": "same target name with different content is renamed __N and logged; never overwritten",
            "hash": "sha256_source (inventory) vs sha256_target (copy) recorded for every copy",
            "copy_scope": "every input file is accounted for: copied, skipped (unreadable) with reason",
        },
    })
    lib_files = sorted(p.relative_to(out_dir).as_posix() for p in (out_dir / "library").rglob("*")
                       if p.is_file()) if (out_dir / "library").exists() else []
    summary["library_files"] = len(lib_files)
    summary["operations"] = len(ops)
    summary["recovered"] = sum(1 for o in ops if o["op"] == "recover" and o["status"] == "ok")

    # ---- change log
    write_json(out_dir / "change_log.json", {
        "case_id": case_id,
        "mode": "audit + organize copies (input tree is never modified)",
        "decisions": [
            {"what": "duplicate criterion", "choice": "sha256 for identical content; 5-token shingle Jaccard >= 0.75 for near duplicates",
             "why": "content, not filenames, decides duplication"},
            {"what": "keeper rule", "choice": "non-copy name > referenced by metadata > shallower path > lexicographic",
             "why": "deterministic and explainable"},
            {"what": "version order", "choice": "admin version note > version/date token > mtime > content similarity",
             "why": "explicit administrative notes outrank heuristics"},
            {"what": "metadata precedence", "choice": "metadata table > in-document header > heading/filename",
             "why": "structured source with row-level provenance is most reliable"},
            {"what": "missing metadata", "choice": "record null/missing_fields with status; never guess",
             "why": "uncertainty must stay visible"},
            {"what": "search answers", "choice": "verbatim passage + file + line range; not found => found=false",
             "why": "answers must be checkable against source text"},
            {"what": "organize", "choice": "copy canonical current/superseded/aliases/_admin into library/ with sha256 logs",
             "why": "hand over the organized tree without mutating the originals"},
        ],
        "skipped": analysis["inventory"]["unreadable"] + analysis["inventory"]["oversize"],
        "warnings": analysis["inventory"]["warnings"] + md["warnings"] + analysis["version_chains"]["warnings"]
                    + analysis["aliases"]["warnings"],
        "unresolved": [f for f in recovery_plan["missing_references"]][:20],
        "generated_by": "library_audit.py",
    })

    # ---- contract + result.json
    contract = case.get("output_contract") if isinstance(case, dict) else {}
    contract = contract if isinstance(contract, dict) else {}
    deliverables = {
        "inventory.json": "输入文件盘点（id/路径/大小/sha256/mtime/角色/编码/是否可读）",
        "manifest.csv": "每文件一行：id、路径、角色、哈希、家族/版本/是否当前、重复归属、元数据字段",
        "duplicates.json": "按内容判定的完全相同组与近似重复组（含保留规则）",
        "aliases.json": "别名与同内容别名（含别名表、正文一致的家族内别名）",
        "version_chains.json": "版本链：顺序、当前版本、每步依据与差异摘要、管理版本说明证据",
        "families.json": "文件家族与版本归属（家族键、版本索引、当前）",
        "metadata.json": "字段级元数据（值+出处+置信度）、冲突与未匹配记录",
        "search_answers.json": "检索/问题答案与逐条可回查证据（文件+行号+原文）、置信度与限制",
        "index.json": "token→文档 postings 索引（可交接、可重建）",
        "recovery_plan.json": "缺失引用/零字节文件/候选恢复与需人工确认项",
        "operation_log.json": "所有复制/恢复操作的前后 sha256 与状态",
        "library/": "整理后的资料树（current/superseded/aliases/_admin/recovered 副本）",
        "audit_report.md": "审计与交接报告（盘点/重复/版本/元数据/检索/归档/校验）",
        "change_log.json": "决策、跳过、告警、未解决项",
        "validation.json": "独立复核结果（错误码与计数）",
    }
    ctx = {"case_id": case_id, "files": sorted(set(deliverables) | {"result.json", "validation.json"})}
    contract_fields = {}
    for key, desc in contract.items():
        contract_fields[key] = contract_value(str(key), str(desc), ctx)

    all_out_files = []
    for p in sorted(out_dir.rglob("*")):
        if p.is_file():
            rel = p.relative_to(out_dir).as_posix()
            if rel in ("validation.json", "result.json"):
                continue
            all_out_files.append(rel)
    result = {
        "case_id": case_id,
        "status": "ok",
        "topic": "科研资料库与文件管理：整理文件，也保留版本关系",
        "summary": {k: summary[k] for k in (
            "files_total", "documents", "text_documents", "binary_documents", "metadata_records",
            "metadata_conflicts", "exact_duplicate_groups", "near_duplicate_groups", "families",
            "families_with_versions", "current_documents", "superseded_documents", "questions",
            "answers_found", "answers_not_found", "library_files", "operations", "recovered",
            "skipped_files")},
        "inventory": "inventory.json",
        "manifest": "manifest.csv",
        "duplicates": "duplicates.json",
        "aliases": "aliases.json",
        "version_chains": "version_chains.json",
        "families": "families.json",
        "metadata": "metadata.json",
        "search_answers": "search_answers.json",
        "index": "index.json",
        "recovery_plan": "recovery_plan.json",
        "operation_log": "operation_log.json",
        "audit_report": "audit_report.md",
        "change_log": "change_log.json",
        "validation": "validation.json",
        "library_dir": "library/",
        "output_contract": contract,
        "contract_fields": contract_fields,
        "deliverables": deliverables,
        "files": sorted(all_out_files + ["result.json", "validation.json"]),
        "sources": {"input_root": analysis["discovery"].get("input_root", ""),
                    "case_json": "case.json", "task_md": "task.md",
                    "metadata_files": md["metadata_files"],
                    "question_files": [f["path"] for f in analysis["files"] if f["role"] == "questions"],
                    "version_note_files": analysis["version_chains"]["note_files"]},
        "uncertainty": [a["qid"] + ": " + a["answer"][:100] for a in analysis["answers"] if not a["found"]][:10]
                       + [f"unmatched metadata record: {u['source']} ({u['reason']})"
                          for u in md["unmatched_records"][:5]]
                       + [f"conflict: {c['path']}#{c['field']}" for c in md["conflicts"][:5]],
        "limitations": [
            "binary documents are hashed/deduped/versioned by bytes, name, mtime and admin notes; their body text is not parsed",
            "alias/family grouping from filenames is a hypothesis refined by content similarity and admin notes; see version_chains.json basis",
            "answers without a verbatim passage are reported as not found instead of guessed",
            "case-specific output_contract keys without a direct artifact mapping are echoed in contract_fields and described in deliverables",
        ],
        "skipped": analysis["inventory"]["unreadable"] + analysis["inventory"]["oversize"],
    }
    for key, val in contract_fields.items():
        if key not in result:
            result[key] = val
    write_json(out_dir / "result.json", result)

    # ---- report + validation (validation depends on report counts)
    first_val = {"status": "PENDING", "checks": 0, "failed": 0}
    report = build_audit_report(analysis, ops, lib_files, recovery_plan, first_val)
    write_text(out_dir / "audit_report.md", report)

    if args.skip_verify:
        print("audit complete (verify skipped)")
        return 0
    val = verify_outputs.run_verify(out_dir, input_root)
    write_json(out_dir / "validation.json", val)
    # final report with real validation status
    report = build_audit_report(analysis, ops, lib_files, recovery_plan, val)
    write_text(out_dir / "audit_report.md", report)
    # rewrite result with status + validation summary
    result["status"] = "ok" if val["status"] == "PASS" else "partial"
    result["validation"] = "validation.json"
    result["validation_status"] = val["status"]
    write_json(out_dir / "result.json", result)
    print(f"AUDIT {val['status']}: files={summary['files_total']} docs={summary['documents']} "
          f"dup_groups={summary['exact_duplicate_groups']} families={summary['families']} "
          f"answers={summary['answers_found']}/{summary['questions']} library_files={summary['library_files']}")
    for e in val["errors"][:15]:
        print("  ERR", e["code"], e["detail"])
    return 0 if val["status"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
