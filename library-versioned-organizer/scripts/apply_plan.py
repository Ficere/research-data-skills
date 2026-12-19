#!/usr/bin/env python3
"""Apply the organisation plan as copies under --output/library, log every
operation with before/after sha256, build index/manifest/version graph, and
support actual recovery / index rebuild.

Modes:
  default               apply plan (idempotent; collision-safe)
  --recover             verify every logged target against its sha256; restore
                        missing/corrupted files from /input (or another library
                        copy with the same hash); write recovery_report.json
  --rebuild-index       rebuild index.json/manifest.csv/version_graph.json from
                        the current output tree + plan (reports drift)

/input is never modified. Copy-then-verify; a failed hash marks the op failed.
"""
from __future__ import annotations

import argparse
import csv
import io
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import mllib as L  # noqa: E402


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def safe_rel(target: str) -> str:
    t = str(target).replace("\\", "/")
    parts = [p for p in t.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts) or t.startswith("/"):
        raise ValueError(f"unsafe target path: {target!r}")
    return "/".join(parts)


def alt_target(target: str, sha: str) -> str:
    base, dot, ext = target.rpartition(".")
    if not dot:
        return f"{target}__{sha[:8]}"
    return f"{base}__{sha[:8]}.{ext}"


def hash_or_empty(p: Path) -> str:
    return L.sha256_file(p) if p.is_file() else ""


def apply_plan(inp: Path, work: Path, out: Path, plan: dict, lib: dict):
    out.mkdir(parents=True, exist_ok=True)
    by_id = {r["file_id"]: r for r in (lib.get("records") or [])}
    pairs = {}
    for r in lib.get("records") or []:
        pairs.setdefault(r["sha256"], []).append(r)
    log = {"case_id": plan.get("case_id"), "generated_at": now(), "mode": "apply",
           "input": str(inp), "output": str(out), "operations": [], "summary": {}}
    for op in plan.get("operations") or []:
        entry = {"op_id": op["op_id"], "action": op["action"], "file_id": op.get("file_id"),
                 "source": op.get("source"), "target": op.get("target", ""),
                 "expected_sha256": op.get("sha256"), "before_hash": "", "after_hash": "",
                 "status": "", "error": "", "timestamp": now(),
                 "family_id": op.get("family_id", ""), "version_role": op.get("version_role", ""),
                 "reason": op.get("reason", "")}
        if op["action"] != "copy":
            entry["status"] = "skipped"
            log["operations"].append(entry)
            continue
        src = inp / op["source"]
        try:
            rel = safe_rel(op["target"])
        except ValueError as e:
            entry["status"] = "failed"
            entry["error"] = str(e)
            log["operations"].append(entry)
            continue
        dest = out / rel
        if not src.is_file():
            entry["status"] = "failed"
            entry["error"] = "source missing in /input"
            log["operations"].append(entry)
            continue
        src_hash = L.sha256_file(src)
        if src_hash != op.get("sha256"):
            entry["status"] = "failed"
            entry["error"] = f"source sha256 changed since index: {src_hash[:12]} != {str(op.get('sha256'))[:12]}"
            log["operations"].append(entry)
            continue
        if dest.is_file():
            entry["before_hash"] = L.sha256_file(dest)
            if entry["before_hash"] == src_hash:
                entry["after_hash"] = entry["before_hash"]
                entry["status"] = "skipped_idempotent"
                entry["target"] = rel
                log["operations"].append(entry)
                continue
            # target exists with different content -> collision resolution
            rel2 = alt_target(rel, src_hash)
            dest2 = out / rel2
            while dest2.is_file() and L.sha256_file(dest2) != src_hash:
                rel2 = alt_target(rel2, src_hash)
                dest2 = out / rel2
            entry["conflict_note"] = f"target existed with different hash; written to {rel2}"
            rel, dest = rel2, dest2
            entry["before_hash"] = hash_or_empty(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            tmp = dest.with_name(dest.name + ".tmp")
            shutil.copyfile(src, tmp)
            shutil.move(str(tmp), str(dest))
            entry["after_hash"] = L.sha256_file(dest)
            if entry["after_hash"] == src_hash:
                entry["status"] = "done" if not entry.get("conflict_note") else "conflict_resolved"
                entry["target"] = rel
            else:
                entry["status"] = "failed"
                entry["error"] = "post-copy hash mismatch"
        except Exception as e:  # noqa: BLE001
            entry["status"] = "failed"
            entry["error"] = f"{type(e).__name__}: {e}"
        log["operations"].append(entry)
    counts = {}
    for e in log["operations"]:
        counts[e["status"]] = counts.get(e["status"], 0) + 1
    log["summary"] = {"operations": len(log["operations"]), "by_status": counts}
    return log


def build_index(inp: Path, out: Path, plan: dict, lib: dict, log: dict | None):
    """Build index.json / manifest.csv / version_graph.json from actual files."""
    by_id = {r["file_id"]: r for r in (lib.get("records") or [])}
    by_sha = {}
    for r in lib.get("records") or []:
        by_sha.setdefault(r["sha256"], []).append(r)
    # effective target per file id: from log if present (latest non-failed), else plan
    eff = {}
    if log:
        for e in log.get("operations") or []:
            if e.get("target") and e.get("status") not in ("failed",):
                eff[e.get("file_id")] = {"target": e["target"], "status": e.get("status"), "sha256": e.get("expected_sha256")}
    for op in plan.get("operations") or []:
        if op.get("file_id") not in eff and op.get("target") and op.get("action") == "copy":
            eff[op["file_id"]] = {"target": op["target"], "status": "planned", "sha256": op.get("sha256")}
    plan_ops = plan.get("operations") or []
    op_by_id = {op["file_id"]: op for op in plan_ops}
    entries = []
    for op in plan_ops:
        if op.get("action") != "copy":
            continue
        fid = op["file_id"]
        info = eff.get(fid) or {}
        target = info.get("target") or op["target"]
        dest = out / target
        actual = hash_or_empty(dest)
        r = by_id.get(fid) or {}
        sha = op.get("sha256")
        aliases = []
        for rr in by_sha.get(sha, []):
            if rr["path"] != r.get("path"):
                aliases.append({"input_path": rr["path"], "file_id": rr["file_id"], "name": rr["name"]})
        entries.append({
            "file_id": fid,
            "library_path": target,
            "source_path": r.get("path"),
            "sha256": sha,
            "actual_sha256": actual,
            "bytes": r.get("bytes"),
            "exists": dest.is_file(),
            "category": op.get("category", ""),
            "family_id": op.get("family_id", ""),
            "version_role": op.get("version_role", ""),
            "canonical_name": op.get("canonical_name", ""),
            "title": r.get("title", ""),
            "year": r.get("year"),
            "authors": r.get("authors", ""),
            "identifiers": r.get("identifiers", {}),
            "readable": r.get("readable", False),
            "extract_status": r.get("extract_status", ""),
            "aliases": aliases,
            "original_name": r.get("name", ""),
            "notes": r.get("notes", []),
        })
    entries.sort(key=lambda e: (e["category"], e["library_path"]))
    index = {
        "case_id": plan.get("case_id"),
        "generated_at": now(),
        "n_files": len(entries),
        "n_unique_sha": len({e["sha256"] for e in entries}),
        "by_category": {},
        "entries": entries,
    }
    for e in entries:
        index["by_category"][e["category"]] = index["by_category"].get(e["category"], 0) + 1
    # version graph with targets
    target_by_fid = {e["file_id"]: e["library_path"] for e in entries}
    fams = []
    for fam in plan.get("families") or []:
        members = []
        for m in fam["members"]:
            rr = by_id.get(m["file_id"], {})
            members.append({
                "file_id": m["file_id"], "name": m["name"], "sha256": m["sha256"],
                "version_role": m["version_role"], "duplicate_of": m.get("duplicate_of"),
                "version_token": m.get("version_token"),
                "library_path": target_by_fid.get(m["file_id"], ""),
                "source_path": rr.get("path", ""),
                "is_current": m["file_id"] == fam["current"],
                "order": m.get("order"),
            })
        fams.append({
            "family_id": fam["family_id"],
            "current": fam["current"],
            "current_library_path": target_by_fid.get(fam["current"], ""),
            "members": members,
            "order_newest_to_oldest": fam["order"],
            "supersedes_evidence": fam.get("supersedes", []),
        })
    graph = {
        "case_id": plan.get("case_id"), "generated_at": now(),
        "rule": "administrative supersedes notes > version token > year/date/mtime; duplicates by sha256; aliases recorded, not duplicated",
        "families": fams,
        "near_duplicates": plan.get("near_duplicates", []),
        "duplicate_groups": plan.get("duplicate_groups", []),
    }
    return index, graph


def write_index_files(out: Path, index: dict, graph: dict):
    L.write_json(out / "index.json", index)
    L.write_json(out / "version_graph.json", graph)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["file_id", "library_path", "source_path", "sha256", "bytes", "category", "family_id",
                "version_role", "title", "year", "authors", "identifiers", "readable", "extract_status",
                "original_name", "aliases", "exists"])
    for e in index["entries"]:
        w.writerow([e["file_id"], e["library_path"], e["source_path"], e["sha256"], e["bytes"],
                    e["category"], e["family_id"], e["version_role"], e["title"], e["year"], e["authors"],
                    "; ".join(f"{k}:{v}" for k, v in (e.get("identifiers") or {}).items()),
                    "yes" if e["readable"] else "no", e["extract_status"], e["original_name"],
                    "; ".join(a["input_path"] for a in e.get("aliases") or []), "yes" if e["exists"] else "no"])
    L.write_text(out / "manifest.csv", buf.getvalue())


def recover(inp: Path, out: Path, plan: dict, lib: dict, prev_log: dict):
    """Restore targets whose hash is missing/different, from /input or same-hash copies."""
    lib_dir = out / "library"
    sha_sources = {}
    for op in plan.get("operations") or []:
        if op.get("action") == "copy":
            sha_sources.setdefault(op.get("sha256"), []).append(inp / op["source"])
    actions = []
    checked = intact = restored = unrecoverable = 0
    for op in plan.get("operations") or []:
        if op.get("action") != "copy":
            continue
        # effective target from previous log first
        target = op["target"]
        for e in prev_log.get("operations") or []:
            if e.get("file_id") == op["file_id"] and e.get("target") and e.get("status") != "failed":
                target = e["target"]
        rel = safe_rel(target)
        dest = out / rel
        sha = op.get("sha256")
        checked += 1
        cur = hash_or_empty(dest)
        if cur == sha:
            intact += 1
            continue
        # attempt restore
        restored_from = ""
        fixed = False
        for src in sha_sources.get(sha, []):
            if src.is_file() and L.sha256_file(src) == sha:
                dest.parent.mkdir(parents=True, exist_ok=True)
                tmp = dest.with_name(dest.name + ".recover.tmp")
                shutil.copyfile(src, tmp)
                shutil.move(str(tmp), str(dest))
                restored_from = f"input:{src.relative_to(inp).as_posix()}"
                fixed = True
                break
        if not fixed and lib_dir.is_dir():
            for cand in lib_dir.rglob("*"):
                if cand.is_file() and L.sha256_file(cand) == sha:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(cand, dest.with_name(dest.name + ".recover.tmp"))
                    shutil.move(str(dest.with_name(dest.name + ".recover.tmp")), str(dest))
                    restored_from = f"library:{cand.relative_to(out).as_posix()}"
                    fixed = True
                    break
        if fixed and hash_or_empty(dest) == sha:
            restored += 1
            actions.append({"file_id": op["file_id"], "target": rel, "action": "restored",
                            "from": restored_from, "sha256": sha, "timestamp": now()})
        else:
            unrecoverable += 1
            actions.append({"file_id": op["file_id"], "target": rel, "action": "unrecoverable",
                            "reason": "no source with matching sha256 found in /input or library copy",
                            "expected_sha256": sha, "actual_sha256": cur, "timestamp": now()})
    indexed = {op["target"] for op in plan.get("operations") or [] if op.get("action") == "copy"}
    indexed |= {e.get("target") for e in prev_log.get("operations") or [] if e.get("target")}
    orphans = []
    if lib_dir.is_dir():
        for cand in sorted(lib_dir.rglob("*")):
            if cand.is_file():
                rel = cand.relative_to(out).as_posix()
                if rel not in indexed:
                    orphans.append({"path": rel, "sha256": L.sha256_file(cand), "bytes": cand.stat().st_size})
    report = {
        "case_id": plan.get("case_id"), "generated_at": now(), "mode": "recover",
        "checked": checked, "intact": intact, "restored": restored, "unrecoverable": unrecoverable,
        "orphans": orphans, "actions": actions,
        "status": "ok" if unrecoverable == 0 else "partial",
        "policy": "target sha256 compared to plan; restore from /input if source hash matches; else from any library copy with same hash; never fabricate bytes; orphan files reported, not deleted",
    }
    return report


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="/input")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--output", default="/app/output")
    ap.add_argument("--recover", action="store_true")
    ap.add_argument("--rebuild-index", action="store_true")
    a = ap.parse_args()
    inp, work, out = Path(a.input), Path(a.work), Path(a.output)
    out.mkdir(parents=True, exist_ok=True)
    plan = L.read_json(work / "plan.json")
    lib = L.read_json(work / "library.json")
    if not plan or not lib:
        print("ERROR: work/plan.json and work/library.json are required (run index_library.py + plan_organization.py first)")
        return 2
    prev_log = L.read_json(out / "operations_log.json")
    if a.recover:
        if not prev_log:
            print("ERROR: no operations_log.json in output; nothing to recover against")
            return 2
        report = recover(inp, out, plan, lib, prev_log)
        L.write_json(out / "recovery_report.json", report)
        # index rebuild after recovery
        index, graph = build_index(inp, out, plan, lib, prev_log)
        write_index_files(out, index, graph)
        print(f"recover: checked={report['checked']} intact={report['intact']} restored={report['restored']} "
              f"unrecoverable={report['unrecoverable']} orphans={len(report['orphans'])} status={report['status']}")
        for act in report["actions"]:
            print(f"  {act['action']}: {act['target']} {act.get('from') or act.get('reason','')}")
        return 0 if report["status"] == "ok" else 1
    if a.rebuild_index:
        index, graph = build_index(inp, out, plan, lib, prev_log)
        write_index_files(out, index, graph)
        missing = [e["library_path"] for e in index["entries"] if not e["exists"]]
        print(f"rebuild-index: files={index['n_files']} missing={len(missing)}")
        for mp in missing:
            print("  MISSING:", mp)
        return 0 if not missing else 1
    log = apply_plan(inp, work, out, plan, lib)
    L.write_json(out / "operations_log.json", log)
    # recovery baseline: every target intact
    L.write_json(out / "recovery_report.json", {
        "case_id": plan.get("case_id"), "generated_at": now(), "mode": "baseline",
        "checked": 0, "intact": 0, "restored": 0, "unrecoverable": 0, "orphans": [],
        "actions": [], "status": "not_run",
        "note": "run apply_plan.py --recover to verify/restore targets against the logged sha256",
    })
    index, graph = build_index(inp, out, plan, lib, log)
    write_index_files(out, index, graph)
    print("apply:", log["summary"])
    for e in log["operations"]:
        if e["status"] == "failed":
            print("  FAILED:", e["op_id"], e["source"], "->", e["target"], e["error"])
    missing = [e["library_path"] for e in index["entries"] if not e["exists"]]
    print(f"index: files={index['n_files']} missing_targets={len(missing)}")
    return 0 if not missing and not any(e["status"] == "failed" for e in log["operations"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
