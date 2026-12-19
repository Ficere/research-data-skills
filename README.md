# Research Data Skills

Reusable Agent Skills for research data operations. Each directory is a self-contained skill
(`SKILL.md` + standard-library Python scripts + reference/templates + synthetic examples).

| Directory | Skill | What it does |
|---|---|---|
| `library-ingest-versioning` | research-library-ingest | Inventory a research document library by content hash, detect duplicates/aliases, rebuild version chains from administrative notes, extract metadata with provenance, answer search questions with verbatim evidence, archive copies with an operation log and recovery plan |
| `data-cleaning-qc` | research-data-cleaning-qc | Clean tabular research data with injected storage/encoding faults: dictionary-driven decoding, sentinel-aware missingness (no imputation), unit/QC rules, deduplication by real keys, and a quality report whose numbers are self-checked against the output tables |
| `analysis-code-runner` | research-analysis-code-runner | Generate, run, debug and verify research analysis code on UCI datasets and SQLite databases: environment probe, reproducible plan, executed code with command/exit logs, result verification against raw data, and honest partial results |

All scripts use the Python standard library only. Examples are synthetic and self-authored;
they are not official cases or answers.
| `library-versioned-organizer` | research-materials-versioned-library | Organise a research file library as copies: hash-first dedupe, version chains from administrative notes, metadata with provenance, classification/naming, operation log, evidence-grounded search answers, hash-verified recovery/index rebuild, read-only gate (skill variant with copy-tree library, per-file index, recovery) |
