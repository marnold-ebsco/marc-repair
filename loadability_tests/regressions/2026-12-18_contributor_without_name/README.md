# Regression: a 100/110/111 with no usable name now rejects the whole record (sunflower -> trillium)

Found 2026-12-18 by the loadability_tests suite. Status: **observed and reproducible; cause not confirmed.**

## Summary

A MARC bib record with a **100, 110 or 111 field whose `$a` is missing or empty** and that has only non-name
subfields (`$e`, `$0`, `$4`, and `$j`/`$q` for the 111):

| | bugfest-sunflower | bugfest-trillium |
|---|---|---|
| Data Import result | record **loads** | record is **discarded** |
| Error | none | `must not be null [contributors[0].name]` |
| Instance created | yes, with `contributors: []` | no instance, no SRS record |

On sunflower the unusable field is quietly dropped and everything else in the record (title, identifiers, ...)
arrives. On trillium the whole record is lost over a field that would have carried no information. In both
releases the stored instance never held a contributor with a name, so nothing useful was lost on sunflower.

A smaller change goes the other way: a name field whose `$a` is only a comma (for example `' , '`) fails on
sunflower and loads on trillium (6 records in the suite; 700/710/711/720 `$a` `,` and 100/700 `$a` `' , '`).

## Scope (from the full suite, 1,270 records, run 2026-12-18)

- 25 records load on sunflower and fail on trillium as delivered: 100, 110 and 111 with an absent or empty `$a`
  plus only non-name subfields.
- A further 22 records have a whitespace-only or `.`-only `$a` plus the same kind of subfields. As delivered
  they fail on **both** releases. `marc_repair` removes the junk `$a` and keeps the rest of the field, which then
  loads on sunflower (the same shape as the 25 above) and fails on trillium. So after `marc_repair`'s repair,
  47 records in the suite still fail on trillium (job 13885: 21 in the 111, 13 in the 100, 13 in the 110).
- 7xx fields (700/710/711/720) with no usable name fail on **both** releases, so they are not part of this regression.
- Every other category in the suite behaves identically on both releases.

Evidence: `../../runs/2026-12-18_sunflower_run1/results.tsv` and `../../runs/2026-12-18_trillium_run1/results.tsv`
(one row per record: outcome and error class). Raw job logs are in each run's `raw/` folder (not committed).

## Environments (Settings > Software versions, via the tenant's entitlements API)

| module | sunflower | trillium |
|---|---|---|
| mod-source-record-manager | 3.10.14 | 4.0.5 |
| data-import-processing-core (library inside SRM) | 4.4.9 | 5.0.0 |
| mod-inventory | 21.1.24 | 22.0.7 |
| mod-inventory-storage | 29.0.23 | 30.0.10 |
| mod-source-record-storage | 5.10.16 | 6.0.5 |
| mod-data-import | 3.3.6 | 3.4.1 |
| mod-di-converter-storage | 2.4.3 | 2.5.0 |

Tenant `fs09000000` on `https://kong-bugfest-<release>.int.aws.folio.org`, login `folio`.
Job profile: *Default - Create instance and SRS MARC Bib*.

## How to replicate

Files in this folder:
- `repro_records.mrc`: 10 records (one control with no 1xx, one with a good 100, the 7 affected shapes, and one
  record for the opposite direction). Every record has 001 `lt-reg-*`, a valid 008, a 245 and a 907 `$a`.
- `repro_records.manifest.tsv`: for each record, what it tests and what we expect on each release.
- `build_repro.py`: regenerates the file (deterministic).

Steps (the same on both tenants):

1. In **Data Import**, upload `repro_records.mrc` and run it with the job profile
   *Default - Create instance and SRS MARC Bib*. Load only this file; avoid running other imports at the same time.
2. When the job finishes, open the job's **log**. Note which records are *created* and which are *discarded*,
   and the error text of each discarded record.
3. In **Inventory**, search for `Title of lt-reg-` to see the instances that were created and open the
   *Contributors* section of each.
4. Compare with the manifest.

Expected result:

| record | sunflower | trillium |
|---|---|---|
| `lt-reg-control`, `lt-reg-100-ok` | created (the 100-ok has contributor "Smith, Jane,") | created (same) |
| `lt-reg-100-absent-a-e`, `-empty-a-e`, `-empty-a-0`, `lt-reg-110-absent-a-4`, `lt-reg-111-absent-a-j` | created, **no contributors** | **discarded**: `must not be null [contributors[0].name]` |
| `lt-reg-100-ws-a-e`, `lt-reg-100-dot-a-e` | discarded: same error | discarded: same error (not a difference as delivered; see the repair note) |
| `lt-reg-100-comma-a` | discarded: same error | created |

Repair note: after `marc_repair` removes the junk `$a` from `lt-reg-100-ws-a-e` and `lt-reg-100-dot-a-e`, they
become the same shape as the absent-`$a` records, so they load on sunflower and fail on trillium.

API check of the stored contributors (any tenant): `GET /inventory/instances?query=title=="Title of lt-reg-100-empty-a-e."`
and read `contributors`. On sunflower it is `[]`, for the control as well.

**Confirmed 2026-12-18:** the 10 records were loaded on both tenants (sunflower job 32458, trillium job 13888) and
every record behaved as the table above says. Sunflower shows 3 errors (`-ws-a-e`, `-dot-a-e`, `-comma-a`),
all expected; trillium shows 7 (the five regression records plus `-ws-a-e` and `-dot-a-e`). The expected column
was first derived from suite records with the same field shape (manifest's last column). On a later run, load
this file first and update the manifest if anything differs.

## What we know about the cause

Confirmed:
- The error text comes from record validation when the instance is posted to inventory-storage; it is not one of
  the data-import "Mapped Instance is invalid" checks (those cover only title, instance type and UUID fields).
- The 4.4.9 -> 5.0.0 mapping library diff has no change to contributor, name or blank-value handling; the mapper
  changes in it are logging only. `mod-inventory`'s `CreateInstanceEventHandler` changed only in logging and
  a request-id header between 21.1.24 and 22.0.7.

Not confirmed:
- The most plausible area is the change in data-import-processing-core 5.0.0 that replaced its own instance
  schemas with the `mod-inventory-storage-dto` classes (MODDICORE-492) along with the Vert.x 5 / RMB 36 upgrade
  (MODDICORE-468). Something that dropped an empty contributor before storage on sunflower no longer does on
  trillium. We did not find that code. Open items: how the mapped JSON is converted to the instance object, and
  inventory-storage 29 -> 30 request handling.

## Impact and workaround

- Data loss: on trillium, the entire bib record is discarded (title, identifiers, holdings links, everything),
  not just the field. On sunflower the empty field was harmless.
- Workaround before loading: remove any 100/110/111 that has no name text in `$a` (and no name-bearing subfield).
  `marc_repair --remove-1xx-without-name` (on by default) does this; see "Follow-up" below. Before 2026-12-18
  `marc_repair` only flagged such fields and left them in place.

## Follow-up

- **Done and verified (2026-12-18):** `marc_repair` now has `--remove-1xx-without-name` (default on; category
  `removed_1xx_without_name`). It removes a 100/110/111 when `$a` is absent, empty or unusable and no name-bearing
  subfield is left; this field carries no name, and Sunflower already discards it. The 350 trillium failures,
  repaired with it, loaded with **0 errors** (trillium job 13891). Before the change 47 of the same 350 still
  failed after repair (job 13885).
- If FOLIO should look at it: ask on the FOLIO data-import channel or open an issue against
  `mod-source-record-manager` / `mod-inventory-storage` using the summary and replication steps above.
  Nothing has been reported yet.
- Re-run the suite on the next FOLIO release to see whether the behaviour changes again.