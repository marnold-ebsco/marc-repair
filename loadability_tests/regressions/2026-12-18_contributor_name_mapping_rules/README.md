# Trillium rejects a 100/110/111 with no usable name: the tenant's stored mapping rules are old

Found 2026-12-18 by the loadability_tests suite. Status: **cause found** (a tenant mapping-rule difference, not a
release regression); `marc_repair` handles it (`--remove-1xx-without-name`, verified on trillium).

## Summary

A MARC bib record with a **100, 110 or 111 field whose `$a` is missing or empty** and that has only non-name
subfields (`$e`, `$0`, `$4`, and `$j`/`$q` for the 111):

| | bugfest-sunflower | bugfest-trillium |
|---|---|---|
| Data Import result | record **loads** | record is **discarded** |
| Error | none | `must not be null [contributors[0].name]` |
| Instance created | yes, with `contributors: []` | no instance, no SRS record |

On sunflower the unusable field is quietly skipped and everything else in the record (title, identifiers, ...)
arrives. On trillium the whole record is lost over a field that would have carried no information.

A smaller difference goes the other way: a name `$a` that is only a comma (for example `' , '`) fails on
sunflower and loads on trillium (6 records in the suite).

## Cause: the two tenants store different MARC-to-instance mapping rules

The rules that turn a MARC bib into an instance are **tenant data** (`GET /mapping-rules/marc-bib`, kept by
mod-source-record-manager), not code. For the contributor name of 100/110/111 they differ:

| setting on the `contributors.name` rule | module default (SRM 3.10.14 and 4.0.5) | sunflower tenant | trillium tenant |
|---|---|---|---|
| `requiredSubfield` | `["a"]` | `["a"]` | **none** |
| name normalisation | `trim_punctuation` | `trim_punctuation` | **`trim_period, trim`** |

- **Why the record is rejected on trillium:** with no required `$a`, a contributor is built from a field that has
  none, its name is null, and inventory-storage rejects the instance. With `requiredSubfield: ["a"]` (sunflower,
  and the current default) the contributor is simply not built when there is no `$a`.
- **Why a lone comma loads on trillium:** `trim_period, trim` does not strip a trailing comma, so `,` survives as a
  name; `trim_punctuation` strips it to nothing.
- **7xx contributors** never had the required-`$a` setting, so they fail on both tenants when they have no name.
- **Both tenants run the same module defaults.** The module's own default rules have the `["a"]` requirement in
  both versions (3.10.14 and 4.0.5). Sunflower's stored rules equal the defaults apart from three local additions
  (856, 907, 998). Trillium's stored rules differ from its defaults in **15 places across 11 tags** (050, 060, 082,
  090, 100, 110, 111, 700, 710, 711, 720). `../../rules_diff.py` regenerates this; the numbers are in each run's
  `metadata.json` (`mapping_rules_vs_default`).

### How old are trillium's rules?

The history of the module's default rules file (`marc_bib_rules.json`) shows trillium's contributor-name settings
match the defaults as they were **before June 2023**:

| date | commit | effect on the 100 name rule |
|---|---|---|
| 2023-04-06 | MODDICORE-323 | `trim_period, trim`, no required subfield (trillium's state) |
| 2023-06-08 | MODDICORE-347 | normalisation changes to `trim_punctuation` |
| 2023-12-07 | MODSOURMAN-1085, "MARC record with a 100 tag without a $a is being discarded on import" | adds `requiredSubfield: ["a"]` (the fix for this very case) |

So FOLIO already knew about, and fixed, this behaviour in the default rules in December 2023. Trillium's tenant
simply still has the older rules. That commit changed only the default rules file (no migration script in it), so
a tenant that already stores the older rules keeps them unless they are refreshed some other way. We did not check
whether other changes migrate stored rules.

Not known: why this tenant has the old rules (never refreshed, or restored/customised from an old snapshot).

## Scope (from the full suite, 1,270 records, run 2026-12-18)

- 25 records load on sunflower and fail on trillium as delivered: 100, 110 and 111 with an absent or empty `$a`
  plus only non-name subfields.
- A further 22 have a whitespace-only or `.`-only `$a` plus the same kind of subfields. As delivered they fail on
  **both** tenants. `marc_repair` (before the new switch) removed the junk `$a` and kept the rest of the field,
  which then loaded on sunflower and failed on trillium. So 47 records still failed on trillium after the first
  repair (job 13885: 21 in the 111, 13 in the 100, 13 in the 110).
- 7xx fields with no usable name fail on **both**; every other category behaves identically.

Evidence: `../../runs/2026-12-18_sunflower_run1/results.tsv` and `../../runs/2026-12-18_trillium_run1/results.tsv`
(one row per record), with module versions and the rule differences in each `metadata.json`.

## How to replicate

Files in this folder:
- `repro_records.mrc`: 10 records (a control with no 1xx, a good 100, the affected shapes, and one for the
  opposite direction). Every record has 001 `lt-reg-*`, a valid 008, a 245 and a 907 `$a`.
- `repro_records.manifest.tsv`: what each record tests and the expected result on each tenant.
- `build_repro.py`: regenerates the file (deterministic).

Steps (the same on any tenant):

1. In **Data Import**, upload `repro_records.mrc` and run it with *Default - Create instance and SRS MARC Bib*.
   Load only this file; avoid other imports at the same time.
2. Open the job log. Note which records were created and which discarded, with the error text.
3. In **Inventory**, search for `Title of lt-reg-` and open each instance's *Contributors*.
4. Read the tenant's rules: `GET /mapping-rules/marc-bib`, tag `100`, the entity with target
   `contributors.name`: `requiredSubfield` should be `["a"]`. Or run `../../rules_diff.py <release> <run_dir>`.

| record | tenant with current default rules (sunflower) | tenant with the older rules (trillium) |
|---|---|---|
| `lt-reg-control`, `lt-reg-100-ok` | created (the 100-ok has contributor "Smith, Jane,") | created (same) |
| `lt-reg-100-absent-a-e`, `-empty-a-e`, `-empty-a-0`, `lt-reg-110-absent-a-4`, `lt-reg-111-absent-a-j` | created, **no contributors** | **discarded**: `must not be null [contributors[0].name]` |
| `lt-reg-100-ws-a-e`, `lt-reg-100-dot-a-e` | discarded: same error | discarded: same error |
| `lt-reg-100-comma-a` | discarded: same error | created |

**Confirmed 2026-12-18:** loaded on both tenants (sunflower job 32458, trillium job 13888); every record behaved as
the table says. The whitespace and `.` cases become the same shape as the absent-`$a` records once the junk `$a` is
removed, so after `marc_repair` they load on sunflower and (without the new switch) failed on trillium.

## Impact, workaround and fix

- On a tenant with the older rules the **whole bib record** is discarded (title, identifiers, everything), not just
  the field. On a tenant with the current default rules the empty field is harmless.
- **Fix in the tenant:** refresh the tenant's mapping rules to the current defaults (an administrator action that
  replaces any local customisation; not done here, since these are shared test tenants).
- **Fix in the data:** `marc_repair --remove-1xx-without-name` (on by default) removes such a field. The 350 trillium
  failures, repaired with it, loaded with **0 errors** (trillium job 13891); before the change 47 of the same 350
  still failed after repair. It is safe on either kind of tenant, since the field carries no name.

## Investigation notes (ruled out)

Before the rules were compared, the 4.4.9 -> 5.0.0 mapping-library diff, `mod-inventory`'s
`CreateInstanceEventHandler` and the DTO change were checked for contributor handling, and nothing relevant was
found. The difference is in data (the stored rules), not in code.

## Follow-up

- Optionally tell the bugfest administrators that bugfest-trillium stores pre-2023 mapping rules, since that changes
  what every Data Import test there shows. Nothing has been reported to FOLIO.
- Re-run the suite, and `rules_diff.py`, after each tenant upgrade or rule refresh.