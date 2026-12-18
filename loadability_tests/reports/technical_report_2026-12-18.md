# FOLIO Data Import loadability test report - 2026-12-18

Environments: **bugfest-sunflower** and **bugfest-trillium** (tenant `fs09000000`). Records tested: 1270 MARC bibliographic records, one defect each, loaded with the job profile *Default - Create instance and SRS MARC Bib*, one job at a time. Run folders: `runs/2026-12-18_sunflower_run1`, `runs/2026-12-18_trillium_run1`.

## Contents

1. [Summary](#1-summary)
2. [What breaks Data Import, and why](#2-what-breaks-data-import-and-why)
3. [Sunflower versus trillium](#3-sunflower-versus-trillium)
4. [Defects that look fatal but load](#4-defects-that-look-fatal-but-load)
5. [Changes since the last run](#5-changes-since-the-last-run)
6. [Repair check: failing records re-loaded as delivered and repaired](#6-repair-check)
7. [Environment and module versions](#7-environment-and-module-versions)
8. [Appendices: every record, by file](#8-appendices-every-record-by-file)
    - [Appendix A: Core fields, identifiers and record structure](#appendix-a)
    - [Appendix B: Main-entry contributors (100, 110, 111, 130)](#appendix-b)
    - [Appendix C: Added-entry contributors (700, 710, 711, 720)](#appendix-c)
    - [Appendix D: Titles (2xx) and every other tag without $a](#appendix-d)
    - [Appendix E: Blank-character and punctuation edge cases](#appendix-e)

## 1. Summary

| file | records | failed on sunflower | failed on trillium |
|---|---|---|---|
| 1_core_fields_and_structure | 42 | 11 | 11 |
| 2_contributors_1xx | 270 | 23 | 48 |
| 3_contributors_7xx | 306 | 190 | 190 |
| 4_titles_and_other_tags_no_a | 427 | 0 | 0 |
| 5_blank_and_punctuation_edge_cases | 225 | 107 | 101 |
| **total** | 1270 | 331 | 350 |

31 records behave differently on the two tenants (section 3). Every ordinary failure is an all-or-nothing failure of the single record: the rest of the file loads. **Exception:** Some kinds of structurally damaged record can cause Data Import to lose its place and "eat" the import: the whole file may be rejected (job in `ERROR` with `FILE_PROCESSING_ERROR`, 0 records processed, no job log), or the job may finish but with a log that is missing entries for records that were not damaged. We have not traced which kinds of damage are responsible. Encoding problems are the main suspects. In three loads of seven encoding test records, the record with a NUL character (0x00) inside a field was missing from the log every time. A record with an ESC character (0x1b), one with invalid UTF-8 bytes, and one whose leader byte 9 disagrees with its actual bytes were each missing in two of three loads. Valid UTF-8 (an emoji, a combining accent) went missing in only one load each. Remove NUL and ESC characters, make sure the text is valid UTF-8 and make leader byte 9 match the encoding before loading.

## 2. What breaks Data Import, and why

Failure classes seen in the job logs (the error names an array slot, such as `contributors[0].name`, never the MARC tag):

| error | sunflower | trillium |
|---|---|---|
| must not be null [contributors[n].name] | 260 | 279 |
| must not be null [identifiers[n].value] | 68 | 68 |
| Mapped Instance is invalid: [Field 'title' is a required field and can not be nu | 1 | 1 |
| Failed to create MARC record in SRS | 1 | 1 |
| Mapped Instance is invalid: [Field 'instanceTypeId' is a required field and can  | 1 | 1 |

What each class means for the MARC record:

- **`must not be null [contributors[0].name]`** - a contributor was mapped with no name. Caused by a 7xx (700/710/711/720) with no name text in any name-bearing subfield, or a 100/110/111 whose `$a` is whitespace or punctuation only with no name-bearing subfield. Blank means any character at or below U+0020 (space, tab, newline, control characters); no-break space, ideographic space and zero-width space are not blank. One trailing `.`, `,` or `\` is stripped from a name before the empty check, so a sole `.`, `,` or `\` fails (on trillium a sole `,` loads), while `..`, `.,`, `-`, `()`, digits and similar load.
- **`must not be null [identifiers[n].value]`** - an identifier whose `$a` is blank. Seen in 010, 019, 020, 022, 024, 028 and 074 (not 035). A zero-length `$a` loads; a field with only `$z` loads; 020/024/028 carrying `$q/$c/$d/$b` alongside a blank `$a` load.
- **`Field 'title' is a required field`** - the record has no 245 field (a 245 with no `$a` loads).
- **`Field 'instanceTypeId' is a required field`** - the record has no 008.
- **`Failed to create MARC record in SRS`** - a non-numeric tag; this one fails in mod-source-record-storage, not in the instance mapping.

## 3. Sunflower versus trillium

Everything else in the suite behaves the same on both releases. The differences:

| record | defect | sunflower | trillium |
|---|---|---|---|
| lt-100-no-a | 100 with no $a | loaded | FAILED |
| lt-110-no-a | 110 with no $a | loaded | FAILED |
| lt-111-no-a | 111 with no $a (sweep) | loaded | FAILED |
| lt2-100-empty-a-plus-e | 100 empty $a plus only $e | loaded | FAILED |
| lt2-100-empty-a-plus-0 | 100 empty $a plus only $0 | loaded | FAILED |
| lt2-100-empty-a-plus-4 | 100 empty $a plus only $4 | loaded | FAILED |
| lt2-110-empty-a-plus-e | 110 empty $a plus only $e | loaded | FAILED |
| lt2-110-empty-a-plus-0 | 110 empty $a plus only $0 | loaded | FAILED |
| lt2-110-empty-a-plus-4 | 110 empty $a plus only $4 | loaded | FAILED |
| lt2-111-empty-a-plus-e | 111 empty $a plus only $e | loaded | FAILED |
| lt2-111-empty-a-plus-j | 111 empty $a plus only $j | loaded | FAILED |
| lt2-111-empty-a-plus-q | 111 empty $a plus only $q | loaded | FAILED |
| lt2-111-empty-a-plus-0 | 111 empty $a plus only $0 | loaded | FAILED |
| lt2-111-empty-a-plus-4 | 111 empty $a plus only $4 | loaded | FAILED |
| lt3-100-a-absent-plus-e | 100 $a absent plus only $e | loaded | FAILED |
| lt3-100-a-absent-plus-0 | 100 $a absent plus only $0 | loaded | FAILED |
| lt3-100-a-absent-plus-4 | 100 $a absent plus only $4 | loaded | FAILED |
| lt3-110-a-absent-plus-e | 110 $a absent plus only $e | loaded | FAILED |
| lt3-110-a-absent-plus-0 | 110 $a absent plus only $0 | loaded | FAILED |
| lt3-110-a-absent-plus-4 | 110 $a absent plus only $4 | loaded | FAILED |
| lt3-111-a-absent-plus-e | 111 $a absent plus only $e | loaded | FAILED |
| lt3-111-a-absent-plus-j | 111 $a absent plus only $j | loaded | FAILED |
| lt3-111-a-absent-plus-q | 111 $a absent plus only $q | loaded | FAILED |
| lt3-111-a-absent-plus-0 | 111 $a absent plus only $0 | loaded | FAILED |
| lt3-111-a-absent-plus-4 | 111 $a absent plus only $4 | loaded | FAILED |
| lt4-700-a-comma | 700 $a only 'comma', no other subfield | FAILED | loaded |
| lt4-710-a-comma | 710 $a only 'comma', no other subfield | FAILED | loaded |
| lt4-711-a-comma | 711 $a only 'comma', no other subfield | FAILED | loaded |
| lt4-720-a-comma | 720 $a only 'comma', no other subfield | FAILED | loaded |
| lt5-100-a-space-comma-space | 100 $a only ' , ' (space-comma-space) | FAILED | loaded |
| lt5-700-a-space-comma-space | 700 $a only ' , ' (space-comma-space) | FAILED | loaded |

- **Worse on trillium (25 records):** 100/110/111 with an absent or empty `$a` and only non-name subfields load on sunflower (the empty field is skipped, the instance has no contributor) and are discarded on trillium.
- **Better on trillium (6 records):** a name `$a` that is only a comma now loads.
- **Cause:** not the FOLIO release. The two tenants store different MARC-to-instance mapping rules: trillium's rules for 100/110/111 have no required `$a` and normalise names with `trim_period, trim`, which are the module defaults from before June 2023; sunflower's match the current defaults (section 7). FOLIO fixed this default in December 2023 (MODSOURMAN-1085). Write-up, evidence and a 10-record repro file: `loadability_tests/regressions/2026-12-18_contributor_name_mapping_rules/`.

## 4. Defects that look fatal but load

Records whose defect description suggests they should fail, but that loaded on both releases. Practitioners often assume these are the cause of a failed record; they are not.

- **Core fields, identifiers and record structure**: 23 records (listed in the appendix). Examples: `lt-245-no-a` (245 present, no $a (only $b)); `lt-245-ws-a` (245 with whitespace-only $a); `lt-245-punct-a` (245 with punctuation-only $a (not yet detected)); `lt-245-no-a-has-246` (245 with no $a, usable 246 exists (fallback))
- **Main-entry contributors (100, 110, 111, 130)**: 222 records (listed in the appendix). Examples: `lt-130-no-a` (130 with no $a (sweep)); `lt2-100-empty-a-plus-b` (100 empty $a plus only $b); `lt2-100-empty-a-plus-c` (100 empty $a plus only $c); `lt2-100-empty-a-plus-d` (100 empty $a plus only $d)
- **Added-entry contributors (700, 710, 711, 720)**: 116 records (listed in the appendix). Examples: `lt-700-ws-a-de` (700 whitespace $a plus $d and $e); `lt-700-empty-a-t` (700 empty $a plus $t (title)); `lt-700-empty-a-plus-b` (700 empty $a plus only $b); `lt-700-empty-a-plus-c` (700 empty $a plus only $c)
- **Titles (2xx) and every other tag without $a**: 425 records (listed in the appendix). Examples: `lt-600-no-a` (600 with no $a); `lt-650-no-a` (650 with no $a); `lt-611-no-a` (611 with no $a); `lt-651-no-a` (651 with no $a)
- **Blank-character and punctuation edge cases**: 118 records (listed in the appendix). Examples: `lt4-010-empty-a` (010 with only an empty $a); `lt4-010-empty-a-z` (010 empty $a plus real $z); `lt4-010-punct-a` (010 punctuation-only $a); `lt4-010-nbsp-a` (010 $a only nbsp)

## 5. Changes since the last run

This is the first run of the categorised suite, so there is no earlier suite run to compare with. Against the earlier single-file loads on sunflower (the 968-record load, part 4 and part 5, 2026-12-17/18) the results are identical: the same 222 records fail from the first three parts, and 51 + 58 from parts 4 and 5 (109 here, from a complete log). Future runs: compare `results.tsv` with the previous run for the same environment.

## 6. Repair check

| environment | records that failed | loaded as delivered | loaded after repair |
|---|---|---|---|
| sunflower | 331 | job 32452: 331 fail | job 32455: 0 fail |
| trillium | 350 | job 13882: 350 fail | job 13885: 47 fail |

After the first repair every failing record loads on sunflower. On trillium 47 still failed (13 x 100, 13 x 110, 21 x 111): the 100/110/111 difference above, plus junk-`$a` fields that become a field with no `$a` once the junk is removed.

`marc_repair` then gained `--remove-1xx-without-name` (on by default), which removes a 100/110/111 with no usable name. The same trillium bundle repaired with it:

| environment | loaded after repair (with the new rule) |
|---|---|
| trillium | job 13891: 0 fail of 350 |

Every record that failed on either release now loads after repair on both. See `regressions/2026-12-18_contributor_name_mapping_rules/`.

## 7. Environment and module versions

Collected 2026-12-18 from the tenant entitlements API.

| module | sunflower | trillium |
|---|---|---|
| mod-data-import | 3.3.6 | 3.4.1 |
| mod-di-converter-storage | 2.4.3 | 2.5.0 |
| mod-inventory | 21.1.24 | 22.0.7 |
| mod-inventory-storage | 29.0.23 | 30.0.10 |
| mod-source-record-manager | 3.10.14 | 4.0.5 |
| mod-source-record-storage | 5.10.16 | 6.0.5 |
| data-import-processing-core (library in mod-source-record-manager) | 4.4.9 | 5.0.0 |

### Mapping rules versus the module defaults

The MARC-to-instance mapping rules are tenant data, not code: a tenant keeps the rules it was created or last refreshed with, so results depend on them. Compared with the default rules of the installed mod-source-record-manager version (`rules_diff.py`):

| tenant | defaults compared | differences | tags that differ | 100 contributor-name rule |
|---|---|---|---|---|
| sunflower | folio-org/mod-source-record-manager@v3.10.14 | 3 | 856, 907, 998 | same as the default |
| trillium | folio-org/mod-source-record-manager@v4.0.5 | 15 | 050, 060, 082, 090, 100, 110, 111, 700, 710, 711, 720 | requiredSubfield ['a'] -> None; normalisation trim_punctuation -> trim_period, trim |

Sunflower's differences are local additions (856, 907, 998); trillium's contributor, call-number (050/060/082/090) and 7xx rules are older than the current defaults.

Job ids (parent job hrId), in load order:

| step | sunflower | trillium |
|---|---|---|
| 1 | 32446 | 13867 |
| 2 | 32437 | 13870 |
| 3 | 32440 | 13873 |
| 4 | 32443 | 13876 |
| 5 | 32449 | 13879 |
| bundle | 32452 | 13882 |
| repaired | 32455 | 13885 |

## 8. Appendices: every record, by file

Failing records are shown in full. Records that loaded are one compact line each.

<a id="appendix-a"></a>

### Appendix A: Core fields, identifiers and record structure

File `records/1_core_fields_and_structure.mrc`: 42 records, sunflower job 32446, trillium job 13867.

**Failing on at least one release (11):**

| record | defect | sunflower | trillium |
|---|---|---|---|
| lt-no245 | no 245 | Mapped Instance is invalid: [Field 'title' is a required field and can not be nu | Mapped Instance is invalid: [Field 'title' is a required field and can not be nu |
| lt-no008 | no 008 | Mapped Instance is invalid: [Field 'instanceTypeId' is a required field and can  | Mapped Instance is invalid: [Field 'instanceTypeId' is a required field and can  |
| lt-badtag | non-numeric tag (FMT) | Failed to create MARC record in SRS, instanceId: 'de4b37ac-ce83-42ef-81a7-866c1e | Failed to create MARC record in SRS, instanceId: 'ae50b5db-f71b-4613-b043-16d49a |
| lt-010-ws-a | 010 with whitespace-only $a | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt-020-ws-a | 020 with whitespace-only $a | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt-019-ws-a | 019 with whitespace-only $a | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt-022-ws-a | 022 with whitespace-only $a | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt-024-ws-a | 024 with whitespace-only $a | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt-028-ws-a | 028 with whitespace-only $a | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt-074-ws-a | 074 with whitespace-only $a | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt-020-ws-a-and-z | 020 whitespace $a plus a real $z (repair leaves $z only) | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |

**Loaded on both releases (31):**

- `lt-control` - no defect (control)
- `lt-245-no-a` - 245 present, no $a (only $b)
- `lt-245-ws-a` - 245 with whitespace-only $a
- `lt-245-punct-a` - 245 with punctuation-only $a (not yet detected)
- `lt-245-no-a-has-246` - 245 with no $a, usable 246 exists (fallback)
- `lt-short008` - 008 only 30 characters
- `lt-010-z-only` - 010 with only $z (no $a at all)
- `lt-010-a-only` - 010 with $a only (expected to load)
- `lt-010-a-and-z` - 010 with $a and $z (expected to load)
- `lt-035-ws-a` - 035 with whitespace-only $a
- `lt-020-z-only` - 020 with only $z (no $a)
- `lt-022-z-only` - 022 with only $z (no $a)
- `lt-024-z-only` - 024 with only $z (no $a)
- `lt-028-b-only` - 028 with only $b (no $a)
- `lt-035-z-only` - 035 with only $z (no $a)
- `lt-074-z-only` - 074 with only $z (no $a)
- `lt-dup100` - two 100 fields (non-repeatable)
- `lt-dup245` - two 245 fields (non-repeatable)
- `lt-dup008` - two 008 fields (non-repeatable)
- `lt-no907a` - no 907 $a (Sierra only; has 001)
- `lt-856-no-a` - 856 with no $a (sweep)
- `lt-880-no-a` - 880 with no $a (sweep)
- `lt-880-no-6` - 880 with no $6
- `lt-856-no-u` - 856 with no $u (only $y)
- `lt-020-empty-a` - 020 with an empty $a
- `lt-245-empty-a` - 245 with an empty $a plus $c
- `lt-bad-indicator` - 650 with a non-standard indicator (x)
- `lt-bad-biblevel` - leader/07 bibliographic level 'z'
- `lt-bad-status` - leader/05 record status 'x'
- `lt-no001` - no 001 (has 907 $a)
- `lt-dup001` - two 001 fields

<a id="appendix-b"></a>

### Appendix B: Main-entry contributors (100, 110, 111, 130)

File `records/2_contributors_1xx.mrc`: 270 records, sunflower job 32437, trillium job 13870.

**Failing on at least one release (48):**

| record | defect | sunflower | trillium |
|---|---|---|---|
| lt-100-no-a | 100 with no $a | loaded | must not be null [contributors[0].name] |
| lt-110-no-a | 110 with no $a | loaded | must not be null [contributors[0].name] |
| lt-111-no-a | 111 with no $a (sweep) | loaded | must not be null [contributors[0].name] |
| lt2-100-empty-a-plus-e | 100 empty $a plus only $e | loaded | must not be null [contributors[0].name] |
| lt2-100-empty-a-plus-0 | 100 empty $a plus only $0 | loaded | must not be null [contributors[0].name] |
| lt2-100-empty-a-plus-4 | 100 empty $a plus only $4 | loaded | must not be null [contributors[0].name] |
| lt2-110-empty-a-plus-e | 110 empty $a plus only $e | loaded | must not be null [contributors[0].name] |
| lt2-110-empty-a-plus-0 | 110 empty $a plus only $0 | loaded | must not be null [contributors[0].name] |
| lt2-110-empty-a-plus-4 | 110 empty $a plus only $4 | loaded | must not be null [contributors[0].name] |
| lt2-111-empty-a-plus-e | 111 empty $a plus only $e | loaded | must not be null [contributors[0].name] |
| lt2-111-empty-a-plus-j | 111 empty $a plus only $j | loaded | must not be null [contributors[0].name] |
| lt2-111-empty-a-plus-q | 111 empty $a plus only $q | loaded | must not be null [contributors[0].name] |
| lt2-111-empty-a-plus-0 | 111 empty $a plus only $0 | loaded | must not be null [contributors[0].name] |
| lt2-111-empty-a-plus-4 | 111 empty $a plus only $4 | loaded | must not be null [contributors[0].name] |
| lt3-100-a-absent-plus-e | 100 $a absent plus only $e | loaded | must not be null [contributors[0].name] |
| lt3-100-a-absent-plus-0 | 100 $a absent plus only $0 | loaded | must not be null [contributors[0].name] |
| lt3-100-a-absent-plus-4 | 100 $a absent plus only $4 | loaded | must not be null [contributors[0].name] |
| lt3-100-a-ws-plus-e | 100 $a ws plus only $e | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-100-a-ws-plus-0 | 100 $a ws plus only $0 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-100-a-ws-plus-4 | 100 $a ws plus only $4 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-100-a-punct-plus-e | 100 $a punct plus only $e | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-100-a-punct-plus-0 | 100 $a punct plus only $0 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-100-a-punct-plus-4 | 100 $a punct plus only $4 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-110-a-absent-plus-e | 110 $a absent plus only $e | loaded | must not be null [contributors[0].name] |
| lt3-110-a-absent-plus-0 | 110 $a absent plus only $0 | loaded | must not be null [contributors[0].name] |
| lt3-110-a-absent-plus-4 | 110 $a absent plus only $4 | loaded | must not be null [contributors[0].name] |
| lt3-110-a-ws-plus-e | 110 $a ws plus only $e | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-110-a-ws-plus-0 | 110 $a ws plus only $0 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-110-a-ws-plus-4 | 110 $a ws plus only $4 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-110-a-punct-plus-e | 110 $a punct plus only $e | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-110-a-punct-plus-0 | 110 $a punct plus only $0 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-110-a-punct-plus-4 | 110 $a punct plus only $4 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-111-a-absent-plus-e | 111 $a absent plus only $e | loaded | must not be null [contributors[0].name] |
| lt3-111-a-absent-plus-j | 111 $a absent plus only $j | loaded | must not be null [contributors[0].name] |
| lt3-111-a-absent-plus-q | 111 $a absent plus only $q | loaded | must not be null [contributors[0].name] |
| lt3-111-a-absent-plus-0 | 111 $a absent plus only $0 | loaded | must not be null [contributors[0].name] |
| lt3-111-a-absent-plus-4 | 111 $a absent plus only $4 | loaded | must not be null [contributors[0].name] |
| lt3-111-a-ws-plus-e | 111 $a ws plus only $e | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-111-a-ws-plus-j | 111 $a ws plus only $j | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-111-a-ws-plus-q | 111 $a ws plus only $q | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-111-a-ws-plus-0 | 111 $a ws plus only $0 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-111-a-ws-plus-4 | 111 $a ws plus only $4 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-111-a-punct-plus-e | 111 $a punct plus only $e | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-111-a-punct-plus-j | 111 $a punct plus only $j | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-111-a-punct-plus-q | 111 $a punct plus only $q | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-111-a-punct-plus-0 | 111 $a punct plus only $0 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-111-a-punct-plus-4 | 111 $a punct plus only $4 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt5-100-a-backslash | 100 $a only '\' (backslash) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |

**Loaded on both releases (222):**

- `lt-130-no-a` - 130 with no $a (sweep)
- `lt2-100-empty-a-plus-b` - 100 empty $a plus only $b
- `lt2-100-empty-a-plus-c` - 100 empty $a plus only $c
- `lt2-100-empty-a-plus-d` - 100 empty $a plus only $d
- `lt2-100-empty-a-plus-f` - 100 empty $a plus only $f
- `lt2-100-empty-a-plus-g` - 100 empty $a plus only $g
- `lt2-100-empty-a-plus-j` - 100 empty $a plus only $j
- `lt2-100-empty-a-plus-k` - 100 empty $a plus only $k
- `lt2-100-empty-a-plus-l` - 100 empty $a plus only $l
- `lt2-100-empty-a-plus-n` - 100 empty $a plus only $n
- `lt2-100-empty-a-plus-p` - 100 empty $a plus only $p
- `lt2-100-empty-a-plus-q` - 100 empty $a plus only $q
- `lt2-100-empty-a-plus-t` - 100 empty $a plus only $t
- `lt2-100-empty-a-plus-u` - 100 empty $a plus only $u
- `lt2-110-empty-a-plus-b` - 110 empty $a plus only $b
- `lt2-110-empty-a-plus-c` - 110 empty $a plus only $c
- `lt2-110-empty-a-plus-d` - 110 empty $a plus only $d
- `lt2-110-empty-a-plus-f` - 110 empty $a plus only $f
- `lt2-110-empty-a-plus-g` - 110 empty $a plus only $g
- `lt2-110-empty-a-plus-k` - 110 empty $a plus only $k
- `lt2-110-empty-a-plus-l` - 110 empty $a plus only $l
- `lt2-110-empty-a-plus-n` - 110 empty $a plus only $n
- `lt2-110-empty-a-plus-p` - 110 empty $a plus only $p
- `lt2-110-empty-a-plus-t` - 110 empty $a plus only $t
- `lt2-110-empty-a-plus-u` - 110 empty $a plus only $u
- `lt2-111-empty-a-plus-c` - 111 empty $a plus only $c
- `lt2-111-empty-a-plus-d` - 111 empty $a plus only $d
- `lt2-111-empty-a-plus-f` - 111 empty $a plus only $f
- `lt2-111-empty-a-plus-g` - 111 empty $a plus only $g
- `lt2-111-empty-a-plus-k` - 111 empty $a plus only $k
- `lt2-111-empty-a-plus-l` - 111 empty $a plus only $l
- `lt2-111-empty-a-plus-n` - 111 empty $a plus only $n
- `lt2-111-empty-a-plus-p` - 111 empty $a plus only $p
- `lt2-111-empty-a-plus-t` - 111 empty $a plus only $t
- `lt2-111-empty-a-plus-u` - 111 empty $a plus only $u
- `lt2-130-empty-a-plus-d` - 130 empty $a plus only $d
- `lt2-130-empty-a-plus-f` - 130 empty $a plus only $f
- `lt2-130-empty-a-plus-g` - 130 empty $a plus only $g
- `lt2-130-empty-a-plus-h` - 130 empty $a plus only $h
- `lt2-130-empty-a-plus-k` - 130 empty $a plus only $k
- `lt2-130-empty-a-plus-l` - 130 empty $a plus only $l
- `lt2-130-empty-a-plus-m` - 130 empty $a plus only $m
- `lt2-130-empty-a-plus-n` - 130 empty $a plus only $n
- `lt2-130-empty-a-plus-o` - 130 empty $a plus only $o
- `lt2-130-empty-a-plus-p` - 130 empty $a plus only $p
- `lt2-130-empty-a-plus-r` - 130 empty $a plus only $r
- `lt2-130-empty-a-plus-s` - 130 empty $a plus only $s
- `lt2-130-empty-a-plus-t` - 130 empty $a plus only $t
- `lt2-130-empty-a-plus-0` - 130 empty $a plus only $0
- `lt3-100-a-absent-plus-b` - 100 $a absent plus only $b
- `lt3-100-a-absent-plus-c` - 100 $a absent plus only $c
- `lt3-100-a-absent-plus-d` - 100 $a absent plus only $d
- `lt3-100-a-absent-plus-f` - 100 $a absent plus only $f
- `lt3-100-a-absent-plus-g` - 100 $a absent plus only $g
- `lt3-100-a-absent-plus-j` - 100 $a absent plus only $j
- `lt3-100-a-absent-plus-k` - 100 $a absent plus only $k
- `lt3-100-a-absent-plus-l` - 100 $a absent plus only $l
- `lt3-100-a-absent-plus-n` - 100 $a absent plus only $n
- `lt3-100-a-absent-plus-p` - 100 $a absent plus only $p
- `lt3-100-a-absent-plus-q` - 100 $a absent plus only $q
- `lt3-100-a-absent-plus-t` - 100 $a absent plus only $t
- `lt3-100-a-absent-plus-u` - 100 $a absent plus only $u
- `lt3-100-a-ws-plus-b` - 100 $a ws plus only $b
- `lt3-100-a-ws-plus-c` - 100 $a ws plus only $c
- `lt3-100-a-ws-plus-d` - 100 $a ws plus only $d
- `lt3-100-a-ws-plus-f` - 100 $a ws plus only $f
- `lt3-100-a-ws-plus-g` - 100 $a ws plus only $g
- `lt3-100-a-ws-plus-j` - 100 $a ws plus only $j
- `lt3-100-a-ws-plus-k` - 100 $a ws plus only $k
- `lt3-100-a-ws-plus-l` - 100 $a ws plus only $l
- `lt3-100-a-ws-plus-n` - 100 $a ws plus only $n
- `lt3-100-a-ws-plus-p` - 100 $a ws plus only $p
- `lt3-100-a-ws-plus-q` - 100 $a ws plus only $q
- `lt3-100-a-ws-plus-t` - 100 $a ws plus only $t
- `lt3-100-a-ws-plus-u` - 100 $a ws plus only $u
- `lt3-100-a-punct-plus-b` - 100 $a punct plus only $b
- `lt3-100-a-punct-plus-c` - 100 $a punct plus only $c
- `lt3-100-a-punct-plus-d` - 100 $a punct plus only $d
- `lt3-100-a-punct-plus-f` - 100 $a punct plus only $f
- `lt3-100-a-punct-plus-g` - 100 $a punct plus only $g
- `lt3-100-a-punct-plus-j` - 100 $a punct plus only $j
- `lt3-100-a-punct-plus-k` - 100 $a punct plus only $k
- `lt3-100-a-punct-plus-l` - 100 $a punct plus only $l
- `lt3-100-a-punct-plus-n` - 100 $a punct plus only $n
- `lt3-100-a-punct-plus-p` - 100 $a punct plus only $p
- `lt3-100-a-punct-plus-q` - 100 $a punct plus only $q
- `lt3-100-a-punct-plus-t` - 100 $a punct plus only $t
- `lt3-100-a-punct-plus-u` - 100 $a punct plus only $u
- `lt3-110-a-absent-plus-b` - 110 $a absent plus only $b
- `lt3-110-a-absent-plus-c` - 110 $a absent plus only $c
- `lt3-110-a-absent-plus-d` - 110 $a absent plus only $d
- `lt3-110-a-absent-plus-f` - 110 $a absent plus only $f
- `lt3-110-a-absent-plus-g` - 110 $a absent plus only $g
- `lt3-110-a-absent-plus-k` - 110 $a absent plus only $k
- `lt3-110-a-absent-plus-l` - 110 $a absent plus only $l
- `lt3-110-a-absent-plus-n` - 110 $a absent plus only $n
- `lt3-110-a-absent-plus-p` - 110 $a absent plus only $p
- `lt3-110-a-absent-plus-t` - 110 $a absent plus only $t
- `lt3-110-a-absent-plus-u` - 110 $a absent plus only $u
- `lt3-110-a-ws-plus-b` - 110 $a ws plus only $b
- `lt3-110-a-ws-plus-c` - 110 $a ws plus only $c
- `lt3-110-a-ws-plus-d` - 110 $a ws plus only $d
- `lt3-110-a-ws-plus-f` - 110 $a ws plus only $f
- `lt3-110-a-ws-plus-g` - 110 $a ws plus only $g
- `lt3-110-a-ws-plus-k` - 110 $a ws plus only $k
- `lt3-110-a-ws-plus-l` - 110 $a ws plus only $l
- `lt3-110-a-ws-plus-n` - 110 $a ws plus only $n
- `lt3-110-a-ws-plus-p` - 110 $a ws plus only $p
- `lt3-110-a-ws-plus-t` - 110 $a ws plus only $t
- `lt3-110-a-ws-plus-u` - 110 $a ws plus only $u
- `lt3-110-a-punct-plus-b` - 110 $a punct plus only $b
- `lt3-110-a-punct-plus-c` - 110 $a punct plus only $c
- `lt3-110-a-punct-plus-d` - 110 $a punct plus only $d
- `lt3-110-a-punct-plus-f` - 110 $a punct plus only $f
- `lt3-110-a-punct-plus-g` - 110 $a punct plus only $g
- `lt3-110-a-punct-plus-k` - 110 $a punct plus only $k
- `lt3-110-a-punct-plus-l` - 110 $a punct plus only $l
- `lt3-110-a-punct-plus-n` - 110 $a punct plus only $n
- `lt3-110-a-punct-plus-p` - 110 $a punct plus only $p
- `lt3-110-a-punct-plus-t` - 110 $a punct plus only $t
- `lt3-110-a-punct-plus-u` - 110 $a punct plus only $u
- `lt3-111-a-absent-plus-c` - 111 $a absent plus only $c
- `lt3-111-a-absent-plus-d` - 111 $a absent plus only $d
- `lt3-111-a-absent-plus-f` - 111 $a absent plus only $f
- `lt3-111-a-absent-plus-g` - 111 $a absent plus only $g
- `lt3-111-a-absent-plus-k` - 111 $a absent plus only $k
- `lt3-111-a-absent-plus-l` - 111 $a absent plus only $l
- `lt3-111-a-absent-plus-n` - 111 $a absent plus only $n
- `lt3-111-a-absent-plus-p` - 111 $a absent plus only $p
- `lt3-111-a-absent-plus-t` - 111 $a absent plus only $t
- `lt3-111-a-absent-plus-u` - 111 $a absent plus only $u
- `lt3-111-a-ws-plus-c` - 111 $a ws plus only $c
- `lt3-111-a-ws-plus-d` - 111 $a ws plus only $d
- `lt3-111-a-ws-plus-f` - 111 $a ws plus only $f
- `lt3-111-a-ws-plus-g` - 111 $a ws plus only $g
- `lt3-111-a-ws-plus-k` - 111 $a ws plus only $k
- `lt3-111-a-ws-plus-l` - 111 $a ws plus only $l
- `lt3-111-a-ws-plus-n` - 111 $a ws plus only $n
- `lt3-111-a-ws-plus-p` - 111 $a ws plus only $p
- `lt3-111-a-ws-plus-t` - 111 $a ws plus only $t
- `lt3-111-a-ws-plus-u` - 111 $a ws plus only $u
- `lt3-111-a-punct-plus-c` - 111 $a punct plus only $c
- `lt3-111-a-punct-plus-d` - 111 $a punct plus only $d
- `lt3-111-a-punct-plus-f` - 111 $a punct plus only $f
- `lt3-111-a-punct-plus-g` - 111 $a punct plus only $g
- `lt3-111-a-punct-plus-k` - 111 $a punct plus only $k
- `lt3-111-a-punct-plus-l` - 111 $a punct plus only $l
- `lt3-111-a-punct-plus-n` - 111 $a punct plus only $n
- `lt3-111-a-punct-plus-p` - 111 $a punct plus only $p
- `lt3-111-a-punct-plus-t` - 111 $a punct plus only $t
- `lt3-111-a-punct-plus-u` - 111 $a punct plus only $u
- `lt3-130-a-absent-plus-d` - 130 $a absent plus only $d
- `lt3-130-a-absent-plus-f` - 130 $a absent plus only $f
- `lt3-130-a-absent-plus-g` - 130 $a absent plus only $g
- `lt3-130-a-absent-plus-h` - 130 $a absent plus only $h
- `lt3-130-a-absent-plus-k` - 130 $a absent plus only $k
- `lt3-130-a-absent-plus-l` - 130 $a absent plus only $l
- `lt3-130-a-absent-plus-m` - 130 $a absent plus only $m
- `lt3-130-a-absent-plus-n` - 130 $a absent plus only $n
- `lt3-130-a-absent-plus-o` - 130 $a absent plus only $o
- `lt3-130-a-absent-plus-p` - 130 $a absent plus only $p
- `lt3-130-a-absent-plus-r` - 130 $a absent plus only $r
- `lt3-130-a-absent-plus-s` - 130 $a absent plus only $s
- `lt3-130-a-absent-plus-t` - 130 $a absent plus only $t
- `lt3-130-a-absent-plus-0` - 130 $a absent plus only $0
- `lt3-130-a-ws-plus-d` - 130 $a ws plus only $d
- `lt3-130-a-ws-plus-f` - 130 $a ws plus only $f
- `lt3-130-a-ws-plus-g` - 130 $a ws plus only $g
- `lt3-130-a-ws-plus-h` - 130 $a ws plus only $h
- `lt3-130-a-ws-plus-k` - 130 $a ws plus only $k
- `lt3-130-a-ws-plus-l` - 130 $a ws plus only $l
- `lt3-130-a-ws-plus-m` - 130 $a ws plus only $m
- `lt3-130-a-ws-plus-n` - 130 $a ws plus only $n
- `lt3-130-a-ws-plus-o` - 130 $a ws plus only $o
- `lt3-130-a-ws-plus-p` - 130 $a ws plus only $p
- `lt3-130-a-ws-plus-r` - 130 $a ws plus only $r
- `lt3-130-a-ws-plus-s` - 130 $a ws plus only $s
- `lt3-130-a-ws-plus-t` - 130 $a ws plus only $t
- `lt3-130-a-ws-plus-0` - 130 $a ws plus only $0
- `lt3-130-a-punct-plus-d` - 130 $a punct plus only $d
- `lt3-130-a-punct-plus-f` - 130 $a punct plus only $f
- `lt3-130-a-punct-plus-g` - 130 $a punct plus only $g
- `lt3-130-a-punct-plus-h` - 130 $a punct plus only $h
- `lt3-130-a-punct-plus-k` - 130 $a punct plus only $k
- `lt3-130-a-punct-plus-l` - 130 $a punct plus only $l
- `lt3-130-a-punct-plus-m` - 130 $a punct plus only $m
- `lt3-130-a-punct-plus-n` - 130 $a punct plus only $n
- `lt3-130-a-punct-plus-o` - 130 $a punct plus only $o
- `lt3-130-a-punct-plus-p` - 130 $a punct plus only $p
- `lt3-130-a-punct-plus-r` - 130 $a punct plus only $r
- `lt3-130-a-punct-plus-s` - 130 $a punct plus only $s
- `lt3-130-a-punct-plus-t` - 130 $a punct plus only $t
- `lt3-130-a-punct-plus-0` - 130 $a punct plus only $0
- `lt4-100-a-digit` - 100 $a only '1'
- `lt4-110-a-digit` - 110 $a only '1'
- `lt4-111-a-digit` - 111 $a only '1'
- `lt5-100-a-semicolon` - 100 $a only ';' (semicolon)
- `lt5-100-a-colon` - 100 $a only ':' (colon)
- `lt5-100-a-slash` - 100 $a only '/' (slash)
- `lt5-100-a-equals` - 100 $a only '=' (equals)
- `lt5-100-a-plus` - 100 $a only '+' (plus)
- `lt5-100-a-bang` - 100 $a only '!' (bang)
- `lt5-100-a-question` - 100 $a only '?' (question)
- `lt5-100-a-rparen` - 100 $a only ')' (rparen)
- `lt5-100-a-lparen` - 100 $a only '(' (lparen)
- `lt5-100-a-rbracket` - 100 $a only ']' (rbracket)
- `lt5-100-a-lbracket` - 100 $a only '[' (lbracket)
- `lt5-100-a-dquote` - 100 $a only '"' (dquote)
- `lt5-100-a-squote` - 100 $a only ''' (squote)
- `lt5-100-a-star` - 100 $a only '*' (star)
- `lt5-100-a-amp` - 100 $a only '&' (amp)
- `lt5-100-a-at` - 100 $a only '@' (at)
- `lt5-100-a-hash` - 100 $a only '#' (hash)
- `lt5-100-a-percent` - 100 $a only '%' (percent)
- `lt5-100-a-tilde` - 100 $a only '~' (tilde)
- `lt5-100-a-underscore` - 100 $a only '_' (underscore)
- `lt5-100-a-pipe` - 100 $a only '|' (pipe)
- `lt5-100-a-lt` - 100 $a only '<' (lt)
- `lt5-100-a-gt` - 100 $a only '>' (gt)
- `lt5-100-a-caret` - 100 $a only '^' (caret)
- `lt5-100-a-dollar` - 100 $a only '$' (dollar)
- `lt5-100-a-backtick` - 100 $a only '`' (backtick)

<a id="appendix-c"></a>

### Appendix C: Added-entry contributors (700, 710, 711, 720)

File `records/3_contributors_7xx.mrc`: 306 records, sunflower job 32440, trillium job 13873.

**Failing on at least one release (190):**

| record | defect | sunflower | trillium |
|---|---|---|---|
| lt-700-no-a | 700 with no $a | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt-710-no-a | 710 with no $a | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt-711-no-a | 711 with no $a | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt-720-no-a | 720 with no $a (sweep) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt-700-empty-a-e | 700 empty $a plus $e | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt-700-punct-a-e | 700 punctuation-only $a plus $e | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt-710-empty-a-e | 710 empty $a plus $e | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt-710-ws-a-e | 710 whitespace $a plus $e | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt-700-empty-a-plus-e | 700 empty $a plus only $e | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt-700-empty-a-plus-m | 700 empty $a plus only $m | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt-700-empty-a-plus-o | 700 empty $a plus only $o | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt-700-empty-a-plus-r | 700 empty $a plus only $r | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt-700-empty-a-plus-s | 700 empty $a plus only $s | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt-700-empty-a-plus-x | 700 empty $a plus only $x | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt-700-empty-a-plus-0 | 700 empty $a plus only $0 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt-700-empty-a-plus-4 | 700 empty $a plus only $4 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt-710-empty-a-plus-e | 710 empty $a plus only $e | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt-710-empty-a-plus-m | 710 empty $a plus only $m | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt-710-empty-a-plus-o | 710 empty $a plus only $o | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt-710-empty-a-plus-r | 710 empty $a plus only $r | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt-710-empty-a-plus-s | 710 empty $a plus only $s | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt-710-empty-a-plus-x | 710 empty $a plus only $x | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt-710-empty-a-plus-0 | 710 empty $a plus only $0 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt-710-empty-a-plus-4 | 710 empty $a plus only $4 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt-711-empty-a-plus-e | 711 empty $a plus only $e | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt-711-empty-a-plus-j | 711 empty $a plus only $j | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt-711-empty-a-plus-q | 711 empty $a plus only $q | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt-711-empty-a-plus-s | 711 empty $a plus only $s | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt-711-empty-a-plus-x | 711 empty $a plus only $x | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt-711-empty-a-plus-0 | 711 empty $a plus only $0 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt-711-empty-a-plus-4 | 711 empty $a plus only $4 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-combo-em | 700 empty $a plus $e $m (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-combo-eo | 700 empty $a plus $e $o (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-combo-er | 700 empty $a plus $e $r (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-combo-es | 700 empty $a plus $e $s (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-combo-ex | 700 empty $a plus $e $x (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-combo-e0 | 700 empty $a plus $e $0 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-combo-e4 | 700 empty $a plus $e $4 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-combo-mo | 700 empty $a plus $m $o (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-combo-mr | 700 empty $a plus $m $r (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-combo-ms | 700 empty $a plus $m $s (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-combo-mx | 700 empty $a plus $m $x (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-combo-m0 | 700 empty $a plus $m $0 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-combo-m4 | 700 empty $a plus $m $4 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-combo-or | 700 empty $a plus $o $r (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-combo-os | 700 empty $a plus $o $s (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-combo-ox | 700 empty $a plus $o $x (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-combo-o0 | 700 empty $a plus $o $0 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-combo-o4 | 700 empty $a plus $o $4 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-combo-rs | 700 empty $a plus $r $s (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-combo-rx | 700 empty $a plus $r $x (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-combo-r0 | 700 empty $a plus $r $0 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-combo-r4 | 700 empty $a plus $r $4 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-combo-sx | 700 empty $a plus $s $x (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-combo-s0 | 700 empty $a plus $s $0 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-combo-s4 | 700 empty $a plus $s $4 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-combo-x0 | 700 empty $a plus $x $0 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-combo-x4 | 700 empty $a plus $x $4 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-combo-04 | 700 empty $a plus $0 $4 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-combo-emorsx04 | 700 empty $a plus $e $m $o $r $s $x $0 $4 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-combo-em | 710 empty $a plus $e $m (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-combo-eo | 710 empty $a plus $e $o (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-combo-er | 710 empty $a plus $e $r (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-combo-es | 710 empty $a plus $e $s (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-combo-ex | 710 empty $a plus $e $x (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-combo-e0 | 710 empty $a plus $e $0 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-combo-e4 | 710 empty $a plus $e $4 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-combo-mo | 710 empty $a plus $m $o (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-combo-mr | 710 empty $a plus $m $r (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-combo-ms | 710 empty $a plus $m $s (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-combo-mx | 710 empty $a plus $m $x (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-combo-m0 | 710 empty $a plus $m $0 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-combo-m4 | 710 empty $a plus $m $4 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-combo-or | 710 empty $a plus $o $r (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-combo-os | 710 empty $a plus $o $s (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-combo-ox | 710 empty $a plus $o $x (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-combo-o0 | 710 empty $a plus $o $0 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-combo-o4 | 710 empty $a plus $o $4 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-combo-rs | 710 empty $a plus $r $s (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-combo-rx | 710 empty $a plus $r $x (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-combo-r0 | 710 empty $a plus $r $0 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-combo-r4 | 710 empty $a plus $r $4 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-combo-sx | 710 empty $a plus $s $x (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-combo-s0 | 710 empty $a plus $s $0 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-combo-s4 | 710 empty $a plus $s $4 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-combo-x0 | 710 empty $a plus $x $0 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-combo-x4 | 710 empty $a plus $x $4 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-combo-04 | 710 empty $a plus $0 $4 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-combo-emorsx04 | 710 empty $a plus $e $m $o $r $s $x $0 $4 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-711-empty-a-combo-ej | 711 empty $a plus $e $j (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-711-empty-a-combo-eq | 711 empty $a plus $e $q (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-711-empty-a-combo-es | 711 empty $a plus $e $s (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-711-empty-a-combo-ex | 711 empty $a plus $e $x (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-711-empty-a-combo-e0 | 711 empty $a plus $e $0 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-711-empty-a-combo-e4 | 711 empty $a plus $e $4 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-711-empty-a-combo-jq | 711 empty $a plus $j $q (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-711-empty-a-combo-js | 711 empty $a plus $j $s (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-711-empty-a-combo-jx | 711 empty $a plus $j $x (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-711-empty-a-combo-j0 | 711 empty $a plus $j $0 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-711-empty-a-combo-j4 | 711 empty $a plus $j $4 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-711-empty-a-combo-qs | 711 empty $a plus $q $s (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-711-empty-a-combo-qx | 711 empty $a plus $q $x (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-711-empty-a-combo-q0 | 711 empty $a plus $q $0 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-711-empty-a-combo-q4 | 711 empty $a plus $q $4 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-711-empty-a-combo-sx | 711 empty $a plus $s $x (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-711-empty-a-combo-s0 | 711 empty $a plus $s $0 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-711-empty-a-combo-s4 | 711 empty $a plus $s $4 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-711-empty-a-combo-x0 | 711 empty $a plus $x $0 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-711-empty-a-combo-x4 | 711 empty $a plus $x $4 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-711-empty-a-combo-04 | 711 empty $a plus $0 $4 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-711-empty-a-combo-ejqsx04 | 711 empty $a plus $e $j $q $s $x $0 $4 (each fails alone) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-plus-h | 700 empty $a plus only $h | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-plus-i | 700 empty $a plus only $i | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-plus-1 | 700 empty $a plus only $1 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-plus-2 | 700 empty $a plus only $2 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-plus-3 | 700 empty $a plus only $3 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-plus-5 | 700 empty $a plus only $5 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-plus-6 | 700 empty $a plus only $6 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-plus-7 | 700 empty $a plus only $7 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-plus-8 | 700 empty $a plus only $8 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-700-empty-a-ALL-non-name | 700 empty $a plus every non-name subfield: emorsx04hi1235678 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-plus-h | 710 empty $a plus only $h | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-plus-i | 710 empty $a plus only $i | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-plus-1 | 710 empty $a plus only $1 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-plus-2 | 710 empty $a plus only $2 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-plus-3 | 710 empty $a plus only $3 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-plus-5 | 710 empty $a plus only $5 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-plus-6 | 710 empty $a plus only $6 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-plus-7 | 710 empty $a plus only $7 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-plus-8 | 710 empty $a plus only $8 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-710-empty-a-ALL-non-name | 710 empty $a plus every non-name subfield: emorsx04hi1235678 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-711-empty-a-plus-i | 711 empty $a plus only $i | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-711-empty-a-plus-1 | 711 empty $a plus only $1 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-711-empty-a-plus-2 | 711 empty $a plus only $2 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-711-empty-a-plus-3 | 711 empty $a plus only $3 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-711-empty-a-plus-5 | 711 empty $a plus only $5 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-711-empty-a-plus-6 | 711 empty $a plus only $6 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-711-empty-a-plus-7 | 711 empty $a plus only $7 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-711-empty-a-plus-8 | 711 empty $a plus only $8 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt2-711-empty-a-ALL-non-name | 711 empty $a plus every non-name subfield: ejqsx04i1235678 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-700-a-absent-plus-e | 700 $a absent plus only $e | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-700-a-absent-plus-m | 700 $a absent plus only $m | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-700-a-absent-plus-o | 700 $a absent plus only $o | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-700-a-absent-plus-r | 700 $a absent plus only $r | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-700-a-absent-plus-s | 700 $a absent plus only $s | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-700-a-absent-plus-x | 700 $a absent plus only $x | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-700-a-absent-plus-0 | 700 $a absent plus only $0 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-700-a-absent-plus-4 | 700 $a absent plus only $4 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-700-a-absent-plus-h | 700 $a absent plus only $h | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-700-a-absent-plus-i | 700 $a absent plus only $i | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-700-a-absent-plus-1 | 700 $a absent plus only $1 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-700-a-absent-plus-2 | 700 $a absent plus only $2 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-700-a-absent-plus-3 | 700 $a absent plus only $3 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-700-a-absent-plus-5 | 700 $a absent plus only $5 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-700-a-absent-plus-6 | 700 $a absent plus only $6 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-700-a-absent-plus-7 | 700 $a absent plus only $7 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-700-a-absent-plus-8 | 700 $a absent plus only $8 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-710-a-absent-plus-e | 710 $a absent plus only $e | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-710-a-absent-plus-m | 710 $a absent plus only $m | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-710-a-absent-plus-o | 710 $a absent plus only $o | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-710-a-absent-plus-r | 710 $a absent plus only $r | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-710-a-absent-plus-s | 710 $a absent plus only $s | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-710-a-absent-plus-x | 710 $a absent plus only $x | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-710-a-absent-plus-0 | 710 $a absent plus only $0 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-710-a-absent-plus-4 | 710 $a absent plus only $4 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-710-a-absent-plus-h | 710 $a absent plus only $h | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-710-a-absent-plus-i | 710 $a absent plus only $i | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-710-a-absent-plus-1 | 710 $a absent plus only $1 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-710-a-absent-plus-2 | 710 $a absent plus only $2 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-710-a-absent-plus-3 | 710 $a absent plus only $3 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-710-a-absent-plus-5 | 710 $a absent plus only $5 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-710-a-absent-plus-6 | 710 $a absent plus only $6 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-710-a-absent-plus-7 | 710 $a absent plus only $7 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-710-a-absent-plus-8 | 710 $a absent plus only $8 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-711-a-absent-plus-e | 711 $a absent plus only $e | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-711-a-absent-plus-j | 711 $a absent plus only $j | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-711-a-absent-plus-q | 711 $a absent plus only $q | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-711-a-absent-plus-s | 711 $a absent plus only $s | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-711-a-absent-plus-x | 711 $a absent plus only $x | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-711-a-absent-plus-0 | 711 $a absent plus only $0 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-711-a-absent-plus-4 | 711 $a absent plus only $4 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-711-a-absent-plus-i | 711 $a absent plus only $i | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-711-a-absent-plus-1 | 711 $a absent plus only $1 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-711-a-absent-plus-2 | 711 $a absent plus only $2 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-711-a-absent-plus-3 | 711 $a absent plus only $3 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-711-a-absent-plus-5 | 711 $a absent plus only $5 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-711-a-absent-plus-6 | 711 $a absent plus only $6 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-711-a-absent-plus-7 | 711 $a absent plus only $7 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt3-711-a-absent-plus-8 | 711 $a absent plus only $8 | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt5-700-a-backslash | 700 $a only '\' (backslash) | must not be null [contributors[0].name] | must not be null [contributors[0].name] |

**Loaded on both releases (116):**

- `lt-700-ws-a-de` - 700 whitespace $a plus $d and $e
- `lt-700-empty-a-t` - 700 empty $a plus $t (title)
- `lt-700-empty-a-plus-b` - 700 empty $a plus only $b
- `lt-700-empty-a-plus-c` - 700 empty $a plus only $c
- `lt-700-empty-a-plus-d` - 700 empty $a plus only $d
- `lt-700-empty-a-plus-q` - 700 empty $a plus only $q
- `lt-700-empty-a-plus-n` - 700 empty $a plus only $n
- `lt-700-empty-a-plus-g` - 700 empty $a plus only $g
- `lt-700-empty-a-plus-f` - 700 empty $a plus only $f
- `lt-700-empty-a-plus-j` - 700 empty $a plus only $j
- `lt-700-empty-a-plus-k` - 700 empty $a plus only $k
- `lt-700-empty-a-plus-l` - 700 empty $a plus only $l
- `lt-700-empty-a-plus-p` - 700 empty $a plus only $p
- `lt-700-empty-a-plus-t` - 700 empty $a plus only $t
- `lt-700-empty-a-plus-u` - 700 empty $a plus only $u
- `lt-710-empty-a-plus-b` - 710 empty $a plus only $b
- `lt-710-empty-a-plus-c` - 710 empty $a plus only $c
- `lt-710-empty-a-plus-d` - 710 empty $a plus only $d
- `lt-710-empty-a-plus-f` - 710 empty $a plus only $f
- `lt-710-empty-a-plus-g` - 710 empty $a plus only $g
- `lt-710-empty-a-plus-k` - 710 empty $a plus only $k
- `lt-710-empty-a-plus-l` - 710 empty $a plus only $l
- `lt-710-empty-a-plus-n` - 710 empty $a plus only $n
- `lt-710-empty-a-plus-p` - 710 empty $a plus only $p
- `lt-710-empty-a-plus-t` - 710 empty $a plus only $t
- `lt-710-empty-a-plus-u` - 710 empty $a plus only $u
- `lt-711-empty-a-plus-c` - 711 empty $a plus only $c
- `lt-711-empty-a-plus-d` - 711 empty $a plus only $d
- `lt-711-empty-a-plus-f` - 711 empty $a plus only $f
- `lt-711-empty-a-plus-g` - 711 empty $a plus only $g
- `lt-711-empty-a-plus-k` - 711 empty $a plus only $k
- `lt-711-empty-a-plus-l` - 711 empty $a plus only $l
- `lt-711-empty-a-plus-n` - 711 empty $a plus only $n
- `lt-711-empty-a-plus-p` - 711 empty $a plus only $p
- `lt-711-empty-a-plus-t` - 711 empty $a plus only $t
- `lt-711-empty-a-plus-u` - 711 empty $a plus only $u
- `lt3-700-a-absent-plus-b` - 700 $a absent plus only $b
- `lt3-700-a-absent-plus-c` - 700 $a absent plus only $c
- `lt3-700-a-absent-plus-d` - 700 $a absent plus only $d
- `lt3-700-a-absent-plus-q` - 700 $a absent plus only $q
- `lt3-700-a-absent-plus-n` - 700 $a absent plus only $n
- `lt3-700-a-absent-plus-g` - 700 $a absent plus only $g
- `lt3-700-a-absent-plus-f` - 700 $a absent plus only $f
- `lt3-700-a-absent-plus-j` - 700 $a absent plus only $j
- `lt3-700-a-absent-plus-k` - 700 $a absent plus only $k
- `lt3-700-a-absent-plus-l` - 700 $a absent plus only $l
- `lt3-700-a-absent-plus-p` - 700 $a absent plus only $p
- `lt3-700-a-absent-plus-t` - 700 $a absent plus only $t
- `lt3-700-a-absent-plus-u` - 700 $a absent plus only $u
- `lt3-710-a-absent-plus-b` - 710 $a absent plus only $b
- `lt3-710-a-absent-plus-c` - 710 $a absent plus only $c
- `lt3-710-a-absent-plus-d` - 710 $a absent plus only $d
- `lt3-710-a-absent-plus-f` - 710 $a absent plus only $f
- `lt3-710-a-absent-plus-g` - 710 $a absent plus only $g
- `lt3-710-a-absent-plus-k` - 710 $a absent plus only $k
- `lt3-710-a-absent-plus-l` - 710 $a absent plus only $l
- `lt3-710-a-absent-plus-n` - 710 $a absent plus only $n
- `lt3-710-a-absent-plus-p` - 710 $a absent plus only $p
- `lt3-710-a-absent-plus-t` - 710 $a absent plus only $t
- `lt3-710-a-absent-plus-u` - 710 $a absent plus only $u
- `lt3-711-a-absent-plus-c` - 711 $a absent plus only $c
- `lt3-711-a-absent-plus-d` - 711 $a absent plus only $d
- `lt3-711-a-absent-plus-f` - 711 $a absent plus only $f
- `lt3-711-a-absent-plus-g` - 711 $a absent plus only $g
- `lt3-711-a-absent-plus-k` - 711 $a absent plus only $k
- `lt3-711-a-absent-plus-l` - 711 $a absent plus only $l
- `lt3-711-a-absent-plus-n` - 711 $a absent plus only $n
- `lt3-711-a-absent-plus-p` - 711 $a absent plus only $p
- `lt3-711-a-absent-plus-t` - 711 $a absent plus only $t
- `lt3-711-a-absent-plus-u` - 711 $a absent plus only $u
- `lt4-700-a-paren` - 700 $a only 'paren', no other subfield
- `lt4-700-a-digit` - 700 $a only 'digit', no other subfield
- `lt4-700-a-x` - 700 $a only 'x', no other subfield
- `lt4-700-d-1` - 700 no $a, $d only '1'
- `lt4-710-a-paren` - 710 $a only 'paren', no other subfield
- `lt4-710-a-digit` - 710 $a only 'digit', no other subfield
- `lt4-710-a-x` - 710 $a only 'x', no other subfield
- `lt4-710-b-1` - 710 no $a, $b only '1'
- `lt4-711-a-paren` - 711 $a only 'paren', no other subfield
- `lt4-711-a-digit` - 711 $a only 'digit', no other subfield
- `lt4-711-a-x` - 711 $a only 'x', no other subfield
- `lt4-711-c-1` - 711 no $a, $c only '1'
- `lt4-720-a-paren` - 720 $a only 'paren', no other subfield
- `lt4-720-a-digit` - 720 $a only 'digit', no other subfield
- `lt4-720-a-x` - 720 $a only 'x', no other subfield
- `lt5-700-a-semicolon` - 700 $a only ';' (semicolon)
- `lt5-700-a-colon` - 700 $a only ':' (colon)
- `lt5-700-a-slash` - 700 $a only '/' (slash)
- `lt5-700-a-equals` - 700 $a only '=' (equals)
- `lt5-700-a-plus` - 700 $a only '+' (plus)
- `lt5-700-a-bang` - 700 $a only '!' (bang)
- `lt5-700-a-question` - 700 $a only '?' (question)
- `lt5-700-a-rparen` - 700 $a only ')' (rparen)
- `lt5-700-a-lparen` - 700 $a only '(' (lparen)
- `lt5-700-a-rbracket` - 700 $a only ']' (rbracket)
- `lt5-700-a-lbracket` - 700 $a only '[' (lbracket)
- `lt5-700-a-dquote` - 700 $a only '"' (dquote)
- `lt5-700-a-squote` - 700 $a only ''' (squote)
- `lt5-700-a-star` - 700 $a only '*' (star)
- `lt5-700-a-amp` - 700 $a only '&' (amp)
- `lt5-700-a-at` - 700 $a only '@' (at)
- `lt5-700-a-hash` - 700 $a only '#' (hash)
- `lt5-700-a-percent` - 700 $a only '%' (percent)
- `lt5-700-a-tilde` - 700 $a only '~' (tilde)
- `lt5-700-a-underscore` - 700 $a only '_' (underscore)
- `lt5-700-a-pipe` - 700 $a only '|' (pipe)
- `lt5-700-a-lt` - 700 $a only '<' (lt)
- `lt5-700-a-gt` - 700 $a only '>' (gt)
- `lt5-700-a-caret` - 700 $a only '^' (caret)
- `lt5-700-a-dollar` - 700 $a only '$' (dollar)
- `lt5-700-a-backtick` - 700 $a only '`' (backtick)
- `lt5-700-d-semicolon` - 700 no $a, $d only ';' (semicolon)
- `lt5-700-d-colon` - 700 no $a, $d only ':' (colon)
- `lt5-700-d-slash` - 700 no $a, $d only '/' (slash)
- `lt5-700-d-equals` - 700 no $a, $d only '=' (equals)
- `lt5-700-d-plus` - 700 no $a, $d only '+' (plus)

<a id="appendix-d"></a>

### Appendix D: Titles (2xx) and every other tag without $a

File `records/4_titles_and_other_tags_no_a.mrc`: 427 records, sunflower job 32443, trillium job 13876.

**Failing on at least one release (0):**

| record | defect | sunflower | trillium |
|---|---|---|---|

**Loaded on both releases (427):**

- `lt-600-no-a` - 600 with no $a
- `lt-650-no-a` - 650 with no $a
- `lt-611-no-a` - 611 with no $a
- `lt-651-no-a` - 651 with no $a
- `lt-730-no-a` - 730 with no $a
- `lt-610-no-a` - 610 with no $a (sweep)
- `lt-630-no-a` - 630 with no $a (sweep)
- `lt-647-no-a` - 647 with no $a (sweep)
- `lt-648-no-a` - 648 with no $a (sweep)
- `lt-653-no-a` - 653 with no $a (sweep)
- `lt-654-no-a` - 654 with no $a (sweep)
- `lt-655-no-a` - 655 with no $a (sweep)
- `lt-656-no-a` - 656 with no $a (sweep)
- `lt-657-no-a` - 657 with no $a (sweep)
- `lt-658-no-a` - 658 with no $a (sweep)
- `lt-662-no-a` - 662 with no $a (sweep)
- `lt-688-no-a` - 688 with no $a (sweep)
- `lt-690-no-a` - 690 with no $a (sweep)
- `lt-740-no-a` - 740 with no $a (sweep)
- `lt-751-no-a` - 751 with no $a (sweep)
- `lt-752-no-a` - 752 with no $a (sweep)
- `lt-753-no-a` - 753 with no $a (sweep)
- `lt-754-no-a` - 754 with no $a (sweep)
- `lt-758-no-a` - 758 with no $a (sweep)
- `lt-760-no-a` - 760 with no $a (sweep)
- `lt-762-no-a` - 762 with no $a (sweep)
- `lt-765-no-a` - 765 with no $a (sweep)
- `lt-767-no-a` - 767 with no $a (sweep)
- `lt-770-no-a` - 770 with no $a (sweep)
- `lt-772-no-a` - 772 with no $a (sweep)
- `lt-773-no-a` - 773 with no $a (sweep)
- `lt-774-no-a` - 774 with no $a (sweep)
- `lt-775-no-a` - 775 with no $a (sweep)
- `lt-776-no-a` - 776 with no $a (sweep)
- `lt-777-no-a` - 777 with no $a (sweep)
- `lt-780-no-a` - 780 with no $a (sweep)
- `lt-785-no-a` - 785 with no $a (sweep)
- `lt-786-no-a` - 786 with no $a (sweep)
- `lt-787-no-a` - 787 with no $a (sweep)
- `lt-788-no-a` - 788 with no $a (sweep)
- `lt-799-no-a` - 799 with no $a (sweep)
- `lt-800-no-a` - 800 with no $a (sweep)
- `lt-810-no-a` - 810 with no $a (sweep)
- `lt-811-no-a` - 811 with no $a (sweep)
- `lt-830-no-a` - 830 with no $a (sweep)
- `lt-841-no-a` - 841 with no $a (sweep)
- `lt-842-no-a` - 842 with no $a (sweep)
- `lt-843-no-a` - 843 with no $a (sweep)
- `lt-844-no-a` - 844 with no $a (sweep)
- `lt-845-no-a` - 845 with no $a (sweep)
- `lt-850-no-a` - 850 with no $a (sweep)
- `lt-852-no-a` - 852 with no $a (sweep)
- `lt-853-no-a` - 853 with no $a (sweep)
- `lt-854-no-a` - 854 with no $a (sweep)
- `lt-855-no-a` - 855 with no $a (sweep)
- `lt-857-no-a` - 857 with no $a (sweep)
- `lt-863-no-a` - 863 with no $a (sweep)
- `lt-864-no-a` - 864 with no $a (sweep)
- `lt-865-no-a` - 865 with no $a (sweep)
- `lt-866-no-a` - 866 with no $a (sweep)
- `lt-867-no-a` - 867 with no $a (sweep)
- `lt-868-no-a` - 868 with no $a (sweep)
- `lt-876-no-a` - 876 with no $a (sweep)
- `lt-877-no-a` - 877 with no $a (sweep)
- `lt-878-no-a` - 878 with no $a (sweep)
- `lt-881-no-a` - 881 with no $a (sweep)
- `lt-882-no-a` - 882 with no $a (sweep)
- `lt-883-no-a` - 883 with no $a (sweep)
- `lt-884-no-a` - 884 with no $a (sweep)
- `lt-885-no-a` - 885 with no $a (sweep)
- `lt-886-no-a` - 886 with no $a (sweep)
- `lt-887-no-a` - 887 with no $a (sweep)
- `lt-650-empty-a` - 650 with an empty $a plus $x
- `lt-041-bad-lang` - 041 $a with an invalid language code
- `lt-008-bad-lang` - 008 language code 'abc' (not a MARC code)
- `lt-600-empty-a-d` - 600 empty $a plus $d
- `lt-600-ws-a-d` - 600 whitespace $a plus $d
- `lt-650-ws-a-x` - 650 whitespace $a plus $x
- `lt-650-punct-a-x` - 650 punctuation-only $a plus $x
- `lt2-240-empty-a-plus-d` - 240 empty $a plus only $d
- `lt2-240-empty-a-plus-f` - 240 empty $a plus only $f
- `lt2-240-empty-a-plus-g` - 240 empty $a plus only $g
- `lt2-240-empty-a-plus-h` - 240 empty $a plus only $h
- `lt2-240-empty-a-plus-k` - 240 empty $a plus only $k
- `lt2-240-empty-a-plus-l` - 240 empty $a plus only $l
- `lt2-240-empty-a-plus-m` - 240 empty $a plus only $m
- `lt2-240-empty-a-plus-n` - 240 empty $a plus only $n
- `lt2-240-empty-a-plus-o` - 240 empty $a plus only $o
- `lt2-240-empty-a-plus-p` - 240 empty $a plus only $p
- `lt2-240-empty-a-plus-r` - 240 empty $a plus only $r
- `lt2-240-empty-a-plus-s` - 240 empty $a plus only $s
- `lt2-240-empty-a-plus-0` - 240 empty $a plus only $0
- `lt2-242-empty-a-plus-b` - 242 empty $a plus only $b
- `lt2-242-empty-a-plus-c` - 242 empty $a plus only $c
- `lt2-242-empty-a-plus-h` - 242 empty $a plus only $h
- `lt2-242-empty-a-plus-n` - 242 empty $a plus only $n
- `lt2-242-empty-a-plus-p` - 242 empty $a plus only $p
- `lt2-242-empty-a-plus-y` - 242 empty $a plus only $y
- `lt2-245-empty-a-plus-b` - 245 empty $a plus only $b
- `lt2-245-empty-a-plus-c` - 245 empty $a plus only $c
- `lt2-245-empty-a-plus-f` - 245 empty $a plus only $f
- `lt2-245-empty-a-plus-g` - 245 empty $a plus only $g
- `lt2-245-empty-a-plus-h` - 245 empty $a plus only $h
- `lt2-245-empty-a-plus-k` - 245 empty $a plus only $k
- `lt2-245-empty-a-plus-n` - 245 empty $a plus only $n
- `lt2-245-empty-a-plus-p` - 245 empty $a plus only $p
- `lt2-245-empty-a-plus-s` - 245 empty $a plus only $s
- `lt2-246-empty-a-plus-b` - 246 empty $a plus only $b
- `lt2-246-empty-a-plus-f` - 246 empty $a plus only $f
- `lt2-246-empty-a-plus-g` - 246 empty $a plus only $g
- `lt2-246-empty-a-plus-h` - 246 empty $a plus only $h
- `lt2-246-empty-a-plus-i` - 246 empty $a plus only $i
- `lt2-246-empty-a-plus-n` - 246 empty $a plus only $n
- `lt2-246-empty-a-plus-p` - 246 empty $a plus only $p
- `lt2-210-empty-a-plus-b` - 210 empty $a plus only $b
- `lt2-222-empty-a-plus-b` - 222 empty $a plus only $b
- `lt2-247-empty-a-plus-b` - 247 empty $a plus only $b
- `lt2-247-empty-a-plus-f` - 247 empty $a plus only $f
- `lt2-247-empty-a-plus-g` - 247 empty $a plus only $g
- `lt2-247-empty-a-plus-h` - 247 empty $a plus only $h
- `lt2-247-empty-a-plus-n` - 247 empty $a plus only $n
- `lt2-247-empty-a-plus-p` - 247 empty $a plus only $p
- `lt2-247-empty-a-plus-x` - 247 empty $a plus only $x
- `lt2-012-no-a` - 012 with no $a (only $8)
- `lt2-013-no-a` - 013 with no $a (only $8)
- `lt2-015-no-a` - 015 with no $a (only $8)
- `lt2-016-no-a` - 016 with no $a (only $8)
- `lt2-017-no-a` - 017 with no $a (only $8)
- `lt2-018-no-a` - 018 with no $a (only $8)
- `lt2-023-no-a` - 023 with no $a (only $8)
- `lt2-025-no-a` - 025 with no $a (only $8)
- `lt2-026-no-a` - 026 with no $a (only $8)
- `lt2-027-no-a` - 027 with no $a (only $8)
- `lt2-029-no-a` - 029 with no $a (only $8)
- `lt2-030-no-a` - 030 with no $a (only $8)
- `lt2-031-no-a` - 031 with no $a (only $8)
- `lt2-032-no-a` - 032 with no $a (only $8)
- `lt2-033-no-a` - 033 with no $a (only $8)
- `lt2-034-no-a` - 034 with no $a (only $8)
- `lt2-036-no-a` - 036 with no $a (only $8)
- `lt2-037-no-a` - 037 with no $a (only $8)
- `lt2-038-no-a` - 038 with no $a (only $8)
- `lt2-040-no-a` - 040 with no $a (only $8)
- `lt2-041-no-a` - 041 with no $a (only $8)
- `lt2-042-no-a` - 042 with no $a (only $8)
- `lt2-043-no-a` - 043 with no $a (only $8)
- `lt2-044-no-a` - 044 with no $a (only $8)
- `lt2-045-no-a` - 045 with no $a (only $8)
- `lt2-046-no-a` - 046 with no $a (only $8)
- `lt2-047-no-a` - 047 with no $a (only $8)
- `lt2-048-no-a` - 048 with no $a (only $8)
- `lt2-049-no-a` - 049 with no $a (only $8)
- `lt2-050-no-a` - 050 with no $a (only $8)
- `lt2-051-no-a` - 051 with no $a (only $8)
- `lt2-052-no-a` - 052 with no $a (only $8)
- `lt2-055-no-a` - 055 with no $a (only $8)
- `lt2-060-no-a` - 060 with no $a (only $8)
- `lt2-061-no-a` - 061 with no $a (only $8)
- `lt2-066-no-a` - 066 with no $a (only $8)
- `lt2-069-no-a` - 069 with no $a (only $8)
- `lt2-070-no-a` - 070 with no $a (only $8)
- `lt2-071-no-a` - 071 with no $a (only $8)
- `lt2-072-no-a` - 072 with no $a (only $8)
- `lt2-080-no-a` - 080 with no $a (only $8)
- `lt2-082-no-a` - 082 with no $a (only $8)
- `lt2-083-no-a` - 083 with no $a (only $8)
- `lt2-084-no-a` - 084 with no $a (only $8)
- `lt2-085-no-a` - 085 with no $a (only $8)
- `lt2-086-no-a` - 086 with no $a (only $8)
- `lt2-088-no-a` - 088 with no $a (only $8)
- `lt2-090-no-a` - 090 with no $a (only $8)
- `lt2-092-no-a` - 092 with no $a (only $8)
- `lt2-096-no-a` - 096 with no $a (only $8)
- `lt2-099-no-a` - 099 with no $a (only $8)
- `lt2-243-no-a` - 243 with no $a (only $8)
- `lt2-250-no-a` - 250 with no $a (only $8)
- `lt2-251-no-a` - 251 with no $a (only $8)
- `lt2-254-no-a` - 254 with no $a (only $8)
- `lt2-255-no-a` - 255 with no $a (only $8)
- `lt2-256-no-a` - 256 with no $a (only $8)
- `lt2-257-no-a` - 257 with no $a (only $8)
- `lt2-258-no-a` - 258 with no $a (only $8)
- `lt2-260-no-a` - 260 with no $a (only $8)
- `lt2-261-no-a` - 261 with no $a (only $8)
- `lt2-262-no-a` - 262 with no $a (only $8)
- `lt2-263-no-a` - 263 with no $a (only $8)
- `lt2-264-no-a` - 264 with no $a (only $8)
- `lt2-265-no-a` - 265 with no $a (only $8)
- `lt2-270-no-a` - 270 with no $a (only $8)
- `lt2-300-no-a` - 300 with no $a (only $8)
- `lt2-306-no-a` - 306 with no $a (only $8)
- `lt2-307-no-a` - 307 with no $a (only $8)
- `lt2-310-no-a` - 310 with no $a (only $8)
- `lt2-321-no-a` - 321 with no $a (only $8)
- `lt2-334-no-a` - 334 with no $a (only $8)
- `lt2-335-no-a` - 335 with no $a (only $8)
- `lt2-336-no-a` - 336 with no $a (only $8)
- `lt2-337-no-a` - 337 with no $a (only $8)
- `lt2-338-no-a` - 338 with no $a (only $8)
- `lt2-340-no-a` - 340 with no $a (only $8)
- `lt2-341-no-a` - 341 with no $a (only $8)
- `lt2-342-no-a` - 342 with no $a (only $8)
- `lt2-343-no-a` - 343 with no $a (only $8)
- `lt2-344-no-a` - 344 with no $a (only $8)
- `lt2-345-no-a` - 345 with no $a (only $8)
- `lt2-346-no-a` - 346 with no $a (only $8)
- `lt2-347-no-a` - 347 with no $a (only $8)
- `lt2-348-no-a` - 348 with no $a (only $8)
- `lt2-351-no-a` - 351 with no $a (only $8)
- `lt2-352-no-a` - 352 with no $a (only $8)
- `lt2-353-no-a` - 353 with no $a (only $8)
- `lt2-355-no-a` - 355 with no $a (only $8)
- `lt2-357-no-a` - 357 with no $a (only $8)
- `lt2-358-no-a` - 358 with no $a (only $8)
- `lt2-361-no-a` - 361 with no $a (only $8)
- `lt2-362-no-a` - 362 with no $a (only $8)
- `lt2-363-no-a` - 363 with no $a (only $8)
- `lt2-365-no-a` - 365 with no $a (only $8)
- `lt2-366-no-a` - 366 with no $a (only $8)
- `lt2-370-no-a` - 370 with no $a (only $8)
- `lt2-371-no-a` - 371 with no $a (only $8)
- `lt2-372-no-a` - 372 with no $a (only $8)
- `lt2-373-no-a` - 373 with no $a (only $8)
- `lt2-374-no-a` - 374 with no $a (only $8)
- `lt2-375-no-a` - 375 with no $a (only $8)
- `lt2-376-no-a` - 376 with no $a (only $8)
- `lt2-377-no-a` - 377 with no $a (only $8)
- `lt2-378-no-a` - 378 with no $a (only $8)
- `lt2-380-no-a` - 380 with no $a (only $8)
- `lt2-381-no-a` - 381 with no $a (only $8)
- `lt2-382-no-a` - 382 with no $a (only $8)
- `lt2-383-no-a` - 383 with no $a (only $8)
- `lt2-384-no-a` - 384 with no $a (only $8)
- `lt2-385-no-a` - 385 with no $a (only $8)
- `lt2-386-no-a` - 386 with no $a (only $8)
- `lt2-387-no-a` - 387 with no $a (only $8)
- `lt2-388-no-a` - 388 with no $a (only $8)
- `lt2-400-no-a` - 400 with no $a (only $8)
- `lt2-410-no-a` - 410 with no $a (only $8)
- `lt2-411-no-a` - 411 with no $a (only $8)
- `lt2-440-no-a` - 440 with no $a (only $8)
- `lt2-490-no-a` - 490 with no $a (only $8)
- `lt2-500-no-a` - 500 with no $a (only $8)
- `lt2-501-no-a` - 501 with no $a (only $8)
- `lt2-502-no-a` - 502 with no $a (only $8)
- `lt2-504-no-a` - 504 with no $a (only $8)
- `lt2-505-no-a` - 505 with no $a (only $8)
- `lt2-506-no-a` - 506 with no $a (only $8)
- `lt2-507-no-a` - 507 with no $a (only $8)
- `lt2-508-no-a` - 508 with no $a (only $8)
- `lt2-510-no-a` - 510 with no $a (only $8)
- `lt2-511-no-a` - 511 with no $a (only $8)
- `lt2-513-no-a` - 513 with no $a (only $8)
- `lt2-514-no-a` - 514 with no $a (only $8)
- `lt2-515-no-a` - 515 with no $a (only $8)
- `lt2-516-no-a` - 516 with no $a (only $8)
- `lt2-518-no-a` - 518 with no $a (only $8)
- `lt2-520-no-a` - 520 with no $a (only $8)
- `lt2-521-no-a` - 521 with no $a (only $8)
- `lt2-522-no-a` - 522 with no $a (only $8)
- `lt2-524-no-a` - 524 with no $a (only $8)
- `lt2-525-no-a` - 525 with no $a (only $8)
- `lt2-526-no-a` - 526 with no $a (only $8)
- `lt2-530-no-a` - 530 with no $a (only $8)
- `lt2-532-no-a` - 532 with no $a (only $8)
- `lt2-533-no-a` - 533 with no $a (only $8)
- `lt2-534-no-a` - 534 with no $a (only $8)
- `lt2-535-no-a` - 535 with no $a (only $8)
- `lt2-536-no-a` - 536 with no $a (only $8)
- `lt2-538-no-a` - 538 with no $a (only $8)
- `lt2-540-no-a` - 540 with no $a (only $8)
- `lt2-541-no-a` - 541 with no $a (only $8)
- `lt2-542-no-a` - 542 with no $a (only $8)
- `lt2-544-no-a` - 544 with no $a (only $8)
- `lt2-545-no-a` - 545 with no $a (only $8)
- `lt2-546-no-a` - 546 with no $a (only $8)
- `lt2-547-no-a` - 547 with no $a (only $8)
- `lt2-550-no-a` - 550 with no $a (only $8)
- `lt2-552-no-a` - 552 with no $a (only $8)
- `lt2-555-no-a` - 555 with no $a (only $8)
- `lt2-556-no-a` - 556 with no $a (only $8)
- `lt2-561-no-a` - 561 with no $a (only $8)
- `lt2-562-no-a` - 562 with no $a (only $8)
- `lt2-563-no-a` - 563 with no $a (only $8)
- `lt2-565-no-a` - 565 with no $a (only $8)
- `lt2-567-no-a` - 567 with no $a (only $8)
- `lt2-580-no-a` - 580 with no $a (only $8)
- `lt2-581-no-a` - 581 with no $a (only $8)
- `lt2-583-no-a` - 583 with no $a (only $8)
- `lt2-584-no-a` - 584 with no $a (only $8)
- `lt2-585-no-a` - 585 with no $a (only $8)
- `lt2-586-no-a` - 586 with no $a (only $8)
- `lt2-588-no-a` - 588 with no $a (only $8)
- `lt2-590-no-a` - 590 with no $a (only $8)
- `lt2-599-no-a` - 599 with no $a (only $8)
- `lt3-240-a-absent-plus-d` - 240 $a absent plus only $d
- `lt3-240-a-absent-plus-f` - 240 $a absent plus only $f
- `lt3-240-a-absent-plus-g` - 240 $a absent plus only $g
- `lt3-240-a-absent-plus-h` - 240 $a absent plus only $h
- `lt3-240-a-absent-plus-k` - 240 $a absent plus only $k
- `lt3-240-a-absent-plus-l` - 240 $a absent plus only $l
- `lt3-240-a-absent-plus-m` - 240 $a absent plus only $m
- `lt3-240-a-absent-plus-n` - 240 $a absent plus only $n
- `lt3-240-a-absent-plus-o` - 240 $a absent plus only $o
- `lt3-240-a-absent-plus-p` - 240 $a absent plus only $p
- `lt3-240-a-absent-plus-r` - 240 $a absent plus only $r
- `lt3-240-a-absent-plus-s` - 240 $a absent plus only $s
- `lt3-240-a-absent-plus-0` - 240 $a absent plus only $0
- `lt3-240-a-ws-plus-d` - 240 $a ws plus only $d
- `lt3-240-a-ws-plus-f` - 240 $a ws plus only $f
- `lt3-240-a-ws-plus-g` - 240 $a ws plus only $g
- `lt3-240-a-ws-plus-h` - 240 $a ws plus only $h
- `lt3-240-a-ws-plus-k` - 240 $a ws plus only $k
- `lt3-240-a-ws-plus-l` - 240 $a ws plus only $l
- `lt3-240-a-ws-plus-m` - 240 $a ws plus only $m
- `lt3-240-a-ws-plus-n` - 240 $a ws plus only $n
- `lt3-240-a-ws-plus-o` - 240 $a ws plus only $o
- `lt3-240-a-ws-plus-p` - 240 $a ws plus only $p
- `lt3-240-a-ws-plus-r` - 240 $a ws plus only $r
- `lt3-240-a-ws-plus-s` - 240 $a ws plus only $s
- `lt3-240-a-ws-plus-0` - 240 $a ws plus only $0
- `lt3-240-a-punct-plus-d` - 240 $a punct plus only $d
- `lt3-240-a-punct-plus-f` - 240 $a punct plus only $f
- `lt3-240-a-punct-plus-g` - 240 $a punct plus only $g
- `lt3-240-a-punct-plus-h` - 240 $a punct plus only $h
- `lt3-240-a-punct-plus-k` - 240 $a punct plus only $k
- `lt3-240-a-punct-plus-l` - 240 $a punct plus only $l
- `lt3-240-a-punct-plus-m` - 240 $a punct plus only $m
- `lt3-240-a-punct-plus-n` - 240 $a punct plus only $n
- `lt3-240-a-punct-plus-o` - 240 $a punct plus only $o
- `lt3-240-a-punct-plus-p` - 240 $a punct plus only $p
- `lt3-240-a-punct-plus-r` - 240 $a punct plus only $r
- `lt3-240-a-punct-plus-s` - 240 $a punct plus only $s
- `lt3-240-a-punct-plus-0` - 240 $a punct plus only $0
- `lt3-242-a-absent-plus-b` - 242 $a absent plus only $b
- `lt3-242-a-absent-plus-c` - 242 $a absent plus only $c
- `lt3-242-a-absent-plus-h` - 242 $a absent plus only $h
- `lt3-242-a-absent-plus-n` - 242 $a absent plus only $n
- `lt3-242-a-absent-plus-p` - 242 $a absent plus only $p
- `lt3-242-a-absent-plus-y` - 242 $a absent plus only $y
- `lt3-242-a-ws-plus-b` - 242 $a ws plus only $b
- `lt3-242-a-ws-plus-c` - 242 $a ws plus only $c
- `lt3-242-a-ws-plus-h` - 242 $a ws plus only $h
- `lt3-242-a-ws-plus-n` - 242 $a ws plus only $n
- `lt3-242-a-ws-plus-p` - 242 $a ws plus only $p
- `lt3-242-a-ws-plus-y` - 242 $a ws plus only $y
- `lt3-242-a-punct-plus-b` - 242 $a punct plus only $b
- `lt3-242-a-punct-plus-c` - 242 $a punct plus only $c
- `lt3-242-a-punct-plus-h` - 242 $a punct plus only $h
- `lt3-242-a-punct-plus-n` - 242 $a punct plus only $n
- `lt3-242-a-punct-plus-p` - 242 $a punct plus only $p
- `lt3-242-a-punct-plus-y` - 242 $a punct plus only $y
- `lt3-245-a-absent-plus-b` - 245 $a absent plus only $b
- `lt3-245-a-absent-plus-c` - 245 $a absent plus only $c
- `lt3-245-a-absent-plus-f` - 245 $a absent plus only $f
- `lt3-245-a-absent-plus-g` - 245 $a absent plus only $g
- `lt3-245-a-absent-plus-h` - 245 $a absent plus only $h
- `lt3-245-a-absent-plus-k` - 245 $a absent plus only $k
- `lt3-245-a-absent-plus-n` - 245 $a absent plus only $n
- `lt3-245-a-absent-plus-p` - 245 $a absent plus only $p
- `lt3-245-a-absent-plus-s` - 245 $a absent plus only $s
- `lt3-245-a-ws-plus-b` - 245 $a ws plus only $b
- `lt3-245-a-ws-plus-c` - 245 $a ws plus only $c
- `lt3-245-a-ws-plus-f` - 245 $a ws plus only $f
- `lt3-245-a-ws-plus-g` - 245 $a ws plus only $g
- `lt3-245-a-ws-plus-h` - 245 $a ws plus only $h
- `lt3-245-a-ws-plus-k` - 245 $a ws plus only $k
- `lt3-245-a-ws-plus-n` - 245 $a ws plus only $n
- `lt3-245-a-ws-plus-p` - 245 $a ws plus only $p
- `lt3-245-a-ws-plus-s` - 245 $a ws plus only $s
- `lt3-245-a-punct-plus-b` - 245 $a punct plus only $b
- `lt3-245-a-punct-plus-c` - 245 $a punct plus only $c
- `lt3-245-a-punct-plus-f` - 245 $a punct plus only $f
- `lt3-245-a-punct-plus-g` - 245 $a punct plus only $g
- `lt3-245-a-punct-plus-h` - 245 $a punct plus only $h
- `lt3-245-a-punct-plus-k` - 245 $a punct plus only $k
- `lt3-245-a-punct-plus-n` - 245 $a punct plus only $n
- `lt3-245-a-punct-plus-p` - 245 $a punct plus only $p
- `lt3-245-a-punct-plus-s` - 245 $a punct plus only $s
- `lt3-246-a-absent-plus-b` - 246 $a absent plus only $b
- `lt3-246-a-absent-plus-f` - 246 $a absent plus only $f
- `lt3-246-a-absent-plus-g` - 246 $a absent plus only $g
- `lt3-246-a-absent-plus-h` - 246 $a absent plus only $h
- `lt3-246-a-absent-plus-i` - 246 $a absent plus only $i
- `lt3-246-a-absent-plus-n` - 246 $a absent plus only $n
- `lt3-246-a-absent-plus-p` - 246 $a absent plus only $p
- `lt3-246-a-ws-plus-b` - 246 $a ws plus only $b
- `lt3-246-a-ws-plus-f` - 246 $a ws plus only $f
- `lt3-246-a-ws-plus-g` - 246 $a ws plus only $g
- `lt3-246-a-ws-plus-h` - 246 $a ws plus only $h
- `lt3-246-a-ws-plus-i` - 246 $a ws plus only $i
- `lt3-246-a-ws-plus-n` - 246 $a ws plus only $n
- `lt3-246-a-ws-plus-p` - 246 $a ws plus only $p
- `lt3-246-a-punct-plus-b` - 246 $a punct plus only $b
- `lt3-246-a-punct-plus-f` - 246 $a punct plus only $f
- `lt3-246-a-punct-plus-g` - 246 $a punct plus only $g
- `lt3-246-a-punct-plus-h` - 246 $a punct plus only $h
- `lt3-246-a-punct-plus-i` - 246 $a punct plus only $i
- `lt3-246-a-punct-plus-n` - 246 $a punct plus only $n
- `lt3-246-a-punct-plus-p` - 246 $a punct plus only $p
- `lt3-210-a-absent-plus-b` - 210 $a absent plus only $b
- `lt3-210-a-ws-plus-b` - 210 $a ws plus only $b
- `lt3-210-a-punct-plus-b` - 210 $a punct plus only $b
- `lt3-222-a-absent-plus-b` - 222 $a absent plus only $b
- `lt3-222-a-ws-plus-b` - 222 $a ws plus only $b
- `lt3-222-a-punct-plus-b` - 222 $a punct plus only $b
- `lt3-247-a-absent-plus-b` - 247 $a absent plus only $b
- `lt3-247-a-absent-plus-f` - 247 $a absent plus only $f
- `lt3-247-a-absent-plus-g` - 247 $a absent plus only $g
- `lt3-247-a-absent-plus-h` - 247 $a absent plus only $h
- `lt3-247-a-absent-plus-n` - 247 $a absent plus only $n
- `lt3-247-a-absent-plus-p` - 247 $a absent plus only $p
- `lt3-247-a-absent-plus-x` - 247 $a absent plus only $x
- `lt3-247-a-ws-plus-b` - 247 $a ws plus only $b
- `lt3-247-a-ws-plus-f` - 247 $a ws plus only $f
- `lt3-247-a-ws-plus-g` - 247 $a ws plus only $g
- `lt3-247-a-ws-plus-h` - 247 $a ws plus only $h
- `lt3-247-a-ws-plus-n` - 247 $a ws plus only $n
- `lt3-247-a-ws-plus-p` - 247 $a ws plus only $p
- `lt3-247-a-ws-plus-x` - 247 $a ws plus only $x
- `lt3-247-a-punct-plus-b` - 247 $a punct plus only $b
- `lt3-247-a-punct-plus-f` - 247 $a punct plus only $f
- `lt3-247-a-punct-plus-g` - 247 $a punct plus only $g
- `lt3-247-a-punct-plus-h` - 247 $a punct plus only $h
- `lt3-247-a-punct-plus-n` - 247 $a punct plus only $n
- `lt3-247-a-punct-plus-p` - 247 $a punct plus only $p
- `lt3-247-a-punct-plus-x` - 247 $a punct plus only $x

<a id="appendix-e"></a>

### Appendix E: Blank-character and punctuation edge cases

File `records/5_blank_and_punctuation_edge_cases.mrc`: 225 records, sunflower job 32449, trillium job 13879.

**Failing on at least one release (107):**

| record | defect | sunflower | trillium |
|---|---|---|---|
| lt4-010-ws-a-z | 010 space-only $a plus real $z | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt4-010-tab-a | 010 $a only tab | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt4-010-newline-a | 010 $a only newline | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt4-010-mixed-ws-a | 010 $a only mixed-ws | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt4-019-ws-a-z | 019 space-only $a plus real $z | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt4-019-tab-a | 019 $a only tab | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt4-019-newline-a | 019 $a only newline | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt4-019-mixed-ws-a | 019 $a only mixed-ws | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt4-020-ws-a-z | 020 space-only $a plus real $z | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt4-020-tab-a | 020 $a only tab | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt4-020-newline-a | 020 $a only newline | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt4-020-mixed-ws-a | 020 $a only mixed-ws | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt4-022-ws-a-z | 022 space-only $a plus real $z | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt4-022-tab-a | 022 $a only tab | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt4-022-newline-a | 022 $a only newline | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt4-022-mixed-ws-a | 022 $a only mixed-ws | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt4-024-tab-a | 024 $a only tab | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt4-024-newline-a | 024 $a only newline | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt4-024-mixed-ws-a | 024 $a only mixed-ws | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt4-028-ws-a-z | 028 space-only $a plus real $z | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt4-028-tab-a | 028 $a only tab | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt4-028-newline-a | 028 $a only newline | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt4-028-mixed-ws-a | 028 $a only mixed-ws | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt4-074-ws-a-z | 074 space-only $a plus real $z | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt4-074-tab-a | 074 $a only tab | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt4-074-newline-a | 074 $a only newline | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt4-074-mixed-ws-a | 074 $a only mixed-ws | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt4-700-a-comma | 700 $a only 'comma', no other subfield | must not be null [contributors[0].name] | loaded |
| lt4-700-a-tab | 700 $a only 'tab', no other subfield | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt4-700-d-dot | 700 no $a, $d only 'dot' | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt4-700-d-space | 700 no $a, $d only 'space' | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt4-710-a-comma | 710 $a only 'comma', no other subfield | must not be null [contributors[0].name] | loaded |
| lt4-710-a-tab | 710 $a only 'tab', no other subfield | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt4-710-b-dot | 710 no $a, $b only 'dot' | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt4-710-b-space | 710 no $a, $b only 'space' | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt4-711-a-comma | 711 $a only 'comma', no other subfield | must not be null [contributors[0].name] | loaded |
| lt4-711-a-tab | 711 $a only 'tab', no other subfield | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt4-711-c-dot | 711 no $a, $c only 'dot' | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt4-711-c-space | 711 no $a, $c only 'space' | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt4-720-a-comma | 720 $a only 'comma', no other subfield | must not be null [contributors[0].name] | loaded |
| lt4-720-a-tab | 720 $a only 'tab', no other subfield | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt4-720-ws-a-real-a | 720 space-only $a plus real $a | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt4-100-a-tab | 100 $a only tab, no name subfield | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt4-100-a-newline | 100 $a only newline, no name subfield | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt4-100-a-mixed-ws | 100 $a only mixed-ws, no name subfield | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt4-110-a-tab | 110 $a only tab, no name subfield | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt4-110-a-newline | 110 $a only newline, no name subfield | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt4-110-a-mixed-ws | 110 $a only mixed-ws, no name subfield | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt4-111-a-tab | 111 $a only tab, no name subfield | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt4-111-a-newline | 111 $a only newline, no name subfield | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt4-111-a-mixed-ws | 111 $a only mixed-ws, no name subfield | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt5-010-soh-a | 010 $a only control char soh | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt5-010-bs-a | 010 $a only control char bs | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt5-010-vt-a | 010 $a only control char vt | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt5-010-ff-a | 010 $a only control char ff | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt5-010-cr-a | 010 $a only control char cr | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt5-010-dle-a | 010 $a only control char dle | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt5-010-space-soh-a | 010 $a only space + control char soh | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt5-020-soh-a | 020 $a only control char soh | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt5-020-bs-a | 020 $a only control char bs | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt5-020-vt-a | 020 $a only control char vt | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt5-020-ff-a | 020 $a only control char ff | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt5-020-cr-a | 020 $a only control char cr | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt5-020-dle-a | 020 $a only control char dle | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt5-020-space-soh-a | 020 $a only space + control char soh | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt5-024-soh-a | 024 $a only control char soh | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt5-024-bs-a | 024 $a only control char bs | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt5-024-vt-a | 024 $a only control char vt | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt5-024-ff-a | 024 $a only control char ff | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt5-024-cr-a | 024 $a only control char cr | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt5-024-dle-a | 024 $a only control char dle | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt5-024-space-soh-a | 024 $a only space + control char soh | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt5-100-soh-a | 100 $a only control char soh | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt5-100-bs-a | 100 $a only control char bs | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt5-100-vt-a | 100 $a only control char vt | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt5-100-ff-a | 100 $a only control char ff | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt5-100-cr-a | 100 $a only control char cr | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt5-100-dle-a | 100 $a only control char dle | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt5-100-space-soh-a | 100 $a only space + control char soh | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt5-700-soh-a | 700 $a only control char soh | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt5-700-bs-a | 700 $a only control char bs | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt5-700-vt-a | 700 $a only control char vt | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt5-700-ff-a | 700 $a only control char ff | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt5-700-cr-a | 700 $a only control char cr | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt5-700-dle-a | 700 $a only control char dle | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt5-700-space-soh-a | 700 $a only space + control char soh | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt5-720-soh-a | 720 $a only control char soh | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt5-720-bs-a | 720 $a only control char bs | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt5-720-vt-a | 720 $a only control char vt | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt5-720-ff-a | 720 $a only control char ff | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt5-720-cr-a | 720 $a only control char cr | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt5-720-dle-a | 720 $a only control char dle | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt5-720-space-soh-a | 720 $a only space + control char soh | must not be null [contributors[0].name] | must not be null [contributors[0].name] |
| lt5-024-i0-ws-a | 024 ind1=0 space-only $a alone | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt5-024-i1-ws-a-z | 024 ind1=1 space-only $a plus real $z | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt5-024-i1-ws-a | 024 ind1=1 space-only $a alone | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt5-024-i2-ws-a-z | 024 ind1=2 space-only $a plus real $z | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt5-024-i2-ws-a | 024 ind1=2 space-only $a alone | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt5-024-i3-ws-a | 024 ind1=3 space-only $a alone | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt5-024-i4-ws-a | 024 ind1=4 space-only $a alone | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt5-024-i5-ws-a | 024 ind1=5 space-only $a alone | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt5-024-i8-ws-a | 024 ind1=8 space-only $a alone | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt5-022-ws-a-y | 022 space-only $a plus $y | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt5-010-ws-a-b | 010 space-only $a plus $b | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt5-074-ws-a-z | 074 space-only $a plus $z | must not be null [identifiers[2].value] | must not be null [identifiers[1].value] |
| lt5-100-a-space-comma-space | 100 $a only ' , ' (space-comma-space) | must not be null [contributors[0].name] | loaded |
| lt5-700-a-space-comma-space | 700 $a only ' , ' (space-comma-space) | must not be null [contributors[0].name] | loaded |

**Loaded on both releases (118):**

- `lt4-010-empty-a` - 010 with only an empty $a
- `lt4-010-empty-a-z` - 010 empty $a plus real $z
- `lt4-010-punct-a` - 010 punctuation-only $a
- `lt4-010-nbsp-a` - 010 $a only nbsp
- `lt4-010-ideographic-space-a` - 010 $a only ideographic-space
- `lt4-010-zero-width-space-a` - 010 $a only zero-width-space
- `lt4-019-empty-a` - 019 with only an empty $a
- `lt4-019-empty-a-z` - 019 empty $a plus real $z
- `lt4-019-punct-a` - 019 punctuation-only $a
- `lt4-019-nbsp-a` - 019 $a only nbsp
- `lt4-019-ideographic-space-a` - 019 $a only ideographic-space
- `lt4-019-zero-width-space-a` - 019 $a only zero-width-space
- `lt4-020-empty-a` - 020 with only an empty $a
- `lt4-020-empty-a-z` - 020 empty $a plus real $z
- `lt4-020-punct-a` - 020 punctuation-only $a
- `lt4-020-nbsp-a` - 020 $a only nbsp
- `lt4-020-ideographic-space-a` - 020 $a only ideographic-space
- `lt4-020-zero-width-space-a` - 020 $a only zero-width-space
- `lt4-022-empty-a` - 022 with only an empty $a
- `lt4-022-empty-a-z` - 022 empty $a plus real $z
- `lt4-022-punct-a` - 022 punctuation-only $a
- `lt4-022-nbsp-a` - 022 $a only nbsp
- `lt4-022-ideographic-space-a` - 022 $a only ideographic-space
- `lt4-022-zero-width-space-a` - 022 $a only zero-width-space
- `lt4-024-empty-a` - 024 with only an empty $a
- `lt4-024-empty-a-z` - 024 empty $a plus real $z
- `lt4-024-ws-a-z` - 024 space-only $a plus real $z
- `lt4-024-punct-a` - 024 punctuation-only $a
- `lt4-024-nbsp-a` - 024 $a only nbsp
- `lt4-024-ideographic-space-a` - 024 $a only ideographic-space
- `lt4-024-zero-width-space-a` - 024 $a only zero-width-space
- `lt4-028-empty-a` - 028 with only an empty $a
- `lt4-028-empty-a-z` - 028 empty $a plus real $z
- `lt4-028-punct-a` - 028 punctuation-only $a
- `lt4-028-nbsp-a` - 028 $a only nbsp
- `lt4-028-ideographic-space-a` - 028 $a only ideographic-space
- `lt4-028-zero-width-space-a` - 028 $a only zero-width-space
- `lt4-035-empty-a` - 035 with only an empty $a
- `lt4-035-empty-a-z` - 035 empty $a plus real $z
- `lt4-035-ws-a-z` - 035 space-only $a plus real $z
- `lt4-035-punct-a` - 035 punctuation-only $a
- `lt4-035-tab-a` - 035 $a only tab
- `lt4-035-newline-a` - 035 $a only newline
- `lt4-035-nbsp-a` - 035 $a only nbsp
- `lt4-035-ideographic-space-a` - 035 $a only ideographic-space
- `lt4-035-zero-width-space-a` - 035 $a only zero-width-space
- `lt4-035-mixed-ws-a` - 035 $a only mixed-ws
- `lt4-074-empty-a` - 074 with only an empty $a
- `lt4-074-empty-a-z` - 074 empty $a plus real $z
- `lt4-074-punct-a` - 074 punctuation-only $a
- `lt4-074-nbsp-a` - 074 $a only nbsp
- `lt4-074-ideographic-space-a` - 074 $a only ideographic-space
- `lt4-074-zero-width-space-a` - 074 $a only zero-width-space
- `lt4-700-a-dash` - 700 $a only 'dash', no other subfield
- `lt4-700-a-zero` - 700 $a only 'zero', no other subfield
- `lt4-700-a-nbsp` - 700 $a only 'nbsp', no other subfield
- `lt4-700-a-zero-width-space` - 700 $a only 'zero-width-space', no other subfield
- `lt4-700-d-nbsp` - 700 no $a, $d only 'nbsp'
- `lt4-700-ws-a-real-d` - 700 space-only $a plus real $d
- `lt4-710-a-dash` - 710 $a only 'dash', no other subfield
- `lt4-710-a-zero` - 710 $a only 'zero', no other subfield
- `lt4-710-a-nbsp` - 710 $a only 'nbsp', no other subfield
- `lt4-710-a-zero-width-space` - 710 $a only 'zero-width-space', no other subfield
- `lt4-710-b-nbsp` - 710 no $a, $b only 'nbsp'
- `lt4-710-ws-a-real-b` - 710 space-only $a plus real $b
- `lt4-711-a-dash` - 711 $a only 'dash', no other subfield
- `lt4-711-a-zero` - 711 $a only 'zero', no other subfield
- `lt4-711-a-nbsp` - 711 $a only 'nbsp', no other subfield
- `lt4-711-a-zero-width-space` - 711 $a only 'zero-width-space', no other subfield
- `lt4-711-c-nbsp` - 711 no $a, $c only 'nbsp'
- `lt4-711-ws-a-real-c` - 711 space-only $a plus real $c
- `lt4-720-a-dash` - 720 $a only 'dash', no other subfield
- `lt4-720-a-zero` - 720 $a only 'zero', no other subfield
- `lt4-720-a-nbsp` - 720 $a only 'nbsp', no other subfield
- `lt4-720-a-zero-width-space` - 720 $a only 'zero-width-space', no other subfield
- `lt4-100-a-nbsp` - 100 $a only nbsp, no name subfield
- `lt4-100-a-ideographic-space` - 100 $a only ideographic-space, no name subfield
- `lt4-100-a-zero-width-space` - 100 $a only zero-width-space, no name subfield
- `lt4-110-a-nbsp` - 110 $a only nbsp, no name subfield
- `lt4-110-a-ideographic-space` - 110 $a only ideographic-space, no name subfield
- `lt4-110-a-zero-width-space` - 110 $a only zero-width-space, no name subfield
- `lt4-111-a-nbsp` - 111 $a only nbsp, no name subfield
- `lt4-111-a-ideographic-space` - 111 $a only ideographic-space, no name subfield
- `lt4-111-a-zero-width-space` - 111 $a only zero-width-space, no name subfield
- `lt4-245-a-tab` - 245 $a only tab
- `lt4-245-a-newline` - 245 $a only newline
- `lt4-245-a-nbsp` - 245 $a only nbsp
- `lt4-245-a-ideographic-space` - 245 $a only ideographic-space
- `lt4-245-a-zero-width-space` - 245 $a only zero-width-space
- `lt4-245-a-mixed-ws` - 245 $a only mixed-ws
- `lt5-010-del-a` - 010 $a only control char del
- `lt5-020-del-a` - 020 $a only control char del
- `lt5-024-del-a` - 024 $a only control char del
- `lt5-100-del-a` - 100 $a only control char del
- `lt5-700-del-a` - 700 $a only control char del
- `lt5-720-del-a` - 720 $a only control char del
- `lt5-024-i0-ws-a-z` - 024 ind1=0 space-only $a plus real $z
- `lt5-024-i3-ws-a-z` - 024 ind1=3 space-only $a plus real $z
- `lt5-024-i4-ws-a-z` - 024 ind1=4 space-only $a plus real $z
- `lt5-024-i5-ws-a-z` - 024 ind1=5 space-only $a plus real $z
- `lt5-024-i7-ws-a-z` - 024 ind1=7 space-only $a plus real $z
- `lt5-024-i7-ws-a` - 024 ind1=7 space-only $a alone
- `lt5-024-i8-ws-a-z` - 024 ind1=8 space-only $a plus real $z
- `lt5-024-ws-a-c` - 024 space-only $a plus $c
- `lt5-024-ws-a-d` - 024 space-only $a plus $d
- `lt5-024-ws-a-q` - 024 space-only $a plus $q
- `lt5-020-ws-a-q` - 020 space-only $a plus $q
- `lt5-020-ws-a-c` - 020 space-only $a plus $c
- `lt5-028-ws-a-b` - 028 space-only $a plus $b
- `lt5-028-ws-a-q` - 028 space-only $a plus $q
- `lt5-100-a-dot-dot` - 100 $a only '..' (dot-dot)
- `lt5-100-a-dot-comma` - 100 $a only '.,' (dot-comma)
- `lt5-100-a-dot-space-comma` - 100 $a only '. ,' (dot-space-comma)
- `lt5-100-a-dash-dot` - 100 $a only '-.' (dash-dot)
- `lt5-700-a-dot-dot` - 700 $a only '..' (dot-dot)
- `lt5-700-a-dot-comma` - 700 $a only '.,' (dot-comma)
- `lt5-700-a-dot-space-comma` - 700 $a only '. ,' (dot-space-comma)
- `lt5-700-a-dash-dot` - 700 $a only '-.' (dash-dot)
