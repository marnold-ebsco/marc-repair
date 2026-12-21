# loadability_tests: FOLIO Data Import loadability suite

A repeatable, categorised set of MARC bib test records (one defect per record) and the tooling to load them,
read the results and write the reports. Re-run it after every major FOLIO upgrade, on each environment you care
about (we use bugfest-sunflower and bugfest-trillium), and compare with the previous run.

**Bibs only for now.** Each run creates about 1,300 instances in the test tenant. Every record carries the id
prefix `lt-` (001) and the title `Title of <id>.`, so anyone in the tenant can recognise and delete them.

## Contents

- [Layout](#layout)
- [Run checklist](#run-checklist)
- [Rules learned the hard way](#rules-learned-the-hard-way)
- [Retention (what is committed)](#retention-what-is-committed)
- [Regressions](#regressions)
- [Open items](#open-items)

## Layout

| path | what |
|---|---|
| `records/` | the 6 files to load (1-5 the original categories, 6 the encoding records, loaded alone because they can damage the importer's job log), plus `oversized.mrc` and `malformed.mrc` (each can abort a whole batch: load separately and last; `malformed.mrc` has a valid `lt-mal-ok-N` sentinel after every damaged record, so the log shows whether later records still load), each with a `.manifest.tsv` (record id, defect). Deterministic, committed |
| `build_parts.py` | the original five-part record builder (kept; every record comes from here) |
| `build.py` | re-cuts those records into the 6 category files (`records/`) |
| `analyze.py` | job-log JSON -> `runs/<run>/results.tsv` (one row per record) |
| `bundle.py` | collects the failing records of a run into `failing_bundle.mrc` |
| `collect_meta.py` | writes `runs/<run>/metadata.json` (module versions from the tenant API) |
| `report.py` | builds `reports/technical_report_<date>.md` and `plain_language_report_<date>.md` |
| `md_to_pdf.py` | renders the plain-language report to PDF |
| `probe_upload.py` | tries the Data Import upload API (see below) |
| `runs/<date>_<release>_runN/` | per-run results (`results.tsv`, `metadata.json`, bundles); `raw/` holds job logs and is not committed |
| `reports/` | generated reports |
| `regressions/<date>_<name>/` | write-up and repro file for each behaviour change found |

## Run checklist

Do all of this per environment. Work in WSL: `.venv/bin/python` from the repo root. Load ONE job at a time.

1. Upload and run the Data Import job for each of `records/1_*.mrc` .. `6_*.mrc`, in order, with the job profile
   *Default - Create instance and SRS MARC Bib*, waiting for each to finish before starting the next.
   Optionally load `oversized.mrc` last (it aborts its batch; its result has not been re-checked since 2026-12-16),
   then `malformed.mrc` (never loaded yet; `analyze.py` does not read it, so read its log by hand against the manifest).
   - The API upload (`probe_upload.py`) works as far as `processFiles`, but the job then stalls at
     NEW/INITIALIZATION on both releases, so use the Data Import UI.
2. Pull each job's log. An upload creates a parent job; read the **child** job: `/metadata-provider/jobExecutions`
   (`parentJobId`), then `/metadata-provider/jobLogEntries/{childId}` (`limit` 100, page with `offset`).
   `sourceRecordOrder` is the 0-based position in the file; the error text is in `error` or
   `relatedInstanceInfo.error`. Save as `runs/<run>/raw/log_<n>b.json` (n = 1..5) and run
   `analyze.py <run_dir> <log_dir> [old_failed.mrc]`.
3. `bundle.py <run_dir>` builds `failing_bundle.mrc`. Load it raw (the failures should hold in isolation).
4. Repair it: `.venv/bin/python marc_repair.py <run>/failing_bundle.mrc -o <run>/failing_bundle_repaired.mrc
   --no-profile --source-system sierra`, load the output, save both logs as `raw/log_bundle_raw.json` and
   `raw/log_bundle_repaired.json`. (`marc_repair`'s own log, PDF and `_added_default_008.txt` are written to
   `<run>/failing_bundle/`, a folder named after the input.)
5. `collect_meta.py <release> <run_dir>`.
6. Repeat on the other environment, then
   `report.py <date> <sunflower_run_dir> <trillium_run_dir>` (paths relative to `loadability_tests/`) and
   `md_to_pdf.py` for the plain-language report. Compare `results.tsv` with the previous run of the same
   environment and write up anything that changed under `regressions/`.
7. If a regression repro folder exists, load its `repro_records.mrc` first on the new release.

## Rules learned the hard way

- **Damaged records can "eat" an import.** Some kinds of structurally damaged record can cause Data Import to lose its place and "eat" the import: the whole file may be rejected (job in `ERROR` with `FILE_PROCESSING_ERROR`, 0 records processed, no job log), or the job may finish but with a log that is missing entries for records that were not damaged. We have not traced which kinds of damage are responsible. Seen with `malformed.mrc` (whole file rejected on both tenants, no log) and with a record that has a symbol subfield code (`$!`): the job finished but its log lost entries for other records, and the same file loaded twice gave different logs. That is why the risky encoding records live in their own file. Encoding records (NUL, ESC, invalid UTF-8, leader/09 mismatch) are the main suspects; details in `runs/2026-12-18_new_tests_findings.md`. Always compare the log's entry count with the manifest before trusting it.
- **One job at a time.** Five uploads at once truncated logs (a job reporting 201/270 with 134 log entries) and
  stalled two jobs at 96-98%. Each file loaded alone completed with a full log.
- The Data Import log names an array slot (`contributors[0].name`), not the MARC tag.
- On a stalled job, cancel it and reload; check the entry count against the manifest before trusting a log.
- Jobs of the first runs (and every probe) stay in the tenant; delete test jobs and instances when finished.

## Retention (what is committed)

Committed: `records/*.mrc` + manifests, per-run `results.tsv`, `metadata.json`, `failing_bundle*.mrc`, the
generated reports and the regression folders. Not committed: `runs/*/raw/` (job-log JSON).

## Regressions

- [2026-12-18 contributor name / mapping rules](regressions/2026-12-18_contributor_name_mapping_rules/README.md): a
  100/110/111 with an absent or empty `$a` loads on sunflower and is rejected on trillium. Cause: the trillium tenant
  stores pre-2023 mapping rules (tenant data, not the release). `marc_repair --remove-1xx-without-name` handles it.

## Open items

- (Done) `marc_repair --remove-1xx-without-name` handles the 100/110/111 regression; verified on trillium.
- Holdings and items are not covered yet.
- Run `rules_diff.py` for each environment: results depend on the tenant's stored MARC-to-instance mapping rules.
