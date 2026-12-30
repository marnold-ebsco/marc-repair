"""Reporting for marc_repair: the log file (category tables, descriptions, run timing,
`write_log`) and the progress reporter. Imports the modules before it."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import textwrap
import time
from datetime import datetime, timezone

from .common import (
    RECORD_LABEL_LEGEND,
    LogEntry,
    display_record_id,
    progress_bar,
    record_label,
)
from .patching import (
    DEFAULT_852_LOCATION_CONTENT,
    NON_STANDARD_FIELD_CATEGORY,
)


def _format_duration(seconds: float) -> str:
    seconds = max(0, int(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h{m:02d}m"
    if m:
        return f"{m}m{s:02d}s"
    return f"{s}s"


#: There is no plain "FIXED" section -- every category that's ever
#: logged with fixed=True is explicitly placed in one of the two
#: sections below (or DUPLICATE RECORDS), so a reader never has to
#: wonder which bucket a given fix landed in.
#:
#: FIXED/REQUIRES ATTENTION: auto-fixed AND data was (or may have been)
#: removed or discarded -- a field, subfield or other content -- so it is
#: worth a second look even though the record is now loadable. A fix that
#: loses nothing belongs in INFORMATIONAL, or in NEEDS REVIEW when the tool
#: had to insert or guess a value. Sits right below NOT
#: FIXED: not as urgent as something left broken, but more urgent
#: than a routine fix.
_FIXED_REQUIRES_ATTENTION = {
    "dropped_dangling_marc8_accent",
    "removed_non_repeatable_duplicate",
    "removed_invalid_subfield",
    "truncated_oversized_field",
    "trimmed_oversized_record",
    "removed_existing_002",
    "field_removed_because_missing_a",
    "removed_non_holdings_008",
    "removed_7xx_missing_a",
    "removed_1xx_without_name",
    "removed_bad_call_number",
    "removed_extra_852_b",
    "holdings_852_duplicate_nr_subfield",
    "incomplete_852",
    "holdings_852_b_suspect_content",
    "removed_untranscodable_subfield",
    "unfixed_non_numeric_tag",
    "truncated_008",
    "merged_duplicate_040_dropped_data",
    "moved_duplicate_dropped_subfield",
}


#: INFORMATIONAL, at the very bottom: a fix applied via a fixed
#: default/constant or a systematic, file-wide transformation rather
#: than judgment applied to that record's own content (a placeholder
#: 008/245, a leader byte reset to a default code, $9 promoted to $0,
#: a misplaced subfield code corrected, the leader's entry-map constant
#: restored, an unparseable tag renamed to an unused 9XX slot,
#: typographic punctuation flattened, a record transcoded MARC-8 ->
#: UTF-8, double-encoded UTF-8 corrected, 999 remapped to 945, an
#: oversized record's leader sentinel applied, short indicators padded
#: with spaces) -- or a detect-only finding not urgent enough for NOT
#: FIXED.
_INFORMATIONAL = {
    "deleted_record",
    "merged_note_only_852",
    "removed_subfield_9_authority_id",
    "added_002_from_001",
    "item_carrier_records",
    "padded_indicators",
    "recoded_852_b_to_i",
    "removed_empty_852_subfield",
    "split_holdings_multiple_852",
    "deduped_010_lccn",
    "added_field",
    "recoded_6xx_b_to_a",
    "recoded_title_only_7xx_to_730",
    "added_default_008",
    "holdings_multiple_004",
    "removed_null_identifier",
    "missing_call_number",
    "leader_byte_defaulted",
    "leader_entry_map_fixed",
    "normalized_subfield_9_to_0",
    "fixed_misplaced_subfield_code",
    "invalid_tag",
    "normalized_smart_characters",
    "stripped_control_chars",
    "relabelled_utf8_record",
    "transcoded_marc8",
    "dangling_880_link",
    "invalid_isbn_issn_checksum",
    "fixed_mojibake",
    "remapped_999_to_945",
    "moved_999_to_949",
    "fixed_language_code_case",
    "split_041_language_codes",
    "oversized_sentinel_fixed",
    "fixed_marc8_diacritic",
    "fixed_marc8_b2_umlaut",
    "restored_marc8_marker_accent",
    "fixed_misread_marc8_accent",
    "removed_010_whitespace_a",
    "removed_identifier_whitespace_a",
    "removed_035_whitespace_a",
    "removed_unusable_1xx_a",
    "removed_whitespace_only_subfield",
    "punctuation_only_subfield",
    "fixed_008_length",
    "collapsed_oversized_field_escapes",
    "holdings_leader_byte_defaulted",
}


#: FLAGGED, NOT CHANGED: a detect-only finding that suggests the record
#: is wrong. The tool changed nothing, so the problem is still in the data
#: that gets loaded, and every one is listed in full (never just
#: header+count). Sorts below NEEDS REVIEW: a guessed fix changed the
#: record, these did not. Low-priority detect-only findings (off by
#: default, or file-wide observations) stay in INFORMATIONAL.
_FLAGGED_NOT_CHANGED = {
    "area_code_in_041",
    "invalid_041_language_code",
    "invalid_008_language_code",
    "doubled_proxy_url",
    "invalid_indicator_value",
    "missing_required_a_flagged",
    "flagged_880_missing_6",
    "suspect_marc8_escape",
    "suspect_hex_encoded_marc8",
    "transcode_marc8_failed",
}


#: NEEDS REVIEW: a fix that inserted or guessed a
#: value (nothing removed), that's always listed in full
#: (never just header+count) because a cataloger would plausibly want
#: to look at each one individually -- unlike the rest of INFORMATIONAL
#: (a fix applied via a fixed default, or a lower-priority detect-only
#: finding not worth a full per-record listing by default). Sits below
#: FIXED/REQUIRES ATTENTION: nothing was actually touched here, so it's
#: less urgent than something the tool changed, but still worth
#: flagging prominently rather than burying at the bottom with
#: everything else.
_NEEDS_REVIEW = {
    "added_default_245",
    "added_245_a_to_existing_245",
    "recovered_untranscodable_subfield",
    "recovered_miscoded_subfield",
    "added_missing_852_location",
    "added_missing_852c",
    "moved_extra_852_c_to_z",
    "invalid_bibliographic_level",
    "reattached_orphaned_field",
    "fixed_misaligned_008",
    "moved_duplicate_to_added_entry",
    "merged_duplicate_040",
    "added_001_from_sirsi_035",
    "holdings_856_missing_u",
    "bib_856_missing_u",
}


#: UNFIXABLE, above even NOT FIXED: a record this tool concluded it
#: genuinely can't repair at all (no consistent directory found by
#: either mode, or a field/base address too large for ISO 2709 to
#: represent) -- see reattach_orphaned_trailing_fields above for the one
#: narrow case that's safely recoverable instead of landing here. Such a
#: record is no longer written into the main output at all: it goes,
#: byte-for-byte unchanged, to a separate "_error" file next to it (see
#: `_error_output_path`), so a badly mangled record can never end up
#: silently mixed into an otherwise-clean load file. Sorted first
#: because it's the one thing a human MUST look at -- everything else
#: in the output is at least loadable as MARC.
_DEDICATED_SECTIONS: dict[str, tuple[int, str]] = {
    "unfixable": (-1, "UNFIXABLE"),
    "record_identifier_required": (-1, "UNFIXABLE"),
    "duplicate_identifier": (2, "DUPLICATE RECORDS"),
    # Report-only checks that never change a record; kept in INFORMATIONAL.
    "non_standard_marc_fields": (5, "INFORMATIONAL"),
    # One summary entry: the list of unmapped tags with counts (see UnmappedFieldTally).
    "unmapped_marc_fields": (5, "INFORMATIONAL"),
}


for _cat in _FIXED_REQUIRES_ATTENTION:
    _DEDICATED_SECTIONS[_cat] = (1, "FIXED/REQUIRES ATTENTION")


for _cat in _FLAGGED_NOT_CHANGED:
    _DEDICATED_SECTIONS[_cat] = (4, "FLAGGED, NOT CHANGED")


for _cat in _NEEDS_REVIEW:
    _DEDICATED_SECTIONS[_cat] = (3, "NEEDS REVIEW")


for _cat in _INFORMATIONAL:
    _DEDICATED_SECTIONS[_cat] = (5, "INFORMATIONAL")


del _cat


def _section_for(entry: LogEntry) -> tuple[int, str]:
    """(sort_order, section_label) for `entry` -- UNFIXABLE, then NOT
    FIXED, then FIXED/REQUIRES ATTENTION, then DUPLICATE RECORDS, then NEEDS REVIEW,
    then FLAGGED, NOT CHANGED, then any other dedicated sections (see `_DEDICATED_SECTIONS`), then
    INFORMATIONAL. There is no plain "FIXED" section -- an unrecognized category logged with fixed=True falls back to
    INFORMATIONAL rather than a generic bucket, so every new fix
    category must be added to `_FIXED_REQUIRES_ATTENTION` or
    `_INFORMATIONAL` above to land somewhere deliberate."""
    dedicated = _DEDICATED_SECTIONS.get(entry.category)
    if dedicated is not None:
        return dedicated
    return (5, "INFORMATIONAL") if entry.fixed else (0, "NOT FIXED")


def _section_for_category(category: str) -> tuple[int, str]:
    """Same as `_section_for`, but for a bare category name with no
    `LogEntry` to hand -- used by `write_log` to print a category's
    header even when this run found zero matching records (so there's
    no entry to look at). Safe to default an unregistered category to
    NOT FIXED without knowing its `fixed` value: `_section_for`'s own
    docstring notes every category ever logged with fixed=True is
    already registered in `_FIXED_REQUIRES_ATTENTION` or
    `_INFORMATIONAL`, so an unregistered category can only ever be a
    detect-only, fixed=False one."""
    dedicated = _DEDICATED_SECTIONS.get(category)
    return dedicated if dedicated is not None else (0, "NOT FIXED")


#: One-line description of what each category check actually does --
#: printed as the second of the four header lines `write_log` writes
#: for every category active in a given run (see `write_log`), so a
#: reader never has to go dig through this file's docstrings to know
#: what e.g. "holdings_852_b_suspect_content" means. Never itself
#: states a DATA LOSS/POSSIBLE DATA LOSS/NO DATA LOSS call -- that's
#: `_CHECK_DATA_LOSS`'s own job, so every category's call line in the
#: log always looks the same regardless of how long its description
#: runs. Keep in sync with docs/REPAIR_CATEGORIES.md (the two aren't
#: generated from a shared source, but should never say something
#: different).
_CHECK_DESCRIPTIONS: dict[str, str] = {
    "unfixable": "Record has no consistent directory in either parsing mode (or a field/base "
    "address too large for ISO 2709 to represent), or (holdings only) could not "
    "be structurally parsed at all, or a split copy's assembled length can't be "
    "represented in ISO 2709's fixed-width leader/directory -- written "
    "unchanged to the _error file instead of the main output. These records "
    "cannot be loaded. By default, also includes a record whose true length "
    "exceeds 99999 bytes (see oversized_sentinel_fixed): spec-valid MARC21, "
    "but known to abort FOLIO Data Import's entire batch with no job log, so "
    "it's diverted here instead of the main output too, unless --allow-"
    "oversized-sentinel is given.",
    "authority_record_not_repaired": "An authority record (leader/06 z). This tool repairs "
    "bibliographic and holdings records only, and the bib repairs would damage it, so it is "
    "written unchanged to its own _authority file instead of the main output. Authority records "
    "are not handled yet.",
    "record_identifier_required": "Bib record has no identifier for its --source-system: "
    "Sierra/iii migrations require a 907 $a (no fallback to 001), any other "
    "system requires a 001. A record without one cannot be loaded -- written "
    "unchanged to the _error file instead of the main output.",
    "diverted_for_review": "A fix that would normally have run was disabled via its own "
    "--no-... flag, and the record it would have applied to was written unchanged to the "
    "_needs_review file instead of the main output, for a human to decide what "
    "to do with it (currently: a record with no 245, with --no-add-default-245 "
    "set).",
    "duplicate_identifier": "The same identifier (usually 001, or 907 $a for Sierra records) is used by "
    "more than one distinct record in this file. (Duplicate 001's may be normal "
    "with records from Symphony.) One entry per identifier, listing each record "
    "in it. With --source-system sirsi, a later record whose fields below 900 "
    "differ from the first's is a true duplicate and gets '-a', '-b', ... "
    "added to its 001 so the file can be loaded -- review, it may need merging. "
    "(Identifiers shared only with item carriers are counted under "
    "item_carrier_records instead.)",
    "item_carrier_records": "--source-system sirsi: Symphony repeats a record to carry item data (999) "
    "too big for one record. These identifiers appear on more than one record, but every "
    "later record's fields below 900 are identical to the first's, so each is an item "
    "carrier, not a true duplicate. Nothing was changed: every 001 is unchanged. Counted "
    "only; the first identifiers are listed.",
    "moved_duplicate_to_added_entry": "A second 100 (another person's name) was recoded as a 700, a second 245 "
    "or 240 was recoded as the added entry it really is (246/730/740, or a "
    "260/250/240/490 when it was a mistagged publication, edition, uniform title "
    "or series), or a near-duplicate was dropped, instead of being removed as a "
    "duplicate of a non-repeatable field. A case that had to drop a subfield the new "
    "field can't carry ($6, $c, ...) is logged as moved_duplicate_dropped_subfield instead.",
    "merged_duplicate_040": "A record had more than one 040 (Cataloging Source, non-repeatable) -- "
    "the later ones were merged into the first (subfields added, a conflicting $a/$c "
    "demoted to $d) instead of being removed. A 040 that was really a 041 (language "
    "codes) was recoded as one. A merge that had to drop something is logged as "
    "merged_duplicate_040_dropped_data instead.",
    "removed_non_repeatable_duplicate": "A non-repeatable field (e.g. 001/005/008) appeared more than once on one "
    "record -- all but one copy removed.",
    "field_removed_because_missing_a": "A holdings heading or caption field lacked a non-empty, "
    "non-punctuation-only $a -- the whole field removed. (Bib 1xx/6xx are only flagged, see "
    "missing_required_a_flagged; a bib 700/710/711/720 is logged as removed_7xx_missing_a.)",
    "removed_non_holdings_008": "A holdings record had more than one 008 and exactly one had a holdings "
    "layout (008/06 receipt status, 008/07 acquisition method) -- the others (a bibliographic 008 "
    "copied in) were removed. Each removed 008 is quoted in full.",
    "removed_unusable_1xx_a": "A 100, 110 or 111 had a $a that FOLIO cannot build a name from (only blank characters, "
    "tab/newline included, or just one . , or \\ left after trimming) and no other name "
    "subfield, which FOLIO rejects the record over. A $a of - or () or a no-break space "
    "loads, so it is left alone. Only that "
    "$a is removed; the rest of the field stays (it then has no $a, which loads, and is "
    "flagged as missing_required_a_flagged). Only seen when --no-remove-1xx-without-name, "
    "which otherwise removes the whole field.",
    "removed_1xx_without_name": "A 100, 110 or 111 had no name text FOLIO can use: the $a was absent, "
    "empty, or only blank characters or punctuation, and no name-bearing subfield (e.g. $d, "
    "$c, $q) was left, only $e, $0, $4 (and $j, $q for a 111). Such a field carries no name, so "
    "the whole field was removed. FOLIO Sunflower drops the empty contributor and loads the "
    "record; FOLIO Trillium rejects the WHOLE record (must not be null "
    "[contributors[0].name]); a blank or punctuation-only $a is rejected by both.",
    "missing_required_a_flagged": "A heading field (1xx, 6xx, a 700/710/711 with another "
    "name subfield, or any other tag in required_a_tags.txt) lacked a non-empty, "
    "non-punctuation-only $a. "
    "FOLIO loads such a record as delivered, so the field is left in place; check the heading.",
    "removed_7xx_missing_a": "A 700, 710, 711 or 720 lacked a usable $a AND had no other "
    "name-bearing subfield (only $e, $0, $4, etc.) -- the whole field removed. One that still "
    "has a name subfield (e.g. $d) loads, so it is only flagged (missing_required_a_flagged).",
    "removed_010_whitespace_a": "A 010 (LCCN) field's $a was present but made up entirely of "
    "blank characters (space, tab, newline; a no-break space is not blank to FOLIO). "
    "Only the $a subfield is removed. Any $b or $z is retained.",
    "removed_035_whitespace_a": "An 035 (system control number) field's $a was present but made "
    "up entirely of whitespace (e.g. a single space). FOLIO loads such a record as delivered, so "
    "this is a quality fix. Only the $a subfield is removed. Any other subfield is retained.",
    "removed_identifier_whitespace_a": "An 019, 020, 022, 024, 028 or 074 field's $a was "
    "present but made up entirely of blank characters (space, tab, newline; a zero-length $a "
    "and a no-break space load), which FOLIO rejects the "
    "whole record over. Only the $a subfield is removed. Any other subfield ($z, $q, ...) is "
    "retained.",
    "removed_whitespace_only_subfield": "A subfield (on any field) was present but made up "
    "entirely of whitespace, so it held no data. Only that subfield is removed; the rest of the "
    "field is retained, or the field is dropped if nothing else was in it.",
    "punctuation_only_subfield": "A subfield (on any field) is made up only of punctuation, no "
    "letters or digits (e.g. \".\" or \"--\"). Reported only, not changed: FOLIO imports it, "
    "and removing it could change the meaning of the field.",
    "deduped_010_lccn": "A record had more than one 010 (LCCN) field, or a single 010 with more "
    "than one $a -- merged into exactly one 010. Every $a on the record is compared with its "
    "whitespace stripped: if they all normalize the same, the stripped value is kept; if two "
    "or more normalize to genuinely different values, the best one is kept as $a (a value "
    "that is a valid LCCN under LC's structure rules, https://www.loc.gov/marc/lccn_structure.html, "
    "always beats one that is not; among valid LCCNs the newest year wins, then the highest "
    "serial) and the others are moved to $z (nothing is lost). NOTE: treating the other LCCNs as "
    "canceled/invalid ($z) is a guess -- it has not been verified that they are invalid, "
    "so each should be checked. Every $z "
    "(Canceled/Invalid LCCN) and $b "
    "(NUCMC control number -- rare, treated the same as $z) from every original 010 is "
    "carried onto the surviving field, de-duplicated -- except a $z matching the surviving "
    "$a, which is dropped as a contradiction.",
    "flagged_880_missing_6": "An 880 (Alternate Graphic Representation) field with no $6 (its only "
    "required subfield: the link to the field it represents), so it is orphaned "
    "from the field it mirrors. Detect-only: the field is kept, because FOLIO "
    "loads the record with it. An 880 without a $a is not flagged.",
    "removed_invalid_subfield": "A subfield code that isn't a lowercase letter or digit -- the subfield "
    "removed.",
    "removed_untranscodable_subfield": "A subfield's MARC-8 content couldn't be transcoded to UTF-8 (genuinely "
    "malformed bytes) -- the subfield removed (and the whole field with it, if "
    "the removed subfield was $a or nothing usable was left); the rest of the "
    "record still transcodes normally.",
    "recovered_untranscodable_subfield": "A subfield ended in a multi-byte MARC-8 character that was cut off. "
    "The readable text was kept and the cut-off character replaced with U+FFFD "
    "(the replacement character); compare against an authoritative source "
    "(e.g. LoC). A cut-off inside text that is already hex-garbled is reported "
    "under suspect_hex_encoded_marc8 instead, with a note, and gets no marker.",
    "removed_bad_call_number": "An 852 $h (call number) that was unusable (e.g. punctuation-only) -- "
    "removed.",
    "removed_extra_852_b": "An 852 had more than one $b (Sublocation) after the first was already "
    "recoded to $i -- the extras removed.",
    "incomplete_852": "One 852 (Location) among several on a holdings record had no $b or $c and was "
    "not a pure $x/$z note field -- dropped rather than becoming its own split record "
    "(any $x/$z notes on it were moved to a location 852).",
    "merged_note_only_852": "An 852 (Location) holding only $x/$z notes, on a record with several "
    "852s, had its notes merged into the nearest preceding 852 that has a location (else the "
    "first one) instead of becoming its own record.",
    "doubled_proxy_url": "A URL subfield (e.g. 856 $u) has a literally duplicated proxy prefix (e.g. "
    "an ezproxy wrapper repeated twice) -- a pre-existing error in the source "
    "record, not something this migration introduced.",
    "non_standard_marc_fields": "A field whose tag isn't in standard_marc_fields.txt "
    "or is listed there as obsolete ([OBSOLETE]). 9XX fields are never reported. Report only -- "
    "nothing is changed or removed. Each tag is listed separately: its first 5 occurrences in "
    "detail, then \"and N more\".",
    "unmapped_marc_fields": "These fields are not mapped to the FOLIO instance record by FOLIO's "
    "default MARC-bib-to-instance mapping (instance_mapped_marc_fields.txt). They will still be "
    "on the MARC records, but will not show up in the instance records. Unmapped fields will not "
    "display on a FOLIO instance record and will not be searchable in Locate. 00X and 9XX "
    "fields are never listed, nor are the tags in the [ignored] section of "
    "instance_mapped_marc_fields.txt (010-199, 300-399, 700-729, 731-739, 741-789 and "
    "800-889 by default). The mapping rules are at "
    "https://github.com/folio-org/mod-source-record-manager/blob/master/"
    "mod-source-record-manager-server/src/main/resources/rules/marc_bib_rules.json . "
    "Report only -- nothing is changed or removed.",
    "suspect_marc8_escape": "A MARC-8 script-switching escape (Hebrew/Arabic/Cyrillic/Greek/CJK) "
    "produces only a single character, welded directly between two ASCII "
    "letters with no word boundary -- almost certainly a miskeyed accented "
    "letter (e.g. ö, é, ñ, ü) already present in the source records, not something this migration "
    "introduced, and not real embedded foreign-script text; never auto-fixed, "
    "since there's no safe way to guess the intended character. One entry per "
    "affected subfield, naming its $6 link and the record's title; each lost "
    "character shows as [?].",
    "suspect_hex_encoded_marc8": 'A field (most often an 880, but any field can be hit, '
    'e.g. a 520) contains one or more "{xxxxxx}" runs '
    "-- 6 ASCII hex-digit characters wrapped in literal curly braces -- "
    "consistent with real MARC-8 content that got hex-encoded and brace-wrapped "
    "(sometimes twice) in the source records, before this tool ever saw them; "
    "never auto-fixed, since the decode is boundary-sensitive and there's no "
    "safe way to guarantee exact byte alignment automatically. Each finding "
    "says whether its decoded preview looks recovered or shows POSSIBLE DATA "
    "LOSS (doesn't decode to valid MARC-8/text; may be truncated or "
    "boundary-shifted). A recovered preview's byte alignment is not "
    "guaranteed, hence \"compare against an authoritative source (e.g. LoC)\". "
    "One entry per damaged subfield, naming its $6 link (880s only) and the record's title. "
    "A subfield that also ends in a cut-off character is noted here, not listed "
    "twice. Detect-only, though, "
    "so this tool never makes it worse: it's reporting damage that already "
    "happened upstream, before the file ever reached this tool.",
    "holdings_852_b_suspect_content": "An 852 $b (Sublocation) looks like data from a prior system migration that "
    "landed in the wrong subfield (not something introduced by this tool) -- "
    "purely numeric, or containing flattened subfield-delimiter markers -- and "
    "is replaced wholesale with "
    f"{DEFAULT_852_LOCATION_CONTENT!r}.",
    "holdings_853_missing_8": "An 853 (Captions and Pattern) field has no $8 (Field link and sequence "
    "number) -- the 863/864/865 enumeration fields that should reference it "
    "can't be linked.",
    "holdings_856_missing_u": "An 856 (Electronic Location and Access) field has no $u (URI) -- the field "
    "exists but has no actual link. Check to see if the link is in an incorrect subfield. "
    "Where the URL is unambiguous (a lost 'u' code, or a bare http(s) URL alone in one subfield) "
    "it is recoded to $u; the action taken is in parentheses.",
    "bib_856_missing_u": "A bib record's 856 (Electronic Location and Access) field has no $u (URI) -- "
    "the field exists but has no actual link. Check to see if the link is in an incorrect subfield. "
    "Where the URL is unambiguous (a lost 'u' code, or a bare http(s) URL alone in $a/$z) it is "
    "recoded to $u; the action taken is in parentheses.",
    "split_holdings_multiple_852": "A holdings record had more than one usable 852 (Location) -- split into "
    'one record per 852, with "-2", "-3", etc. appended to each additional '
    "copy's 001.",
    "unfixed_non_numeric_tag": "A field's tag isn't 3 numeric digits -- normally auto-renamed to an unused "
    "9XX slot (see invalid_tag); this fires only when that never happens. Named "
    "'unfixed' because neither path that lands here actually gives the tag a "
    "valid replacement: --no-fix-invalid-tags skips the rename attempt "
    "entirely, so the invalid tag is left exactly as it was (no loss, but still "
    "won't load in FOLIO); every 9XX slot already taken means there's nowhere "
    "left to rename to, so the whole field is discarded instead of repaired. "
    "This count is 0 unless one of those two conditions actually occurs in this "
    "file.",
    "dangling_880_link": "An 880 (Alternate Graphic Representation) field's $6 linkage doesn't match "
    "any other field's own $6 back-reference.",
    "invalid_isbn_issn_checksum": "An 020/022 $a's check digit doesn't match the rest of the number.",
    "merged_bib_holdings_record": "A holdings record also holds a bib description (245) and "
    "several 008s -- a Sierra bib and its check-in (holdings) record merged into one record. "
    "Run split_merged_checkins on the file to split them into a holdings file and a bib file; "
    "marc_repair offers to do that, then repair both, when run from a terminal.",
    "holdings_escape_sequence": "A holdings record contains a raw ESC (0x1B) byte -- likely an "
    "un-transcoded MARC-8 escape sequence (MARC-8-to-UTF-8 conversion was not "
    "applied: switched off, failed, or the record already declares UTF-8).",
    "transcode_marc8_failed": "MARC-8-to-UTF-8 transcoding failed for this record's content -- left as "
    "MARC-8, error recorded.",
    "added_001_from_sirsi_035": "--source-system sirsi: the record had no 001, so one was built from, in "
    "order, its first 035 $a containing 'Sirsi' (any casing; label and spaces removed), its first "
    "914 $a, an OCLC number or other 035 $a, or, as a last resort, a 'sirsi-' hash of its own "
    "title/author/imprint data. The source field is left in place; each entry says which was "
    "used. Check that the value is the Sirsi record number, especially for the fallbacks.",
    "added_002_from_001": "For Data Engineers: there were Sierra-like 001s which necessitated "
    "switching to using the 002. In the task definition use \"ilsFlavour\": \"custom\" and add "
    "\"customBibIdField\": \"002\" to the task. (--source-system sirsi: every record got a 002 "
    "copied from its 001; where the 001 is b, c, i, o or v plus 8 digits the letter was stripped, "
    "since the transform/load would otherwise drop the last digit.)",
    "removed_existing_002": "--source-system sirsi: the record already had a 002 with a different "
    "value; it was removed and replaced by the 002 copied from the 001.",
    "added_default_008": "Record had no 008 -- a fixed generic placeholder was inserted (a blank "
    "32-byte one for a holdings record; with --add-008-date-from-773, a bib record's date is "
    "taken from its 773 $d when that gives exactly one year).",
    "added_default_245": 'Record had no 245 field -- a title was taken from another field, '
    'or a placeholder '
    '($a "No title") was inserted.',
    "added_245_a_to_existing_245": "A 245 existed but had no usable $a (absent, empty or only "
    "whitespace) -- quality fix, FOLIO loads such a record as is. A $a was taken from another "
    'title field when one exists, otherwise a placeholder ($a "No title") was inserted.',
    "moved_extra_852_c_to_z": "852 (Location) had more than one $c (Shelving location) -- only the first "
    "is read as the location, so each later $c was moved to a $z (Public note) rather than "
    "lost. The tool is guessing it is a note; check each (listed per record).",
    "added_missing_852c": "852 (Location) had no $c (Shelving location) -- a placeholder was inserted "
    "(disable with --no-fix-missing-852c) -- only fills a gap that was already "
    "empty; never overwrites an existing $c. Only runs for a record identified "
    "as OCLC WMS-sourced (see _is_wms_holdings_record), since $c is only that "
    "system's live location subfield. Where this file's own records with a $c "
    "show a consistent location for records like this one (same 852 $b, 007 type, "
    "serial-ness and call-number presence), the line adds '(perhaps should be "
    "<location>)' -- a suggestion only, never written.",
    "normalized_subfield_9_to_0": "DEPRECATED (off by default; --normalize-subfield-9 turns it on): a $9 "
    "subfield was rewritten to $0 (MARC21's standard authority-control-number code). Replaced by "
    "removed_subfield_9_authority_id.",
    "removed_subfield_9_authority_id": "A $9 was removed from a field where FOLIO expects an authority "
    "ID (1XX, 240, 246, 247, 6XX, 7XX, 8XX). FOLIO requires a UUID there and generates its own when a "
    "heading is linked, so any $9 arriving in these fields is either a local key from the old system "
    "or a stale UUID that points at no authority. FOLIO would not keep that value anyway: it discards "
    "it on load, or in some fields (a 246, for example) rejects the whole record over it. Removing "
    "it first loses nothing FOLIO would have kept. A $9 in any other field is left alone.",
    "normalized_smart_characters": 'Typographic ("smart") quotes/dashes were flattened to their plain-ASCII '
    "equivalents.",
    "stripped_control_chars": "Stray NUL (0x00) and ESC (0x1b) control characters were removed from "
    "subfield text; they are not valid in UTF-8 and can make a record fail to load.",
    "relabelled_utf8_record": "The leader said MARC-8 but every non-ASCII byte in the record is valid "
    "UTF-8, so it was read as UTF-8 (converting it as MARC-8 would have turned e.g. an e-acute into "
    "other characters) and the leader was set to UTF-8. Also used when a MARC-8 record (escape "
    "sequences in some fields) has other subfields that are valid UTF-8: those subfields were read "
    "as UTF-8 and the rest as MARC-8.",
    "dropped_dangling_marc8_accent": "A subfield ends in an accent byte with no letter after it. MARC-8 "
    "puts accents before their letter, so the converter dropped it. If the record is really Latin-1 "
    "that byte was a letter (e.g. e-acute) that is now missing.",
    "transcoded_marc8": "A MARC-8/ANSEL-encoded record was converted to UTF-8 and the leader's "
    "encoding byte flipped to match.",
    "fixed_misplaced_subfield_code": "A space was detected between the subfield delimiter character and the "
    "subfield code. Stray space removed.",
    "removed_null_identifier": "A subfield with no data at all (e.g. a bare $8, or an empty $a), in any "
    "position in the field, was removed.",
    "deleted_record": "Records whose leader byte 05 (record status) is 'd' -- these are deleted "
    "records. Nothing was changed. Should they be removed before processing?",
    "missing_call_number": "An 852 (Location) had no $h (call number) at all -- left untouched; a call "
    "number can legitimately be absent.",
    "leader_byte_defaulted": "A leader byte (record status/type/bib level/encoding level) held a value "
    "outside MARC21's defined set -- reset to a safe default.",
    "holdings_leader_byte_defaulted": "Same as leader_byte_defaulted, using holdings' own valid-value set.",
    "leader_entry_map_fixed": "Leader bytes 20-23 (the entry map) weren't the MARC21-fixed constant "
    '"4500" -- corrected.',
    "invalid_tag": "A non-numeric tag was renamed to an unused 9XX slot (see "
    "unfixed_non_numeric_tag for when this isn't possible).",
    "invalid_indicator_value": "An indicator held a value outside MARC21's defined set for that field.",
    "invalid_bibliographic_level": "Leader byte 7 (bibliographic level) held a value outside MARC21's defined "
    "set -- defaulted to 'm' (Monograph/Item).",
    "fixed_mojibake": 'Double-encoded UTF-8 ("mojibake") was corrected.',
    "fixed_marc8_b2_umlaut": "A German umlaut vowel destroyed by escape junk + byte 0xB2 was filled in "
    'because a word list confirmed the word (e.g. "G_cke" -> "Göcke"). A '
    "lexicon-backed guess, not verified against the source record; on by "
    "default when a lexicon file is found, off with --no-b2-lexicon.",
    "fixed_misread_marc8_accent": "A word held a Latin-1 letter that was really a MARC-8 accent byte "
    "(e.g. \"Jos\" + a-circumflex + \"e\" for Jos\u00e9). Read back as MARC-8 it gives a word this "
    "same file spells correctly at least once, so it was "
    "rewritten. Off with --no-fix-misread-marc8-accents.",
    "restored_marc8_marker_accent": "A word had a letter followed by the superscript-plus marker "
    "(ESC p + ESC s, a lost accent). The same file spells the word correctly with an accent "
    "elsewhere, every correct spelling agrees, and there are enough of them, so the accented "
    "letter was restored. Off with --no-fix-marc8-marker-accents.",
    "fixed_marc8_diacritic": "A MARC-8 diacritic mark was lost to either a bogus script-switching escape "
    'sequence around a confirmed-by-volume payload byte (e.g. "Haure" + '
    '<escape> + "au" -> "Hauréau") or a bare, un-escaped byte standing in for '
    'an Arabic transliteration mark, a French/Occitan cedilla, a Russian "soft '
    'sign", a Polish/Lithuanian ogonek, or a German diaeresis (e.g. "al-h" + '
    '<bare byte> + "ujjah" -> "al-ḥujjah") -- the mark was reapplied to (or '
    "reinserted at) the position it was lost from. Also recovers plain ASCII "
    "punctuation/whitespace trapped inside the escape when it and the escape's "
    'closing sequence got swapped (e.g. "Facolta" + <escape> + " " (trapped) + '
    '<close> + "di lettere" -> "Facoltà di lettere"). See suspect_marc8_escape '
    "for the same defect's unconfirmed payloads, left for a human to review.",
    "area_code_in_041": "A 041 language subfield holds what looks like a MARC geographic area code "
    "(e.g. n-us---, s-cl---), which belongs in 043 $a. Detect-only -- nothing was changed (on by "
    "default; --no-check-041-area-code turns it off). "
    "FOLIO treats only the language codes defined by the Library of Congress "
    "(https://www.loc.gov/marc/languages/language_code.html) as valid; any "
    "other code is invalid.",
    "split_041_language_codes": "A 041 language subfield holding several codes separated by spaces "
    "(\"fre eng\"), or subfield delimiters typed as text (\"eng $a chi $h eng\"), were split into "
    "real repeated subfields, one per code, when every piece is an approved "
    "MARC language code (on by default; --no-split-041-language-codes turns it off). Nothing is lost. "
    "FOLIO treats only the language codes defined by the Library of Congress "
    "(https://www.loc.gov/marc/languages/language_code.html) as valid; any "
    "other code is invalid.",
    "fixed_language_code_case": "A language code differing from an approved MARC code only by case "
    "(ENG, Heb) in 008/35-37 or a 041 language subfield was lowercased, and \"n/a\" was changed "
    "to \"und\" (on by default; "
    "--no-fix-language-code-case turns it off). Nothing is lost. "
    "FOLIO treats only the language codes defined by the Library of Congress "
    "(https://www.loc.gov/marc/languages/language_code.html) as valid; any "
    "other code is invalid.",
    "invalid_041_language_code": "A 041 language subfield ($a $b $d $e $f $g $h $j $k $m $n) holds "
    "something that is not an approved MARC language code (approved_language_codes.txt), or a "
    "length that is not a whole number of 3-letter codes. Several codes run together are checked "
    "3 characters at a time; fields coded in another scheme (indicator 2 = 7 or a $2) are skipped. "
    "Detect-only -- nothing was changed (on by default; --no-check-041-language turns it off). "
    "FOLIO treats only the language codes defined by the Library of Congress "
    "(https://www.loc.gov/marc/languages/language_code.html) as valid; any "
    "other code is invalid.",
    "invalid_008_language_code": "A bibliographic 008's language code (35-37) is not an approved "
    "MARC language code (approved_language_codes.txt; blank and \"|||\" are also valid). Detect-only "
    "-- nothing was changed (on by default; --no-check-008-language turns it off). "
    "FOLIO treats only the language codes defined by the Library of Congress "
    "(https://www.loc.gov/marc/languages/language_code.html) as valid; any "
    "other code is invalid.",
    "fixed_misaligned_008": "A bibliographic 008 had its fixed fields shifted, so the language code "
    "was not at 35-37 and read as junk. Two kinds: (1) the run of blanks at 008/11 was too long or "
    "short -- blanks were removed/added to put the language code back (found by looking for exactly "
    "one approved MARC language code; only blanks are ever discarded; counted, not listed); "
    "(2) 4 extra blanks at 15-18 (where the place code belongs) pushed every later byte 4 "
    "positions right and cut off the last 4 (language, modified record, cataloging source), "
    "leaving only the language's first letter at 39 -- the blanks were removed and the 008 rebuilt: "
    "the language is the first approved code from 041 $a or 040 $b starting with that letter, else "
    "\"|||\"; modified record blank; cataloging source \"|\" (not recoverable); each listed, "
    "check the language. On by default; --no-fix-misaligned-008 turns it off. Runs before the "
    "008 length fix.",
    "moved_999_to_949": "A 999 field (not indicators ff) was retagged to 949 (on by default; "
    "--no-move-999-to-949 turns it off). FOLIO reserves 999 with indicators ff for its own record "
    "identifiers ($i/$s), so a source system's own 999 (e.g. Sirsi/Sierra item data) "
    "conflicts with it and Data Import rejects the record; a real 999 ff is never touched.",
    "remapped_999_to_945": 'A 999 field was retagged to 945 (indicators forced to "ff") -- only with '
    "--remap-999-to-945.",
    "trimmed_oversized_record": "A record was over 99999 bytes (the most ISO 2709's leader can "
    "declare) -- whole fields were removed, largest first, until it fit: 9xx "
    "(never a 999 with indicators ff), then 5xx with their linked 880s, then "
    "6xx with theirs. The log lists every removed field. If that still would not "
    "fit, nothing is removed and the record is diverted as unfixable. Disable "
    "with --no-trim-oversized-record.",
    "oversized_sentinel_fixed": "A record's true length exceeds ISO 2709's 5-digit field -- leader declares "
    "the documented 99999 sentinel instead (nothing lost; the real end is still "
    "found from the record terminator). Only happens with --allow-oversized-"
    "sentinel -- by default, a record like this is diverted to the _error file "
    "and logged as unfixable instead (see --allow-oversized-sentinel's own help).",
    "padded_indicators": "A data field had 0 or 1 indicator characters instead of 2 -- padded with "
    "spaces.",
    "holdings_missing_004": "Holdings record has no 004 (link to its bib record) at all.",
    "holdings_multiple_004": "Holdings record has more than one 004 -- not necessarily wrong (can "
    "legitimately link to more than one bib record). The first is kept here; each "
    "additional one becomes its own duplicate holdings record in a separate "
    "_additional004s file.",
    "holdings_852_duplicate_nr_subfield": "852 (Location) had a Not-Repeatable subfield (e.g. $h) more than once -- "
    "every occurrence after the first removed.",
    "fixed_008_length": "008 was shorter than 40 characters (32 for a holdings record) -- padded "
    "with spaces to fit. Nothing was lost.",
    "truncated_008": "008 was longer than 40 characters (32 for a holdings record) -- the trailing "
    "bytes past that length were discarded (the original content is in each entry).",
    "merged_duplicate_040_dropped_data": "A second (or later) 040 was merged into the first, but part of it "
    "could not be kept: a subfield with no place in the merged 040, or an 040 that held a "
    "call number or ISBN, was dropped (listed per entry).",
    "moved_duplicate_dropped_subfield": "A second (or later) 100, 240 or 245 was recoded as an added entry, "
    "but a subfield the new field cannot carry ($6, $c, $k, ...) was dropped (listed per "
    "entry).",
    "added_field": "A field required via --ensure-field was missing entirely -- inserted with "
    "the given content.",
    "added_missing_852_location": "852 (Location) had no usable $b or $c (FOLIO reads the location "
    "only from those) -- a placeholder was inserted so the field means something.",
    "reattached_orphaned_field": "A field that had drifted outside its record's own boundaries was "
    "reattached to the record it actually belongs to.",
    "removed_empty_852_subfield": "An 852 (Location) subfield (other than $h) was present but held no data -- "
    "removed.",
    "recoded_title_only_7xx_to_730": "A 700/710/711 had a $t (title) but no name in $a -- recoded as a 730 "
    "(Added Entry--Uniform Title), with the $t moved to $a, rather than "
    "removed.",
    "recovered_miscoded_subfield": "A subfield had an invalid or missing code, or a heading had no $a. Rather than "
    "discard the content, the code was corrected by the first rule that fits: an "
    "uppercase code is lowercased; a doubled $ is collapsed; a \"|\" in the text that "
    "became a delimiter (De + G Press) is put back (De|G Press); a code lost in front of the "
    "text is guessed from the tag and position; a 999 volume is appended to the call "
    "number ($a); a 130/240 $t, or the one text subfield of a 650/651/655, becomes $a. "
    "Each fix is a guess -- check them. What no rule fits is still removed (see "
    "removed_invalid_subfield, field_removed_because_missing_a).",
    "recoded_6xx_b_to_a": "A 650/651/655 had no $a but started with a $b -- recoded so the $b is the "
    "$a (the heading term was just mis-coded) rather than removing the field.",
    "recoded_852_b_to_i": "852 had a second $b positioned after $h -- recoded to $i (it's the "
    "cutter/copy number that goes with $h, just miscoded).",
    "truncated_oversized_field": "A field's real, delimiter-bounded content is longer than 9999 bytes -- too "
    "long for ISO 2709's 4-digit directory length field to ever declare, so the "
    "source record's own directory entry for it was already a lie. Collapsing "
    "redundant MARC-8 escapes (see collapsed_oversized_field_escapes) did not "
    "make it fit, so the field was cut at the last `--` or subfield boundary "
    "that fits; the rest of the record, including everything after it, still "
    "recovers.",
    "collapsed_oversized_field_escapes": "A field's real content was longer than 9999 bytes (see "
    "truncated_oversized_field) but fit once redundant MARC-8 escapes were "
    "collapsed: adjacent same-set escape reset/re-designations were merged and "
    "spurious one-character subscript/superscript escape pairs (ESC b/p, digit, "
    "ESC s) were removed. Nothing else was changed; the field's own text is "
    "kept in full.",
}


#: Each category's own data-loss call (DATA LOSS/POSSIBLE DATA LOSS/NO DATA LOSS) -- printed
#: in isolation as the third of the four header lines `write_log`
#: writes for every active category (see `write_log`), never folded
#: into `_CHECK_DESCRIPTIONS`'s own text, so a reader can always find
#: the call on its own line no matter how the description wraps.
#: Header line printed (once per category, never per detail line) right
#: after the data-loss call for every category in `_CHECK_UNLOADABLE`.
UNLOADABLE_CALL = "UNLOADABLE WITHOUT REMEDIATION"

#: Categories whose underlying defect keeps the record from loading in
#: FOLIO Data Import as delivered (judged on the record BEFORE this tool
#: touched it), so the repair/diversion is what makes it loadable. Set by
#: the user from a live FOLIO import test on 2026-12-16 (one defect per
#: record; see loadability_tests/build_parts.py). That test showed these
#: LOAD, so they are deliberately NOT here: a short 008, a 245 with no
#: $a, a 1xx/6xx with no $a, an 010 $z-only, a whitespace 035 $a, and
#: duplicate non-repeatable fields. 907 $a (Sierra) can't be tested with
#: a plain Data Import. Independent of the DATA LOSS call. Add a category here
#: to label it; keep docs/REPAIR_CATEGORIES.md and the PDF intro in step.
_CHECK_UNLOADABLE: frozenset[str] = frozenset({
    "added_default_245",            # no 245 field at all (a 245 with no $a loads)
    "diverted_for_review",          # same, with the placeholder disabled
    "added_default_008",
    "invalid_tag",
    "unfixed_non_numeric_tag",
    "removed_010_whitespace_a",
    "removed_identifier_whitespace_a",
    "removed_7xx_missing_a",
    "removed_1xx_without_name",     # rejected by Trillium (and by Sunflower if the $a is junk)
    "removed_unusable_1xx_a",
    "record_identifier_required",   # Sierra: missing 907 $a
})

_CHECK_DATA_LOSS: dict[str, str] = {
    "unfixable": "DATA LOSS",
    "record_identifier_required": "DATA LOSS",
    "authority_record_not_repaired": "NO DATA LOSS",
    "diverted_for_review": "DATA LOSS",
    "duplicate_identifier": "POSSIBLE DATA LOSS",
    "removed_non_repeatable_duplicate": "POSSIBLE DATA LOSS",
    "field_removed_because_missing_a": "POSSIBLE DATA LOSS",
    "removed_non_holdings_008": "POSSIBLE DATA LOSS",
    "removed_7xx_missing_a": "POSSIBLE DATA LOSS",
    "removed_1xx_without_name": "POSSIBLE DATA LOSS",
    "missing_required_a_flagged": "NO DATA LOSS",
    "removed_unusable_1xx_a": "NO DATA LOSS",
    "removed_010_whitespace_a": "NO DATA LOSS",
    "removed_identifier_whitespace_a": "NO DATA LOSS",
    "removed_035_whitespace_a": "NO DATA LOSS",
    "removed_whitespace_only_subfield": "NO DATA LOSS",
    "punctuation_only_subfield": "NO DATA LOSS",
    "deduped_010_lccn": "NO DATA LOSS",
    "flagged_880_missing_6": "NO DATA LOSS",
    "removed_invalid_subfield": "POSSIBLE DATA LOSS",
    "removed_subfield_9_authority_id": "NO DATA LOSS",
    "removed_untranscodable_subfield": "DATA LOSS",
    "recovered_untranscodable_subfield": "POSSIBLE DATA LOSS",
    "removed_bad_call_number": "POSSIBLE DATA LOSS",
    "removed_extra_852_b": "POSSIBLE DATA LOSS",
    "incomplete_852": "POSSIBLE DATA LOSS",
    "merged_note_only_852": "NO DATA LOSS",
    "doubled_proxy_url": "NO DATA LOSS",
    "suspect_marc8_escape": "NO DATA LOSS",
    "suspect_hex_encoded_marc8": "POSSIBLE DATA LOSS",
    "holdings_852_b_suspect_content": "POSSIBLE DATA LOSS",
    "holdings_853_missing_8": "POSSIBLE DATA LOSS",
    "holdings_856_missing_u": "POSSIBLE DATA LOSS",
    "bib_856_missing_u": "POSSIBLE DATA LOSS",
    "split_holdings_multiple_852": "NO DATA LOSS",
    "unfixed_non_numeric_tag": "POSSIBLE DATA LOSS",
    "dangling_880_link": "NO DATA LOSS",
    "invalid_isbn_issn_checksum": "NO DATA LOSS",
    "holdings_escape_sequence": "NO DATA LOSS",
    "merged_bib_holdings_record": "NO DATA LOSS",
    "transcode_marc8_failed": "POSSIBLE DATA LOSS",
    "added_001_from_sirsi_035": "NO DATA LOSS",
    "added_002_from_001": "NO DATA LOSS",
    "item_carrier_records": "NO DATA LOSS",
    "removed_existing_002": "DATA LOSS",
    "added_default_008": "NO DATA LOSS",
    "added_default_245": "NO DATA LOSS",
    "added_245_a_to_existing_245": "NO DATA LOSS",
    "added_missing_852c": "NO DATA LOSS",
    "moved_extra_852_c_to_z": "NO DATA LOSS",
    "normalized_subfield_9_to_0": "NO DATA LOSS",
    "normalized_smart_characters": "NO DATA LOSS",
    "stripped_control_chars": "NO DATA LOSS",
    "relabelled_utf8_record": "NO DATA LOSS",
    "dropped_dangling_marc8_accent": "POSSIBLE DATA LOSS",
    "transcoded_marc8": "NO DATA LOSS",
    "fixed_misplaced_subfield_code": "NO DATA LOSS",
    "removed_null_identifier": "NO DATA LOSS",
    "missing_call_number": "NO DATA LOSS",
    "leader_byte_defaulted": "NO DATA LOSS",
    "holdings_leader_byte_defaulted": "NO DATA LOSS",
    "leader_entry_map_fixed": "NO DATA LOSS",
    "invalid_tag": "NO DATA LOSS",
    "invalid_indicator_value": "NO DATA LOSS",
    "invalid_bibliographic_level": "NO DATA LOSS",
    "fixed_mojibake": "NO DATA LOSS",
    "fixed_marc8_b2_umlaut": "NO DATA LOSS",
    "fixed_marc8_diacritic": "NO DATA LOSS",
    "restored_marc8_marker_accent": "NO DATA LOSS",
    "fixed_misread_marc8_accent": "NO DATA LOSS",
    "remapped_999_to_945": "NO DATA LOSS",
    "moved_999_to_949": "NO DATA LOSS",
    "fixed_misaligned_008": "NO DATA LOSS",
    "invalid_008_language_code": "NO DATA LOSS",
    "invalid_041_language_code": "NO DATA LOSS",
    "area_code_in_041": "NO DATA LOSS",
    "fixed_language_code_case": "NO DATA LOSS",
    "split_041_language_codes": "NO DATA LOSS",
    "oversized_sentinel_fixed": "NO DATA LOSS",
    "padded_indicators": "NO DATA LOSS",
    "holdings_missing_004": "POSSIBLE DATA LOSS",
    "holdings_multiple_004": "NO DATA LOSS",
    "holdings_852_duplicate_nr_subfield": "POSSIBLE DATA LOSS",
    "fixed_008_length": "NO DATA LOSS",
    "truncated_008": "DATA LOSS",
    "merged_duplicate_040_dropped_data": "DATA LOSS",
    "moved_duplicate_dropped_subfield": "DATA LOSS",
    "added_field": "NO DATA LOSS",
    "added_missing_852_location": "NO DATA LOSS",
    "reattached_orphaned_field": "NO DATA LOSS",
    "removed_empty_852_subfield": "NO DATA LOSS",
    "recoded_852_b_to_i": "NO DATA LOSS",
    "recoded_title_only_7xx_to_730": "NO DATA LOSS",
    "moved_duplicate_to_added_entry": "NO DATA LOSS",
    "merged_duplicate_040": "NO DATA LOSS",
    "recoded_6xx_b_to_a": "NO DATA LOSS",
    "recovered_miscoded_subfield": "NO DATA LOSS",
    "truncated_oversized_field": "DATA LOSS",
    "trimmed_oversized_record": "DATA LOSS",
    "collapsed_oversized_field_escapes": "POSSIBLE DATA LOSS",
    "non_standard_marc_fields": "NO DATA LOSS",
    "unmapped_marc_fields": "NO DATA LOSS",
    "deleted_record": "NO DATA LOSS",
}


#: A short plain-language parenthetical appended to a category's own
#: name in `write_log`'s "=== SECTION: category ===" header line (only,
#: not the description or per-record lines below it) -- for the rare
#: category whose bare machine-readable name (e.g. "fixed_mojibake")
#: doesn't mean much to a reader without cataloging/MARC-internals
#: background, even with the description line right below it.
_CATEGORY_DISPLAY_NOTE: dict[str, str] = {
    "fixed_mojibake": "character encoding issue",
}


#: Categories listed in full (every matching record) by default,
#: rather than just the header + count `write_log` always writes for
#: every category active in a run -- see `write_log`. Chosen by two
#: criteria: real content was discarded or altered (a library needs to
#: know exactly which records), or the finding is something a cataloger
#: would plausibly want to go fix one-by-one (e.g. a broken URL) rather
#: than accept in bulk. Everything else defaults to header+count only
#: -- get the full list for any of those via --log-full (repeatable).
#: Note this can never include an INFORMATIONAL category, though --
#: see `write_log`.
#: Deliberately excludes a couple of categories that are both
#: individually real and can be very high-volume across a file,
#: unlikely to ever be individually fixed (dangling_880_link,
#: invalid_isbn_issn_checksum) -- on request.
_ALWAYS_FULL_CATEGORIES = {
    "truncated_008",
    "merged_duplicate_040_dropped_data",
    "moved_duplicate_dropped_subfield",
    "added_001_from_sirsi_035",
    "removed_existing_002",
    "area_code_in_041",
    "invalid_041_language_code",
    "invalid_008_language_code",
    "fixed_misaligned_008",
    "unfixable",
    "record_identifier_required",
    "authority_record_not_repaired",
    "diverted_for_review",
    "duplicate_identifier",
    "moved_duplicate_to_added_entry",
    "merged_duplicate_040",
    "removed_non_repeatable_duplicate",
    "field_removed_because_missing_a",
    "removed_non_holdings_008",
    "removed_7xx_missing_a",
    "removed_1xx_without_name",
    "flagged_880_missing_6",
    "removed_invalid_subfield",
    "recovered_miscoded_subfield",
    "removed_untranscodable_subfield",
    "recovered_untranscodable_subfield",
    "truncated_oversized_field",
    "trimmed_oversized_record",
    "removed_bad_call_number",
    "removed_extra_852_b",
    "incomplete_852",
    "doubled_proxy_url",
    "suspect_marc8_escape",
    "suspect_hex_encoded_marc8",
    "holdings_852_b_suspect_content",
    "holdings_853_missing_8",
    "holdings_856_missing_u",
    "bib_856_missing_u",
    "holdings_escape_sequence",
    "transcode_marc8_failed",
    "reattached_orphaned_field",
    "holdings_missing_004",
    "holdings_852_duplicate_nr_subfield",
    "added_missing_852_location",
    "added_default_245",
    "added_245_a_to_existing_245",
    "added_default_008",
    "unfixed_non_numeric_tag",
    "invalid_bibliographic_level",
    "invalid_indicator_value",
    "missing_required_a_flagged",
    "added_missing_852c",
    "moved_extra_852_c_to_z",
}


#: Categories whose per-entry `detail` already carries its own "NO
#: DATA LOSS" vs. "POSSIBLE DATA LOSS" call (see
#: `strip_duplicate_non_repeatable_fields`) -- for these, `write_log`
#: collapses every NO DATA LOSS entry into a single summary count
#: line instead of listing each one, since an exact-duplicate removal
#: needs no individual review and would otherwise bury the POSSIBLE
#: DATA LOSS entries that do.
#: Categories where entries that were fixed are only counted (value = what
#: the count line says was done) and just the ones NOT fixed are listed.
_SUMMARIZE_FIXED_ENTRIES = {
    "bib_856_missing_u": "recoded to $u",
    "holdings_856_missing_u": "recoded to $u",
}

#: Categories listed in full except for entries whose detail does NOT start with the given
#: text, which are only counted (category -> (listed prefix, what the count line says)).
_COUNT_UNLESS_DETAIL_STARTS = {
    "fixed_misaligned_008": ("008 had 4 extra blanks", "realigned at 008/11"),
    "field_removed_because_missing_a": (
        "removed =", "had a field removed that held only an $8 link and no content"),
}

_SUMMARIZE_NO_DATA_LOSS_ENTRIES = {
    "removed_non_repeatable_duplicate",
    "deduped_010_lccn",
}


#: DEAD (currently empty, kept for possible future use): categories
#: listed in full as just one comma-delimited line of record
#: identifiers (bib numbers; "record N" for one with no identifier),
#: de-duplicated and in file order, instead of one detail line per
#: record -- see `write_log`. recoded_title_only_7xx_to_730 used to be
#: the only member; it now gets a normal indented detail line per record.
_ID_LIST_ONLY_CATEGORIES: set[str] = set()


#: Categories whose log section puts a blank line between the
#: (POSSIBLE) DATA LOSS entries and the NO DATA LOSS ones.
_BLANK_LINE_BETWEEN_LOSS_GROUPS = {"bib_856_missing_u", "holdings_856_missing_u"}


#: Where each 852 (Location)-related category sits within its own
#: section's 852 cluster (see `_category_sort_key`) -- whole-field/
#: whole-record concerns first (no single subfield to blame: either
#: the field as a whole, or a subfield that varies per record, e.g.
#: "whichever non-repeatable code got duplicated"), then subfield-
#: specific ones grouped and ordered by subfield code.
_852_CATEGORY_ORDER: dict[str, tuple[int, str]] = {
    "added_missing_852_location": (0, ""),
    "incomplete_852": (0, ""),
    "merged_note_only_852": (0, ""),
    "split_holdings_multiple_852": (0, ""),
    "removed_empty_852_subfield": (0, ""),
    "holdings_852_duplicate_nr_subfield": (0, ""),
    "holdings_852_b_suspect_content": (1, "b"),
    "recoded_852_b_to_i": (1, "b"),
    "removed_extra_852_b": (1, "b"),
    "added_missing_852c": (1, "c"),
    "moved_extra_852_c_to_z": (1, "c"),
    "removed_bad_call_number": (1, "h"),
    "missing_call_number": (1, "h"),
}


def _category_sort_key(category: str) -> tuple:
    """Sort key for a category within its section: every non-852
    category keeps its plain alphabetical order; every 852 category
    (see `_852_CATEGORY_ORDER`) sorts after all of those, clustered
    together as one block -- whole-852/whole-record concerns first,
    then subfield-specific ones in subfield-code order -- rather than
    scattered wherever its own name happens to fall alphabetically."""
    order852 = _852_CATEGORY_ORDER.get(category)
    if order852 is None:
        return (0, 0, "", category)
    scope, subfield = order852
    return (1, scope, subfield, category)


def run_dir_for(input_path: str, run_ts: str) -> str:
    """The one folder a run writes everything into (repaired .mrc, logs, PDFs,
    text reports): next to the input, named after it minus the extension plus
    the run's timestamp ("a/bib.mrc" -> "a/bib_20261221T190109Z")."""
    base = os.path.splitext(input_path)[0]
    path = f"{base}_{run_ts}"
    os.makedirs(path, exist_ok=True)
    return path


def _default_log_path(run_dir: str, out_path: str, run_ts: str) -> str:
    """Default timestamped log path, inside the run folder."""
    stem = os.path.splitext(os.path.basename(out_path))[0]
    return os.path.join(run_dir, f"{stem}_log_{run_ts}.log")


def _timestamped_log_path(path: str, run_ts: str) -> str:
    """Insert `run_ts` right before `path`'s extension, so every log this
    tool writes is timestamped -- even one named explicitly via --log --
    and repeat runs never silently overwrite or blend into a prior run's
    log."""
    base, ext = os.path.splitext(path)
    return f"{base}_{run_ts}{ext}"


#: Written by install.sh next to marc_repair.py: `sha=`, `date=` (the commit's
#: committer date) and `ref=` lines. `.marc_repair_install_version` is the older,
#: SHA-only marker the installer has always written.
INSTALL_INFO_FILE = ".marc_repair_install_info"
INSTALL_VERSION_FILE = ".marc_repair_install_version"


def _utc_iso(stamp: str) -> str:
    """A git/GitHub ISO-8601 timestamp (any UTC offset) as `YYYY-MM-DDTHH:MM:SSZ`;
    returned unchanged when it doesn't parse."""
    try:
        return datetime.fromisoformat(stamp.strip()).astimezone(timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
    except ValueError:
        return stamp.strip()


def _git(base_dir: str, *args: str) -> str | None:
    try:
        done = subprocess.run(
            ["git", "-C", base_dir, *args], capture_output=True, text=True, timeout=5
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def script_version(base_dir: str | None = None) -> str:
    """One line saying which commit of the script this run used, so a log shows
    whether the run was made with an up-to-date copy: `<sha> (committed <UTC
    time>, ref <ref>)`.

    A git checkout is asked directly (and flagged `+ uncommitted changes` when
    tracked files differ from that commit). An install.sh install has no `.git`,
    so it reads the info file the installer wrote, or failing that the older
    SHA-only marker (no date). `base_dir` is the folder holding marc_repair.py."""
    if base_dir is None:
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if os.path.exists(os.path.join(base_dir, ".git")):
        head = _git(base_dir, "log", "-1", "--format=%H%n%cI")
        if head and "\n" in head:
            sha, stamp = head.split("\n", 1)
            ref = _git(base_dir, "rev-parse", "--abbrev-ref", "HEAD") or "?"
            dirty = " + uncommitted changes" if _git(
                base_dir, "status", "--porcelain", "--untracked-files=no"
            ) else ""
            return f"{sha[:12]} (committed {_utc_iso(stamp)}, ref {ref}){dirty}"
    info: dict[str, str] = {}
    try:
        with open(os.path.join(base_dir, INSTALL_INFO_FILE), encoding="utf-8") as fh:
            for line in fh:
                key, sep, value = line.partition("=")
                if sep:
                    info[key.strip()] = value.strip()
    except OSError:
        pass
    if info.get("sha"):
        when = f"committed {_utc_iso(info['date'])}" if info.get("date") else "commit date unknown"
        ref = f", ref {info['ref']}" if info.get("ref") else ""
        return f"{info['sha'][:12]} ({when}{ref})"
    try:
        with open(os.path.join(base_dir, INSTALL_VERSION_FILE), encoding="utf-8") as fh:
            sha = fh.read().strip()
    except OSError:
        sha = ""
    if sha:
        return f"{sha[:12]} (commit date unknown: re-run install.sh to record it)"
    return "unknown (not a git checkout and no install.sh record found)"


def _write_run_timing_header(
    log_path: str,
    started: datetime,
    finished: datetime,
    source_path: str,
    repaired_path: str,
    problem_path: str | None,
    source_count: int | None = None,
    repaired_count: int | None = None,
    problem_count: int | None = None,
    review_path: str | None = None,
    review_count: int | None = None,
    extra_lines: list[str] | None = None,
    deleted_path: str | None = None,
    deleted_count: int | None = None,
) -> None:
    """Write a run-level started/finished/elapsed line, followed by the
    source/repaired/problem/needs-review filenames for this run, as the
    very first lines of the log file -- the stdout summary doesn't
    persist once the terminal scrolls away, so the log file needs its
    own record of when the run ran, how long it took, and which files it
    read from/wrote to. Elapsed is wall-clock `finished - started`, to
    .01s.

    `problem_path`/`review_path` are None when the run has no actual
    error/needs-review file to name -- both are written lazily (see
    `_LazyBinaryWriter`) and never created at all when there's nothing to
    put in them, so a caller passing a real path here must first confirm
    the file actually exists; the line is omitted entirely rather than
    naming a file that was never written.

    Each path is reduced to its basename -- the log is meant to be a quick
    at-a-glance record of which files were involved, not a durable pointer
    back to them (the run's own stdout/args already has the full paths).

    `*_count` is the record count for the matching file, appended in
    parentheses when given; None (e.g. --sample-log's placeholder paths,
    which never actually read/write any records) omits it."""
    elapsed = (finished - started).total_seconds()

    def _named(path: str, count: int | None) -> str:
        name = os.path.basename(path)
        if count is None:
            return name
        record_word = "record" if count == 1 else "records"
        return f"{name} ({count} {record_word})"

    with open(log_path, "w", encoding="utf-8") as fh:
        fh.write(
            f"=== RUN: started {started.strftime('%Y-%m-%dT%H:%M:%SZ')}, "
            f"finished {finished.strftime('%Y-%m-%dT%H:%M:%SZ')}, "
            f"elapsed {elapsed:.2f}s ===\n"
        )
        fh.write(f"Source filename: {_named(source_path, source_count)}\n")
        fh.write(f"Repaired filename: {_named(repaired_path, repaired_count)}\n")
        if problem_path is not None:
            fh.write(f"Problem filename: {_named(problem_path, problem_count)}\n")
        if review_path is not None:
            fh.write(f"Needs-review filename: {_named(review_path, review_count)}\n")
        if deleted_path is not None:
            fh.write(f"Deleted-records filename: {_named(deleted_path, deleted_count)}\n")
        fh.write(f"Script version: {script_version()}\n")
        fh.write(RECORD_LABEL_LEGEND + "\n")
        for line in extra_lines or ():
            fh.write(line + "\n")
        fh.write("\n")


#: Max total characters allowed in each line of a wrapped "=== ... ==="
#: description header (prefix and, on the closing line, the " ===" suffix
#: included) -- see `_write_description_header`.
_DESCRIPTION_LINE_WIDTH = 78


def _write_description_header(fh, description: str) -> None:
    """Write `description` (the data-loss call -- "DATA LOSS"/"POSSIBLE
    DATA LOSS"/"NO DATA LOSS" -- NOT included; see `_CHECK_DATA_LOSS`
    and its own isolated "=== <call> ===" line, written separately by
    the caller right after this) as one or more "=== ..." lines,
    wrapped so no line exceeds `_DESCRIPTION_LINE_WIDTH` characters.
    The first line is prefixed "=== "; continuation lines are prefixed
    "===   " (indented two extra spaces so the wrapped text still
    lines up). Unlike a self-contained "=== ... ===" header line, none
    of these get a closing " ===" suffix -- the data-loss line right
    after is what closes out this whole header block instead."""
    first_prefix = "=== "
    cont_prefix = "===   "
    wrap_width = _DESCRIPTION_LINE_WIDTH - len(cont_prefix)
    lines = textwrap.wrap(description, width=wrap_width) or [""]
    for i, line in enumerate(lines):
        prefix = first_prefix if i == 0 else cont_prefix
        fh.write(f"{prefix}{line}\n")


def write_log(
    path: str,
    entries: list[LogEntry],
    active_categories: set[str] = frozenset(),
    full_categories: set[str] | None = None,
    count_notes: dict[str, str] | None = None,
    include_zero: bool = False,
    list_clean_checks: bool = False,
    separate_file_notes: dict[str, str] | None = None,
    count_lines: dict[str, str] | None = None,
) -> None:
    """Write `entries` grouped into sections -- NOT FIXED, then FIXED/
    REQUIRES ATTENTION, then DUPLICATE RECORDS, NEEDS REVIEW, then INFORMATIONAL at
    the bottom (there is no plain "FIXED" section -- see
    `_section_for`) -- and then by category within each.

    Every category in `active_categories` (every check that actually
    ran this invocation, whether or not it found anything -- the
    caller, `main`/`repair_holdings_records`, is responsible for this
    set being complete: a category whose check didn't run at all this
    invocation, e.g. one gated behind an off-by-default flag, must not
    be in it) gets a header, even one with zero matching records:

        === <SECTION>: <category> ===
        === <description of what the check does, wrapped by
        ===   `_write_description_header` so no line exceeds
        ===   `_DESCRIPTION_LINE_WIDTH` characters -- never itself
        ===   says DATA LOSS/POSSIBLE DATA LOSS/NO DATA LOSS>
        === <DATA LOSS|POSSIBLE DATA LOSS|NO DATA LOSS, from
        ===   `_CHECK_DATA_LOSS`, isolated on its own line> ===
        === <N> record(s) ===

    -- or, when a category can log more than one finding per record
    (e.g. suspect_marc8_escape, one per escape in the record), the
    count line instead reads:

        === <N> instance(s) in <M> record(s) ===

    so a reader isn't left guessing whether the number is findings or
    distinct records -- see the `n_instances`/`n_records` split below.
    This split only fires when the two numbers actually differ; a
    category that's always one finding per record still gets the
    plain "<N> record(s)" form.

    -- so a run's log always documents every check it performed, not
    just the ones that found something. Below that header, every
    matching record is listed in full only if `category` is in
    `full_categories` (defaults to `_ALWAYS_FULL_CATEGORIES` when not
    given); otherwise the header's count is all a reader gets, and
    --log-full is how they'd ask for the rest. This split point is the
    whole reason `_ALWAYS_FULL_CATEGORIES` is a small curated set
    rather than "everything": a run with (say) 50,000 padded-indicator
    fixes and 3 doubled-proxy-URLs should make both facts easy to
    find, not bury the 3 under the 50,000.

    INFORMATIONAL categories never get listed in full, regardless of
    `full_categories` -- they're the highest-volume, least-actionable
    findings (typographic normalization, MARC-8 transcoding, and the
    like), so a header+count is genuinely all there is to say about
    them. A category worth a cataloger's individual attention belongs
    in FIXED/REQUIRES ATTENTION or NEEDS REVIEW instead, not forced
    full while still sitting in INFORMATIONAL.

    `count_notes` (category -> note text) appends " - <note>" onto
    that category's own count line, for a category whose per-record
    entries don't by themselves add up to some other total a reader
    would want -- e.g. split_holdings_multiple_852's count is the
    number of *input* records split, not how many holdings records
    that produced in total.

    Unless `include_zero` is set, a category with no findings gets no
    header block above. With `list_clean_checks=True` every such category
    (still only those in `active_categories`, i.e. checks that really ran)
    is listed once, by name with a one-line description, in a closing
    "CHECKS PERFORMED WITH NO FINDINGS" block, showing the full scope of
    what was tested. By default that block is left out (the log shows only
    findings)."""
    # non_standard_marc_fields has its own report (the *_non_standard_fields.txt
    # supplement, see `write_non_standard_supplement`), so it is kept out of the log.
    entries = [e for e in entries if e.category != NON_STANDARD_FIELD_CATEGORY]
    active_categories = set(active_categories) - {NON_STANDARD_FIELD_CATEGORY}
    if full_categories is None:
        full_categories = _ALWAYS_FULL_CATEGORIES
    groups: dict[tuple[int, str, str], list[LogEntry]] = {}
    for e in entries:
        order, label = _section_for(e)
        groups.setdefault((order, label, e.category), []).append(e)
    for category in active_categories:
        order, label = _section_for_category(category)
        groups.setdefault((order, label, category), [])

    def _group_sort_key(key: tuple[int, str, str]) -> tuple:
        order, label, category = key
        return (order, label, *_category_sort_key(category))

    ordered = sorted(groups, key=_group_sort_key)
    skipped: list[tuple[str, str]] = []
    if not include_zero:
        kept = []
        for key in ordered:
            if groups[key]:
                kept.append(key)
            else:
                skipped.append((key[1], key[2]))
        ordered = kept

    with open(path, "a", encoding="utf-8") as fh:
        for section_num, (order, label, category) in enumerate(ordered):
            group = groups[(order, label, category)]
            if section_num > 0:
                fh.write("\n")
            note = _CATEGORY_DISPLAY_NOTE.get(category)
            display_category = f"{category} ({note})" if note else category
            fh.write(f"=== {label}: {display_category} ===\n")
            description = _CHECK_DESCRIPTIONS.get(category, "(no description available)")
            _write_description_header(fh, description)
            data_loss_call = _CHECK_DATA_LOSS.get(category)
            if data_loss_call:
                fh.write(f"=== {data_loss_call} ===\n")
            if category in _CHECK_UNLOADABLE:
                fh.write(f"=== {UNLOADABLE_CALL} ===\n")
            count_note = (count_notes or {}).get(category)
            n_instances = len(group)
            n_records = len({e.record_idx for e in group})
            if n_instances == n_records:
                count_line = f"{n_instances} record(s)"
            else:
                count_line = f"{n_instances} instance(s) in {n_records} record(s)"
            if category == "duplicate_identifier" and group \
                    and "\n\t\tposition " in group[0].detail:
                # one entry per identifier, so say how many records those cover
                n_dup_records = sum(e.detail.count("\n\t\tposition ") for e in group)
                count_line = f"{n_instances} identifier(s) on {n_dup_records} record(s)"
            if count_note:
                count_line += f" - {count_note}"
            if category in (count_lines or {}):
                count_line = count_lines[category]
            fh.write(f"=== {count_line} ===\n")
            if category in (separate_file_notes or {}):
                fh.write(separate_file_notes[category] + "\n")
            elif category in full_categories and label != "INFORMATIONAL":
                if category in _ID_LIST_ONLY_CATEGORIES:
                    ids = dict.fromkeys(
                        display_record_id(e.record_id) or f"#{e.record_idx}" for e in group
                    )
                    fh.write(", ".join(ids) + "\n")
                elif category in _SUMMARIZE_FIXED_ENTRIES:
                    fixed_count = sum(1 for e in group if e.fixed)
                    if fixed_count:
                        fh.write(f"\t{fixed_count} record(s) {_SUMMARIZE_FIXED_ENTRIES[category]}"
                                 " -- NO DATA LOSS (not listed)\n")
                    for e in group:
                        if not e.fixed:
                            fh.write(e.render() + "\n")
                elif category in _COUNT_UNLESS_DETAIL_STARTS:
                    prefix, counted_as = _COUNT_UNLESS_DETAIL_STARTS[category]
                    n_counted = sum(1 for e in group if not e.detail.startswith(prefix))
                    if n_counted:
                        fh.write(f"\t{n_counted} record(s) {counted_as} -- NO DATA LOSS "
                                 "(not listed)\n")
                    for e in group:
                        if e.detail.startswith(prefix):
                            fh.write(e.render() + "\n")
                elif category in _SUMMARIZE_NO_DATA_LOSS_ENTRIES:
                    no_loss_count = sum(1 for e in group if "NO DATA LOSS" in e.detail)
                    if no_loss_count:
                        fh.write(
                            f"\t{no_loss_count} record(s) where the fields are "
                            "exact duplicates -- NO DATA LOSS\n"
                        )
                    for e in group:
                        if "NO DATA LOSS" not in e.detail:
                            fh.write(e.render() + "\n")
                elif (_CHECK_DATA_LOSS.get(category) == "NO DATA LOSS"
                        and category not in _BLANK_LINE_BETWEEN_LOSS_GROUPS):
                    for line in collapse_identical_entries(group):
                        fh.write(line + "\n")
                else:
                    # DATA LOSS entries first, NO DATA LOSS last (stable)
                    prev_no_loss = None
                    for e in sorted(group, key=_data_loss_rank):
                        no_loss = _data_loss_rank(e) == 2
                        if (category in _BLANK_LINE_BETWEEN_LOSS_GROUPS
                                and prev_no_loss is not None
                                and no_loss != prev_no_loss):
                            fh.write("\n")
                        prev_no_loss = no_loss
                        fh.write(e.render() + "\n")
        if skipped and list_clean_checks:
            if ordered:
                fh.write("\n")
            fh.write(f"=== CHECKS PERFORMED WITH NO FINDINGS ({len(skipped)}) ===\n")
            for label, category in skipped:
                description = _CHECK_DESCRIPTIONS.get(category, "(no description available)")
                fh.write(f"{label}: {category} -- {_first_sentence(description)}\n")


#: Identical entries (same detail text) in a NO DATA LOSS category are written as
#: one line with a count once there are this many of them.
_COLLAPSE_MIN_IDENTICAL = 5


def collapse_identical_entries(group: list) -> list[str]:
    """The lines to write for `group`, where `_COLLAPSE_MIN_IDENTICAL` or more
    entries with the same detail text become one line --
    `\\t×676\\t<detail>` -- followed by every record label, wrapped. Nothing is
    left out: each record still appears, just once instead of next to a
    repeat of the same text. Fewer than that stay as ordinary lines. Lines
    keep the order of each detail's first appearance."""
    by_detail: dict[str, list] = {}
    for e in group:
        by_detail.setdefault(e.detail, []).append(e)
    lines: list[str] = []
    for detail, entries in by_detail.items():
        if len(entries) < _COLLAPSE_MIN_IDENTICAL:
            lines.extend(e.render() for e in entries)
            continue
        lines.append(f"\t×{len(entries):,}\t{detail}")
        labels = ", ".join(
            record_label(e.record_idx, display_record_id(e.record_id), e.record_id)
            for e in entries
        )
        lines.extend(textwrap.wrap(
            labels, width=110, initial_indent="\t\t", subsequent_indent="\t\t",
            break_long_words=False, break_on_hyphens=False,
        ))
    return lines


def write_category_detail_file(path: str, entries: list[LogEntry], category: str) -> bool:
    """Write every `category` entry to its own file (the main log carries
    only a count and a note). Returns False, writing nothing, if there
    were none."""
    group = [e for e in entries if e.category == category]
    if not group:
        return False
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(f"=== {category}: all occurrences ===\n")
        fh.write(f"=== {len(group)} record(s) ===\n")
        for e in group:
            fh.write(e.render() + "\n")
    return True


def _data_loss_rank(entry) -> int:
    """Sort key: 0 = DATA LOSS, 1 = unmarked/POSSIBLE DATA LOSS,
    2 = NO DATA LOSS."""
    if "NO DATA LOSS" in entry.detail:
        return 2
    if "POSSIBLE DATA LOSS" in entry.detail:
        return 1
    return 0 if "DATA LOSS" in entry.detail else 1


def _first_sentence(text: str) -> str:
    """`text` up to and including its first sentence-ending period (or
    all of it if there isn't one), whitespace collapsed to single spaces."""
    flat = " ".join(text.split())
    m = re.search(r"\.(\s|$)", flat)
    return flat[: m.end()].strip() if m else flat


class ProgressReporter:
    """Prints a periodic progress line to stderr while a long run is in
    flight -- otherwise a multi-minute run on a huge file gives no sign of
    life until it's completely done. Throttled by both time and record
    count so it doesn't spam a redirected/logged stderr, and self-adjusts
    between an in-place updating line (interactive terminal) and full
    lines (piped/redirected output, e.g. into a log file).
    """

    #: Records to let go by, uncounted, before the estimate's own sample
    #: window starts -- see `maybe_print_estimate`.
    _ESTIMATE_WARMUP_RECORDS = 20

    def __init__(self, total_bytes: int, min_interval: float | None = None):
        self.total_bytes = total_bytes
        self.is_tty = sys.stderr.isatty()
        # an interactive terminal can take frequent in-place updates; a
        # redirected/logged stderr should get full lines only occasionally,
        # or a long run would spam the log with thousands of them
        default_interval = 0.5 if self.is_tty else 10.0
        self.min_interval = min_interval if min_interval is not None else default_interval
        self.start_time = time.perf_counter()
        self.last_print_time = 0.0
        self.bytes_read = 0
        # Bytes of the records actually processed so far, when the caller
        # tracks it; the % and ETA prefer it over `bytes_read`, which jumps a
        # whole chunk at a time and runs ahead of the work.
        self.bytes_consumed = 0
        self.printed_anything = False
        self._last_line_len = 0
        self.estimate_shown = False
        # Set once `_ESTIMATE_WARMUP_RECORDS` records have gone by -- the
        # estimate's own sample window is measured from here, not from
        # `start_time` (see `maybe_print_estimate`).
        self._estimate_warmup_n: int | None = None
        self._estimate_warmup_bytes: int | None = None
        self._estimate_warmup_time: float | None = None

    def on_progress(self, bytes_read: int) -> None:
        self.bytes_read = bytes_read

    def maybe_print_estimate(self, n_records: int, bytes_consumed: int) -> None:
        """Print a one-time, early, rough total-runtime estimate -- separate
        from the ongoing ETA in `maybe_print` below, which only starts
        appearing once that method's own throttle interval has elapsed
        (up to 10s on a non-tty stderr, meaning a modest-sized run could
        finish before it ever prints anything).

        The sample used for the estimate is NOT measured from
        `self.start_time` (i.e. from construction) -- it's measured from
        the moment `_ESTIMATE_WARMUP_RECORDS` records have gone by, with
        everything before that point thrown away entirely. A real run
        showed the very first stretch of a run can be dominated by a
        one-time cost -- e.g. the first disk read, before any OS
        read-ahead/page-cache has kicked in -- that has nothing to do
        with this tool's actual steady-state per-record throughput;
        sampling through it produced a rate ~30x too slow and a runtime
        estimate (1h03m) wildly higher than the real one (~2min). Once
        that warm-up point is reached, waits for at least 200 further
        records and 1.0s of further elapsed time -- still fires as
        early as possible otherwise.

        `bytes_consumed` must be actual bytes consumed by the
        `n_records` processed so far (the caller tracks this from each
        record's own text) -- NOT `self.bytes_read`, which reflects the
        streaming reader's buffered read-ahead and can jump to a whole
        32MB+ chunk almost instantly, long before the records in it are
        actually processed. Using that instead here was a real bug: it
        made the very first estimate wildly too optimistic (a "~0s"
        estimate on a run that actually took 12 seconds), because it
        divided a large already-buffered byte count by only a handful
        of actually-finished records, understating the true average
        record size by two orders of magnitude.
        """
        self.bytes_consumed = bytes_consumed
        if self.estimate_shown or not self.total_bytes or bytes_consumed <= 0:
            return
        if n_records < self._ESTIMATE_WARMUP_RECORDS:
            return
        if self._estimate_warmup_time is None:
            # this is the first call past the warm-up floor -- anchor the
            # sample window here and wait for the next call to measure
            # anything, so whatever happened before this point (most
            # likely that first, possibly-slow disk read) never factors
            # into the rate below
            self._estimate_warmup_n = n_records
            self._estimate_warmup_bytes = bytes_consumed
            self._estimate_warmup_time = time.perf_counter()
            return
        elapsed = time.perf_counter() - self._estimate_warmup_time
        sample_n = n_records - self._estimate_warmup_n
        sample_bytes = bytes_consumed - self._estimate_warmup_bytes
        if sample_n < 200 or elapsed < 1.0:
            return
        self.estimate_shown = True
        avg_bytes_per_record = sample_bytes / sample_n
        rate = sample_n / elapsed
        if avg_bytes_per_record <= 0 or rate <= 0:
            return
        estimated_total_records = self.total_bytes / avg_bytes_per_record
        estimated_total_time = estimated_total_records / rate
        print(
            f"Estimated total runtime: ~{_format_duration(estimated_total_time)} "
            f"for {self.total_bytes / 1_000_000:.1f} MB "
            f"(rough estimate from {sample_n:,} records after an initial "
            f"{self._ESTIMATE_WARMUP_RECORDS}-record warm-up; assumes no "
            "record needs the invalid-tag second pass)",
            file=sys.stderr,
        )

    def maybe_print(self, n_records: int) -> None:
        now = time.perf_counter()
        if now - self.last_print_time < self.min_interval:
            return
        self.last_print_time = now
        elapsed = now - self.start_time
        if self.total_bytes:
            # a size bar like "[####......]  40% (560 of 1,400 MB)", then ETA
            done = min(self.bytes_consumed or self.bytes_read, self.total_bytes)
            parts = [progress_bar(done, self.total_bytes)]
            if done > 0 and done < self.total_bytes:
                eta = elapsed * (self.total_bytes - done) / done
                parts.append(f"ETA {_format_duration(eta)}")
            parts.append(f"elapsed {_format_duration(elapsed)}")
        else:
            rate = n_records / elapsed if elapsed > 0 else 0
            parts = [
                f"{n_records:,} records",
                f"{rate:,.0f} rec/s",
                f"elapsed {_format_duration(elapsed)}",
            ]
        line = " | ".join(parts)
        end = "\r" if self.is_tty else "\n"
        if self.is_tty:
            # an in-place line must overwrite the longer one before it
            line = line.ljust(self._last_line_len)
            self._last_line_len = len(line)
        print(line, end=end, file=sys.stderr)
        self.printed_anything = True

    def finish(self) -> None:
        if self.printed_anything and self.is_tty:
            print(file=sys.stderr)  # move off the in-place progress line
