#!/usr/bin/env python3
"""Synthetic end-to-end self-check for the research-materials library skill.

Run: PYTHONDONTWRITEBYTECODE=1 python3 scripts/selfcheck.py --work /tmp/lib-selfcheck
Builds a small 11-file library (2 protocol versions with an admin version note,
an exact duplicate, metadata table, CSV data, a summary, a corrupt PDF, task.md,
case.json, workorder), runs the full pipeline and asserts outputs, recovery and
negative gates. No hidden/formal case is used.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PY = sys.executable


def run(script, *args, check=False):
    r = subprocess.run([PY, str(HERE / script), *[str(a) for a in args]],
                       capture_output=True, text=True,
                       env={"PYTHONDONTWRITEBYTECODE": "1",
                            "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"})
    if check and r.returncode != 0:
        raise SystemExit(f"{script} failed: {r.stdout[-1500:]}\n{r.stderr[-800:]}")
    return r


def wjson(p, o):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(o, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def make_docx(path: Path, paragraphs: list[str]):
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    xml = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
           f"<w:body>{body}</w:body></w:document>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="xml" ContentType="application/xml"/></Types>')
        z.writestr("_rels/.rels", '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>')
        z.writestr("word/document.xml", xml)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", default="/tmp/lib-selfcheck")
    a = ap.parse_args()
    base = Path(a.work)
    if base.exists():
        shutil.rmtree(base)
    inp, work, out = base / "input", base / "work", base / "output"
    inp.mkdir(parents=True)
    checks = []

    def ok(name, cond, detail=""):
        checks.append((name, bool(cond)))
        print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if (detail and not cond) else ""))

    # ------------------------------------------------------------- synthetic input
    (inp / "task.md").write_text(
        "# Synthetic library task\n\nOrganize the shared folder, keep version relations, "
        "answer the search questions and keep a recovery log.\n", encoding="utf-8")
    wjson(inp / "case.json", {
        "case_id": "SELF-LIB-01",
        "output_contract": {"library_index": "library_index.json", "manifest": "manifest.csv",
                            "operations_log": "operations_log.json", "version_graph": "version_graph.json",
                            "search_answers": "search_answers.json", "handover": "handover.md"},
        "workorder": "Deduplicate, rebuild version chains from admin notes, answer questions.",
        "organization_rules": {"categories": [
            {"name": "protocols", "keywords": ["protocol", "sop"]},
            {"name": "data", "extensions": ["csv"]},
            {"name": "reports", "keywords": ["summary", "report"]},
        ]},
        "version_notes": ["smith2023_protocol_v2.docx supersedes smith2023_protocol_v1.docx"],
        "aliases": {"pilot_data.csv": ["pilot_data_backup.csv"]},
        "questions": [
            {"query_id": "Q1", "question": "What is the latest version of the Smith 2023 protocol?"},
            {"query_id": "Q2", "question": "Are there duplicate files in the library?"},
            {"query_id": "Q3", "question": "Which files are aliases or renamed copies?"},
            {"query_id": "Q4", "question": "Which protocol mentions magnetic beads for DNA extraction?"},
            {"query_id": "Q5", "question": "Which files could not be read?"},
        ],
        "metadata": [
            {"file": "smith2023_protocol_v1.docx", "title": "Smith 2023 DNA extraction protocol",
             "authors": "Smith J; Lee K", "year": 2023, "doi": "10.1000/synthetic.protocol"},
            {"file": "smith2023_protocol_v2.docx", "title": "Smith 2023 DNA extraction protocol",
             "authors": "Smith J; Lee K", "year": 2023, "doi": "10.1000/synthetic.protocol"},
            {"file": "pilot_data.csv", "title": "Pilot data 2023", "authors": "Smith J", "year": 2023},
            {"file": "results_summary.md", "title": "Results summary 2024", "authors": "Lee K", "year": 2024},
        ],
    })
    make_docx(inp / "smith2023_protocol_v1.docx", [
        "Smith 2023 DNA extraction protocol — version 1",
        "Use 10 mL lysis buffer and magnetic beads for DNA extraction.",
        "Incubate at 56 C for 30 minutes.",
    ])
    make_docx(inp / "smith2023_protocol_v2.docx", [
        "Smith 2023 DNA extraction protocol — version 2",
        "Use 20 mL lysis buffer and magnetic beads for DNA extraction.",
        "Incubate at 56 C for 45 minutes; added a wash step.",
    ])
    (inp / "admin_version_notes.md").write_text(
        "# Administrative version notes\n\n"
        "- smith2023_protocol_v2.docx supersedes smith2023_protocol_v1.docx (updated lysis volume and incubation time).\n"
        "- pilot_data_backup.csv is an alias of pilot_data.csv.\n", encoding="utf-8")
    (inp / "pilot_data.csv").write_text(
        "sample_id,yield_ng,conc_ng_ul\nS01,420,14.0\nS02,380,12.7\nS03,510,17.0\n", encoding="utf-8")
    (inp / "pilot_data_backup.csv").write_text(
        "sample_id,yield_ng,conc_ng_ul\nS01,420,14.0\nS02,380,12.7\nS03,510,17.0\n", encoding="utf-8")
    (inp / "results_summary.md").write_text(
        "# Results summary\n\nIn 2024 we processed 3 pilot samples. Mean yield was 436.7 ng. "
        "All samples used the magnetic beads DNA extraction workflow.\n", encoding="utf-8")
    (inp / "corrupt_scan.pdf").write_bytes(b"%PDF-1.4\n" + b"\x00\x01\x02 corrupted scan bytes\n")
    (inp / "metadata.csv").write_text(
        "file,title,authors,year,doi\n"
        "smith2023_protocol_v1.docx,Smith 2023 DNA extraction protocol,Smith J; Lee K,2023,10.1000/synthetic.protocol\n"
        "smith2023_protocol_v2.docx,Smith 2023 DNA extraction protocol,Smith J; Lee K,2023,10.1000/synthetic.protocol\n"
        "pilot_data.csv,Pilot data 2023,Smith J,2023,\n", encoding="utf-8")
    (inp / "workorder.md").write_text(
        "# Workorder\n\n1. Copy into a library tree.\n2. Keep superseded versions.\n3. Answer Q1-Q5.\n", encoding="utf-8")
    n_inputs = len(list(inp.iterdir()))

    # ------------------------------------------------------------------ run pipeline
    run("probe_env.py", "--work", work, check=True)
    r = run("discover_input.py", "--input", inp, "--work", work)
    ok("discover exits 0", r.returncode == 0, r.stderr[-400:])
    info = json.loads((work / "case_info.json").read_text())
    ok("case_id detected", info["case_id"] == "SELF-LIB-01", info.get("case_id"))
    ok("5 questions parsed", len(info["questions"]) == 5, str(len(info["questions"])))
    ok("contract mapped", info["contract_fields"][0]["candidate_files"] == ["library_index.json"], str(info["contract_fields"]))
    r = run("index_library.py", "--input", inp, "--work", work)
    ok("index_library exits 0", r.returncode == 0, r.stdout[-800:] + r.stderr[-400:])
    lib = json.loads((work / "library.json").read_text())
    ok("all inputs indexed", len(lib["records"]) == n_inputs and lib["counts"]["files"] == len(lib["records"]),
       f"{len(lib['records'])} vs {n_inputs}")
    rec_by_name = {r_["name"]: r_ for r_ in lib["records"]}
    ok("docx extracted (2 versions)", all(rec_by_name[n]["readable"] for n in
                                          ("smith2023_protocol_v1.docx", "smith2023_protocol_v2.docx")))
    ok("corrupt PDF marked unreadable", not rec_by_name["corrupt_scan.pdf"]["readable"])
    ok("version note edges found", any(e["newer"] == rec_by_name["smith2023_protocol_v2.docx"]["file_id"]
                                       and e["older"] == rec_by_name["smith2023_protocol_v1.docx"]["file_id"]
                                       for e in lib["supersedes_edges"]), str(lib["supersedes_edges"]))
    r = run("plan_organization.py", "--work", work)
    ok("plan exits 0", r.returncode == 0, r.stdout[-800:] + r.stderr[-400:])
    plan = json.loads((work / "plan.json").read_text())
    ok("one duplicate deduped", plan["counts"]["dedupe"] == 1 and
       any(o["source"] == "pilot_data_backup.csv" and o["action"] == "dedupe" for o in plan["operations"]),
       json.dumps(plan["counts"]))
    ok("task/case skipped", plan["counts"]["skip"] == 2 and
       {o["source"] for o in plan["operations"] if o["action"] == "skip"} == {"task.md", "case.json"})
    fam_v = next(f for f in plan["families"] if any(m["name"] == "smith2023_protocol_v2.docx" for m in f["members"]))
    ok("v2 is current, v1 superseded", rec_by_name["smith2023_protocol_v2.docx"]["file_id"] == fam_v["current"] and
       fam_v["order"][0] == rec_by_name["smith2023_protocol_v2.docx"]["file_id"] and len(fam_v["members"]) == 2,
       str(fam_v["order"]))
    ok("version evidence recorded", any("supersedes" in (s.get("evidence") or "") for s in fam_v["supersedes"]),
       str(fam_v["supersedes"]))
    targets = {o["source"]: o["target"] for o in plan["operations"] if o["action"] == "copy"}
    ok("category + canonical naming", targets["smith2023_protocol_v2.docx"].startswith("library/protocols/2023_smith")
       and targets["pilot_data.csv"].startswith("library/data/2023_")
       and "corrupt_scan.pdf" in targets and targets["corrupt_scan.pdf"].startswith("library/_unreadable/"),
       str(targets))
    ok("admin files to _admin", targets["metadata.csv"].startswith("library/_admin/")
       and targets["admin_version_notes.md"].startswith("library/_admin/")
       and targets["workorder.md"].startswith("library/_admin/"), str(targets))
    ok("superseded in _versions", "_versions/" in targets["smith2023_protocol_v1.docx"], targets["smith2023_protocol_v1.docx"])
    r = run("apply_plan.py", "--input", inp, "--work", work, "--output", out)
    ok("apply exits 0", r.returncode == 0, r.stdout[-800:] + r.stderr[-400:])
    log = json.loads((out / "operations_log.json").read_text())
    ok("8 copies done + 1 dedupe + 2 skip", log["summary"]["by_status"].get("done") == 8 and
       log["summary"]["by_status"].get("skipped") == 3, json.dumps(log["summary"]))
    idx = json.loads((out / "index.json").read_text())
    ok("index has 8 library files", idx["n_files"] == 8 and len(idx["entries"]) == 8, str(idx["n_files"]))
    ok("index entry has aliases for duplicate", any(e["source_path"] == "pilot_data.csv" and
                                                    any(a["input_path"] == "pilot_data_backup.csv" for a in e["aliases"])
                                                    for e in idx["entries"]))
    ok("manifest exists", (out / "manifest.csv").is_file() and (out / "manifest.csv").stat().st_size > 0)
    r = run("answer_queries.py", "--work", work, "--output", out)
    ok("answer_queries exits 0", r.returncode == 0, r.stdout[-800:] + r.stderr[-400:])
    ans = json.loads((out / "search_answers.json").read_text())
    byq = {x["query_id"]: x for x in ans["answers"]}
    ok("Q1 latest version -> v2", byq["Q1"]["intent"] == "latest_version" and byq["Q1"]["status"] == "answered"
       and "v2" in byq["Q1"]["answer"] and any("v2" in (e.get("library_path") or "") for e in byq["Q1"]["evidence"]),
       json.dumps(byq["Q1"], ensure_ascii=False)[:500])
    ok("Q2 duplicates -> pilot backup", byq["Q2"]["intent"] == "duplicates" and "pilot_data_backup.csv" in byq["Q2"]["answer"],
       byq["Q2"]["answer"])
    ok("Q3 aliases answered", byq["Q3"]["intent"] == "alias" and "pilot_data_backup.csv" in byq["Q3"]["answer"],
       byq["Q3"]["answer"])
    ok("Q4 content search hits protocol", byq["Q4"]["intent"] == "content" and byq["Q4"]["status"] == "answered"
       and "magnetic beads" in " ".join(e.get("quote", "") for e in byq["Q4"]["evidence"]).lower(),
       json.dumps(byq["Q4"], ensure_ascii=False)[:400])
    ok("Q5 unreadable -> corrupt PDF", byq["Q5"]["intent"] == "unreadable" and "corrupt_scan.pdf" in byq["Q5"]["answer"],
       byq["Q5"]["answer"])
    # baseline verify (before assemble, result.json missing -> expected fail on result only)
    r = run("verify_outputs.py", "--input", inp, "--work", work, "--output", out)
    ok("verify before assemble passes with result warning", r.returncode == 0 and
       "RESULT_NOT_YET" in r.stdout and all(k not in r.stdout for k in ("COPY_TARGET", "EXTRA", "EVIDENCE_QUOTE")),
       r.stdout[-1000:])
    r = run("assemble_outputs.py", "--input", inp, "--work", work, "--output", out)
    ok("assemble exits 0", r.returncode == 0, r.stdout[-800:] + r.stderr[-300:])
    res = json.loads((out / "result.json").read_text())
    ok("result has case_id + contract fields + status ok", res["case_id"] == "SELF-LIB-01" and res["status"] == "ok"
       and res["library_index"] == "library_index.json" and res["manifest"] == "manifest.csv"
       and res["operations_log"] == "operations_log.json" and res["version_graph"] == "version_graph.json"
       and res["search_answers"] == "search_answers.json" and res["handover"] == "handover.md",
       json.dumps(res.get("outputs")))
    ok("contract files exist", all((out / f).is_file() and (out / f).stat().st_size > 0
                                   for f in ("library_index.json", "manifest.csv", "operations_log.json",
                                             "version_graph.json", "search_answers.json", "handover.md")))
    r = run("verify_outputs.py", "--input", inp, "--work", work, "--output", out)
    ok("final verify passes", r.returncode == 0 and "RESULT: PASS" in r.stdout, r.stdout[-1000:])

    # ------------------------------------------------------------------ recovery
    rec_out = base / "output_recover"
    shutil.copytree(out, rec_out)
    tgt_v2 = targets["smith2023_protocol_v2.docx"]
    (rec_out / tgt_v2).unlink()
    tgt_sum = targets["results_summary.md"]
    (rec_out / tgt_sum).write_text("tampered content", encoding="utf-8")
    r = run("apply_plan.py", "--input", inp, "--work", work, "--output", rec_out, "--recover")
    ok("recover exits 0", r.returncode == 0, r.stdout[-800:] + r.stderr[-300:])
    rec = json.loads((rec_out / "recovery_report.json").read_text())
    ok("recover restored 2 files", rec["restored"] == 2 and rec["unrecoverable"] == 0 and rec["status"] == "ok",
       json.dumps({k: rec[k] for k in ("checked", "intact", "restored", "unrecoverable")}))
    ok("recovered files match source hashes",
       hashlib.sha256((rec_out / tgt_v2).read_bytes()).hexdigest() == hashlib.sha256((inp / "smith2023_protocol_v2.docx").read_bytes()).hexdigest()
       and (rec_out / tgt_sum).read_text() != "tampered content")
    r = run("verify_outputs.py", "--input", inp, "--work", work, "--output", rec_out)
    ok("verify after recovery passes", r.returncode == 0 and "RESULT: PASS" in r.stdout, r.stdout[-800:])
    # unrecoverable case: delete a target and its /input source
    unrec_in = base / "input_missing"
    shutil.copytree(inp, unrec_in)
    unrec_out = base / "output_missing"
    shutil.copytree(out, unrec_out)
    (unrec_out / targets["pilot_data.csv"]).unlink()
    (unrec_in / "pilot_data.csv").unlink()
    # also remove any same-hash copy from the library to force unrecoverable
    r = run("apply_plan.py", "--input", unrec_in, "--work", work, "--output", unrec_out, "--recover")
    ok("recover marks missing source unrecoverable", r.returncode == 1 and
       json.loads((unrec_out / "recovery_report.json").read_text())["unrecoverable"] >= 1,
       r.stdout[-500:])

    # ------------------------------------------------------------------ negatives
    def neg(name, mutate, expect_code):
        o2 = base / f"neg_{name}"
        if o2.exists():
            shutil.rmtree(o2)
        shutil.copytree(out, o2)
        mutate(o2)
        rr = run("verify_outputs.py", "--input", inp, "--work", work, "--output", o2)
        ok("negative:" + name, rr.returncode == 1 and expect_code in rr.stdout, rr.stdout[-700:])

    neg("tampered_copy", lambda o: (o / targets["pilot_data.csv"]).write_text("hacked\n"), "COPY_TARGET")
    neg("orphan_file", lambda o: (o / "library" / "extra.txt").write_text("x"), "NO_ORPHAN_FILES")
    neg("fabricated_quote",
        lambda o: (lambda d: (d["answers"][0]["evidence"].append({"file_id": "F01", "library_path": "x", "source_path": "x",
                                                                   "locator": "line 1", "quote": "this quote does not exist anywhere",
                                                                   "sha256": "00"}), wjson(o / "search_answers.json", d)))(
            json.loads((o / "search_answers.json").read_text())), "EVIDENCE_QUOTE")
    neg("dropped_answer",
        lambda o: (lambda d: (d["answers"].pop(), wjson(o / "search_answers.json", d)))(
            json.loads((o / "search_answers.json").read_text())), "ANSWER_Q")

    print(f"\nRESULT: {'PASS' if all(c[1] for c in checks) else 'FAIL'} ({sum(1 for c in checks if c[1])}/{len(checks)} checks)")
    return 0 if all(c[1] for c in checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
