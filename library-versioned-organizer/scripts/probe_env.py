#!/usr/bin/env python3
"""Probe the runtime: Python version, PDF/DOCX extraction libraries and binaries.

Usage: python3 scripts/probe_env.py [--work DIR]
Writes <work>/env_report.json and prints a summary. Never fails hard.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import platform
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import mllib as L  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", default="/app/work")
    a = ap.parse_args()
    mods = ["pypdf", "PyPDF2", "fitz", "pdfplumber", "docx", "openpyxl"]
    bins = ["pdftotext", "mutool", "qpdf", "tesseract", "pandoc"]
    report = {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "modules": {m: importlib.util.find_spec(m) is not None for m in mods},
        "binaries": {b: shutil.which(b) for b in bins},
        "pdf_routes": [],
    }
    if report["binaries"]["pdftotext"]:
        report["pdf_routes"].append("pdftotext")
    if report["modules"]["pypdf"]:
        report["pdf_routes"].append("pypdf")
    if report["modules"]["fitz"]:
        report["pdf_routes"].append("fitz")
    if report["modules"]["pdfplumber"]:
        report["pdf_routes"].append("pdfplumber")
    report["pdf_routes"].append("builtin")
    if report["modules"]["docx"]:
        report["docx_routes"] = ["python-docx", "builtin"]
    else:
        report["docx_routes"] = ["builtin"]
    L.write_json(Path(a.work) / "env_report.json", report)
    print("python      :", report["python"])
    print("modules     :", json.dumps(report["modules"]))
    print("binaries    :", json.dumps({k: bool(v) for k, v in report["binaries"].items()}))
    print("pdf routes  :", " > ".join(report["pdf_routes"]))
    print("docx routes :", " > ".join(report["docx_routes"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
