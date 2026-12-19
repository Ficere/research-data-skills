#!/usr/bin/env python3
"""Independent verifier for the research-library outputs.

Re-reads the input tree and the produced artifacts and emits validation.json with
explicit error codes. It never trusts the summary written by the audit script:
counts are recomputed from manifest.csv, inventory.json, the output directory and
the input files.

Exit code 0 = PASS, 1 = FAIL (errors listed), 2 = could not run.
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
from common import decode_bytes, read_json, write_json  # noqa: E402

REQUIRED = ["result.json", "inventory.json", "manifest.csv", "duplicates.json", "aliases.json",
            "version_chains.json", "metadata.json", "search_answers.json", "index.json",
            "operation_log.json", "recovery_plan.json", "audit_report.md", "change_log.json"]


def walk_input(root: Path):
    out = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in ("__pycache__", ".git"))
        for fn in sorted(filenames):
            p = Path(dirpath) / fn
            rp = p.relative_to(root).as_posix()
            try:
                out[rp] = p.read_bytes()
            except OSError:
                out[rp] = None
    return out


def load_json_file(p: Path, errors, code="E_JSON_PARSE"):
    if not p.exists():
        errors.append({"code": "E_OUTPUT_MISSING", "detail": f"missing {p.name}"})
        return None
    try:
        txt = p.read_text(encoding="utf-8-sig")
    except Exception as exc:
        errors.append({"code": "E_OUTPUT_UNREADABLE", "detail": f"{p.name}: {exc}"})
        return None
    if not txt.strip():
        errors.append({"code": "E_EMPTY_OUTPUT", "detail": f"{p.name} is empty"})
        return None
    try:
        return json.loads(txt)
    except Exception as exc:
        errors.append({"code": code, "detail": f"{p.name}: {exc}"})
        return None


def run_verify(out_dir: Path, input_root: Path):
    errors = []
    checks = []
    info = {}

    def chk(code, ok, detail=""):
        checks.append({"code": code, "ok": bool(ok), "detail": detail})
        if not ok:
            errors.append({"code": code, "detail": detail})

    for name in REQUIRED:
        p = out_dir / name
        if not p.exists() or p.stat().st_size == 0:
            chk("E_OUTPUT_MISSING", False, f"required output missing or empty: {name}")

    result = load_json_file(out_dir / "result.json", errors) or {}
    inventory = load_json_file(out_dir / "inventory.json", errors) or {}
    duplicates = load_json_file(out_dir / "duplicates.json", errors) or {}
    aliases = load_json_file(out_dir / "aliases.json", errors) or {}
    versions = load_json_file(out_dir / "version_chains.json", errors) or {}
    metadata = load_json_file(out_dir / "metadata.json", errors) or {}
    answers_doc = load_json_file(out_dir / "search_answers.json", errors) or {}
    index = load_json_file(out_dir / "index.json", errors) or {}
    oplog = load_json_file(out_dir / "operation_log.json", errors) or {}
    recovery = load_json_file(out_dir / "recovery_plan.json", errors) or {}
    change_log = load_json_file(out_dir / "change_log.json", errors) or {}
    case = read_json(input_root / "case.json", default={}) or {}

    # ---- manifest.csv
    manifest_rows = []
    mp = out_dir / "manifest.csv"
    if mp.exists():
        try:
            text = mp.read_text(encoding="utf-8-sig")
            manifest_rows = list(csv.DictReader(io.StringIO(text)))
        except Exception as exc:
            chk("E_MANIFEST_PARSE", False, str(exc))
    chk("E_MANIFEST_COUNT", len(manifest_rows) == inventory.get("n_files", -1),
        f"manifest rows={len(manifest_rows)} inventory n_files={inventory.get('n_files')}")

    # ---- case id + contract
    want_case = case.get("case_id") or case.get("id") or ""
    if want_case:
        chk("E_CASE_ID", str(result.get("case_id", "")) == str(want_case),
            f"result.case_id={result.get('case_id')!r} case.json={want_case!r}")
    contract = case.get("output_contract") or {}
    if isinstance(contract, dict):
        missing = [k for k in contract if k not in result]
        chk("E_CONTRACT_MISSING", not missing, f"output_contract keys missing in result.json: {missing}")
    chk("E_RESULT_STATUS", result.get("status") in ("ok", "partial"),
        f"result.status={result.get('status')!r}")
    chk("E_RESULT_FILES", isinstance(result.get("files"), list) and bool(result.get("files")),
        "result.files must list deliverables")

    # ---- inventory coverage vs actual input bytes
    inv_files = {f["id"]: f for f in inventory.get("files", [])}
    actual = walk_input(input_root)
    inv_paths = {f["path"] for f in inventory.get("files", [])}
    missing_inv = sorted(set(actual) - inv_paths)
    chk("E_INVENTORY_COVERAGE", not missing_inv, f"input files missing from inventory: {missing_inv[:10]}")
    import hashlib
    bad_hash = []
    for f in inventory.get("files", []):
        data = actual.get(f["path"])
        if not f.get("readable", True):
            if f.get("sha256"):
                bad_hash.append(f"{f['path']}: unreadable file must not carry a sha256")
            continue
        if data is None:
            bad_hash.append(f"{f['path']}: no longer present")
            continue
        if hashlib.sha256(data).hexdigest() != f.get("sha256"):
            bad_hash.append(f["path"])
    chk("E_INVENTORY_HASH", not bad_hash, f"sha256 mismatch vs input bytes: {bad_hash[:10]}")
    chk("E_MANIFEST_IDS", {r.get("id") for r in manifest_rows} == set(inv_files),
        "manifest ids != inventory ids")

    # ---- duplicates
    dup_ok = True
    dup_detail = []
    for g in duplicates.get("exact_groups", []):
        shas = {inv_files.get(i, {}).get("sha256") for i in g.get("files", [])}
        if shas != {g.get("sha256")}:
            dup_ok = False
            dup_detail.append(f"group {g.get('sha256', '')[:10]}: {shas}")
    chk("E_DUPLICATE_GROUP", dup_ok, "; ".join(dup_detail[:5]))
    near_ok = all((g.get("max_similarity") or 0) >= 0.75 for g in duplicates.get("near_groups", []))
    chk("E_NEAR_DUPLICATE_THRESHOLD", near_ok, "near group below 0.75")

    # ---- version chains: acyclic + current consistency
    cycle_ok = True
    cur_ok = True
    vdetail = []
    for ch in versions.get("chains", []):
        ids = [v["item_id"] for v in ch.get("versions", [])]
        if len(set(ids)) != len(ids):
            cur_ok = False
            vdetail.append(f"{ch.get('family')}: duplicate version item ids")
        edges = ch.get("supersedes_edges", [])
        graph = {i: set() for i in ids}
        for e in edges:
            if e["older"] in graph and e["newer"] in graph:
                graph[e["older"]].add(e["newer"])
        # detect cycle
        color = {i: 0 for i in ids}

        def dfs(u):
            color[u] = 1
            for v in graph[u]:
                if color.get(v) == 1:
                    return True
                if color.get(v) == 0 and dfs(v):
                    return True
            color[u] = 2
            return False

        if any(color[i] == 0 and dfs(i) for i in ids):
            cycle_ok = False
            vdetail.append(f"{ch.get('family')}: cycle in supersedes_edges")
        # consecutive edges must direct forward
        pos = {i: n for n, i in enumerate(ids)}
        for e in edges:
            if e["older"] in pos and e["newer"] in pos and pos[e["older"]] > pos[e["newer"]]:
                cycle_ok = False
                vdetail.append(f"{ch.get('family')}: edge {e['older']}->{e['newer']} contradicts version order")
        cur = ch.get("current")
        if cur not in ids:
            cur_ok = False
            vdetail.append(f"{ch.get('family')}: current not in versions")
        elif inv_files.get(cur, {}).get("sha256") != ch.get("current_sha256"):
            cur_ok = False
            vdetail.append(f"{ch.get('family')}: current sha mismatch")
        if ch.get("current_path") not in actual:
            cur_ok = False
            vdetail.append(f"{ch.get('family')}: current_path missing in input")
    chk("E_VERSION_CYCLE", cycle_ok, "; ".join(vdetail[:5]))
    chk("E_VERSION_CURRENT", cur_ok, "; ".join(vdetail[:5]))

    # ---- metadata provenance
    meta_ok = True
    mdetail = []
    for iid, rec in (metadata.get("records") or {}).items():
        if rec.get("path") not in actual:
            meta_ok = False
            mdetail.append(f"{iid}: path not in input")
        for k, fv in (rec.get("fields") or {}).items():
            if not isinstance(fv, dict) or not fv.get("source") or not fv.get("confidence"):
                meta_ok = False
                mdetail.append(f"{iid}.{k}: missing source/confidence")
            if fv.get("kind") == "in_document_header":
                txt = decode_bytes(actual.get(rec.get("path"), b""))[0] or ""
                if fv.get("quote") and fv["quote"] not in txt:
                    meta_ok = False
                    mdetail.append(f"{iid}.{k}: header quote not verbatim")
            if fv.get("kind") == "metadata_table":
                src = fv.get("source", "").split("#")[0]
                if src and src not in actual:
                    meta_ok = False
                    mdetail.append(f"{iid}.{k}: metadata source file missing {src}")
    chk("E_METADATA_PROVENANCE", meta_ok, "; ".join(mdetail[:5]))

    # ---- answers: every question has an answer; evidence verbatim
    qa = answers_doc.get("answers", [])
    q_ok = isinstance(qa, list) and len(qa) == answers_doc.get("n_questions", len(qa))
    qdetail = []
    if not q_ok:
        qdetail.append("n_questions != len(answers)")
    seen_qids = set()
    for a in qa:
        if not a.get("qid") or a["qid"] in seen_qids:
            q_ok = False
            qdetail.append(f"missing/duplicate qid {a.get('qid')}")
        seen_qids.add(a.get("qid"))
        if not isinstance(a.get("answer"), str) or not a["answer"].strip():
            q_ok = False
            qdetail.append(f"{a.get('qid')}: empty answer text")
        if a.get("found") is False and a.get("evidence"):
            q_ok = False
            qdetail.append(f"{a.get('qid')}: not-found answer carries evidence")
    chk("E_ANSWER_MISSING", q_ok, "; ".join(qdetail[:5]))
    ev_ok = True
    evdetail = []
    for a in qa:
        for ev in (a.get("evidence") or []) + (a.get("supporting") or []):
            kind = ev.get("kind")
            fpath = ev.get("file") or ""
            if kind in ("passage", "note_line"):
                data = actual.get(fpath)
                if data is None:
                    ev_ok = False
                    evdetail.append(f"{a.get('qid')}: evidence file missing {fpath}")
                    continue
                text = decode_bytes(data)[0] or ""
                if not ev.get("quote") or ev["quote"] not in text:
                    ev_ok = False
                    evdetail.append(f"{a.get('qid')}: quote not verbatim in {fpath}")
                    continue
                if ev.get("line_start") and ev.get("line_end") and kind == "passage":
                    lines = text.splitlines()
                    a0, b0 = ev["line_start"], ev["line_end"]
                    if not (1 <= a0 <= b0 <= len(lines)):
                        ev_ok = False
                        evdetail.append(f"{a.get('qid')}: line range out of bounds in {fpath}")
                    elif len(ev["quote"]) <= 2000 and "\n".join(lines[a0 - 1:b0]) != ev["quote"]:
                        ev_ok = False
                        evdetail.append(f"{a.get('qid')}: quote != lines {a0}-{b0} in {fpath}")
            elif kind == "metadata_field":
                if fpath not in actual or not ev.get("value"):
                    ev_ok = False
                    evdetail.append(f"{a.get('qid')}: metadata_field evidence incomplete")
                else:
                    txt = decode_bytes(actual[fpath])[0] or ""
                    if str(ev["value"]) not in txt:
                        ev_ok = False
                        evdetail.append(f"{a.get('qid')}: metadata value not present in {fpath}")
    chk("E_QUOTE_NOT_VERBATIM", ev_ok, "; ".join(evdetail[:8]))

    # ---- library copies vs operation log
    lib_dir = out_dir / "library"
    lib_files = []
    if lib_dir.exists():
        for p in sorted(lib_dir.rglob("*")):
            if p.is_file():
                lib_files.append(p.relative_to(out_dir).as_posix())
    ops = oplog.get("operations", [])
    target_sha = {}
    for op in ops:
        if op.get("status") == "ok":
            if op["target"] in target_sha and target_sha[op["target"]] != op.get("sha256_target"):
                chk("E_OPERATION_OVERWRITE", False, f"two different writes to {op['target']}")
            target_sha[op["target"]] = op.get("sha256_target")
    lib_ok = True
    ldetail = []
    import hashlib
    for lf in lib_files:
        if lf not in target_sha:
            lib_ok = False
            ldetail.append(f"{lf}: no ok operation recorded")
            continue
        h = hashlib.sha256((out_dir / lf).read_bytes()).hexdigest()
        if h != target_sha[lf]:
            lib_ok = False
            ldetail.append(f"{lf}: bytes differ from logged sha")
    for t, sha in target_sha.items():
        if t.startswith("library/") and t not in lib_files:
            lib_ok = False
            ldetail.append(f"{t}: logged but missing")
    chk("E_LIBRARY_HASH", lib_ok, "; ".join(ldetail[:8]))
    chk("E_LIBRARY_EMPTY", bool(lib_files) or not any(
        f.get("role") in ("document", "binary", "other") for f in inventory.get("files", [])),
        "library/ has no files although documents exist")

    # ---- audit report counts line
    report = (out_dir / "audit_report.md").read_text(encoding="utf-8") if (out_dir / "audit_report.md").exists() else ""
    m = re.search(r"^COUNTS:\s*(.+)$", report, re.M)
    rep_counts = {}
    if m:
        for part in m.group(1).split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                try:
                    rep_counts[k.strip()] = int(v.strip())
                except ValueError:
                    pass
    want = {
        "files_total": len(manifest_rows),
        "documents": sum(1 for f in inventory.get("files", []) if f.get("role") in ("document", "binary", "other")),
        "exact_duplicate_groups": len(duplicates.get("exact_groups", [])),
        "near_duplicate_groups": len(duplicates.get("near_groups", [])),
        "families": len(versions.get("chains", [])),
        "version_chains": sum(1 for c in versions.get("chains", []) if c.get("n_versions", 0) > 1),
        "metadata_records": len(metadata.get("records") or {}),
        "questions": len(qa),
        "answers_found": sum(1 for a in qa if a.get("found")),
        "library_files": len(lib_files),
        "operations": len(ops),
    }
    bad_rep = {k: (rep_counts.get(k), v) for k, v in want.items() if rep_counts.get(k) != v}
    chk("E_AUDIT_COUNTS", bool(rep_counts) and not bad_rep,
        f"audit report COUNTS mismatch (reported, recomputed): {bad_rep}")

    # ---- result summary consistency
    summ = result.get("summary") or {}
    sbad = {}
    for k, v in want.items():
        if k in summ and summ[k] != v:
            sbad[k] = (summ[k], v)
    chk("E_SUMMARY_COUNTS", not sbad, f"result.summary mismatch: {sbad}")

    # ---- index sanity
    idx_ok = isinstance(index.get("postings"), dict) and isinstance(index.get("documents"), list)
    if idx_ok:
        n_docs = len(index.get("documents", []))
        bad_post = [t for t, pl in index.get("postings", {}).items()
                    if not isinstance(pl, list) or any(len(x) != 2 for x in pl)]
        idx_ok = not bad_post
    chk("E_INDEX_SHAPE", idx_ok, "index.json postings/documents malformed")

    info = {"checks": len(checks), "failed": len(errors),
            "counts": {k: want[k] for k in want}}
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
    write_json(vp, res)
    print(f"VERIFY {res['status']}: {res['checks']} checks, {res['failed']} failed")
    for e in res["errors"][:25]:
        print(f"  [{e['code']}] {e['detail']}")
    return 0 if res["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
