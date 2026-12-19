#!/usr/bin/env python3
"""End-to-end self-check on a synthetic, self-authored research library.

Builds a fictional library (versions, identical copies, aliases, admin version
notes, metadata table with a conflict, questions, workorder), runs the skill,
asserts the results, checks determinism, and runs negative tests against the
verifier. Optionally emits the synthetic case + example output as text-only
examples under ../examples/.
"""
from __future__ import annotations

import argparse
import copy
import csv
import io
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

NOTES_V1 = """Title: Coastal Microbiome Survey
Author: Lin Wei
Year: 2023
Project: PRJ-01
Doc type: project notes

# Coastal Microbiome Survey - working notes

Sampling sites: Station A and Station B.
We collected surface sediment with sterile cores and stored samples at -80 C.
Preliminary 16S rRNA sequencing suggests sulfate reduction is active in both stations.
"""

NOTES_V2 = """Title: Coastal Microbiome Survey
Author: Lin Wei
Year: 2024
Project: PRJ-01
Doc type: project notes

# Coastal Microbiome Survey - working notes

Sampling sites: Station A, Station B and Station C.
We collected surface sediment with sterile cores and stored samples at -80 C.
Preliminary 16S rRNA sequencing suggests sulfate reduction is active in all three stations.
An additional qPCR run was added for Station C.
"""

NOTES_V3 = """Title: Coastal Microbiome Survey
Author: Lin Wei
Year: 2024
Project: PRJ-01
Doc type: project notes

# Coastal Microbiome Survey - final notes

Sampling sites: Station A, Station B, Station C and Station D.
We collected surface sediment with sterile cores and stored samples at -80 C.
16S rRNA sequencing and qPCR both suggest sulfate reduction is active at all four stations.
Station D was added after the review meeting; the final analysis includes it.
"""

PROTOCOL_2022 = """Title: Sampling Protocol
Author: CHEN Yu
Year: 2022
DOI: 10.1234/syn.2022.001
Journal: Journal of Synthetic Tests
Project: PRJ-01

# Sampling Protocol (2022)

Collect triplicate surface swabs at each station with sterile swabs.
Transport the samples on ice and store them at -80 C.
Each batch is labelled with the station code and the collection date.
"""

PROTOCOL_V2 = """Title: Sampling Protocol
Author: CHEN Yu
Year: 2023
DOI: 10.1234/syn.2022.001
Journal: Journal of Synthetic Tests
Project: PRJ-01

# Sampling Protocol (v2, RNAlater amendment)

Collect triplicate surface swabs at each station with sterile swabs.
Store the swabs in RNAlater at 4 C for up to 24 h before freezing at -80 C.
Each batch is labelled with the station code and the collection date.
"""

GRANT_V1 = """# Seed Grant Draft v1

Objective: build a coastal observatory for microbial ecology.
Budget: 120000 CNY for two years.
Deliverables: one protocol, one open dataset, one workshop.
"""

GRANT_V2 = """# Seed Grant Draft v2

Objective: build a coastal observatory for microbial ecology and share the data openly.
Budget: 150000 CNY for two years.
Deliverables: two protocols, one open dataset, one workshop and one training course.
"""

OTHER_NOTES = """# Laboratory logistics notes

The freezer alarm log was reviewed on Monday and the backup battery was replaced.
The liquid nitrogen delivery is scheduled for next week.
Room booking for the seminar series is handled by the front office.
"""

SUPPLEMENT = """# Supplementary material index

Supplement S1: station coordinates and sampling dates.
Supplement S2: qPCR standard curves for the sulfate reduction assay.
Supplement S3: sequencing read counts per sample.
"""

WORKORDER = """# Workorder

1. Inventory every file in the library (hash, size, role) without modifying it.
2. Decide duplicates and aliases by content, not by filename.
3. Rebuild the version chains using the administrative version notes.
4. Attach metadata with field-level provenance.
5. Answer the search questions with verbatim evidence.
6. Recover missing referenced files where a content-identical candidate exists.
7. Rebuild the index and copy the organized library into the output tree with an operation log.
"""

QUESTIONS = [
    {"id": "Q1", "question": "Which sampling sites are mentioned in the final project notes?"},
    {"id": "Q2", "question": "What is the current version of the Coastal Microbiome Survey notes?"},
    {"id": "Q3", "question": "Which files are identical duplicates of the Sampling Protocol?"},
    {"id": "Q4", "question": "Who authored the Sampling Protocol and what DOI does it have?"},
    {"id": "Q5", "question": "What incubation temperature was used for the methane enrichment?"},
    {"id": "Q6", "question": "How many documents are in the library?"},
]

VERSION_NOTES = """# Version administration notes

- project_notes_v3_final.md supersedes project_notes_v2.md (approved 2026-01-10).
- project_notes_v2.md replaces project_notes_v1.md.
- protocol_v2.txt replaces protocol_2022.txt.
- protocol_2022.txt is obsolete and must not be used for new samples.
- grant_draft_v2.md is the current version of the grant draft.
"""

ALIAS_MAP = """alias,canonical
protocol_2022 (copy).txt,protocol_2022.txt
project_notes_old.md,project_notes_v3_final.md
"""

METADATA = """file,title,authors,year,doi,journal,project,doc_type
protocol_2022.txt,Sampling Protocol,CHEN Yu,2022,10.1234/syn.2022.001,Journal of Synthetic Tests,PRJ-01,protocol
project_notes_v2.md,Coastal Microbiome Survey,Lin Wei,2023,,,PRJ-01,notes
missing_doc_v9.md,Missing Document,LIN Wei,2021,,,PRJ-01,notes
"""


def build_case(input_dir: Path):
    if input_dir.exists():
        shutil.rmtree(input_dir)
    (input_dir / "library" / "old").mkdir(parents=True)
    files = {
        "library/project_notes_v1.md": NOTES_V1,
        "library/project_notes_v1_copy.md": NOTES_V1,
        "library/project_notes_v2.md": NOTES_V2,
        "library/project_notes_v3_final.md": NOTES_V3,
        "library/protocol_2022.txt": PROTOCOL_2022,
        "library/protocol_2022 (copy).txt": PROTOCOL_2022,
        "library/protocol_v2.txt": PROTOCOL_V2,
        "library/old/grant_draft_v1.md": GRANT_V1,
        "library/old/grant_draft_v2.md": GRANT_V2,
        "library/other_lab_notes.md": OTHER_NOTES,
        "library/supplement.md": SUPPLEMENT,
        "version_notes.md": VERSION_NOTES,
        "alias_map.csv": ALIAS_MAP,
        "metadata.csv": METADATA,
        "questions.json": json.dumps(QUESTIONS, ensure_ascii=False, indent=1) + "\n",
        "workorder.md": WORKORDER,
    }
    for rel, text in files.items():
        write_text(input_dir / rel, text)
    case = {
        "case_id": "SYN-LIB-01",
        "topic": "科研资料库与文件管理（合成示例，非正式案例）",
        "task_instruction": "盘点 /input 的资料库，按内容判定重复与别名、重建版本链、维护带出处的元数据、"
                            "回答检索问题、执行恢复/重建索引/归档并记录操作。全部依据仅来自输入文件。",
        "output_contract": {
            "case_id": "原样保留",
            "inventory": "输入盘点清单",
            "metadata": "带出处的元数据清单",
            "version_chains": "版本链与当前版本",
            "search_answers": "带原文证据的检索答案",
            "operation_log": "归档/恢复操作记录",
        },
    }
    write_json(input_dir / "case.json", case)
    return files


def run_pipeline(input_dir: Path, out_dir: Path, work: Path):
    if out_dir.exists():
        shutil.rmtree(out_dir)
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONPATH=str(HERE))
    r1 = subprocess.run([sys.executable, str(HERE / "discover.py"), "--input", str(input_dir),
                         "--work", str(work)], capture_output=True, text=True, env=env)
    r2 = subprocess.run([sys.executable, str(HERE / "library_audit.py"), "--input", str(input_dir),
                         "--work", str(work), "--out", str(out_dir)], capture_output=True, text=True, env=env)
    return r1, r2


class Checks:
    def __init__(self):
        self.rows = []

    def ok(self, name, cond, detail=""):
        self.rows.append((name, bool(cond), detail))
        if not cond:
            print(f"  FAIL {name}: {detail}")

    def done(self):
        passed = sum(1 for _, ok, _ in self.rows if ok)
        return passed, len(self.rows)


def verify_expect(neg_dir: Path, input_dir: Path, code: str, checks: Checks, label: str):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONPATH=str(HERE))
    r = subprocess.run([sys.executable, str(HERE / "verify_outputs.py"), "--input", str(input_dir),
                        "--out", str(neg_dir), "--json-out", str(neg_dir / "validation.json")],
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
        work = (Path.cwd() / work)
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
    checks.ok("pipeline:audit_rc", r2.returncode == 0, f"{r2.stdout[-400:]} {r2.stderr[-400:]}")

    def load(name):
        return read_json(out_dir / name, default={}) or {}

    result = load("result.json")
    inv = load("inventory.json")
    dups = load("duplicates.json")
    vers = load("version_chains.json")
    meta = load("metadata.json")
    ans = load("search_answers.json")
    oplog = load("operation_log.json")
    recov = load("recovery_plan.json")
    val = load("validation.json")
    aliases = load("aliases.json")
    chains = {c["family_key"]: c for c in vers.get("chains", [])}

    checks.ok("status:validation_pass", val.get("status") == "PASS", json.dumps(val.get("errors", [])[:3]))
    checks.ok("status:result_ok", result.get("status") == "ok", result.get("status"))
    checks.ok("inventory:coverage", inv.get("n_files") == 17, inv.get("n_files"))
    roles = inv.get("roles", {})
    checks.ok("inventory:roles", roles.get("document", 0) == 11 and roles.get("metadata") == 1
              and roles.get("version_note") == 1 and roles.get("alias") == 1 and roles.get("questions") == 1,
              roles)

    # duplicates by content
    exact = dups.get("exact_groups", [])
    checks.ok("duplicates:exact_groups", len(exact) == 2, [g["paths"] for g in exact])
    exact_sets = [set(g["paths"]) for g in exact]
    checks.ok("duplicates:protocol_pair", {"library/protocol_2022.txt", "library/protocol_2022 (copy).txt"} in exact_sets)
    checks.ok("duplicates:notes_pair", {"library/project_notes_v1.md", "library/project_notes_v1_copy.md"} in exact_sets)
    checks.ok("duplicates:canonical_rule",
              any(g["canonical_path"] == "library/protocol_2022.txt" for g in exact))

    # version chains
    pn = chains.get("project_notes")
    checks.ok("versions:project_notes_chain", pn is not None and pn["n_versions"] == 3,
              pn and [v["path"] for v in pn["versions"]])
    if pn:
        checks.ok("versions:project_notes_order",
                  [v["path"] for v in pn["versions"]] == ["library/project_notes_v1.md",
                                                          "library/project_notes_v2.md",
                                                          "library/project_notes_v3_final.md"],
                  [v["path"] for v in pn["versions"]])
        checks.ok("versions:project_notes_current", pn["current_path"] == "library/project_notes_v3_final.md")
        checks.ok("versions:project_notes_alias",
                  [a["path"] for a in pn["versions"][0]["aliases"]] == ["library/project_notes_v1_copy.md"],
                  pn["versions"][0]["aliases"])
        checks.ok("versions:admin_note_evidence",
                  any("supersedes project_notes_v2" in e.get("quote", "") for e in pn["evidence"]),
                  pn["evidence"])
        checks.ok("versions:diff_summary",
                  pn["versions"][1]["diff_from_previous"]["identical_content"] is False and
                  pn["versions"][1]["diff_from_previous"]["added_lines"] > 0)
    pr = chains.get("protocol")
    checks.ok("versions:protocol_chain", pr is not None and pr["n_versions"] == 2 and
              pr["current_path"] == "library/protocol_v2.txt", pr and [v["path"] for v in pr["versions"]])
    if pr:
        checks.ok("versions:protocol_alias", [a["path"] for a in pr["versions"][0]["aliases"]] ==
                  ["library/protocol_2022 (copy).txt"], pr["versions"][0]["aliases"])
    gd = chains.get("grant_draft")
    checks.ok("versions:grant_chain", gd is not None and gd["n_versions"] == 2 and
              gd["current_path"] == "library/old/grant_draft_v2.md", gd and [v["path"] for v in gd["versions"]])

    # metadata provenance + conflict
    recs = meta.get("records", {})
    by_path = {r["path"]: r for r in recs.values()}
    prot = by_path.get("library/protocol_2022.txt", {})
    checks.ok("metadata:table_values",
              prot.get("fields", {}).get("authors", {}).get("value") == "CHEN Yu" and
              prot["fields"]["authors"].get("confidence") == "high" and
              "metadata.csv#row1" == prot["fields"]["authors"].get("source"),
              prot.get("fields", {}).get("authors"))
    checks.ok("metadata:header_fill",
              by_path.get("library/supplement.md", {}).get("fields", {}).get("title", {}).get("kind")
              in ("first_heading", "in_document_header"))
    checks.ok("metadata:conflict", any(c["path"] == "library/project_notes_v2.md" and c["field"] == "year"
                                       and c["chosen"] == "2023" for c in meta.get("conflicts", [])),
              meta.get("conflicts"))
    checks.ok("metadata:unmatched", any("missing_doc_v9.md" in json.dumps(u) for u in meta.get("unmatched_records", [])))
    oln = by_path.get("library/other_lab_notes.md", {}).get("fields", {}).get("title", {})
    checks.ok("metadata:heading_title",
              oln.get("value") == "Laboratory logistics notes" and
              oln.get("confidence") in ("medium", "low") and
              oln.get("kind") in ("in_document_header", "first_heading"), oln)

    # answers
    answers = {a["qid"]: a for a in ans.get("answers", [])}
    checks.ok("answers:count", len(answers) == 6 and ans.get("n_questions") == 6, len(answers))
    checks.ok("answers:q1_found", answers.get("Q1", {}).get("found") is True and
              answers["Q1"].get("evidence") and "Station" in answers["Q1"].get("answer", ""),
              answers.get("Q1", {}).get("answer", "")[:120])
    checks.ok("answers:q2_version", answers.get("Q2", {}).get("intent") == "version" and
              "project_notes_v3_final.md" in answers.get("Q2", {}).get("answer", ""),
              answers.get("Q2", {}).get("answer", "")[:140])
    checks.ok("answers:q3_duplicate", answers.get("Q3", {}).get("intent") == "duplicate" and
              "protocol_2022 (copy).txt" in answers.get("Q3", {}).get("answer", ""),
              answers.get("Q3", {}).get("answer", "")[:140])
    checks.ok("answers:q4_metadata", answers.get("Q4", {}).get("intent") == "metadata" and
              "CHEN Yu" in answers.get("Q4", {}).get("answer", "") and "10.1234" in answers.get("Q4", {}).get("answer", ""),
              answers.get("Q4", {}).get("answer", "")[:140])
    checks.ok("answers:q5_not_found", answers.get("Q5", {}).get("found") is False and
              answers["Q5"].get("evidence") == [] and "未" in answers["Q5"].get("answer", ""),
              answers.get("Q5"))
    checks.ok("answers:q6_count", answers.get("Q6", {}).get("intent") == "count" and
              answers["Q6"].get("structured", {}).get("documents") == 11, answers.get("Q6"))
    # evidence verbatim (independent check)
    verbatim = True
    for a in ans.get("answers", []):
        for ev in (a.get("evidence") or []) + (a.get("supporting") or []):
            if ev.get("kind") in ("passage", "note_line"):
                txt = (input_dir / ev["file"]).read_text(encoding="utf-8")
                if ev["quote"] not in txt:
                    verbatim = False
    checks.ok("answers:evidence_verbatim", verbatim)

    # aliases
    ents = aliases.get("alias_entries", [])
    checks.ok("aliases:table_resolved", any(e["alias"] == "protocol_2022 (copy).txt" and
                                            e.get("canonical_item") for e in ents), ents)
    checks.ok("aliases:unresolved_warned", any("project_notes_old.md" in w for w in aliases.get("warnings", [])),
              aliases.get("warnings"))

    # organize / operations
    ops = oplog.get("operations", [])
    checks.ok("organize:all_copied", len([o for o in ops if o["status"] == "ok"]) == 17, len(ops))
    lib_root = out_dir / "library"
    checks.ok("organize:current_present", (lib_root / "current" / "project_notes_v3_final.md").exists())
    checks.ok("organize:superseded_present", (lib_root / "superseded" / "project_notes" / "project_notes_v1.md").exists())
    checks.ok("organize:admin_present", (lib_root / "_admin" / "metadata" / "metadata.csv").exists())
    checks.ok("organize:hash_logged", all(o["sha256_source"] == o["sha256_target"] for o in ops if o["status"] == "ok"))
    checks.ok("recover:plan", any("missing_doc_v9.md" in json.dumps(x) for x in recov.get("missing_references", [])))
    checks.ok("recovery:requested", recov.get("recover_requested") is True)

    # determinism
    out2 = base / "run" / "output2"
    run_work2 = base / "run" / "w2"
    r3, r4 = run_pipeline(input_dir, out2, run_work2)
    same = r3.returncode == 0 and r4.returncode == 0
    diff_files = []
    if same:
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
    checks.ok("determinism:byte_identical", same and not diff_files, diff_files[:8])

    # negative tests
    neg = base / "neg"
    def fresh_neg(name):
        d = neg / name
        if d.exists():
            shutil.rmtree(d)
        shutil.copytree(out_dir, d)
        return d

    d = fresh_neg("missing_manifest")
    (d / "manifest.csv").unlink()
    verify_expect(d, input_dir, "E_OUTPUT_MISSING", checks, "missing_manifest")

    d = fresh_neg("tampered_quote")
    a_doc = read_json(d / "search_answers.json")
    for a in a_doc["answers"]:
        if a["evidence"]:
            a["evidence"][0]["quote"] = "This sentence was never in any source file."
            a["evidence"][0]["kind"] = "passage"
            a["evidence"][0]["line_start"] = 1
            a["evidence"][0]["line_end"] = 1
            break
    write_json(d / "search_answers.json", a_doc)
    verify_expect(d, input_dir, "E_QUOTE_NOT_VERBATIM", checks, "tampered_quote")

    d = fresh_neg("manifest_missing_row")
    lines = (d / "manifest.csv").read_text(encoding="utf-8").splitlines()
    (d / "manifest.csv").write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8")
    verify_expect(d, input_dir, "E_MANIFEST_COUNT", checks, "manifest_missing_row")

    d = fresh_neg("version_cycle")
    vdoc = read_json(d / "version_chains.json")
    ch = next(c for c in vdoc["chains"] if c["n_versions"] >= 2)
    ch["supersedes_edges"].append({"older": ch["versions"][-1]["item_id"],
                                   "newer": ch["versions"][0]["item_id"],
                                   "basis": "tampered", "evidence": {}})
    write_json(d / "version_chains.json", vdoc)
    verify_expect(d, input_dir, "E_VERSION_CYCLE", checks, "version_cycle")

    d = fresh_neg("library_tamper")
    lp = d / "library" / "current" / "project_notes_v3_final.md"
    lp.write_text(lp.read_text(encoding="utf-8") + "\ntampered\n", encoding="utf-8")
    verify_expect(d, input_dir, "E_LIBRARY_HASH", checks, "library_tamper")

    d = fresh_neg("wrong_case_id")
    r = read_json(d / "result.json")
    r["case_id"] = "WRONG"
    write_json(d / "result.json", r)
    verify_expect(d, input_dir, "E_CASE_ID", checks, "wrong_case_id")

    d = fresh_neg("missing_contract_key")
    r = read_json(d / "result.json")
    r.pop("search_answers", None)
    write_json(d / "result.json", r)
    verify_expect(d, input_dir, "E_CONTRACT_MISSING", checks, "missing_contract_key")

    d = fresh_neg("audit_counts")
    rp = d / "audit_report.md"
    rp.write_text(rp.read_text(encoding="utf-8").replace("files_total=17", "files_total=16"), encoding="utf-8")
    verify_expect(d, input_dir, "E_AUDIT_COUNTS", checks, "audit_counts")

    d = fresh_neg("inventory_hash")
    iv = read_json(d / "inventory.json")
    iv["files"][0]["sha256"] = "0" * 64
    write_json(d / "inventory.json", iv)
    verify_expect(d, input_dir, "E_INVENTORY_HASH", checks, "inventory_hash")

    d = fresh_neg("empty_result")
    (d / "result.json").write_text("", encoding="utf-8")
    verify_expect(d, input_dir, "E_OUTPUT_MISSING", checks, "empty_result")

    d = fresh_neg("missing_evidence_answer")
    a_doc = read_json(d / "search_answers.json")
    a_doc["answers"].append({"qid": "Q99", "question": "extra", "answer": "", "found": True, "evidence": []})
    a_doc["n_questions"] = len(a_doc["answers"])
    write_json(d / "search_answers.json", a_doc)
    verify_expect(d, input_dir, "E_ANSWER_MISSING", checks, "empty_answer")

    # binary + unreadable handling (work-only mini case; not emitted)
    b_in = base / "misc" / "input"
    b_out = base / "misc" / "output"
    b_w = base / "misc" / "w"
    if (base / "misc").exists():
        shutil.rmtree(base / "misc")
    (b_in / "library").mkdir(parents=True)
    write_text(b_in / "library" / "note.md", "# Note\n\nThe sample was stored at -80 C.\n")
    (b_in / "library" / "image.bin").write_bytes(b"\x00\x01\x02binary\x00" * 10)
    (b_in / "case.json").write_text(json.dumps({"case_id": "SYN-MISC-01"}), encoding="utf-8")
    unreadable_path = b_in / "library" / "secret.txt"
    write_text(unreadable_path, "secret\n")
    os.chmod(unreadable_path, 0)
    readable_still = True
    try:
        unreadable_path.read_bytes()
    except PermissionError:
        readable_still = False
    rb, ra = run_pipeline(b_in, b_out, b_w)
    os.chmod(unreadable_path, 0o644)
    binv = read_json(b_out / "inventory.json", default={}) or {}
    bval = read_json(b_out / "validation.json", default={}) or {}
    checks.ok("misc:pipeline_rc", ra.returncode == 0, f"{ra.stdout[-300:]} {ra.stderr[-300:]}")
    if not readable_still:
        roles_b = binv.get("roles", {})
        checks.ok("misc:unreadable_recorded", "library/secret.txt" in binv.get("unreadable", []) and
                  "library/secret.txt" in (read_json(b_out / "result.json", default={}) or {}).get("skipped", []),
                  binv.get("unreadable"))
        checks.ok("misc:unreadable_validation_pass", bval.get("status") == "PASS", bval.get("errors"))
    checks.ok("misc:binary_inventoried", any(f["path"] == "library/image.bin" and f["role"] == "binary"
                                             for f in binv.get("files", [])))
    b_ops = (read_json(b_out / "operation_log.json", default={}) or {}).get("operations", [])
    b_op = next((o for o in b_ops if o["source"] == "library/image.bin"), None)
    checks.ok("misc:binary_copied_bytes", b_op is not None and b_op["status"] == "ok" and
              (b_out / b_op["target"]).exists() and
              sha256_file(b_out / b_op["target"]) == sha256_file(b_in / "library" / "image.bin"),
              b_op)
    b_ans = read_json(b_out / "search_answers.json", default={}) or {}
    checks.ok("misc:binary_not_searched", b_ans.get("n_questions", 0) == 0)

    # ---------------- optional example emission (text only)
    if args.emit_examples:
        ex = OUTPUTS / "examples"
        sc = ex / "synthetic_case"
        eo = ex / "example_output"
        if sc.exists():
            shutil.rmtree(sc)
        if eo.exists():
            shutil.rmtree(eo)
        shutil.copytree(input_dir, sc)
        shutil.copytree(out_dir, eo)
        # the archive copies (library/**) are regenerated by the skill and would
        # duplicate the input; omit them from the example bundle to respect the
        # 50-file text-resource limit
        if (eo / "library").exists():
            shutil.rmtree(eo / "library")
        # strip any bytecode that might have leaked and scrub host paths from text
        for d in (sc, eo):
            for p in list(d.rglob("__pycache__")):
                shutil.rmtree(p)
        for p in eo.rglob("*"):
            if p.is_file() and p.suffix.lower() in (".json", ".md", ".csv", ".txt"):
                t = p.read_text(encoding="utf-8")
                t2 = t.replace(str(input_dir), "/input").replace(str(out_dir), "/app/output")
                if t2 != t:
                    p.write_text(t2, encoding="utf-8")
        readme = ex / "README.md"
        readme.write_text(
            "# Examples (synthetic, self-authored)\n\n"
            "`synthetic_case/` is a fictional library used by `scripts/selfcheck.py`; it is NOT one of the\n"
            "official cases. `example_output/` is the text output produced by running the skill on it; the\n"
            "`library/` archive copies are omitted here to keep the package within the 50-file text-resource\n"
            "limit and are regenerated by `library_audit.py`. Binaries (previews, copied binary inputs) are\n"
            "never placed in the submission package.\n", encoding="utf-8")
        write_text(ex / "README.md",
                   "# Examples (synthetic, self-authored)\n\n"
                   "`synthetic_case/` is a fictional library used by `scripts/selfcheck.py`; it is NOT one of the\n"
                   "official cases. `example_output/` is the text output produced by running the skill on it\n"
                   "(previews / binaries are never placed in the submission package).\n")
        # sanity: examples text only
        bad = [p.as_posix() for p in ex.rglob("*") if p.is_file() and p.suffix.lower() in
               (".png", ".jpg", ".jpeg", ".pdf", ".docx", ".xlsx", ".pptx", ".zip", ".bin")]
        checks.ok("emit_examples:text_only", not bad, bad)

    passed, total = checks.done()
    print(f"RESULT: {'PASS' if passed == total else 'FAIL'} ({passed}/{total} checks)")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
