# Examples (synthetic, self-authored)

`synthetic_case/` holds fictional CSV snapshots (iris/wine/concrete shapes), a data dictionary
and analysis requests. It is NOT one of the official cases. SQLite databases (`wine.sqlite`,
`lab.db`) are binaries and are therefore generated at runtime by `scripts/selfcheck.py` (not
shipped in the text-only examples). `example_output/` is the text output of running the skill
on it (generated code, execution log, verification, report, result.json).
