# Cleaning workorder (synthetic example)

- Decode each table (GB18030, UTF-8 with a mojibake header) and output UTF-8 CSV files.
- Report all concentrations in mg/L (convert µg/mL 1:1 to mg/L); dates as ISO YYYY-MM-DD.
- Do not impute missing values and do not infer population statistics.
- Deduplicate by sample_id, keep the most complete row.
- Flag values outside the dictionary/QC ranges; record every change.
