# Why MARC records fail FOLIO Data Import: a practical guide

Based on 1270 test records loaded into FOLIO bugfest tenants on 2026-12-18: **Sunflower** (mod-source-record-manager 3.10.14) and **Trillium** (mod-source-record-manager 4.0.5). Each test record was valid except for one defect, so every result points at exactly one cause. The job profile was *Default - Create instance and SRS MARC Bib*.

Every section is numbered and every subsection lettered, so any point can be cited by reference: "see 2C" means section 2, subsection C; "2C.3" means the third point in it.

## Contents

1. [How a record is rejected](#1-how-a-record-is-rejected)
    - [1A. Where the failure shows](#1a-where-the-failure-shows)
    - [1B. How common failures are](#1b-how-common-failures-are)
2. [Field by field: what is required and what is safe](#2-field-by-field-what-is-required-and-what-is-safe)
    - [2A. Required for the record to load](#2a-required-for-the-record-to-load)
    - [2B. Identifier fields: 010, 019, 020, 022, 024, 028, 074](#2b-identifier-fields-010-019-020-022-024-028-074)
    - [2C. Main entries: 100, 110, 111](#2c-main-entries-100-110-111)
    - [2D. Added entries: 700, 710, 711, 720](#2d-added-entries-700-710-711-720)
    - [2E. Everything else](#2e-everything-else)
3. [What counts as blank](#3-what-counts-as-blank)
    - [3A. Blank](#3a-blank)
    - [3B. Looks blank but is not](#3b-looks-blank-but-is-not)
    - [3C. Punctuation in names](#3c-punctuation-in-names)
4. [Checklist: a record did not load](#4-checklist-a-record-did-not-load)
    - [4A. Match the log message to the cause](#4a-match-the-log-message-to-the-cause)
    - [4B. Not a cause](#4b-not-a-cause)
5. [Differences between Sunflower and Trillium](#5-differences-between-sunflower-and-trillium)
    - [5A. What differs](#5a-what-differs)
    - [5B. Why](#5b-why)
6. [Limits of this testing](#6-limits-of-this-testing)
    - [6A. Scope](#6a-scope)
    - [6B. Malformed records](#6b-malformed-records)

## 1. How a record is rejected

### 1A. Where the failure shows

> Data Import maps each MARC record to a FOLIO instance and then stores it. A record is rejected on its own; the other records in the file still load. The job log shows the failure on the record, and the message names a position in the instance (for example `contributors[0].name` or `identifiers[2].value`), **not the MARC tag**. Work back from the position to the field (section 4).

### 1B. How common failures are

> Of the 1270 test records, 331 failed on Sunflower and 350 on Trillium. Almost everything that looks wrong in a MARC record loads anyway; the causes of failure are few.

## 2. Field by field: what is required and what is safe

### 2A. Required for the record to load

> | field | requirement | if it is missing |
> |---|---|---|
> | 245 | the field must exist | rejected: `Field 'title' is a required field` |
> | 008 | the field must exist | rejected: `Field 'instanceTypeId' is a required field` |
> | every tag | the tag must be three digits | rejected: `Failed to create MARC record in SRS` |
>
> Loaded fine: a 245 with no `$a` (only `$b`, only `$c`, blank or `.`), a 008 shorter than 40 characters, no 001, two 001s, duplicate 100/245/008 fields, wrong indicators, an invalid bibliographic level or record status in the leader, and an invalid language code in 008 or 041.

### 2B. Identifier fields: 010, 019, 020, 022, 024, 028, 074

> - **2B.1** **Fails:** a `$a` that is blank (see 3A). The log says `identifiers[n].value`.
> - **2B.2** **Loads:** a zero-length `$a`; a field with only `$z`; 020/024/028 whose blank `$a` sits beside `$q`, `$c`, `$d` or `$b`; and a blank `$a` in **035** (035 never fails).
> - **2B.3** Oddity: a 024 with a blank `$a` plus `$z` fails only when the first indicator is 1 or 2.

### 2C. Main entries: 100, 110, 111

> - **2C.1** **Loads:** a real name in `$a`; any field that has a name-bearing subfield even if `$a` is blank.
> - **2C.2** **Fails:** a `$a` that is only blank or punctuation, when the field has no name-bearing subfield. For 100/110 the subfields that carry no name are `$e`, `$0`, `$4`; for 111 also `$j`, `$q`.
> - **2C.3** **A missing or empty `$a`** with only those subfields: loads on **Sunflower** (the empty field is dropped, the instance simply has no contributor) but **the whole record is rejected on Trillium**. This depends on the tenant's mapping rules (5B).
> - **2C.4** 130 (and 240, 242, 245, 246, 210, 222, 247) never fail, with or without `$a`.

### 2D. Added entries: 700, 710, 711, 720

> - **2D.1** **Loads:** a real name in `$a`, or no `$a` but one of the name-bearing subfields: 700 `b c d f g j k l n p q t u`; 710 `b c d f g k l n p t u`; 711 `c d f g k l n p t u`.
> - **2D.2** **Fails:** no usable name text anywhere. 720 has no name-bearing subfield other than `$a`. A 700/710 with only `$e m o r s x 0 4` (a 711 with only `$e j q s x 0 4`), or only `$h i 1 2 3 5 6 7 8`, fails. The log says `contributors[n].name`.

### 2E. Everything else

> A missing, empty or blank `$a` loads in every other standard tag from 010 to 899 that was tested (including 6xx, 730/740/75x, 8xx), and an 880 with no `$6` or an 856 with no `$u` also loads.

## 3. What counts as blank

### 3A. Blank

> "Blank" means there are no readable characters: only spaces, tabs, line breaks, or invisible formatting marks (in any number).

### 3B. Looks blank but is not

> These are treated as real text, so a field containing only them loads: a no-break space, a wide (ideographic) space as used in Chinese, Japanese and Korean text, a zero-width space, and the delete (DEL) control character.

### 3C. Punctuation in names

> In a **name**, one final period, comma or backslash is ignored before the check. A name that is only a period, comma or backslash therefore fails (a lone comma loads on Trillium). Names made only of `..`, `.,`, `-`, `()`, `; : / = +` or digits load.

## 4. Checklist: a record did not load

### 4A. Match the log message to the cause

> | ref | the log says | what to look for in the record |
> |---|---|---|
> | 4A.1 | `must not be null [contributors[n].name]` | a 7xx with no usable name text (see 2D); a 100/110/111 with a blank or punctuation-only `$a` and no name-bearing subfield; on Trillium also a 100/110/111 with no or an empty `$a`. `n` is the position among the mapped contributors, not the field order in the record. |
> | 4A.2 | `must not be null [identifiers[n].value]` | an identifier field (010, 019, 020, 022, 024, 028, 074) with a blank `$a`. `n` counts mapped identifiers (including the 001 and 035). |
> | 4A.3 | `Field 'title' is a required field` | no 245 field. |
> | 4A.4 | `Field 'instanceTypeId' is a required field` | no 008 field. |
> | 4A.5 | `Failed to create MARC record in SRS` | a field tag that is not three digits. |
> | 4A.6 | job stalls at NEW / INITIALIZATION, or the file has a record over 99,999 bytes | an oversized record (leader length sentinel) aborts the whole batch; remove it and reload. Several imports running at once can also stall; load one job at a time. |
>

### 4B. Not a cause

> Wrong indicators, short 008, bad leader values, language codes, duplicate 245/100/008, missing 001, and the loaded-fine cases in 2A.

## 5. Differences between Sunflower and Trillium

### 5A. What differs

> 31 of the 1270 test records behave differently on the two test tenants:
>
> - **5A.1** **Worse on Trillium (25 records):** a 100/110/111 with a missing or empty `$a` and only non-name subfields. Sunflower loaded the record without a contributor; Trillium rejects the whole record.
> - **5A.2** **Better on Trillium (6 records):** a name `$a` that is only a comma loads.
> - **5A.3** Everything else tested behaves the same.

### 5B. Why

> **The cause is the tenant's mapping rules, not the FOLIO release.** The rules that turn a MARC record into an instance are stored in each tenant, so a tenant created or last refreshed under an older release keeps the older rules after an upgrade. Trillium's test tenant stores rules from before June 2023, in which the 100/110/111 name has no required `$a` and trailing punctuation is trimmed differently; Sunflower's match the current defaults, which skip a name field with no `$a`. FOLIO changed the default in December 2023 (MODSOURMAN-1085). To check your own tenant, read `GET /mapping-rules/marc-bib`, tag 100, the entity whose target is `contributors.name`: `requiredSubfield` should be `["a"]`.

## 6. Limits of this testing

### 6A. Scope

> - **6A.1** Bibliographic records only; holdings and items were not tested.
> - **6A.2** The default Create instance and SRS MARC Bib profile; custom field mapping profiles can change what is required.
> - **6A.3** Results depend on the tenant's MARC-to-instance mapping rules (5B), which differ between the two test tenants. Check your own tenant's rules before relying on a single result.
> - **6A.4** Two test releases on one shared test system. Results can change with a FOLIO upgrade; the suite is re-run after major releases.

### 6B. Malformed records

> A record is **malformed** when its internal structure is damaged so that it cannot be read as MARC at all: for example, a length in the leader that does not match the record, a directory that does not match the fields, or a missing record terminator. Malformed records will not import, and they are outside what this guide tests; fix or remove them before loading.
