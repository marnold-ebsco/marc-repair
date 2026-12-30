# marc_repair

A general-purpose tool for repairing broken MARC21 (ISO 2709) files and
patching common missing/invalid fields — without silently guessing at data
it can't be sure about.

Handles everything from a single record pasted into a chat box that lost
its control characters, to a multi-gigabyte, multi-million-record export
with scattered corruption, in one pass with bounded memory.

## The problem

MARC21 binary records (`.mrc`) are notoriously easy to corrupt in ways that
break most tools outright:

- A leader or directory byte gets mangled (e.g. the entry-map field that
  should always read `4500` becomes `45x0`), so the declared record length
  or field offsets no longer match reality.
- A record gets copy/pasted through something that can't carry raw control
  bytes (a chat box, an email client, a spreadsheet cell) and silently
  drops every `0x1E`/`0x1F`/`0x1D` delimiter.
- Individual fields are missing required subfields, have invalid subfield
  codes, wrong indicator counts, or the record is missing 008 entirely.
- A record is legitimately encoded in legacy MARC-8/ANSEL, not UTF-8.
- The same identifier is reused across multiple, genuinely different
  records.
- A record is too large for ISO 2709's fixed-width length fields to
  represent at all.

Most of these either crash a naive parser or get silently mis-parsed. This
tool is built around one rule: **never silently guess**. Where a fix is
unambiguous, it's applied and logged. Where it's genuinely ambiguous, the
tool says so instead of picking an answer.

## How it works

### Two repair modes, auto-detected per record

**Mode 1 — intact delimiters, corrupted leader/directory.** This is the
common real-world case: some byte(s) in the leader or directory got
mangled, so the declared length or field offsets are wrong, but the actual
field data still has its real `0x1E`/`0x1F` bytes. This mode ignores the
stale declared lengths entirely and re-derives every field's true
boundaries from those real delimiters, then rebuilds a correct leader and
directory around them. Fast and deterministic — no guessing involved.

**Mode 2 — delimiters are just gone.** For text that's been stripped of
its control bytes entirely (e.g. pasted through a chat box). This mode
falls back to the still-intact *directory* — plain digits, never binary,
so paste-proof — as ground truth, and does a whole-record backtracking
search for the unique way to re-insert delimiters that makes every field's
reconstructed length match what the directory declares. When more than one
insertion is possible, or the search runs out of its work budget, the
field is reported `UNRESOLVED` and needs a manual override rather than
being guessed. (A long free-text field whose valid subfield codes include
common English letters — a title's `$a`/`$b`/`$c`, say — can genuinely have
several structurally-valid splits that only human judgment can
disambiguate; that's a property of the missing information, not a bug.)

For each record, Mode 1 is tried first; Mode 2 only kicks in when the data
doesn't actually have real delimiters to trust.

### Self-determining record boundaries

Record boundaries are *not* found by scanning for the next record's leader
up front. Instead, each record determines its own true end from its own
content — real delimiters for Mode 1, directory-length arithmetic for Mode
2 — and the next record picks up exactly where the previous one ended.
This matters because a corrupted entry-map field makes the *next* leader
undetectable by pattern-matching; a naive "slice up front, then parse each
slice" approach would silently merge that record's bytes into the
previous one and lose it. (This was a real bug found and fixed during
development — it was silently dropping ~18% of records from a 91MB real
file before the self-determining redesign.)

### Streaming, not whole-file-in-memory

The CLI always reads the input incrementally in chunks (default 32MB)
rather than loading the whole file into memory, and writes each record out
immediately after processing rather than collecting them all first. Memory
use stays bounded by roughly one chunk plus one record's worth of parsed
data at a time, regardless of whether the input has a thousand records or
ten million.

### Tolerating a corrupted byte in an otherwise-UTF-8 file

Real exports can be almost entirely valid UTF-8 but still have a single
byte somewhere that isn't — seen in production data as a legacy byte
standing in for one digit of a leader's fixed `4500` entry-map constant.
`detect_encoding` only samples the first few MB to decide whether to read
a file as UTF-8 or Latin-1, so a bad byte much further into a large file
doesn't change that file-wide guess (correctly — falling back to Latin-1
for the *whole* file just to route around one bad byte would silently
mangle every genuine multi-byte UTF-8 character elsewhere in it). Instead,
the streaming decoder treats an invalid byte as data to carry through
losslessly (via `errors="surrogateescape"`), not a fatal error: parsing
never depended on that byte being valid in the first place (Mode 1 finds
record boundaries from real delimiters), and writing a record back out
round-trips the byte to its original value unless normal repair already
replaces it outright — e.g. the entry map, which is always rewritten as
literal `4500` and never copied through from the original leader.

### Records that truly can't be fixed go to a separate `_error` file

A record neither mode can parse at all (no consistent directory found),
or one with a field/base address too large for ISO 2709's fixed-width
directory to represent, is never written into the main output file —
doing so would silently mix a badly mangled record into an otherwise
clean load file. Instead it's written, byte-for-byte unchanged, to a
second file next to the main output: `--out INPUT_repaired.mrc` (or
whatever `-o` was given) gets a sibling `INPUT_repaired_error.mrc`, created
only if at least one such record actually occurs. Every one is logged
under category `unfixable`, in its own UNFIXABLE section — sorted above
even NOT FIXED, since it's the one thing in the log that requires action
before the run's output is usable at all — with the underlying reason
(the same detail Mode 1/2 or `assemble_marc` itself already produce)
included in full, e.g. "no consistent directory found for this record
at all" or "field is 10005 bytes, but the directory's length field is
only 4 digits". The CLI exits with status 1 whenever this happens, the
same as it always has for a record needing manual attention. The
holdings-only pipeline (`--repair-holdings`/`--split-bib-holdings`)
treats its own equivalent cases the exact same way — a structurally
unparseable holdings record, or a split copy too large to represent —
also lands under `unfixable`/UNFIXABLE in its own `_error` file, not
left in the main holdings output.

### Holdings records with multiple 852s

In the holdings pipeline, a record with more than one 852 (Location) is
split into one holdings record per 852 that has a `$b` or a usable `$c` (category
`split_holdings_multiple_852`); all other fields are copied into each
copy and copies after the first get `-2`, `-3`, ... appended to the 001.
An 852 with neither in such a record that holds only `$x`/`$z` notes is merged into the nearest
preceding location 852 (else the first), keeping its notes (`merged_note_only_852`, no data loss).
Any other 852 with neither (e.g. only `$a`) is dropped, not copied (`incomplete_852`), its notes
moved to a location 852. A record with no 852 at all, or several 852s none of which has a
`$b`/`$c` gets `$b` `Migration` (`$c` for WMS; `added_missing_852_location`): one new 852 if none has `$a` either,
otherwise added to each `$a` 852 (FOLIO reads the location only from `$b`/`$c`). `$c`-only (WMS-style) 852s are kept and split. A record with a single 852 is never
split or dropped; a missing location is handled by
`added_missing_852_location` instead. The split runs after the other 852
fixes: a suspect `$b` replaced by the placeholder still counts, an empty
`$b` removed earlier does not. Disable with `--no-split-multiple-852`
(see `docs/REPAIR_CATEGORIES.md`).

### What gets fixed automatically vs. flagged

| Issue | Behavior |
|---|---|
| Corrupted leader/directory (Mode 1) | Fixed automatically — no flag needed |
| Record too large for the leader's 5-digit length field | Fixed automatically, using MARC21's own documented sentinel (`99999`); nothing is lost since the real end is always found from the terminator; logged as `oversized_sentinel_fixed` (INFORMATIONAL) |
| Single field or base address too large to represent at all | Not fixable — no sentinel exists for these; diverted to a separate `_error` file unchanged, logged as `unfixable` (UNFIXABLE, see above) |
| Bib record with no identifier for its source system (`--source-system sierra`: no `907 $a`, no fallback to `001`; `other`: no `001`) | Not fixable — it can't be loaded; diverted to the `_error` file unchanged, logged as `record_identifier_required` (its own entry in the UNFIXABLE section, see above) and removed from the main output. The source system is asked for interactively when not given; with no terminal (stdin not a tty) the check is skipped with a warning |
| Sirsi/Symphony bib with no `001` (`--source-system sirsi`) | The `001` is built from the first of: a `035 $a` containing `Sirsi` in any casing, label and spaces removed (`(Sirsi) a445304` becomes `a445304`); the first `914 $a` (same cleanup); an OCLC number in an `035 $a` (`(OCoLC)ocm12345` becomes `ocm12345`), else the first other `035 $a` with its source kept (`(DLC)2001012345` becomes `DLC2001012345`); else `sirsi-` plus a 12-character hash of the title, author, edition, imprint and extent. The source field stays. Logged as `added_001_from_sirsi_035` under **NEEDS REVIEW**, with the detail line saying which source was used, so the fallbacks can be checked. A Sirsi record is never unfixable for a missing `001` |
| Sirsi/Symphony bib repeating an earlier record's `001` (`--source-system sirsi`) | Symphony repeats a record to carry item data (`999`) that is too big for one record. If every field below 900 is identical to the first record's, the repeat is a carrier: left alone and only counted, as `item_carrier_records` (**INFORMATIONAL**: one count line and the first 25 identifiers). If any field below 900 differs it is a true duplicate: `-a`, `-b`, … (`-aa` after `-z`) is added to its `001` so it can be loaded, logged as one `duplicate_identifier` entry per identifier (**DUPLICATE RECORDS**, every record listed); review these, they may need merging. A suffix already taken by a real `001` is skipped, and a real `X-a` arriving later is itself compared and renamed (`X-a-a`) |
| Missing 245, or a 245 present but missing $a | A stand-in title is looked up first — the first of 130/240/246/242/222 with a non-empty $a, or failing that an 880 linked via $6 to 245 or to one of those tags — and its $a copied in; only when none of those exist does the placeholder `$aNo title` get added, since many real-world imports reject a record with no title at all. Either way the result lands as a new field or, if a 245 already exists (e.g. one with only `$h[electronic resource]`), patched into the existing field alongside its other subfields, not stripped and rebuilt; `--ensure-field "245:..."` takes priority per-record if supplied; `--no-add-default-245` to leave such records untouched instead. When the "No title" placeholder is the one used, a heuristic also flags records that look like abandoned/test stubs (few fields, no author/subject access points) in the log detail. Logged in full as `added_default_245` under **FIXED/REQUIRES ATTENTION**, since a placeholder title is worth a second look even though it's not discarded real data |
| Missing any other field | `--ensure-field` (opt-in; you supply the content); logged as `added_field` under **FIXED/REQUIRES ATTENTION** since a human-supplied value is worth double-checking |
| Missing 008 | Placeholder inserted unconditionally (a fixed, material-type-agnostic default — real content still needs `--ensure-field "008:..."`, which takes priority per-record); every MARC21 record must have an 008, so there's no flag to leave one out; with `--add-008-date-from-773` (off by default) a record whose 773 $d gives exactly one year gets that year as Date 1 (Date Type `s`) instead, logged as `derived_008_date_from_773`; otherwise logged as `added_default_008` under **INFORMATIONAL** with a one-line summary (count and the default added); the full record list goes to a separate `<log>_added_default_008.txt` file |
| A second (or later) 040 (Cataloging Source) | Merged into the first 040 instead of removed: a later `$c`/`$d`/`$e` is added (a `$d` naming the same agency as `$a`/`$c` is skipped), a conflicting `$a`/`$c` is demoted to `$d`, result in `$a $b $c $d $e` order. A 040 that is really language codes (`$h`, or `$a` like `eng`/`gereng`) becomes a 041 (when the record has none); one holding a call number or ISBN is dropped and flagged. Exact copies are left to the removal below. `--no-merge-duplicate-040` to turn off. Logged in full as `merged_duplicate_040` under **FIXED/REQUIRES ATTENTION** |
| A second (or later) 100, 240 or 245 | The extra 100 is recoded as a 700 (indicator 1 kept or guessed from a comma, a trailing "(editor)"-style role moved to `$e`, `$6` dropped). The extra 240 becomes a 730, or a 246 when it is just part of the 245 title (frequency statements are left alone). The extra 245 becomes a 246 when it is a plain variant title (no `$c`/`$6`, not an edition statement, first 245 not a mistagged uniform title/series); otherwise a near-duplicate is dropped, a real title that follows a mistagged uniform-title/series 245 takes its place (the first becomes a 240/730/490), a publication statement becomes a 260, an edition statement a 250, and a further volume/part title a 740 (its `$c` dropped, flagged). Anything else falls through to the duplicate-non-repeatable removal below. `--no-move-duplicate-100-to-700`, `--no-move-duplicate-245-to-246`, `--no-recode-misfiled-duplicate-245` and `--no-move-duplicate-240-to-730` turn each off. Logged in full as `moved_duplicate_to_added_entry` under **FIXED/REQUIRES ATTENTION** |
| 700/710/711 with a `$t` (title) but no name in `$a` | Recoded as a 730 (`$t` moved to `$a`, other title subfields kept, nonfiling indicator set from a leading English article, indicator 2 = 2) before the missing-`$a` removal below can discard it; `--no-recode-title-only-7xx` to leave it for that removal instead. Logged as `recoded_title_only_7xx_to_730` (one detail line per record: the first field recoded, plus "and N more" if there were others) |
| 650/651/655 with no `$a` that starts with a single `$b` | `$b` recoded to `$a` before the missing-`$a` removal below; `--no-recode-6xx-b-to-a` to leave it for that removal instead. Logged as `recoded_6xx_b_to_a` (every recoded record listed) |
| A subfield with an invalid code (uppercase, doubled `$`, lost, or a 999 volume), or a 130/240/650/651/655 with no `$a` | Recovered by guessing the code instead of removed, before the two removals: an uppercase code is lowercased, `$$c` becomes `$c`, a 999 `$V...` volume is joined onto its `$a`, a literal `|` in the text that became a delimiter (`$bDe` + `$G Press,`) is put back (`De|G Press,`), a lost code is guessed from the tag and position, and a 130/240 `$t` (or the one text subfield of a 650/651/655) becomes `$a`. Anything no rule fits is still removed. `--no-recode-miscoded-subfields` to turn it off. Logged as `recovered_miscoded_subfield` in NEEDS REVIEW (every fix listed, with a short note on what broke and what was done) |
| Fields missing a required `$a` | Removed by default (see `required_a_tags.txt`, editable); `--no-strip-missing-required-a` to leave them instead; the exact removed content is logged in full as `field_removed_because_missing_a` under **FIXED/REQUIRES ATTENTION** since real data was discarded |
| Subfield code is a stray space immediately followed by its real, still-present code (e.g. raw `\x1f c2000.` really meaning `$c` "c2000." — a common AACR2-era copyright-date convention, corrupted by one extra inserted space; seen at real scale in production data) | Corrected by default, before invalid-code removal below gets a chance to discard it — nothing is guessed or lost, the real code is simply the very next character; `--no-fix-misplaced-subfield-codes` to leave it for invalid-code removal to strip instead. Logged as `fixed_misplaced_subfield_code` (INFORMATIONAL — header + count only, never listed in full) |
| Invalid subfield codes (not `[a-z0-9]`) | Removed unconditionally — no flag leaves these in place, since there's no safe way to guess what an unusable code should have been; the exact removed content is logged in full as `removed_invalid_subfield` under **FIXED/REQUIRES ATTENTION** since real data was discarded |
| A field where every subfield's data is empty (any tag) | Removed by default (not logged since nothing is discarded); `--no-strip-empty-fields` to leave them instead |
| Data field with 0 or 1 indicator characters instead of 2 | Padded with spaces by default; `--no-fix-bad-indicators` to leave it instead (such a field then fails Mode 1 and falls back to Mode 2/UNRESOLVED); logged as `padded_indicators` under **FIXED/REQUIRES ATTENTION** |
| `999` fields without indicators `ff` (a source system's own field, usually Sirsi Dynix item data; FOLIO reserves `999 ff` for its own record identifiers `$i`/`$s`, so Data Import rejects records that carry one) | Moved to `949` by default (indicators and subfields unchanged; a real `999 ff` is never touched; never done with `--source-system sirsi`); `--no-move-999-to-949` to leave them. Logged as `moved_999_to_949` (INFORMATIONAL — header + count only). Separate, older option for Sierra: `--remap-999-to-945` (below) |
| `999` fields (Sierra's internal item-linking field, not part of MARC21), with `--remap-999-to-945` | Left as-is by default (not every source is Sierra-originated, and it's not a structural defect); pass `--remap-999-to-945` to retag every one to `945` with indicators `ff` (a locally-defined field other systems will actually accept) instead. Logged as `remapped_999_to_945` (INFORMATIONAL — header + count only, never listed in full, since a record can carry many 999s) |
| `$9` in a field FOLIO maps `$9` to an authority id (1XX, 240, 246, 247, 6XX, 7XX, 8XX) | Removed by default (UUID or not); `--no-remove-subfield-9-authority-id` to leave. FOLIO needs a UUID there and writes its own when a heading is linked: Data Import drops every `$9` on authority-linkable fields, keeps a UUID as a dangling authority id on the others and rejects the whole record over a non-UUID (e.g. a 246). `$9` in any other field is not touched by this check. **If your own ETL deliberately writes FOLIO authority UUIDs into `$9` (pre-linked headings) and runs this tool as one of its steps, pass `--no-remove-subfield-9-authority-id`**, or those links are removed. Logged as `removed_subfield_9_authority_id` (INFORMATIONAL, NO DATA LOSS — a count per tag, with every removed value in a `_removed_subfield_9_authority_id.txt` side file next to the log) |
| `$9` subfields (legacy/local stand-in for `$0`) — **DEPRECATED**, replaced by the row above | Left as-is by default (FOLIO loads `$9` as written everywhere it does not map it to an authority id, and the rewrite turned local keys into meaningless `$0` values); `--normalize-subfield-9` rewrites them to `$0` as before, and would also turn a FOLIO authority-link UUID into a `$0`; `--no-normalize-subfield-9` to leave as-is. Logged as `normalized_subfield_9_to_0` (INFORMATIONAL — header + count only, never listed in full, since this can be nearly every record in a file that uses `$9`) |
| Typographic "smart" Unicode punctuation (curly quotes, em/en dashes, ellipsis — see table below) | Normalized to plain ASCII by default; `--no-normalize-smart-characters` to leave as-is. Logged as `normalized_smart_characters` (INFORMATIONAL — header + count only, never listed in full, since this can be nearly every record in a file with typographic punctuation) |
| UTF-8 text inside a MARC-8 record that has escape sequences in other fields (mixed record) | An ESC-free subfield whose bytes are valid UTF-8 is read as UTF-8 and the rest as MARC-8 (needs `--fix-record-encoding`, on by default, and a Latin-1 file read). Logged under `relabelled_utf8_record` (INFORMATIONAL) |
| Accent lost behind the superscript-plus marker (`ESC p + ESC s`, e.g. `Abendla+ndische`) | Restored to the accented letter (`Abendländische`) only when the same file spells the word correctly elsewhere and every correct spelling agrees (3-letter words need 10, 4-letter 3, longer 2). `--no-fix-marc8-marker-accents` to turn off; costs one extra read of a Latin-1 input. Logged as `restored_marc8_marker_accent` (INFORMATIONAL). Unresolved marker words are left as they are |
| MARC-8 accent byte read as a Latin-1 letter in a UTF-8 file (`Josâe` for `José`) | Read back as MARC-8 only when the same file spells the converted word correctly at least once. `--no-fix-misread-marc8-accents` to turn off; costs one extra read of a UTF-8 input. Logged as `fixed_misread_marc8_accent` (INFORMATIONAL). Words with no correct spelling in the file are left alone |
| Legacy MARC-8/ANSEL encoding | Converted to UTF-8 by default (requires `pymarc`; the run fails loudly if it's missing, rather than silently leaving non-UTF-8 output — install it, or pass `--no-transcode-marc8` if you explicitly want non-UTF-8 records left as-is). Logged as `transcoded_marc8` (INFORMATIONAL — header + count only, never listed in full, since this can be nearly every record in a legacy file) |
| A MARC-8 subfield whose last multi-byte (CJK) character is cut off at the end of the field | The readable text is kept and the cut-off character is replaced with U+FFFD (the field is kept even if it was `$a`); the log line names the field (with its `$6` link) and the record's title, and says to compare against an authoritative source (e.g. LoC). If the subfield is also hex-garbled (next row), no U+FFFD is added and the cut-off is noted on the `suspect_hex_encoded_marc8` entry instead. Any other subfield that cannot be transcoded is still removed (`removed_untranscodable_subfield`). Same switch as above (`--no-transcode-marc8`). Logged as `recovered_untranscodable_subfield` in NEEDS REVIEW (listed in full) |
| A bare `0xB2` byte in MARC-8 text (the whole German a/o/u-umlaut letter destroyed, not just its combining mark — e.g. "G" + junk + "cke" meaning "Göcke") | Filled in only when a lexicon word list agrees on which vowel it was (see [0xB2 lexicon-gated umlaut repair](#0xb2-lexicon-gated-umlaut-repair) below); on by default if `working/b2_lexicon.json` exists, `--b2-lexicon PATH` to point at a different file, `--no-b2-lexicon` to disable. A lexicon-backed guess, not a verified fix — logged in full as `fixed_marc8_b2_umlaut` under **FIXED/REQUIRES ATTENTION** |
| A tag that isn't 3 numeric digits (e.g. `24A` from directory corruption) | Renamed to an unused tag in the 900-999 locally-defined range by default, picked from tags seen during the normal single pass (no extra full pass — only the rare record needing this gets a second, targeted look afterward); logged as `invalid_tag` (INFORMATIONAL). If every 900-999 tag is already taken elsewhere in the file, there's nowhere left to rename to — the whole field is removed instead (FOLIO can't load a non-numeric tag either way), via a full second pass over the output file since removal changes the record's byte length; logged in full as `unfixed_non_numeric_tag` under **FIXED/REQUIRES ATTENTION**, since real field content is discarded. `--no-fix-invalid-tags` skips the rename attempt entirely, leaving the tag untouched instead of removed (also logged as `unfixed_non_numeric_tag`) — named "unfixed" because neither path actually gives the tag a valid replacement |
| A URL subfield with a literally duplicated proxy prefix (e.g. an ezproxy wrapper repeated twice) | Always detected and logged in full as `doubled_proxy_url` (NEEDS REVIEW), never auto-fixed — no safe correction to guess |
| Duplicate record identifiers (same `001`, or `907$a` if it looks like a Sierra bib number, on more than one record) | Always detected and logged (DUPLICATE RECORDS), never auto-fixed — no safe correction to guess |
| A single Hebrew/Arabic/Cyrillic/Greek/CJK character welded directly between two ASCII letters with no word boundary (e.g. real data found: "Schr" + one CJK character + "inger", almost certainly a miskeyed "ö") | Always detected and logged as `suspect_marc8_escape` (NOT FIXED), never auto-fixed — there's no safe way to guess the intended character; flag this to the source system/cataloger to correct |
| A run of one or more `{xxxxxx}` groups (6 ASCII hex-digit characters in literal curly braces) in a field's content — seen in real data inside 880 fields, where it decodes (strip the braces, concatenate the hex digits, `bytes.fromhex()`, repeat once more if the result is still ASCII and still matches the same pattern) back to the record's own real MARC-8 content, which got hex-encoded and brace-wrapped — sometimes twice — somewhere upstream of the file | Always detected and logged in full as `suspect_hex_encoded_marc8` (NEEDS REVIEW), never auto-fixed — the decode is boundary-sensitive (a stray byte or incomplete trailing hex digit commonly survives), so there is one entry per damaged subfield, naming the field (tag, subfield, `$6` link) and the record's title, with its decoded preview as readable text (a stray leading byte is dropped and the CJK escape restored) and an explicit recovered / POSSIBLE DATA LOSS call (recovered only if the bytes convert cleanly) rather than silently rewriting the field; every entry says to compare against an authoritative source (e.g. LoC); group/layer counts are developer detail, not logged; flag this to the source system to find and fix the upstream double-encoding bug |
| Records with leader byte 05 (record status) = `d` (deleted) | Counted and reported as `deleted_record` (INFORMATIONAL — header + count only), never changed or removed unless you say so: interactive runs ask "Remove deleted records?" (or pass `--remove-deleted-records` / `--no-remove-deleted-records`). If yes, each is copied unchanged to `*_deleted.mrc` and left out of the repaired file; the log count notes they were removed, and `*_deleted_list.txt` lists them (record number, 001, 245). `--no-check-deleted-records` to turn the check off |
| Leader bytes 05/06/08/17 (record status, type of record, type of control, encoding level) outside their valid MARC21 code set | Defaulted (05→`c`, 06→`a`, 08/17→blank) by default; `--no-fix-invalid-leader-bytes` to leave as-is; logged as `leader_byte_defaulted` (INFORMATIONAL) |
| Double-encoded UTF-8 ("mojibake" — see table below) in a record already declaring UTF-8 | Fixed by default, one damaged character sequence at a time (any UTF-8 lead byte + continuation bytes shown as Windows-1252 characters, including the five bytes cp1252 leaves undefined, e.g. `Ã` + U+0081 for `Á`; Polish/Czech/Cyrillic/Greek/Arabic/CJK as well as `Ã`/`Â`/`â€`; correct text in the same subfield no longer blocks the repair; up to 3 layers of double-encoding are undone). A sequence is only rewritten when re-decoding as strict UTF-8 actually succeeds, which is effectively impossible by coincidence for text that wasn't really double-encoded; `--no-fix-mojibake` to leave as-is; logged as `fixed_mojibake` (INFORMATIONAL) |
| A Not-Repeatable field appears more than once (see `non_repeatable_tags.txt`, editable — e.g. two `245`s; real data found: a second "245" containing only `$a "2nd ed."`, almost certainly a mistagged `250`) | One occurrence is kept, every later one removed by default so the record is loadable — a strict importer like FOLIO can reject or mishandle the duplicate otherwise. Which one is kept is normally the first, with tag-specific exceptions: a duplicated `001` in a Sierra/Symphony record (`003` = "SIRSI", case-insensitive) keeps whichever occurrence starts with `u` (that system's real bib-id convention) rather than a stray OCLC number/barcode; a duplicated `005` or `008` keeps the most recent by date (ties keep the first). `--no-strip-duplicate-non-repeatable-fields` to leave as-is; the exact removed content is logged in full as `removed_non_repeatable_duplicate` under **FIXED/REQUIRES ATTENTION** (see Logging below) since real data was discarded |
| Language code that is only wrong by case (`ENG`, `Heb`) in 008/35-37 or a 041 language subfield | Lowercased by default when the lowercase form is an approved MARC code; nothing is lost. `--no-fix-language-code-case` to leave them. Logged as `fixed_language_code_case` (INFORMATIONAL — header + count only) |
| 041 language subfield with several codes separated by spaces (`fre eng`), or subfield delimiters typed as text (`eng $a chi $h eng`) | Split into one repeated subfield per code (`$a fre $a eng`; typed `$x` markers become real subfields) by default, only when every piece is an approved MARC code (case ignored; nothing is lost). `--no-split-041-language-codes` to leave them. Logged as `split_041_language_codes` (INFORMATIONAL — header + count only) |
| 041 language subfield holding a geographic area code (`n-us`, `s-cl---`) — those belong in 043 `$a` | Detect-only, on by default; `--no-check-041-area-code` to skip. Logged in full as `area_code_in_041` under **NEEDS REVIEW** |
| 041 language subfield (`$a $b $d $e $f $g $h $j $k $m $n`) that is not an approved MARC language code, or whose length is not a whole number of 3-letter codes (codes run together, e.g. `engfre`, are checked 3 characters at a time; a field with indicator 2 = `7` or a `$2` uses another scheme and is skipped) | Detect-only, on by default; `--no-check-041-language` to skip. Logged in full as `invalid_041_language_code` under **NEEDS REVIEW**, with up to 3 suggested codes (two-letter ISO 639-1 codes map to their MARC code) |
| 008 language code (35-37) that is not an approved MARC language code ([LC list](https://www.loc.gov/marc/languages/language_code.html), kept in `approved_language_codes.txt`; blank and `\|\|\|` are also valid, obsolete codes still count as known) | Detect-only, on by default; `--no-check-008-language` to skip. Logged in full as `invalid_008_language_code` under **NEEDS REVIEW**. Runs after the realignment below, so it reports what is left in the output |
| 008 whose fixed fields after date1 are shifted, so the language code (`eng`) is not at 35-37 (e.g. a blank run at 008/11 that is 1-3 characters too long; language reads as junk) | Realigned by default: the tail (31-37) is anchored to its correct place and blanks at 008/11 are removed/added; only blanks are ever discarded, so a field that would lose a non-blank character is left alone. Date1 `n.d.` becomes type `n`, `uuuu`/`uuuu`. A 41-byte 008 is handled here, before the length fix below would cut the last letter off `eng`. The language is found by looking for exactly one approved MARC language code after the usual tail pattern; none or several leaves the field alone. `--no-fix-misaligned-008` to leave them. Logged as `fixed_misaligned_008` (INFORMATIONAL — header + count only) |
| 008 not exactly 40 characters | Padded with trailing spaces (no loss) or truncated to 40, discarding any trailing bytes past 40 (possible data loss), by default — a wrong-length 008 can make a record unloadable; `--no-fix-008-length` to leave as-is; the original content is logged in full as `fixed_008_length` under **FIXED/REQUIRES ATTENTION** |
| A data field indicator character that isn't a digit or blank | Always detected and logged in full as `invalid_indicator_value` (NEEDS REVIEW), never auto-fixed — no safe correction to guess |
| Leader byte 07 (bibliographic level) outside its valid MARC21 code set | Defaulted to `m` (Monograph/Item) by default; logged in full as `invalid_bibliographic_level` under **FIXED/REQUIRES ATTENTION**, since overwriting an invalid value is an arbitrary replacement, not a recovery of the original intent |
| An 880 field's `$6` linking subfield references a tag that doesn't exist elsewhere in the record | Off by default — pass `--check-dangling-880-links` to detect and log it as `dangling_880_link` (INFORMATIONAL); never auto-fixed — breaks the record's own romanized/original-script pairing |
| A 020 (ISBN) or 022 (ISSN) `$a` whose check digit fails the standard checksum for its length | Off by default — pass `--check-isbn-issn-checksum` to detect and log it as `invalid_isbn_issn_checksum` (INFORMATIONAL); never auto-fixed — no safe way to know which digit was wrong |
| A record that can't be auto-repaired by either mode at all | Never dropped, but not written into the main output either — diverted unchanged to a separate `_error` file (see above), logged as `unfixable` (UNFIXABLE) |
| A trailing field physically present in the file but missing its own directory entry (so excluded from its record's declared length) — always shaped like a personal name heading ($a plus any of $b/$c/$d/$e/$q/$4) immediately after the record it belongs to | Reattached to that record as a new `=700` by default — the tag itself is a guess (however confident: this subfield-code shape is essentially unambiguous), so it's logged in full as `reattached_orphaned_field` under **FIXED/REQUIRES ATTENTION**; `--no-reattach-orphaned-fields` to leave it `unfixable` (diverted to the `_error` file) instead |

The main output file has the same number of records as the input, minus any diverted to the `_error` file (every input record still ends up in exactly one of the two) and minus one for every successful `reattached_orphaned_field` fix, which by design merges two records-worth of input bytes (a real record, plus a trailing fragment that was never really a separate record to begin with) into one output record.

### Smart-character normalization

`normalize_smart_characters` replaces typographic Unicode punctuation
with plain ASCII equivalents, character-by-character, in every
subfield and control field:

| From | To | What it is |
|---|---|---|
| `' ' ‚ ‛` | `'` or `,` | curly single quotes / low-9 quote |
| `" " „ ‟` | `"` | curly double quotes |
| `–` `—` | `-` `--` | en-dash, em-dash |
| `‐ ‑ ‒` | `-` | hyphen, non-breaking hyphen, figure dash |
| `…` | `...` | ellipsis character (one codepoint) → three literal periods |
| `′ ″` | `'` `"` | prime, double-prime (often used for feet/inches, minutes/seconds) |
| non-breaking space | regular space | |
| soft hyphen | removed | invisible hyphenation hint |

These characters are valid Unicode and not a structural defect — a
properly UTF-8-declared record can legitimately contain them — but
some downstream MARC tooling (including MarcEdit) flags them as
suspect, and older/MARC-8-oriented systems can mis-render them even
when the UTF-8 declaration is correct. It's a judgment call (some
cataloging practice deliberately keeps typographic quotes/dashes),
which is why it's overridable (`--no-normalize-smart-characters`)
rather than hardcoded on with no escape. Logged as
`normalized_smart_characters` under the INFORMATIONAL section (see
below) since it changes real content via a fixed substitution table
rather than reconstructing the record's own original data.

### 0xB2 lexicon-gated umlaut repair

A bare `0xB2` byte in MARC-8 text doesn't stand for a combining mark like
the other overloaded bytes — the whole German umlaut letter (ä/ö/ü) was
destroyed, so there's nothing left in the byte or the letter before it to
say which vowel it was. `marc_repair.py` only fills the gap when a word
list (the "lexicon") backs one vowel with enough support and a clear
majority, and the record shows German evidence (008/041); otherwise the
word is left alone. This is opt-in data, not code you need to install —
`marc_repair.py` runs fine without it, just without this one fix.

To build the lexicon file, run the orchestration script once:

```bash
python tools/context_probe/build_b2_lexicon.py \
    --corpus working/GTU_bibs.mrc --out working/b2_lexicon.json
```

This scans your own corpus for cleanly-encoded diacritic words, then pulls
in two outside sources for coverage a single corpus can't provide on its
own: the Debian `wngerman` word list and the Library of Congress SKOS
subject-authority dump (downloaded via `apt-get download`/`curl`, not
installed system-wide). Add `--corpus-only` to skip those downloads
entirely (thinner coverage, nothing to fetch), or `--include-lc-names` to
also pull in the much larger (~2.6 GB) LC names dump. Every intermediate
file lands under the gitignored `working/` tree and is never committed —
the licenses on the outside sources haven't been verified for
redistribution, only for this kind of local, non-distributed use (see
`tools/context_probe/build_b2_lexicon.py`'s docstring and `HANDOFF.md`'s
"HOWTO: build the `--b2-lexicon` file" for the full manual walkthrough and
license notes).

Once `working/b2_lexicon.json` exists, `marc_repair.py` picks it up
automatically; no flag needed unless you want a different path
(`--b2-lexicon PATH`) or want it off (`--no-b2-lexicon`).

### What "loads in FOLIO" depends on

The **UNLOADABLE WITHOUT REMEDIATION** labels, and the rules behind them (what FOLIO treats as a blank or
unusable name, which empty `$a` fields it rejects, and so on), come from test loads into FOLIO test tenants
(bugfest Sunflower and Trillium; see `loadability_tests/`). They are a guide, not a guarantee, because what Data
Import accepts depends partly on the tenant's **MARC-to-instance mapping rules**. Those rules are tenant data
(stored by mod-source-record-manager, `/mapping-rules/marc-bib`), so a tenant created or last refreshed under an
older release keeps the older rules even after an upgrade, and loads some records differently from a tenant on
the current defaults. Example: a 100/110/111 with no `$a` loads on a tenant with the current default rules (the
empty field is skipped) but the whole record is rejected on a tenant with the pre-December-2023 rules.
The repairs are chosen to be safe under both. `loadability_tests/rules_diff.py` shows how a tenant's stored rules
differ from the module defaults (it keeps only the differences; default rule sets are fetched on demand, not
archived).
### Logging

Every run that changes or flags anything writes one combined,
timestamped log file (default `OUTPUT_log_TIMESTAMP.log`, see `--log`).
The repaired `.mrc` (and its `_error`, `_additional004s`, `_needs_review`
companions, plus `--sample-problems` output) is written next to the original
input. Everything else -- the log, its PDF, the text reports
(`_added_default_008.txt`, `_non_standard_fields.txt`, `_deleted_list.txt`)
and the `--split-bib-holdings` intermediates -- goes into one folder next to the
input, named after it without the extension plus the run's UTC timestamp
(`bib.mrc` -> `bib_20261221T190109Z/`). An explicit `-o PATH` or `--log PATH` is
used as given.
Entries are grouped into sections, in this order:

There is no plain "FIXED" section — every successful fix lands in one
of the two sections below (or DUPLICATE RECORDS), so it's always clear
which bucket a given fix fell into:

1. **NOT FIXED** — still needs your attention: detect-only findings
   this tool never touches (a failed MARC-8 transcode, a holdings 852
   subfield that looks like data flattened into the wrong place, a
   holdings 853 with no `$8`, etc.) — no auto-fix exists, so there's
   nothing to promote out of this section
2. **FIXED/REQUIRES ATTENTION** — the record is now loadable, but real
   data was discarded or altered (or added from outside the record) to
   get there, so it's worth a second look even though nothing is
   technically broken anymore: a duplicate Not-Repeatable field removed
   (`removed_non_repeatable_duplicate`, with the exact removed content),
   an 008 padded/truncated to the required 40 characters
   (`fixed_008_length`, with the original content), a field with an
   invalid subfield code removed (`removed_invalid_subfield`), a
   heading field missing its required `$a` removed (`field_removed_because_missing_a`),
   a missing field added from a human-supplied `--ensure-field` value
   (`added_field`), a placeholder 245 inserted
   (`added_default_245`), a non-numeric tag with
   nowhere left to rename to, removed entirely
   (`unfixed_non_numeric_tag`, when every 900-999 slot is already
   taken), or leader byte 07 (bibliographic level) reset to a default
   code (`invalid_bibliographic_level`). The goal throughout this tool
   is a MARC file that's always loadable, even when that requires
   discarding something — but that loss is always surfaced here, never
   silent.
3. **NEEDS REVIEW** — detect-only, never touched, but always listed in
   full (every matching record, not just header+count) because a
   cataloger would plausibly want to look at each one individually: a
   doubled proxy URL prefix (`doubled_proxy_url`), an indicator value
   outside `[0-9 ]` (`invalid_indicator_value`). Less urgent than FIXED/
   REQUIRES ATTENTION (nothing was actually changed here), but more
   prominent than plain INFORMATIONAL below
4. **DUPLICATE RECORDS** — the same identifier (`001`, or `907$a` if it
   looks like a Sierra bib number) used on more than one record
5. **INFORMATIONAL** — either fixed via a fixed default/constant rather
   than recovered from the record itself (a leader byte reset to a
   default code, the leader's entry-map constant restored, `$9`
   promoted to `$0`, typographic punctuation flattened, double-encoded
   UTF-8 corrected, a record transcoded MARC-8 → UTF-8, a non-numeric
   tag renamed to an unused 9XX slot, a misaligned 008 realigned, `999` moved to `949` or remapped to `945`, an
   oversized record's leader sentinel applied), or a lower-priority
   detect-only finding (a dangling 880 `$6` link, an ISBN/ISSN with a
   bad check digit). The header + count for every category here always
   shows, but the per-record detail never does — these are the
   highest-volume, least-actionable findings, so a header + count is
   genuinely all there is to say about any of them. Unlike every other
   section, this one is never listed in full, not even via
   `--log-full`: if one of these needs the full per-record list, that's
   a sign it belongs in FIXED/REQUIRES ATTENTION or NEEDS REVIEW
   instead

**Trimmed by default (`--log-zero` to undo):** the log lists only
categories that found something. `--log-clean-checks` (off by default) adds
a closing `=== CHECKS PERFORMED WITH NO FINDINGS (N) ===` block naming every
check that ran but found nothing, with a one-line description, so the log
shows the full scope of what was tested (profile key `log_clean_checks`).
`--log-zero` restores the full
header + `0 record(s)` block for every category instead (`--sample-log`
always does this). Checks that didn't run (off-by-default flags) appear in
neither place.

**Update notice and `--self-update` (`--no-update-check` to skip the notice):**
on an `install.sh` installation, each run starts by comparing the installed
commit with the latest on GitHub and prints a one-line notice when a newer
one exists; at an interactive terminal it also asks `Update now? [y/N]` and,
on yes, updates exactly as `--self-update` does (non-interactive runs such as
cron or pipes only print the notice, never prompt). With `--self-update` it
updates without asking: it runs the installer against the
same install directory and then restarts the same command line with the new
code (Python can't swap its own modules mid-run, so it restarts rather than
carrying on). A git checkout is never touched (use `git pull`); being offline,
or an install with no version record, is silent. A current install prints "up to date", and an unreachable GitHub prints "update check skipped". A failed update warns and
the run continues with the installed version. Code: `marc_repair_lib/self_update.py`.

**PDF copy of each log (`--no-pdf-log` to skip):** every bib and holdings
log is also written as a PDF next to it, with the same name apart from
`.pdf`. It has a run-summary page, a clickable table of contents (section
-> category, with page numbers), a heading per section and category, PDF
bookmarks, and "Page X of Y" footers (each footer also links back to the
contents). It is built from the finished `.log` (`marc_repair_lib/pdf_log.py`),
so the two always agree; the `.log` stays the source of truth. A 700,000-record
run's ~30,000-line log takes about 2-3 seconds and ~600 pages. Needs
`reportlab` (in `requirements.txt`); if it's missing, or the PDF fails for
any reason, the run still succeeds and prints a warning. Text the PDF font
can't draw shows as `?`, with a count and the first few offending code points
on the first page. DejaVu (Latin, Greek, Cyrillic, ...) and GNU Unifont (CJK
and most other scripts, used per character for anything DejaVu lacks) are
bundled in `marc_repair_lib/fonts/` (shipped by `install.sh`) and embedded in
the PDF, so nothing needs installing on the host. Unifont is a pixel-style
font, so CJK text looks blocky. Still `?`: right-to-left scripts' shaping
(Arabic/Hebrew draw unjoined, left-to-right) and anything outside Unifont. The
fonts are SIL OFL; see the license files beside them.

Two detect-only checks don't even run by default, since they're pure
overhead with no fix attached unless you're actually looking for their
specific finding: `--check-dangling-880-links` and
`--check-isbn-issn-checksum`. Both land in INFORMATIONAL once enabled,
so — same as everything else there — you get a header + count, not a
per-record list.

...and by category within each section, with a header and count, so e.g.
all 375 missing-008 findings sit together instead of scattered by record
order.

## Performance

The tool is CPU-bound, not I/O-bound, and scales linearly with input
size. Real timings, measured on the same 16-core machine against two
real files (91MB/48,017 records, and a 2.6GB/706,109-record production
export):

| File | CPython | PyPy | Speedup |
|---|---|---|---|
| 91MB / 48,017 records | 17.6s | 12.2s | 1.44x |
| 2.6GB / 706,109 records | 8m 06s | 4m 51s | 1.67x |

PyPy runs the exact same code — no code changes, no behavior
difference. Both runs above produced byte-identical output `.mrc`
files and identical logs (aside from timestamps), and the full test
suite (225 tests) passes unmodified under PyPy. The speedup ratio
improves with file size, since PyPy's JIT warm-up cost matters less
over a longer run.

See [PyPy (optional, faster on large files)](#pypy-optional-faster-on-large-files)
in Installation below for setup.

## Installation

> **Python upgraded? Rebuild the venv.** A venv records the Python minor
> version it was built with, and on machines where `python3` is a floating
> alias (mise, pyenv shims) that alias can move to a new version later. The
> venv's packages stay under the old `lib/python3.X/`, so the new interpreter
> cannot see them: `pymarc not installed`, or `No module named pip` during a
> self-update. marc_repair now detects this at startup, exits with code 2 and
> prints the exact fix:
>
> ```bash
> ./install.sh --dir <install dir> --recreate-venv
> ```
>
> `install.sh` also rebuilds a stale venv on its own, so a normal self-update
> repairs it. **Already-broken installs (old code, no working pip) need the
> manual command once -- run it twice**, because the first run only refreshes
> `install.sh` itself ("re-run the same command to pick up the fix").

Requires **Python 3.12+**. The core tool is pure Python (standard library
only) — nothing to install for repairing structural corruption, missing
fields, invalid subfields, or bad indicators. These steps assume a clean
machine with nothing pre-installed.

```bash
git clone <this repo>   # or just copy marc_repair.py + required_a_tags.txt
cd marc_repair
```

### Quick install (no full clone)

`install.sh` fetches only the files needed to run the tool (the script and its modules,
`pyproject.toml`, `requirements.txt`, the two tag files, and the docs)
pinned to one commit, and builds a ready-to-use venv with the `marc_repair`
command installed into it — no `git clone`, no repo history, no test
fixtures. If `~/.local/bin` is already on your `PATH`, it also symlinks
`marc_repair` there so you can run it bare, with no venv activation step
(pass `--no-link` to skip this).

```bash
curl -fsSL https://raw.githubusercontent.com/marnold-ebsco/marc-repair/main/install.sh \
  | bash -s --            # installs to ./marc_repair; add --interpreter pypy for PyPy instead
```

This creates `marc_repair` in whatever directory you ran the command
from. Pass `--dir PATH` to install somewhere else instead (e.g. `--dir
~/marc_repair`).

#### Updating an existing install (no `install.sh`, no `.git`)

`install.sh` is not one of the files it installs, so an installed copy
(e.g. on an EC2 box) has no local `install.sh` and no `.git` directory —
`git pull` doesn't apply. To update, pipe a fresh `install.sh` in from
GitHub via `curl`, every time, and point it at the directory the tool was
originally installed into (the one containing `marc_repair.py`, the venv,
and `.marc_repair_install_version`) with `--dir`:

```bash
# See whether an update is available; changes nothing
curl -fsSL https://raw.githubusercontent.com/marnold-ebsco/marc-repair/main/install.sh   | bash -s -- --dir /path/to/install --check

# Update in place (re-pulls the files at the latest commit on main; the
# existing venv is reused unless the interpreter choice changes)
curl -fsSL https://raw.githubusercontent.com/marnold-ebsco/marc-repair/main/install.sh   | bash -s -- --dir /path/to/install
```

Without `--dir`, `install.sh` installs to `./marc_repair` relative to the
current directory, creating a second copy instead of updating yours. Add
`--ref TAG_OR_BRANCH` to install from something other than `main`.

If `--check` says "No existing install found at ..." for a directory you
know already has the tool, that directory has no `.marc_repair_install_version`
file (it was copied or set up by hand, not by `install.sh`). `--check`
changes nothing, so it can only report this. Run the update once without
`--check`: it overwrites the installed files (`marc_repair.py`,
`pyproject.toml`, `requirements.txt`, the tag files, `README.md`, `docs/`)
with the latest versions — back up any local edits first — and writes the
version file, so later `--check` runs work normally.

If you do have a local `install.sh` (e.g. you cloned the repo), `./install.sh
--dir /path/to/install [--check]` works the same way.

Run `install.sh --help` for all options.

### CPython (standard, recommended for most use)

Ubuntu 24.04 ships Python 3.12 by default; on an older/different system,
install a 3.12+ interpreter first (e.g. via the
[deadsnakes PPA](https://github.com/deadsnakes)) before continuing.

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip
python3 --version   # confirm 3.12 or higher

python3 -m venv venv
./venv/bin/pip install .
```

This installs `pymarc` (used for `--transcode-marc8`'s MARC-8/ANSEL ->
UTF-8 conversion, deferring to its LC-authoritative tables rather than
reimplementing them from scratch) — everything else is pure Python /
stdlib. Run the tool against this venv's interpreter:

```bash
./venv/bin/python marc_repair.py bad_length_bib.mrc
```

For a bare `marc_repair` command instead (no venv activation, no
`python`/`.py` to type), use [Quick install](#quick-install-no-full-clone)'s
`install.sh` — it sets up the venv the same way *and* writes that
wrapper for you (deliberately not something `pip install .` does on its
own: see `pyproject.toml`'s comment on why).

### PyPy (optional, faster on large files)

See [Performance](#performance) above — PyPy runs this tool's exact,
unmodified code roughly 1.4-1.7x faster with identical output, at the
cost of maintaining a second interpreter/venv alongside CPython. It's
worth setting up if you regularly repair very large files; skip it
otherwise.

```bash
sudo apt update
sudo apt install -y pypy3 pypy3-venv
pypy3 --version

pypy3 -m venv pypy_venv
./pypy_venv/bin/pip install .
```

Then run the tool exactly the same way, just pointing at the PyPy venv's
interpreter instead:

```bash
./pypy_venv/bin/python marc_repair.py bad_length_bib.mrc
```

### CPython vs. PyPy: which to use

| | CPython | PyPy |
|---|---|---|
| Speed on large files | Baseline | ~1.4-1.7x faster (see [Performance](#performance)); the larger the file, the bigger the win |
| Startup/small-job overhead | Minimal — negligible interpreter startup cost | JIT warm-up adds fixed overhead per run; for a single record or a small file, that overhead can outweigh the eventual speedup |
| Ecosystem/tooling compatibility | Guaranteed — this is the reference implementation every package targets | Generally solid for pure-Python code like this tool, but any *future* dependency isn't guaranteed to have PyPy-compatible (or C-extension-free) wheels |
| Matches project convention | Yes — this project targets Python 3.12+ | No — the Ubuntu-packaged `pypy3` used here implements the Python 3.9 language level |
| Maintenance | One interpreter/venv | A second interpreter/venv to install and keep in sync alongside CPython |
| Verified correctness | N/A (reference behavior) | Confirmed byte-identical output/logs and all 225 tests passing vs. CPython on real files (see [Performance](#performance)) |

**Rule of thumb:** use CPython by default; reach for PyPy only for large,
repeated, or time-sensitive batch runs (e.g. a multi-gigabyte production
export) where the speedup is worth maintaining a second venv.

### Keeping interpreters and dependencies up to date

Both interpreters come from `apt`, so `sudo apt update && sudo apt
upgrade` picks up new patch releases of whichever `python3`/`pypy3`
package the system currently has installed. A newer *major* version
(e.g. Python 3.13, or a `pypy3` build tracking a newer CPython language
level) generally isn't offered by `apt` until the next Ubuntu release,
so check `python3 --version` / `pypy3 --version` after upgrading — if
you need a version ahead of what `apt` offers, that's a deadsnakes-PPA
(CPython) or a fresh download from [pypy.org](https://www.pypy.org/download.html)
(PyPy) rather than an in-place `apt` upgrade. Either way, a venv tracks
whichever interpreter it was created with, so after installing a new
interpreter version, re-create the venv rather than expecting the existing
one to pick it up. For an `install.sh` install, run
`./install.sh --dir <install dir> --recreate-venv` (marc_repair detects a
stale venv and prints this command); for a git checkout, use
`python3 -m venv venv` / `pypy3 -m venv pypy_venv`.

For dependencies (currently just `pymarc`, declared in `pyproject.toml`,
plus `pytest`/`flake8` for development), re-run the same install command
to pick up newer versions — `pip` always installs the latest release
satisfying the version constraint unless pinned tighter:

```bash
./venv/bin/pip install --upgrade .
./pypy_venv/bin/pip install --upgrade .   # if using PyPy
```

After upgrading either an interpreter or a dependency, re-run the test
suite (see [Testing](#testing) below) before trusting the result on
real data — this is exactly the kind of change the PyPy comparison in
[Performance](#performance) was verified against (byte-identical
output, all 225 tests passing), and the same verification should be
repeated whenever a version changes.

## Usage

```bash
# Fix a file with a corrupted leader/directory. Output defaults to
# INPUT_repaired.mrc next to the input.
marc_repair bad_length_bib.mrc

# Pick the output path explicitly and also dump a human-readable .mrk
# version for review.
marc_repair bad_length_bib.mrc -o out.mrc --mrk out.mrk

# Just count the records in a file and exit -- no parsing/repair, no
# output file, as fast as possible (counts raw record-terminator bytes
# in big binary chunks; a 91 MB/48,017-record file counts in ~0.3s).
marc_repair huge_export.mrc --count

# A record missing 245 gets its title backfilled from 130/240/246/242/
# 222 or a linked 880 if any of those exist, else a placeholder (245: 00
# $aNo title); a record missing 008 gets a fixed generic default. Either
# way it's logged. Supply real content per-record instead with
# --ensure-field (which takes priority over the placeholder); each spec
# is TAG:INDICATORS:CODE=VALUE, or TAG:CONTENT for a control field.
marc_repair bad_missing245_bib.mrc --ensure-field "245:00:a=Real title"
marc_repair bad_bib.mrc \
    --ensure-field "008:780615s19uu    xx a                    d"

# Some fields require a non-empty $a to mean anything (e.g. 650 with no $a
# is just a bare subject subdivision, not a subject) -- by default such
# fields are removed and logged (see required_a_tags.txt, editable --
# see its header comment for exceptions like 505). A subfield code that
# isn't a lowercase letter or digit (unconditional -- no way to leave one
# in place, see below), a data field with 0 or 1 indicator characters
# instead of 2, and a field with no non-empty subfields at all are also
# fixed by default. All of the above run automatically -- nothing extra
# to pass:
marc_repair bad_bib_mandatoryfields.mrc

# Turn most of the above off if you'd rather see them flagged (or left
# alone) instead of fixed -- invalid subfield codes have no --no- switch,
# since there's no safe way to guess what an unusable code should have
# been:
marc_repair bad_bib.mrc \
    --no-strip-missing-required-a \
    --no-fix-bad-indicators \
    --no-strip-empty-fields

# A record legitimately declares legacy MARC-8/ANSEL encoding. Convert it
# to UTF-8 and flip the leader byte accordingly. Requires pymarc.
marc_repair bad_bib_badescape.mrc --transcode-marc8

# Repair text that lost ALL its delimiters (Mode 2), and supply an
# override for a field the automatic solver flagged as ambiguous.
marc_repair pasted_records.txt --overrides overrides.json

# A file too large to comfortably hold in memory as a single string (many
# millions of records) -- streamed automatically, no flag needed.
marc_repair huge_export.mrc
```

Run `marc_repair --help` for the full flag reference — the
module docstring at the top of `marc_repair.py` has the same content plus
more detail on each mode.

### Overrides file (Mode 2 only)

If a record falls back to Mode 2 and a field's subfield split is
genuinely ambiguous, it's reported `UNRESOLVED` on stderr with the tag and
raw text still needing a split. Supply the correct split via a JSON file:

```json
{
  "<record_index>": {
    "<field_index>": {"indicators": "  ", "subfields": [["a", "..."], ["b", "..."]]}
  }
}
```

Both indices are 0-based, in the order records/fields appear. Run once
without `--overrides` first, then fill this in from the stderr output and
re-run with `--overrides overrides.json`.

## Switching checks on and off

Every repair or check is one setting with two spellings, `--NAME` and `--no-NAME` (e.g. `--fix-mojibake` /
`--no-fix-mojibake`); the full list, defaults and log categories are in the Switches section of
`docs/REPAIR_CATEGORIES.md`. A command-line switch beats a profile, so it can undo a profile's choice. Old
`--no-*` spellings still work. `--group-NAME` / `--no-group-NAME` sets a related set at once (for example
`--no-group-marc8-encoding`); a switch given individually wins over its group, in either order.

The log's run header records what was changed, so a missing section is never a mystery:
`Switches: --no-group-detect-only, --no-fix-bad-indicators (profile)` (or `Switches: all defaults`),
followed by `Checks switched off (no section in this log): ...` naming the log categories whose check
did not run. A switch that came from a profile is marked `(profile)`.

## Using profiles

`marc_repair` has about 60 switches, and different shops want different
combinations (a cautious "flag, don't fix" run, a Sierra migration, a
fix-everything run). A **profile** is a named, saved set of switches, so you
choose a philosophy once instead of retyping it on every run.

### What a profile is

A profile is a small JSON file. Its keys are the long option names without the
dashes, using the *positive* meaning — so `--no-fix-mojibake` is
`"fix_mojibake": false`:

```json
{
  "name": "sierra",
  "description": "Sierra-sourced bibs: require a 907 $a identifier and retag 999 to 945",
  "options": {
    "source_system": "sierra",
    "remap_999_to_945": true
  }
}
```

- Only list what differs from the built-in defaults; anything omitted keeps its
  default (including any default that changes in a later version).
- Booleans are `true`/`false`; repeatable switches (`--log-full`,
  `--ensure-field`) are lists; `--sample-limit` is a number; the rest are strings.
- Per-run options are never stored in a profile: the input file, `-o/--out`,
  `--log`, `--mrk`, `--overrides`, `--sample-problems`, `--sample-log`, `--count`.
- A typo in an option name, or a value of the wrong type, is an error that names
  the problem, not something silently ignored.

### Where profiles live and which one runs

Profiles are the `*.json` files in the **profile directory**: `profiles/` next
to `marc_repair.py`, or the directory given with `--profile-dir DIR` (if `DIR`
isn't a readable directory you get a warning and the default is used).

| Profiles found | What happens |
|---|---|
| none | runs exactly as before — built-in defaults |
| one | used automatically; the run prints `Using profile: NAME (path)` and continues |
| several | a numbered menu is shown (each name with its description); `0` picks none |

Related switches: `--profile NAME|PATH` skips the menu (NAME matches a profile's
name or file name; PATH is any profile file), `--no-profile` ignores profiles,
and `--list-profiles` lists what was found and exits. With several profiles and
no terminal (cron, piped input, or `nohup ... &`, which detaches stdin), the run
stops with an error instead of guessing — pass `--profile NAME` or
`--no-profile`. From a terminal (including `screen`/`tmux`) it never errors; you
get the menu. `--count` and `--sample-log` never
load a profile.

**Precedence:** built-in defaults, then the profile, then switches on the
command line — so an explicit switch always wins (`--profile sierra
--sample-limit 5`). A repeatable switch such as `--log-full` *adds* to the
profile's list rather than replacing it.

### Profiles and `--split-bib-holdings`

A profile that sets `split_bib_holdings` splits the file and repairs both
halves in one run. The bib half runs with the same profile and switches as the
run itself (its output and log names are derived from the bib file, so `-o` and
`--log` are not shared). The holdings half honours the holdings-relevant subset
(`fix_missing_852c`, `allow_single_digit_852b`, `allow_oversized_sentinel`,
`trim_oversized_record`, `log_full`, `log_zero`). So a `mark-wms`-style profile
can carry your bib preferences too; there is no need to run a bib profile
afterwards.

### Creating a profile

Use the separate `marc_repair_profile.py` script. It reads the same option
list as `marc_repair`, so it can't drift out of date. Profiles are written to
the profile directory (`--profile-dir` to choose another); an existing profile
is only overwritten after you confirm, or with `--force`.

```bash
# Interactive: walks through every option the profile can hold, showing its
# help text. Enter keeps the default, q finishes early, then it asks for a
# one-line description.
python marc_repair_profile.py init cautious

# From switches: stores whatever you pass that differs from the defaults.
python marc_repair_profile.py save sierra --description "Sierra bibs" \
    --source-system sierra --remap-999-to-945
```

### Example profiles

`profiles/examples/` ships three ready-made profiles. They are *not* active
where they are, so they don't change anything until you copy the ones you want
up into `profiles/` (or point `--profile-dir` at the examples):

| Profile | Intent |
|---|---|
| `conservative` | structural repairs only; turns off the recoding and removal of content |
| `full` | every default repair plus the optional checks, zero-count log headers, and `--guarantee-importable` |
| `sierra` | Sierra-sourced bibs: `--source-system sierra`, `--remap-999-to-945` |

```bash
cp profiles/examples/conservative.json profiles/
marc_repair export.mrc          # one profile -> used automatically
marc_repair --list-profiles
```

## Files

| File | Purpose |
|---|---|
| `marc_repair.py` | The tool's entry point (run this); re-exports the four modules below |
| `marc_repair_lib/` (`common.py`, `qa.py`, `core.py`, `marc8.py`, `patching.py`, `report.py`, `cli.py`) | The implementation package, layered in that order (constants and types, QA checks and identifier helpers, detection/reconstruction/streaming/assembly, MARC-8 repair and transcoding, required-field patching, log writing and progress reporting, holdings repair/profiles/CLI). Must sit beside `marc_repair.py` |
| `split_merged_checkins.py` | Standalone tool for Sierra check-in exports where the bib and the holdings record are merged into one record: writes a holdings file and a bib file (`split_merged_checkins INPUT.mrc --existing-bibs BIBS.mrc`; the field routing is in its docstring). `install.sh` installs it as `split_merged_checkins` |
| `marc_repair_profile.py` | Creates run profiles (`init` wizard, `save` from switches); see [Using profiles](#using-profiles) |
| `profiles/` | Profile directory searched by `marc_repair`; `profiles/examples/` holds sample profiles (inactive until copied up) |
| `pyproject.toml` | Packaging metadata — `pip install .` installs the `pymarc` dependency (deliberately no console-script entry point; see its comment, and `install.sh`'s wrapper, for why) |
| `required_a_tags.txt` | Editable tag list for `--strip-missing-required-a` — deliberately external, since which fields truly require `$a` is a cataloging-practice judgment call, not something to hardcode |
| `non_repeatable_tags.txt` | Editable tag list for `--strip-duplicate-non-repeatable-fields` — deliberately conservative (only tags whose Not-Repeatable status is well-established); extend it if you find more in your own data |
| `standard_marc_fields.txt` | Editable list of accepted (`[standard]`) and obsolete (`[obsolete]`) bibliographic field tags, drawn from [LC's ECBD list](https://www.loc.gov/marc/bibliographic/ecbdlist.html) plus accepted local fields (019, 029, 049, 069, 090, 092, 096, 099, 590, 599, 690, 799, plus the obsolete-but-accepted 265 and 440; a `[wms]` section adds OCLC WMS's local tags for `--source-system wms`, and a `[sirsi]` section adds 596 (library ownership) plus the local 598, 914, 926, 938, 948, 949, 970 and 999, for `--source-system sirsi`). Any other tag is reported by the default-on, report-only `non_standard_marc_fields` check (not in the main log; every occurrence is written to a separate `<log>_non_standard_fields.txt` report; 9XX never reported; obsolete and suspicious tags get an orange label, e.g. `Obsolete tag, consider moving to 020 $c.` or `Should this be 041 (language codes)?`, from the hand-edited `[hints]` section and a few content checks; disable with `--no-check-non-standard-fields`). Regenerate with `tools/build_standard_marc_fields.py` |
| `instance_mapped_marc_fields.txt` | The bib tags FOLIO's default MARC-bib-to-instance mapping rules map to the instance record (generated from `marc_bib_rules.json` in folio-org/mod-source-record-manager by `tools/build_instance_mapped_marc_fields.py`, or from your own tenant's rules export; tag level only). Any other tag (00X and 9XX excepted, and the tags in the file's editable `[ignored]` section, 010-199, 300-399, 700-729, 731-739, 741-789 and 800-889 by default) is listed with its counts, local-use ranges 59x, 69x and 79x starred, by the default-on, information-only `unmapped_marc_fields` check: these fields stay on the MARC record but do not show in the instance record and are not searchable in Locate. Disable with `--no-check-unmapped-fields`; point at another list with `--instance-mapped-fields-file` |
| `requirements.txt` | `pymarc`, for installs that skip `pyproject.toml` (e.g. `pip install -r requirements.txt`) |
| `tests/test_marc_repair_core.py` | pytest suite — parsing/assembly, splitting, logging, and other tests not specific to bib or holdings content |
| `tests/test_marc_repair_bib.py` | pytest suite — bib-only repair categories |
| `tests/test_marc_repair_holdings.py` | pytest suite — holdings-only repair categories |
| `tests/fixtures/` | Real (anonymized) MARC extracts exercising each defect class |
| `tools/generate_repair_categories_doc.py` | Source of truth for `docs/REPAIR_CATEGORIES.md` — edit the row data here and re-run it, not the markdown file directly |
| `tools/find_probable_ebooks.py` | Standalone helper (needs `pymarc`): `python tools/find_probable_ebooks.py <in.mrc> <out.tsv>` lists records that are probably ebooks -- language material with an 856 `$u` plus an online/electronic indicator (008/23, 006, 007) -- as a tab-separated file with the evidence. Read-only; not part of the repair pipeline |

## Testing

```bash
python3 -m venv venv
./venv/bin/pip install . pytest flake8
./venv/bin/python -m pytest tests/ -v
./venv/bin/python -m flake8 --max-line-length=100 marc_repair.py
```
