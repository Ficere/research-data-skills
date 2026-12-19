#!/usr/bin/env python3
"""Probe the runtime environment (no network, no file writes outside --work)."""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import platform
import shutil
import sys
from pathlib import Path

MODULES = ["csv", "json", "sqlite3", "hashlib", "difflib", "unicodedata", "yaml", "pandas",
           "numpy", "scipy", "matplotlib", "openpyxl", "docx", "fitz", "pdfplumber", "PIL",
           "sklearn", "chardet", "charset_normalizer"]
TOOLS = ["python3", "python", "pdftotext", "tesseract", "libreoffice", "soffice", "git",
         "sqlite3", "rsvg-convert", "cairosvg", "jq"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", default="/app/work")
    args = ap.parse_args()
    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    mods = {}
    for m in MODULES:
        spec = importlib.util.find_spec(m)
        mods[m] = bool(spec)
    report = {
        "python": sys.version.split()[0],
        "executable": sys.executable,
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cwd": os.getcwd(),
        "env": {k: os.environ.get(k, "") for k in ("HOME", "LANG", "LC_ALL", "PYTHONHASHSEED", "TZ")},
        "modules": mods,
        "tools": {t: shutil.which(t) for t in TOOLS},
        "input_dir": {"exists": Path("/input").exists(), "entries": sorted(
            p.name for p in Path("/input").iterdir())[:50] if Path("/input").exists() else []},
        "output_dir": {"exists": Path("/app/output").exists()},
        "stdlib_only_ok": True,
        "notes": [
            "the skill scripts use the Python standard library only",
            "no wall-clock timestamp is written into deliverables; file mtimes come from the input",
        ],
    }
    out = work / "env_report.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"python {report['python']} at {report['executable']}; input_exists={report['input_dir']['exists']}; "
          f"modules: " + ", ".join(k for k, v in mods.items() if v))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
