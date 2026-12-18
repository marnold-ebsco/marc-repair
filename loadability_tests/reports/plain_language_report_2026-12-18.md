# Why MARC records fail FOLIO Data Import: a practical guide

Based on 1301 test records loaded into FOLIO bugfest tenants on 2026-12-18: **Sunflower** (mod-source-record-manager 3.10.14) and **Trillium** (mod-source-record-manager 4.0.5). Each test record was valid except for one defect, so every result points at exactly one cause. The job profile was *Default - Create instance and SRS MARC Bib*.

Every section is numbered and every subsection lettered, so any point can be cited by reference: "see 2C" means section 2, subsection C; "2C.3" means the third point in it. Terms such as "blank" and "name-bearing subfield" are defined in Appendix A (A1, A4) and referred to from the text.

## Contents

- [1. How a record is rejected](#1-how-a-record-is-rejected)
    - [1A. Where the failure shows](#1a-where-the-failure-shows)
    - [1B. How common failures are](#1b-how-common-failures-are)
    - [1C. Damaged records can stop a whole import](#1c-damaged-records-can-stop-a-whole-import)
- [2. Field by field: what is required and what is safe](#2-field-by-field-what-is-required-and-what-is-safe)
    - [2A. Required for the record to load](#2a-required-for-the-record-to-load)
    - [2B. Identifier fields: 010, 019, 020, 022, 024, 028, 074](#2b-identifier-fields-010-019-020-022-024-028-074)
    - [2C. Main entries: 100, 110, 111](#2c-main-entries-100-110-111)
    - [2D. Added entries: 700, 710, 711, 720](#2d-added-entries-700-710-711-720)
    - [2E. Everything else](#2e-everything-else)
- [3. Checklist: a record did not load](#3-checklist-a-record-did-not-load)
    - [3A. Match the log message to the cause](#3a-match-the-log-message-to-the-cause)
    - [3B. What does not cause a record to fail](#3b-what-does-not-cause-a-record-to-fail)
- [4. Differences between Sunflower and Trillium](#4-differences-between-sunflower-and-trillium)
    - [4A. What differs](#4a-what-differs)
    - [4B. Why](#4b-why)
- [Appendix A. Definitions](#appendix-a-definitions)
    - [A1. Blank](#a1-blank)
    - [A2. Looks blank but is not](#a2-looks-blank-but-is-not)
    - [A3. Punctuation in names](#a3-punctuation-in-names)
    - [A4. Name-bearing subfields](#a4-name-bearing-subfields)
    - [A5. Malformed record](#a5-malformed-record)
- [Appendix B. Limits of this testing](#appendix-b-limits-of-this-testing)
    - [B1. Scope](#b1-scope)
    - [B2. Malformed records](#b2-malformed-records)

## 1. How a record is rejected

### 1A. Where the failure shows

> Data Import maps each MARC record to a FOLIO instance and then stores it. A record is rejected on its own; the other records in the file still load. The job log shows the failure on the record, and the message names a position in the instance (for example `contributors[0].name` or `identifiers[2].value`), **not the MARC tag**. Work back from the position to the field (section 3).

### 1B. How common failures are

> Of the 1301 test records, 333 failed on Sunflower and 352 on Trillium. Almost everything that looks wrong in a MARC record loads anyway; the causes of failure are few.

### 1C. Damaged records can stop a whole import

> **Warning.** Some kinds of structurally damaged record can cause Data Import to lose its place and "eat" the import: the whole file may be rejected (job in `ERROR` with `FILE_PROCESSING_ERROR`, 0 records processed, no job log), or the job may finish but with a log that is missing entries for records that were not damaged. We have not traced which kinds of damage are responsible. If a load shows far fewer log entries than records, or no log at all, look for damaged records (A5) before trusting the log. Load a file you suspect on its own.
>
> **Suspected causes.** Encoding problems are the main suspects. In three loads of seven encoding test records, the record with a NUL character (0x00) inside a field was missing from the log every time. A record with an ESC character (0x1b), one with invalid UTF-8 bytes, and one whose leader byte 9 disagrees with its actual bytes were each missing in two of three loads. Valid UTF-8 (an emoji, a combining accent) went missing in only one load each. Remove NUL and ESC characters, make sure the text is valid UTF-8 and make leader byte 9 match the encoding before loading.

## 2. Field by field: what is required and what is safe

### 2A. Required for the record to load

> | field | requirement | if it is missing |
> |---|---|---|
> | 245 | the field must exist | rejected: `Field 'title' is a required field` |
> | 008 | the field must exist | rejected: `Field 'instanceTypeId' is a required field` |
> | every tag | the tag must be three digits | rejected: `Failed to create MARC record in SRS` |
>
> These all load fine:
>
> - **2A.1** A 245 with **no `$a`**: the field has only `$b`, or only `$c`.
> - **2A.2** A 245 whose `$a` is **present but blank** (only spaces; see A1) or contains **only a period** (`.`).
> - **2A.3** A 008 **shorter** than 40 characters (tested at 30 and 39), an empty or all-blank 008, and a 008 **longer** than 40 characters (tested at 41 and 60).
> - **2A.4** No 001, or two 001s.
> - **2A.5** Duplicate 100, 245 or 008 fields.
> - **2A.6** Wrong indicators.
> - **2A.7** An invalid bibliographic level or record status in the leader.
> - **2A.8** An invalid language code in 008 or 041.

### 2B. Identifier fields: 010, 019, 020, 022, 024, 028, 074

> - **2B.1** **Fails:** a `$a` that is present but blank (A1). The log says `identifiers[n].value`.
> - **2B.2** **Loads:** a `$a` that is present but zero-length (nothing in it at all).
> - **2B.3** **Loads:** a `$a` that is missing altogether: the field has only `$z` (or, for 028, only `$b`).
> - **2B.4** **Loads:** a blank `$a` in 020, 024 or 028 when the field also has `$q`, `$c`, `$d` or `$b`.
> - **2B.5** **Loads:** a blank `$a` in **035** (035 never fails).
> - **2B.6** Oddity: a 024 with a blank `$a` plus `$z` fails only when the first indicator is 1 or 2.

### 2C. Main entries: 100, 110, 111

> - **2C.1** **Loads:** a real name in `$a`.
> - **2C.2** **Loads:** a `$a` that is blank, empty or missing, **if** the field has another subfield that carries a name (see A4).
> - **2C.3** **Fails:** a `$a` that contains only blank or punctuation (A1, A3) and the field has no name-bearing subfield.
> - **2C.4** **Depends on the tenant:** a `$a` that is empty or missing altogether, and the field has only subfields that carry no name (A4). Sunflower loads the record (the empty field is dropped, so the instance simply has no contributor); **Trillium rejects the whole record**. The cause is the tenant's mapping rules (4B).
> - **2C.5** 130 (and 240, 242, 245, 246, 210, 222, 247) never fail, with or without `$a`.

### 2D. Added entries: 700, 710, 711, 720

> - **2D.1** **Loads:** a real name in `$a`, or no usable `$a` but at least one name-bearing subfield (A4).
> - **2D.2** **Fails:** no usable name text anywhere: the field has no `$a`, or a blank one, and only subfields that carry no name (A4). 720 has no name-bearing subfield other than `$a`. The log says `contributors[n].name`.

### 2E. Everything else

> A missing, empty or blank `$a` loads in every other standard tag from 010 to 899 that was tested (including 6xx, 730/740/75x, 8xx), and an 880 with no `$6` or an 856 with no `$u` also loads.

## 3. Checklist: a record did not load

### 3A. Match the log message to the cause

> | ref | the log says | what to look for in the record |
> |---|---|---|
> | 3A.1 | `must not be null [contributors[n].name]` | a 7xx with no usable name text (see 2D); a 100/110/111 with a blank or punctuation-only `$a` and no name-bearing subfield (A4); on Trillium also a 100/110/111 with no or an empty `$a` and no name-bearing subfield. `n` is the position among the mapped contributors, not the field order in the record. |
> | 3A.2 | `must not be null [identifiers[n].value]` | an identifier field (010, 019, 020, 022, 024, 028, 074) with a blank `$a` (A1). `n` counts mapped identifiers (including the 001 and 035). |
> | 3A.3 | `Field 'title' is a required field` | no 245 field. |
> | 3A.4 | `Field 'instanceTypeId' is a required field` | no 008 field. |
> | 3A.5 | `Failed to create MARC record in SRS` | a field tag that is not three digits. |
> | 3A.6 | job stalls at NEW / INITIALIZATION, or the file has a record over 99,999 bytes | an oversized or otherwise damaged record (A5) can abort the whole batch; remove it and reload. Several imports running at once can also stall; load one job at a time. |
>

### 3B. What does not cause a record to fail

> Wrong indicators, short 008, bad leader values, language codes, duplicate 245/100/008, missing 001, and the other cases listed as loading fine in section 2.

## 4. Differences between Sunflower and Trillium

### 4A. What differs

> 31 of the 1301 test records behave differently on the two test tenants:
>
> - **4A.1** **Worse on Trillium (25 records):** a 100/110/111 with a missing or empty `$a` and only subfields that carry no name (A4). Sunflower loaded the record without a contributor; Trillium rejects the whole record.
> - **4A.2** **Better on Trillium (6 records):** a name `$a` that is only a comma loads.
> - **4A.3** Everything else tested behaves the same, except that 6 encoding records have no job-log entry on at least one tenant (1C) and are left out of this comparison.

### 4B. Why

> **The cause is the tenant's mapping rules, not the FOLIO release.** The rules that turn a MARC record into an instance are stored in each tenant, so a tenant created or last refreshed under an older release keeps the older rules after an upgrade. Trillium's test tenant stores rules from before June 2023, in which the 100/110/111 name has no required `$a` and trailing punctuation is trimmed differently; Sunflower's match the current defaults, which skip a name field with no `$a`. FOLIO changed the default in December 2023 (MODSOURMAN-1085). To check your own tenant, read `GET /mapping-rules/marc-bib`, tag 100, the entity whose target is `contributors.name`: `requiredSubfield` should be `["a"]`.

## Appendix A. Definitions

### A1. Blank

> "Blank" means there are no readable characters: only spaces, tabs, line breaks, or invisible formatting marks (in any number).

### A2. Looks blank but is not

> These are treated as real text, so a field containing only them loads: a no-break space, a wide (ideographic) space as used in Chinese, Japanese and Korean text, a zero-width space, and the delete (DEL) control character.

### A3. Punctuation in names

> In a **name**, one final period, comma or backslash is ignored before the check. A name that is only a period, comma or backslash therefore fails (a lone comma loads on Trillium). A name made of several punctuation marks or symbols loads (for example `..`, `.,`, `-`, `()`, `; : / = +`), as does a name made only of digits.

### A4. Name-bearing subfields

> A subfield is **name-bearing** if FOLIO treats its text as part of a name. A field with a blank, empty or missing `$a` still loads if it has at least one name-bearing subfield.
>
> | field | name-bearing subfields (besides `$a`) | subfields that carry no name |
> |---|---|---|
> | 100, 110 | any other subfield | `$e` `$0` `$4` |
> | 111 | any other subfield | `$e` `$j` `$q` `$0` `$4` |
> | 700 | `$b` `$c` `$d` `$f` `$g` `$j` `$k` `$l` `$n` `$p` `$q` `$t` `$u` | `$e` `$m` `$o` `$r` `$s` `$x` `$0` `$4`, and `$h` `$i` `$1` `$2` `$3` `$5` `$6` `$7` `$8` |
> | 710 | `$b` `$c` `$d` `$f` `$g` `$k` `$l` `$n` `$p` `$t` `$u` | `$e` `$m` `$o` `$r` `$s` `$x` `$0` `$4`, and `$h` `$i` `$1` `$2` `$3` `$5` `$6` `$7` `$8` |
> | 711 | `$c` `$d` `$f` `$g` `$k` `$l` `$n` `$p` `$t` `$u` | `$e` `$j` `$q` `$s` `$x` `$0` `$4`, and `$h` `$i` `$1` `$2` `$3` `$5` `$6` `$7` `$8` |
> | 720 | none | everything except `$a` |
>

### A5. Malformed record

> A record is **malformed** when its internal structure is damaged so that it cannot be read as MARC at all: for example, a length in the leader that does not match the record, a directory that does not match the fields, or a missing record terminator. Damage of this kind can make Data Import reject the whole file or lose log entries for other records (see 1C).

## Appendix B. Limits of this testing

### B1. Scope

> - **B1.1** Bibliographic records only; holdings and items were not tested.
> - **B1.2** The default Create instance and SRS MARC Bib profile; custom field mapping profiles can change what is required.
> - **B1.3** Results depend on the tenant's MARC-to-instance mapping rules (4B), which differ between the two test tenants. Check your own tenant's rules before relying on a single result.
> - **B1.4** Two test releases on one shared test system. Results can change with a FOLIO upgrade; the suite is re-run after major releases.
> - **B1.5** A 008 longer than 40 characters was tested only at 41 and 60 characters.

### B2. Malformed records

> Malformed records (A5) will not import, and certain kinds can cause Data Import to reject the whole file or to drop log entries for good records around them. We did not have the time to trace which kinds of damage are responsible, so treat any damaged record as able to take its file down with it: fix or remove it before loading.
