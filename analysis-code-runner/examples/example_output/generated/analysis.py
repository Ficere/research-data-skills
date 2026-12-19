#!/usr/bin/env python3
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

PLAN_SHA_PLACEHOLDER = "9a911f2372d67e30a06dba864aeb2ae2d973e705a3524ba6f4ee3e2d6461bf85"
LIB_SHA_PLACEHOLDER = "19f31271ec4b677623bfaa9bf93e52faf9cf99346185a55fe209a8f8402dc6e1"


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
