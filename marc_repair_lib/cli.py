"""Command line, run orchestration, holdings repair and profiles for marc_repair. The
top of the import stack: imports the other marc_repair modules."""

from __future__ import annotations

import argparse
import itertools
import json
import os
import re
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Callable

from .switches import (
    GROUP_DESTS, ToggleAction, add_switch_arguments, describe_switches, inactive_categories,
    switch_values,
)
from .common import (
    LogEntry,
    join_004,
    ParsedRecord,
    RepairError,
)
from .qa import (
    find_punctuation_only_subfields,
    LEADER_17_ENCODING_LEVEL_VALID_HOLDINGS,
    SOURCE_SYSTEMS,
    _SOURCE_SYSTEM_IDENTIFIER,
    find_dangling_880_links,
    CARRIER_CATEGORY,
    CARRIER_ID_LIST_LIMIT,
    SirsiDuplicateTracker,
    find_duplicate_identifiers,
    find_invalid_indicator_values,
    record_fingerprint_below_900,
    find_invalid_isbn_issn_checksums,
    find_deleted_record,
    find_suspicious_fields,
    fix_008_length,
    fix_invalid_bibliographic_level,
    fix_invalid_leader_bytes,
    missing_identifier_reason,
    set_sierra_bib_format,
    set_source_system,
    record_identifier,
)
from .core import (
    ESCAPE,
    _find_004_issues,
    _sniff_record_types,
    assemble_marc,
    check_holdings_record,
    count_records,
    detect_encoding,
    iter_repair_stream,
    read_intact_record,
    reattach_orphaned_trailing_fields,
    split_bib_holdings,
    to_mrk,
    trim_oversized_record,
)
from .marc8 import (
    DEFAULT_B2_LEXICON_PATH,
    HEX_CUT_OFF_NOTE,
    HEX_DAMAGED_CUT_OFF,
    cut_off_label,
    build_marc8_corpus_index,
    build_marker_accent_index,
    build_misread_accent_index,
    fix_marc8_marker_accents,
    fix_misread_marc8_accents,
    find_suspect_hex_encoded_marc8,
    find_suspect_marc8_escapes,
    fix_marc8_b2_umlaut,
    fix_marc8_diacritic_escapes,
    load_b2_lexicon,
    transcode_marc8_to_utf8,
    reinterpret_utf8_record,
    find_dangling_marc8_accents,
)
from .patching import (
    strip_whitespace_only_subfields,
    DEFAULT_852_C_CONTENT,
    DEFAULT_852_LOCATION_CONTENT,
    DEFAULT_HOLDINGS_REQUIRED_A_TAGS_FILE,
    DEFAULT_NON_REPEATABLE_TAGS_FILE,
    DEFAULT_REQUIRED_A_TAGS_FILE,
    DEFAULT_INSTANCE_MAPPED_FIELDS_FILE,
    DEFAULT_STANDARD_MARC_FIELDS_FILE,
    HOLDINGS_008_LENGTH,
    HOLDINGS_CAPTION_PATTERN_TAGS,
    HOLDINGS_CAPTION_PATTERN_VALID_CODES,
    HOLDINGS_ENUM_CHRON_TAGS,
    HOLDINGS_ENUM_CHRON_VALID_CODES,
    NON_STANDARD_FIELD_CATEGORY,
    NonStandardFieldTally,
    UNMAPPED_FIELD_CATEGORY,
    UnmappedFieldTally,
    _rewrite_stripping_invalid_tags,
    DEFAULT_008_CONTENT,
    derive_008_date_from_773,
    add_001_from_sirsi_035,
    SIRSI_002_CATEGORY,
    Sirsi002Tally,
    add_default_008,
    add_default_245,
    add_default_holdings_008,
    drop_non_holdings_008,
    find_merged_bib_holdings,
    Location852cSuggester,
    add_missing_852c,
    dedupe_010_fields,
    ensure_field,
    find_853_missing_8,
    find_856_missing_u,
    find_and_fix_mojibake,
    fix_852_b_suspect_content,
    fix_852_call_number,
    fix_852_multiple_b,
    fix_invalid_tags,
    fix_misplaced_subfield_codes,
    fix_missing_852_location,
    load_instance_mapped_fields,
    load_standard_marc_fields,
    load_tag_list,
    merge_duplicate_040,
    move_duplicate_100_to_700,
    move_duplicate_240_to_730,
    move_duplicate_245_to_246,
    normalize_smart_characters,
    strip_control_chars,
    normalize_subfield_9_to_0,
    remove_nonuuid_subfield_9,
    summarize_removed_subfield_9,
    parse_ensure_field_spec,
    pick_unused_9xx_tag,
    recode_6xx_b_to_a,
    recover_invalid_subfield_codes,
    recover_missing_a,
    recode_856_missing_u,
    recode_misfiled_duplicate_245,
    recode_title_only_7xx_to_730,
    count_008_languages,
    find_area_code_in_041,
    fix_language_code_case,
    split_041_language_codes,
    count_041_languages,
    find_invalid_041_language,
    find_invalid_008_language,
    language_hint,
    fix_008_trailing_shift,
    fix_misaligned_008,
    move_999_to_949,
    remap_999_to_945,
    split_holdings_multiple_004,
    split_holdings_multiple_852,
    move_extra_852_c_to_z,
    strip_852_duplicate_non_repeatable_subfields,
    strip_duplicate_non_repeatable_fields,
    strip_empty_852_subfields,
    strip_empty_fields,
    strip_invalid_subfield_codes,
    strip_missing_required_a,
    flag_missing_required_a,
    remove_1xx_without_name,
    strip_unusable_1xx_a,
    REMOVE_IF_MISSING_A_TAGS,
    strip_null_identifiers,
    flag_880_missing_6,
    strip_whitespace_only_010_a,
    strip_whitespace_only_identifier_a,
    load_field_hints,
    write_non_standard_supplement,
)
from . import self_update
from .pdf_log import write_pdf_log_safe, write_pdf_supplement_safe
from .report import (
    ProgressReporter,
    _ALWAYS_FULL_CATEGORIES,
    _CHECK_DESCRIPTIONS,
    _section_for,
    _default_log_path,
    _timestamped_log_path,
    run_dir_for,
    _write_run_timing_header,
    write_log,
    write_category_detail_file,
)


_DROPPED_RE = re.compile(r"\bdropped\b")


#: 700/710/711/720 with no $a fail FOLIO import; 730/740/75x and 1xx/6xx load.
_FAILING_7XX = ("removed =700", "removed =710", "removed =711", "removed =720")


def _missing_a_category(detail: str) -> str:
    """A 7xx removed for lacking $a fails FOLIO import as delivered; the other
    required-$a tags (1xx/6xx) load, so they log under the plain category."""
    return "removed_7xx_missing_a" if detail.startswith(_FAILING_7XX) else \
        "field_removed_because_missing_a"


def _identifier_ws_category(detail: str) -> str:
    """035 with a whitespace-only $a loads in FOLIO; 019/020/022/024/028/074 fail."""
    return "removed_035_whitespace_a" if detail.startswith("removed =035 ") else \
        "removed_identifier_whitespace_a"


def _moved_category(detail: str) -> str:
    """A duplicate 100/240/245 recode that had to drop a subfield is data
    loss (FIXED/REQUIRES ATTENTION); one that kept everything is not."""
    if _DROPPED_RE.search(detail):
        return "moved_duplicate_dropped_subfield"
    return "moved_duplicate_to_added_entry"


def _merged_040_category(detail: str) -> str:
    """Same split for the 040 merge: anything dropped is data loss."""
    if _DROPPED_RE.search(detail):
        return "merged_duplicate_040_dropped_data"
    return "merged_duplicate_040"


def _untranscodable_category(detail: str) -> str:
    """A subfield dropped is data loss; one kept with a marker for the cut-off
    character is a guess to review."""
    if "; dropped " in detail:
        return "removed_untranscodable_subfield"
    if HEX_DAMAGED_CUT_OFF in detail:
        return "cut_off_in_hex_field"
    return "recovered_untranscodable_subfield"


def _parsed_has_escape(parsed: ParsedRecord) -> bool:
    """Does any field of this record still hold a raw ESC (0x1B) byte?"""
    return any(
        ESCAPE in (f.content or "") or any(ESCAPE in data for _, data in (f.subfields or []))
        for f in parsed.fields
    )


_LINK_ONLY_BODY_RE = re.compile(r"\$(.)([^$]*)")


def _holdings_missing_a_detail(detail: str) -> str:
    """Mark a removed 863-868 field that held nothing but $8 link numbers
    (every other subfield empty) so the report counts it instead of listing it."""
    head = detail.split("\t", 1)[0]
    body = head[len("removed =000  XX"):] if head.startswith("removed =") else ""
    tokens = _LINK_ONLY_BODY_RE.findall(body)
    if tokens and all(code == "8" or not data.strip() for code, data in tokens):
        return "link-only " + detail
    return detail


def _008_length_category(detail: str) -> str:
    """A truncated 008 lost its trailing bytes; a padded one lost nothing, and
    neither did one whose cut-off tail was all blanks."""
    if "; truncated to " in detail:
        m_len = re.search(r"truncated to (\d+); original content: '(.*)'", detail)
        if m_len and not m_len.group(2)[int(m_len.group(1)):].strip():
            return "fixed_008_length"
        return "truncated_008"
    return "fixed_008_length"


def check_holdings_records(
    path: str, log_path: str, chunk_size: int = 16 * 1024 * 1024
) -> int:
    """Run `check_holdings_record` over every record in a holdings file
    (e.g. one of `split_bib_holdings`'s outputs) and write every issue
    found to its own combined log at `log_path`, grouped the same way as
    the main repair log (see `write_log`) -- everything lands in NOT
    FIXED, since this function only detects, never modifies. For actual
    repair, see `repair_holdings_records`, which the CLI's
    `--split-bib-holdings` uses instead.
    Returns the number of records that had at least one issue.
    """
    encoding = detect_encoding(path)
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    log_entries: list[LogEntry] = []
    n_flagged = 0
    idx = 0
    # See the matching comment in `split_bib_holdings` -- a cursor plus
    # periodic compaction avoids re-copying the whole buffer on every
    # single record.
    compact_threshold = 2 * chunk_size

    def _check(raw: bytes) -> None:
        nonlocal n_flagged, idx
        rec_text = raw.decode(encoding)
        issues, record_id = check_holdings_record(rec_text, encoding, with_004=True)
        if issues:
            n_flagged += 1
            for category, detail in issues:
                log_entries.append(LogEntry(category, False, ts, idx, record_id, detail))
        idx += 1

    with open(path, "rb") as fh:
        buf = b""
        pos = 0
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            buf += chunk
            while True:
                term = buf.find(b"\x1d", pos)
                if term == -1:
                    break
                _check(buf[pos:term + 1])
                pos = term + 1
            if pos > compact_threshold:
                buf = buf[pos:]
                pos = 0
        remainder = buf[pos:]
        if remainder:
            _check(remainder)
    if log_entries:
        write_log(log_path, log_entries)
    return n_flagged


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _default_output_path(input_path: str, run_dir: str | None = None) -> str:
    # The repaired .mrc is the deliverable: it lives beside the original input,
    # not in the run folder (which holds only logs/reports). run_dir is kept
    # for call compatibility and deliberately ignored.
    # Always .mrc regardless of the input's own extension (e.g. .marc,
    # .dat, pasted-text .txt) -- the repaired output is always valid
    # binary MARC, so it should always get the extension that implies
    # that, not whatever the (possibly misleading) input happened to use.
    base, _ext = os.path.splitext(input_path)
    return f"{base}_repaired.mrc"


def _load_overrides(path: str) -> dict[int, dict[int, list[tuple[str, list[tuple[str, str]]]]]]:
    """overrides.json shape:
    {
      "<record_index>": {
        "<field_index>": {"indicators": "  ", "subfields": [["a", "..."], ["b", "..."]]}
      }
    }
    """
    with open(path, encoding="utf-8") as fh:
        raw = json.load(fh)
    out: dict[int, dict[int, list]] = {}
    for rec_idx, fields in raw.items():
        out[int(rec_idx)] = {}
        for field_idx, spec in fields.items():
            indicators = spec["indicators"]
            subfields = [(c, d) for c, d in spec["subfields"]]
            out[int(rec_idx)][int(field_idx)] = (indicators, subfields)
    return out


@contextmanager
def _null_writer():
    """A context manager that yields None -- used in place of an optional
    output file (e.g. --mrk not requested) so callers can write `with
    open(...) as fh, (real_or_null) as maybe_fh:` uniformly and just check
    `if maybe_fh:` before writing, without an extra branch for "not
    requested at all"."""
    yield None


def _error_output_path(out_path: str) -> str:
    """Insert "_error" right before `out_path`'s extension -- e.g.
    "bib_repaired.mrc" -> "bib_repaired_error.mrc" -- mirroring
    `_timestamped_log_path`'s own insert-before-extension convention.
    Records this tool concludes it truly can't repair at all (see the
    UNFIXABLE section) are written here, byte-for-byte unchanged,
    instead of the main output -- so a badly mangled record can never
    end up silently mixed into an otherwise-clean load file."""
    base, ext = os.path.splitext(out_path)
    return f"{base}_error{ext}"


def _deleted_output_path(out_path: str) -> str:
    """"bib_repaired.mrc" -> "bib_repaired_deleted.mrc". With --remove-deleted-records,
    each record whose leader byte 05 is 'd' is copied here, byte-for-byte unchanged, and
    left out of the repaired file. Created lazily (see `_LazyBinaryWriter`)."""
    base, ext = os.path.splitext(out_path)
    return f"{base}_deleted{ext}"


def _authority_output_path(out_path: str) -> str:
    """"bib_repaired.mrc" -> "bib_repaired_authority.mrc". Authority records (leader/06 z)
    are copied here byte-for-byte unchanged and left out of the repaired file: this tool
    repairs bibliographic and holdings records only. Created lazily (see `_LazyBinaryWriter`)."""
    base, ext = os.path.splitext(out_path)
    return f"{base}_authority{ext}"


def _deleted_list_path(deleted_path: str) -> str:
    """"x_deleted.mrc" -> "x_deleted_list.txt" """
    return f"{os.path.splitext(deleted_path)[0]}_list.txt"


def write_deleted_list(deleted_path: str, run_dir: str | None = None) -> str:
    """Read the _deleted MARC file and write a tab-separated list of its records (record
    number, 001, 245 text) next to it. Nothing is printed; returns the list's path."""
    list_path = _deleted_list_path(deleted_path)
    if run_dir:
        list_path = os.path.join(run_dir, os.path.basename(list_path))
    with open(list_path, "w", encoding="utf-8", errors="replace") as fh:
        fh.write("record\t001\t245\n")
        for n, (parsed, _text) in enumerate(iter_repair_stream(deleted_path), 1):
            f001 = next((f.content for f in parsed.fields if f.tag == "001"), "") or ""
            f245 = next((f for f in parsed.fields if f.tag == "245"), None)
            title = " ".join(v for _c, v in (f245.subfields or [])) if f245 else ""
            fh.write(f"{n}\t{f001}\t{title}\n".replace("\r", " "))
    return list_path


def _additional_004_output_path(out_path: str) -> str:
    """Insert "_additional004s" right before `out_path`'s extension --
    e.g. "bib_repaired.mrc" -> "bib_repaired_additional004s.mrc" --
    mirroring `_error_output_path`'s own insert-before-extension
    convention. A holdings record with more than one 004 (Control
    Number -- see `split_holdings_multiple_004`) has every 004 past
    the first split out into its own duplicate record here, instead of
    the main output, so a file that's normally one 004 per holdings
    record stays that way for every downstream consumer -- created
    lazily (see `_LazyBinaryWriter`): a run with no multi-004 records
    never creates an empty file."""
    base, ext = os.path.splitext(out_path)
    return f"{base}_additional004s{ext}"


class _LazyBinaryWriter:
    """A binary file opened only on its first `write()` -- so a run with
    no UNFIXABLE records never creates an empty "_error" file that never
    needed to exist. Usable as its own context manager, alongside the
    other `with open(...) as ...` handles in `main`."""

    def __init__(self, path: str):
        self.path = path
        self._fh = None

    def __enter__(self) -> "_LazyBinaryWriter":
        return self

    def __exit__(self, *exc_info: object) -> None:
        if self._fh is not None:
            self._fh.close()

    def write(self, data: bytes) -> None:
        if self._fh is None:
            self._fh = open(self.path, "wb")
        self._fh.write(data)


def _needs_review_output_path(out_path: str) -> str:
    """Insert "_needs_review" right before `out_path`'s extension -- e.g.
    "bib_repaired.mrc" -> "bib_repaired_needs_review.mrc" -- mirroring
    `_error_output_path`'s own insert-before-extension convention. See
    `_divert_to_review`: a record some auto-fix would normally have
    touched, but whose fix is disabled via its own --no-... flag, is
    written here, byte-for-byte unchanged, instead of the main output,
    so a human can decide what to do with it instead of it silently
    missing whatever that fix would have supplied."""
    base, ext = os.path.splitext(out_path)
    return f"{base}_needs_review{ext}"


def _divert_to_review(
    log: Callable[[str, bool, int, str, str], None],
    review_fh: "_LazyBinaryWriter",
    review_path: str,
    rec_text: str,
    encoding_used: str,
    record_idx: int,
    rec_id: str,
    reason: str,
) -> None:
    """Shared by every "--no-fix-X diverts the record instead of leaving
    it half-fixed" check (currently just --no-add-default-245; see
    `main`'s bib loop) -- logs one "diverted_for_review" entry (always
    fixed=False, so it sorts into NOT FIXED -- see `_section_for`) whose
    detail states `reason`, that the record was copied unchanged to
    `review_path`, and the path itself, then writes `rec_text` there
    byte-for-byte unchanged, same as `_error_output_path`'s own
    byte-for-byte UNFIXABLE diversion. A future check that wants this
    same "pull it out for a human instead" behavior just calls this with
    its own `reason` -- no new log category or section registration
    needed, since an unregistered fixed=False category already lands in
    NOT FIXED on its own (see `_section_for`'s docstring)."""
    log(
        "diverted_for_review", False, record_idx, rec_id,
        f"{reason} -- record copied unchanged to {review_path} for manual review "
        "instead of being auto-fixed",
    )
    review_fh.write(rec_text.encode(encoding_used, errors="surrogateescape"))


def _read_text(path: str) -> str:
    """Read a MARC file or pasted-text file. See `_read_text_with_encoding`;
    this just discards which encoding was used, for callers that don't need
    to re-encode anything back to bytes later."""
    return _read_text_with_encoding(path)[0]


def _read_text_with_encoding(path: str) -> tuple[str, str]:
    """Read a MARC file or pasted-text file, returning (text, encoding_used).
    Real .mrc files may be UTF-8 or legacy MARC-8/Latin-1; try UTF-8 first
    (the common case for both pasted text and modern exports) and fall back
    to Latin-1, which never fails and preserves every byte 1:1 -- important
    both because this tool searches for exact control-character byte values,
    and so a record that can't be auto-repaired can still be passed through
    byte-for-byte using the same encoding it was read with."""
    with open(path, "rb") as fh:
        raw = fh.read()
    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return raw.decode("latin-1"), "latin-1"


#: Every category `repair_holdings_records` can log, run unconditionally
#: on every invocation regardless of any of its own parameters -- used
#: to build that run's `active_categories` for `write_log` (see below;
#: "added_missing_852c" is the one holdings category NOT here, since it
#: only runs at all when `fix_missing_852c` is set).
_HOLDINGS_ALWAYS_ACTIVE_CATEGORIES = {
    "unfixable",
    "padded_indicators",
    "holdings_escape_sequence",
    "transcoded_marc8",
    "removed_untranscodable_subfield",
    "removed_non_holdings_008",
    "merged_bib_holdings_record",
    "fixed_mojibake",
    "holdings_leader_byte_defaulted",
    "normalized_subfield_9_to_0",
    "normalized_smart_characters",
    "stripped_control_chars",
    "relabelled_utf8_record",
    "dropped_dangling_marc8_accent",
    "fixed_misplaced_subfield_code",
    "removed_invalid_subfield",
    "field_removed_because_missing_a",
    "added_default_008",
    "fixed_008_length",
    "recoded_852_b_to_i",
    "removed_extra_852_b",
    "removed_bad_call_number",
    "missing_call_number",
    "deleted_record",
    "added_missing_852_location",
    "removed_empty_852_subfield",
    "removed_null_identifier",
    "holdings_missing_004",
    "holdings_multiple_004",
    "holdings_852_duplicate_nr_subfield",
    "moved_extra_852_c_to_z",
    "holdings_852_b_suspect_content",
    "holdings_853_missing_8",
    "holdings_856_missing_u",
    "incomplete_852",
    "split_holdings_multiple_852",
    "oversized_sentinel_fixed",
    "truncated_oversized_field",
    "trimmed_oversized_record",
    "collapsed_oversized_field_escapes",
}


def repair_holdings_records(
    input_path: str,
    output_path: str,
    log_path: str,
    fix_missing_852c: bool = True,
    allow_single_digit_852b: bool = False,
    allow_oversized_sentinel: bool = False,
    trim_oversized_record_enabled: bool = True,
    full_categories: set[str] | None = None,
    on_progress: Callable[[int], None] | None = None,
    on_record: Callable[[int], None] | None = None,
    on_estimate: Callable[[int, int], None] | None = None,
    include_zero: bool = False,
    list_clean_checks: bool = False,
    switches: dict[str, bool] | None = None,
    header_lines: list[str] | None = None,
) -> dict[str, int]:
    """Actually repair a holdings-only MARC file (e.g. one of
    `split_bib_holdings`'s outputs) -- unlike `check_holdings_records`
    (still available, and still purely read-only), this rewrites the
    file. It reuses this tool's same self-determining structural repair
    (`iter_repair_stream`, Mode 1/2 -- fixes bad length/bad directory for
    free, since those are just consequences of a stale declared length
    once the record's real content is re-derived) plus the subset of
    the main bib pipeline's content fixes that are safe and meaningful
    for a holdings record specifically:

      * short-indicator padding (via `iter_repair_stream`'s own
        `fix_bad_indicators`)
      * double-encoded UTF-8 ("mojibake") correction
      * leader byte 05 defaulted the same way as bib records; byte 06
        (type of record) defaults to 'u' (Unknown) instead of bib's
        'a' (Language material); byte 17 (encoding level) is checked
        against holdings' OWN code set
        (`LEADER_17_ENCODING_LEVEL_VALID_HOLDINGS`, which includes 'm'
        and excludes blank, unlike the shared bib/authority/holdings
        union) and defaults to 'u' rather than blank -- see
        `fix_invalid_leader_bytes`. Logged as
        "holdings_leader_byte_defaulted" -- FIXED/REQUIRES ATTENTION,
        not INFORMATIONAL like the bib pipeline's equivalent -- since
        this changes real classification bytes and is worth
        highlighting rather than burying in the bottom, off-by-default
        section
      * $9 -> $0 subfield code normalization
      * typographic "smart" character normalization
      * misplaced-subfield-code recovery (a stray space between the
        delimiter and its real code -- see `fix_misplaced_subfield_codes`),
        same as the bib pipeline; runs first so these are recovered
        rather than caught by invalid-code removal below. Header+count
        always shown; not listed per-record by default (see
        `full_categories`) since this can be a large fraction of a
        file with this defect
      * invalid (non a-z0-9) subfield code removal
      * empty-field removal
      * a missing 008 gets a blank, syntactically-valid placeholder
        (see `add_default_holdings_008` -- there's no institution-
        agnostic *content* default the way bib's placeholder has one)
      * a wrong-length 008 is padded/truncated to the holdings-specific
        32 bytes (see `HOLDINGS_008_LENGTH`), not bib's 40
      * a missing 004 (Control Number linking to the bib record) is
        flagged NOT FIXED (category "holdings_missing_004", never
        invented -- see `_find_004_issues`); more than one is resolved
        the same way multiple 852s are (see `split_holdings_multiple_004`):
        the first 004 is kept on this record, and every additional one
        becomes its own duplicate holdings record (every other field
        copied verbatim) written to a separate "_additional004s" file
        (see `_additional_004_output_path`) rather than the main
        output -- flagged INFORMATIONAL (category "holdings_multiple_004",
        since a legitimate multi-bib link isn't necessarily wrong), NO
        DATA LOSS: every 004 is preserved, just reshaped to one per
        record
      * more than one 852 (Location) field is actually resolved --
        see `split_holdings_multiple_852`: the record is split into
        one output holdings record per usable ($b-bearing) 852, every
        other field duplicated verbatim into each copy, flagged FIXED
        (category "split_holdings_multiple_852"). An 852 with no $b
        at all isn't duplicated into any copy -- there's no location
        to split out -- it's dropped and flagged NOT FIXED instead
        (category "incomplete_852"). Every copy after the first gets
        "-2", "-3", etc. appended to field 001, so they no longer
        share one identifier (see `_suffix_holdings_identifier`).
        This is the one point in this pipeline where a single input
        record can produce more than one output record; see
        `on_estimate`'s caller and the returned "written" count below
      * more than one occurrence, WITHIN one 852, of a subfield the
        MARC 21 spec defines as Not Repeatable there (e.g. two $h --
        see `_852_NON_REPEATABLE_CODES` for the full list, and note $b/
        $c are deliberately excluded: both are officially Repeatable,
        unlike the pattern `fix_852_multiple_b` above actually corrects)
        has every occurrence after the first removed (category
        "holdings_852_duplicate_nr_subfield", FIXED/REQUIRES ATTENTION:
        real data discarded, the kept copy isn't necessarily the
        "right" one); see `strip_852_duplicate_non_repeatable_subfields`
      * an 852 $b (Sublocation) that's purely numeric or contains
        multiple literal "#" characters (a sign of subfields flattened
        into plain text by whatever exported the record) is replaced
        wholesale with `DEFAULT_852_LOCATION_CONTENT` (category
        "holdings_852_b_suspect_content", FIXED/REQUIRES ATTENTION:
        real data discarded, this tool has no way to know what the
        real location should have been) -- unless
        --allow-single-digit-852b is given, in which case a
        single-digit $b is left untouched instead; see
        `fix_852_b_suspect_content`
      * an 853 (Captions and Pattern -- Basic) field with no $8 (Field
        link and sequence number) -- the subfield an 863 needs to find
        its caption/pattern -- is flagged NOT FIXED (category
        "holdings_853_missing_8"): a real issue this institution's own
        downstream FOLIO/transform validation already flags, and this
        tool has no way to invent a real link/sequence number; see
        `find_853_missing_8`
      * an 856 (Electronic Location and Access) field with no $u (URI)
        gets the same treatment as bib's (category
        "holdings_856_missing_u"): an unambiguous URL in another
        subfield is recoded to $u (`recode_856_missing_u`); the rest
        is flagged NOT FIXED (`find_856_missing_u`)
      * 863/864/865/866/867/868 (Enumeration and Chronology / Textual
        Holdings, all three "levels") missing a non-empty, non-
        punctuation-only $a are removed the same way bib's
        `strip_missing_required_a` removes a heading field missing $a
        (see holdings_required_a_tags.txt); 853/854/855 (Captions and
        Pattern) get the same check but against {$a, $g, $i} instead of
        just {$a} -- see `HOLDINGS_CAPTION_PATTERN_VALID_CODES` -- since
        $g is a recognized alternate to $a there, and $i alone is valid
        for a chronology-only pattern with no enumeration captions at
        all. Both logged as "field_removed_because_missing_a", same
        category as the bib pipeline's equivalent
      * an 852 (Location) with more than one $b (Sublocation) subfield
        is always fixed down to one (see `fix_852_multiple_b`): if
        every $b has the exact same content, all but the first are
        just removed as a plain duplicate (the one genuinely
        unambiguous case, worded distinctly in the log -- "duplicate",
        not "no way to tell"); otherwise, if there's exactly two
        distinct $b's, $h is present, one $b is before it and the
        other after, and there's no $i (Item part) already, the second
        $b is recoded to $i instead -- it's actually the cutter
        number/date/copy note that goes with $h's classification, just
        miscoded; otherwise, if exactly one $b looks like something
        other than a location code (see `_is_852_b_non_location`) that
        one is removed and the real location kept; otherwise (every
        remaining $b looks equally location-like, or none does) the
        last one is removed as an arbitrary fallback. The recode case
        lands under its own category ("recoded_852_b_to_i"); all three
        removal cases share another ("removed_extra_852_b") -- both
        FIXED/REQUIRES ATTENTION, since real data was reinterpreted or
        discarded either way, worth a second look regardless of which
        of the four happened
      * 852 (Location)'s $h (Classification part -- the call number) is
        handled two ways depending on what's actually wrong (see
        `fix_852_call_number`): present but unusable (empty or
        punctuation-only) is a bad subfield, so just that subfield is
        removed and the rest of the field left alone (category
        "removed_bad_call_number", FIXED/REQUIRES ATTENTION -- real
        data discarded); missing entirely isn't a fix at all -- nothing
        to remove, so the field is left completely untouched and just
        flagged (category "missing_call_number", INFORMATIONAL: a call
        number can legitimately be absent, e.g. for some serials/
        electronic holdings, so this isn't as urgent as a genuine
        defect). Header+count always shown; per-record listing only
        via `full_categories` -- off by default since it can be a
        large fraction of a file, same reasoning as
        "removed_null_identifier" below)
      * an 852 field that survives the above but has no usable location
        in $a, $b, or $c -- which subfield actually carries it is
        source-system-dependent (see `fix_missing_852_location`) --
        always gets a placeholder inserted into $c if the record's own
        004 identifies it as OCLC WMS-sourced (see
        `_is_wms_holdings_record`), $b otherwise (the subfield most
        other systems treat as location-bearing); unlike $c below this
        isn't opt-in
      * if `fix_missing_852c` is set (on by default -- see
        --no-fix-missing-852c) and the record's own 004 identifies it
        as OCLC WMS-sourced (see `_is_wms_holdings_record`), an 852
        (Location) field missing $c (shelving location) gets a
        placeholder $c appended (see `add_missing_852c`); no-op for a
        non-WMS record, since $c isn't that record's live location
        subfield
      * any remaining subfield within an 852 that has no data at all
        (e.g. a bare $2 with nothing after it) is removed -- except
        $h, already handled specifically above -- see
        `strip_empty_852_subfields` (category
        "removed_empty_852_subfield", FIXED/REQUIRES ATTENTION); runs
        after all the other 852 content fixes above, so it only mops
        up whatever they didn't already turn into something else
      * any subfield with no data at all on any OTHER field (852 is
        fully covered by the fixes above) is likewise removed -- see
        `strip_null_identifiers` (category "removed_null_identifier",
        INFORMATIONAL). The fix itself always runs; header+count
        always shown, per-record listing only via `full_categories`
        -- off by default, same large-fraction-of-a-file reasoning as
        "fixed_misplaced_subfield_code" above
      * a non-numeric tag is renamed to an unused 9XX slot, same
        deferred two-pass approach `main` uses for bib records (needs
        every tag in the *holdings* file specifically, so this is
        tracked separately from the bib pass)
      * an 001 (or other record identifier -- see `record_identifier`)
        reused across more than one record in this run is flagged for
        every record involved (category "duplicate_identifier",
        DUPLICATE RECORDS section, same as the bib pipeline) -- see
        `find_duplicate_identifiers`; this is a whole-file check, run
        once after the full pass, same as the bib pipeline's equivalent

    Deliberately NOT applied here (bib-specific, would misfire on a
    holdings record): a placeholder 245 (holdings records have no 245),
    `strip_duplicate_non_repeatable_fields` (its tag list --
    non_repeatable_tags.txt -- was built against bibliographic field
    semantics), and `remap_999_to_945` (a Sierra/bib-specific
    convention). MARC-8-to-UTF-8 transcoding is also skipped for now (an
    explicit, temporary scope decision, not a permanent one) -- an ESC
    byte is still flagged (category "holdings_escape_sequence", NOT
    FIXED) rather than silently left in a record declared UTF-8. A null
    identifier (subfield present but empty) IS fixed, though -- see
    `strip_null_identifiers` above.

    A record that can't be structurally parsed at all, or whose split
    copy assembles too large for ISO 2709 to represent, is diverted --
    byte-for-byte unchanged -- to a separate "_error" file next to the
    main output (see `_error_output_path`), exactly like the main bib
    pipeline treats its own unfixable records (category "unfixable",
    UNFIXABLE section, DATA LOSS: it's excluded from the main output
    entirely). By default, a split copy over 99999 bytes is diverted
    here too, the same way the bib pipeline's own main() loop does --
    confirmed empirically that FOLIO Data Import aborts its entire batch
    with no job log on a record needing that sentinel, rather than
    rejecting just the one record. Pass `allow_oversized_sentinel=True`
    (default False -- see main()'s --allow-oversized-sentinel) only if
    your import target is confirmed to handle the sentinel correctly;
    it's then written to the main output as usual (category
    oversized_sentinel_fixed). One case where output record count differs from input
    record count in the *other* direction is `split_holdings_multiple_852`
    above: one input record with multiple usable 852s becomes multiple
    output records. `split_holdings_multiple_004` is similar but writes
    its extra copies to `_additional_004_output_path(output_path)`
    instead, so it never affects `output_path`'s own record count.

    `on_progress`/`on_record` mirror `split_bib_holdings`'s parameters
    of the same name -- liveness only, no effect on the repair.
    `on_estimate`, if given, is called after every record with
    (records processed so far, bytes consumed so far) -- meant to be
    wired to a `ProgressReporter`'s `maybe_print_estimate`, which
    self-throttles to fire (at most) once early in a long run and is a
    cheap no-op every other call, the same way `main`'s own bib loop
    uses it.

    Returns {"total": n, "written": n, "unfixable": n, "log_lines": n,
    "not_fixed": n, "additional_004_written": n} -- "total" is input
    records read, "written" is output records actually written to
    `output_path` (excludes anything diverted to the "_error" file or
    to the "_additional004s" file; equal to "total" - "unfixable"
    unless `split_holdings_multiple_852` also happened).
    "additional_004_written" is how many extra records
    `split_holdings_multiple_004` wrote to the "_additional004s" file
    (0 if that file was never created).
    """
    def on(dest: str) -> bool:
        """Is this repair/check's switch on? (see switches.py; `switches` None = all defaults)"""
        return switches is None or switches.get(dest, True)

    run_started = datetime.now(timezone.utc)
    encoding_used = detect_encoding(input_path)
    holdings_required_a_tags = load_tag_list(DEFAULT_HOLDINGS_REQUIRED_A_TAGS_FILE)
    error_path = _error_output_path(output_path)
    additional_004_path = _additional_004_output_path(output_path)
    deleted_path = _deleted_output_path(output_path)
    # off unless asked for: `on()` would treat a missing key as True
    remove_deleted = bool(switches and switches.get("remove_deleted_records", False))
    n_deleted = 0
    log_entries: list[LogEntry] = []
    used_tags: set[str] = set()
    pending_tag_fixes: list[tuple[int, int, int, str]] = []
    id_records: list[tuple[int, str, str]] = []
    location_suggester = Location852cSuggester()
    pending_c_suggestions: list[tuple[LogEntry, tuple]] = []
    n_total = 0
    n_written = 0
    n_unfixable = 0
    n_new_holdings_records = 0
    n_additional_004_written = 0
    bytes_consumed_for_estimate = 0

    # The current record's original 004 value(s), appended to its identifier
    # in holdings log lines: "record N (id / 004)".
    current_004 = [""]
    id_004: dict[int, str] = {}  # record_idx -> 004 text, for duplicate_identifier rows

    def log(category: str, fixed: bool, record_idx: int, rec_id: str, detail: str) -> None:
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if rec_id and current_004[0]:
            rec_id = join_004(rec_id, current_004[0])
        log_entries.append(LogEntry(category, fixed, ts, record_idx, rec_id, detail))

    with open(output_path, "wb") as out_fh, _LazyBinaryWriter(error_path) as error_fh, \
            _LazyBinaryWriter(additional_004_path) as additional_004_fh, \
            _LazyBinaryWriter(deleted_path) as deleted_fh:
        record_stream = iter_repair_stream(
            input_path, on_progress=on_progress, fix_bad_indicators=on("fix_bad_indicators"),
            collapse_oversized_fields=on("collapse_oversized_field_escapes"),
            truncate_oversized_fields=on("truncate_oversized_field"),
        )
        for i, (parsed, rec_text) in enumerate(record_stream):
            n_total += 1
            current_004[0] = ", ".join(
                f.content for f in parsed.fields if f.tag == "004" and f.content
            )
            if current_004[0]:
                id_004[i] = current_004[0]
            if on_record is not None:
                on_record(n_total)
            # errors="surrogateescape" here and below: rec_text is the raw,
            # untouched original text, so it can still carry a
            # surrogate-escaped byte from a source-file corruption that
            # wasn't valid UTF-8 (see iter_repair_stream) -- round-tripping
            # it back to that same original byte, rather than raising, is
            # exactly what "written unchanged to the error file" already
            # means here.
            if on_estimate is not None:
                bytes_consumed_for_estimate += len(
                    rec_text.encode(encoding_used, errors="surrogateescape")
                )
                on_estimate(n_total, bytes_consumed_for_estimate)

            if parsed.unresolved:
                reason = parsed.unresolved[0][3]
                print(
                    f"record {i}: UNFIXABLE ({reason}) -- writing to {error_path} instead",
                    file=sys.stderr,
                )
                log("unfixable", False, i, "", f"written to {error_path} unchanged: {reason}")
                error_fh.write(rec_text.encode(encoding_used, errors="surrogateescape"))
                n_unfixable += 1
                continue

            if remove_deleted and find_deleted_record(parsed):
                # copied unchanged to the _deleted file, left out of the repaired file,
                # and reported like any deleted_record -- with a note saying it was removed
                log(
                    "deleted_record", False, i, record_identifier(parsed),
                    "LDR/05 is 'd' (record marked deleted) -- REMOVED from the repaired "
                    f"file; copied unchanged to {deleted_path}",
                )
                deleted_fh.write(rec_text.encode(encoding_used, errors="surrogateescape"))
                n_deleted += 1
                continue

            for tag, spaces_added, original_indicators, preview in parsed.indicator_fixes:
                rec_id = record_identifier(parsed)
                log(
                    "padded_indicators", True, i, rec_id,
                    f"padded {spaces_added} space(s) into short indicators on ={tag} "
                    f"(was {original_indicators!r}, first subfield {preview!r})",
                )
            for tag, before, after, stripped, preview in parsed.collapsed_oversized_fields:
                rec_id = record_identifier(parsed)
                log(
                    "collapsed_oversized_field_escapes", True, i, rec_id,
                    f"={tag} was {before} bytes, over ISO 2709's 9999-byte "
                    f"directory length limit -- collapsed to {after} bytes "
                    f"({stripped} spurious escape pair(s) removed; "
                    f"preview: {preview!r})",
                )
            for tag, before, after, tail in parsed.truncated_oversized_fields:
                rec_id = record_identifier(parsed)
                log(
                    "truncated_oversized_field", True, i, rec_id,
                    f"={tag} was {before} bytes, over ISO 2709's 9999-byte "
                    f"directory length limit -- truncated to {after} bytes "
                    f"(dropped tail starts: {tail!r})",
                )
            has_escape = ESCAPE in rec_text
            if has_escape and on("transcode_holdings_marc8"):
                try:
                    transcoded, removed_untranscodable = transcode_marc8_to_utf8(parsed)
                except (UnicodeDecodeError, RuntimeError) as exc:
                    # parsed is left untouched on failure; the ESC is flagged below
                    log(
                        "transcode_marc8_failed", False, i, record_identifier(parsed),
                        f"could not transcode MARC-8 -> UTF-8: {exc}",
                    )
                else:
                    rec_id = record_identifier(parsed)
                    for detail in removed_untranscodable:
                        log("removed_untranscodable_subfield", True, i, rec_id, detail)
                    if transcoded:
                        log("transcoded_marc8", True, i, rec_id, "transcoded MARC-8 -> UTF-8")
                    has_escape = _parsed_has_escape(parsed)
            if has_escape and on("check_holdings_escape_sequences"):
                rec_id = record_identifier(parsed)
                log(
                    "holdings_escape_sequence", False, i, rec_id,
                    "contains an ESC (0x1B) byte -- possible unconverted MARC-8 "
                    "escape sequence (MARC-8-to-UTF-8 conversion was not applied: "
                    "switched off, failed, or the record already declares UTF-8)",
                )
            rec_id = record_identifier(parsed)
            if on("check_deleted_records"):
                for detail in find_deleted_record(parsed):
                    log("deleted_record", False, i, rec_id, detail)
            if on("fix_mojibake"):
                for detail in find_and_fix_mojibake(parsed):
                    log("fixed_mojibake", True, i, rec_id, detail)
            if on("fix_invalid_leader_bytes"):
                for detail in fix_invalid_leader_bytes(
                    parsed,
                    type_of_record_default="u",
                    encoding_level_valid=LEADER_17_ENCODING_LEVEL_VALID_HOLDINGS,
                    encoding_level_default="u",
                ):
                    log("holdings_leader_byte_defaulted", True, i, rec_id, detail)
            if on("normalize_subfield_9"):
                for detail in normalize_subfield_9_to_0(parsed):
                    log("normalized_subfield_9_to_0", True, i, rec_id, detail)
            if on("normalize_smart_characters"):
                for detail in normalize_smart_characters(parsed):
                    log("normalized_smart_characters", True, i, rec_id, detail)
            if on("strip_control_chars"):
                for detail in strip_control_chars(parsed, strip_esc=False):
                    log("stripped_control_chars", True, i, rec_id, detail)
            if on("fix_misplaced_subfield_codes"):
                for detail in fix_misplaced_subfield_codes(parsed):
                    log("fixed_misplaced_subfield_code", True, i, rec_id, detail)
            for detail in strip_invalid_subfield_codes(parsed):
                log("removed_invalid_subfield", True, i, rec_id, detail)
            if on("strip_missing_required_a"):
                for detail in strip_missing_required_a(
                    parsed, holdings_required_a_tags - HOLDINGS_ENUM_CHRON_TAGS,
                ):
                    log("field_removed_because_missing_a", True, i, rec_id,
                        _holdings_missing_a_detail(detail))
                for detail in strip_missing_required_a(
                    parsed, HOLDINGS_ENUM_CHRON_TAGS,
                    valid_codes=HOLDINGS_ENUM_CHRON_VALID_CODES,
                ):
                    log("field_removed_because_missing_a", True, i, rec_id,
                        _holdings_missing_a_detail(detail))
                for detail in strip_missing_required_a(
                    parsed, HOLDINGS_CAPTION_PATTERN_TAGS,
                    valid_codes=HOLDINGS_CAPTION_PATTERN_VALID_CODES,
                ):
                    log("field_removed_because_missing_a", True, i, rec_id,
                        _holdings_missing_a_detail(detail))
            if on("strip_empty_fields"):
                strip_empty_fields(parsed)
            if on("check_merged_checkin_records"):
                for detail in find_merged_bib_holdings(parsed):
                    log("merged_bib_holdings_record", False, i, rec_id, detail)
            if on("remove_non_holdings_008"):
                for detail in drop_non_holdings_008(parsed):
                    log("removed_non_holdings_008", True, i, rec_id, detail)
            if on("add_default_008"):
                for detail in add_default_holdings_008(parsed):
                    log("added_default_008", True, i, rec_id, detail)
            if on("fix_008_length"):
                for detail in fix_008_length(parsed, expected_len=HOLDINGS_008_LENGTH):
                    log(_008_length_category(detail), True, i, rec_id, detail)
            recoded_b_to_i, removed_extra_b = fix_852_multiple_b(
                parsed, recode=on("recode_852_b_to_i"), remove=on("remove_extra_852_b"),
            )
            for detail in recoded_b_to_i:
                log("recoded_852_b_to_i", True, i, rec_id, detail)
            for detail in removed_extra_b:
                log("removed_extra_852_b", True, i, rec_id, detail)
            removed_call_number, missing_call_number = fix_852_call_number(
                parsed, remove_bad=on("remove_bad_call_number"),
            )
            for detail in removed_call_number:
                log("removed_bad_call_number", True, i, rec_id, detail)
            if on("check_missing_call_number"):
                for detail in missing_call_number:
                    log("missing_call_number", False, i, rec_id, detail)
            if on("add_missing_852_location"):
                for detail in fix_missing_852_location(parsed):
                    log("added_missing_852_location", True, i, rec_id, detail)
            location_suggester.observe(parsed)
            if fix_missing_852c and on("fix_missing_852c"):
                missing_c_keys = location_suggester.keys_missing_c(parsed)
                for detail, key in zip(add_missing_852c(parsed), missing_c_keys):
                    log("added_missing_852c", True, i, rec_id, detail)
                    pending_c_suggestions.append((log_entries[-1], key))
            if on("remove_empty_852_subfields"):
                for detail in strip_empty_852_subfields(parsed):
                    log("removed_empty_852_subfield", True, i, rec_id, detail)
            if on("remove_null_identifiers"):
                for detail in strip_null_identifiers(parsed):
                    log("removed_null_identifier", True, i, rec_id, detail)
            if on("check_holdings_missing_004") and not any(f.tag == "004" for f in parsed.fields):
                for category, detail in _find_004_issues(0):
                    log(category, False, i, rec_id, detail)
            if on("remove_duplicate_852_nr_subfields"):
                for detail in strip_852_duplicate_non_repeatable_subfields(parsed):
                    log("holdings_852_duplicate_nr_subfield", True, i, rec_id, detail)
            if on("move_extra_852_c_to_z"):
                for detail in move_extra_852_c_to_z(parsed):
                    log("moved_extra_852_c_to_z", True, i, rec_id, detail)
            if on("fix_852_b_suspect_content"):
                for detail in fix_852_b_suspect_content(parsed, allow_single_digit_852b):
                    log("holdings_852_b_suspect_content", True, i, rec_id, detail)
            if on("check_853_missing_8"):
                for detail in find_853_missing_8(parsed):
                    log("holdings_853_missing_8", False, i, rec_id, detail)
            if on("fix_holdings_856_missing_u"):
                for detail in recode_856_missing_u(parsed):
                    log("holdings_856_missing_u", True, i, rec_id,
                        f"{detail} -- NO DATA LOSS")
                for detail in find_856_missing_u(parsed):
                    log("holdings_856_missing_u", False, i, rec_id,
                        f"{detail} -- DATA LOSS")

            if on("split_multiple_852"):
                records_to_write, incomplete_852_details = split_holdings_multiple_852(parsed)
            else:
                records_to_write, incomplete_852_details = [parsed], []
            for detail in incomplete_852_details:
                log("incomplete_852", False, i, rec_id, detail)
            if len(records_to_write) > 1:
                n_new_holdings_records += len(records_to_write) - 1
                log(
                    "split_holdings_multiple_852", True, i, rec_id,
                    f"record had {len(records_to_write) + len(incomplete_852_details)} "
                    f"852 (Location) fields; split into {len(records_to_write)} "
                    "holdings records, one per usable 852",
                )

            resolved_records = []
            additional_004_records: list[ParsedRecord] = []
            for rec in records_to_write:
                if on("split_multiple_004"):
                    main_rec, extra_004_recs = split_holdings_multiple_004(rec)
                else:
                    main_rec, extra_004_recs = rec, []
                resolved_records.append(main_rec)
                if extra_004_recs:
                    n_additional_004_written += len(extra_004_recs)
                    additional_004_records.extend(extra_004_recs)
                    log(
                        "holdings_multiple_004", False, i, rec_id,
                        f"record has {1 + len(extra_004_recs)} 004 (Control "
                        "Number) field(s) -- kept the first here, wrote "
                        f"{len(extra_004_recs)} additional record(s) (one per "
                        f"remaining 004) to {additional_004_path}",
                    )
            records_to_write = resolved_records

            if trim_oversized_record_enabled and on("trim_oversized_record"):
                for rec in records_to_write:
                    trim_detail = trim_oversized_record(rec)
                    if trim_detail:
                        log("trimmed_oversized_record", True, i, rec_id, trim_detail)
            try:
                assembled_records = [assemble_marc(rec) for rec in records_to_write]
                additional_004_assembled = [
                    assemble_marc(rec) for rec in additional_004_records
                ]
            except RepairError as exc:
                print(
                    f"record {i}: {exc} -- writing to {error_path} instead",
                    file=sys.stderr,
                )
                log("unfixable", False, i, rec_id, f"written to {error_path} unchanged: {exc}")
                error_fh.write(rec_text.encode(encoding_used, errors="surrogateescape"))
                n_unfixable += 1
                if rec_id:
                    id_records.append((i, rec_id, rec_text[:5]))
                continue

            if rec_id:
                id_records.append((i, rec_id, assembled_records[0][:5].decode("ascii")))

            for rec, assembled in zip(records_to_write, assembled_records):
                if len(assembled) > 99999 and not allow_oversized_sentinel:
                    # Same reasoning as the bib pipeline's own default
                    # behavior: spec-valid MARC21, but known to abort
                    # FOLIO Data Import's whole batch with no log --
                    # diverted to the _error file instead.
                    print(
                        f"record {i}: {len(assembled)} bytes, requires the MARC21 "
                        f"oversized-length sentinel -- writing to {error_path} "
                        "instead",
                        file=sys.stderr,
                    )
                    log(
                        "unfixable", False, i, rec_id,
                        f"record is {len(assembled)} bytes, requiring the leader's "
                        "MARC21 oversized-length sentinel (99999) -- known to make "
                        "FOLIO Data Import abort the whole job with no log -- "
                        f"written to {error_path} unchanged instead of the main "
                        "output",
                    )
                    error_fh.write(assembled)
                    n_unfixable += 1
                    continue
                if len(assembled) > 99999:
                    log(
                        "oversized_sentinel_fixed", True, i, rec_id,
                        f"record is {len(assembled)} bytes; leader declares the "
                        "MARC21 sentinel 99999 instead (real end is still found "
                        "from the record terminator, nothing lost) -- kept in the "
                        "main output only because allow_oversized_sentinel is set",
                    )

                offset = out_fh.tell()
                out_fh.write(assembled)
                n_written += 1

                has_invalid_tag = False
                for f in rec.fields:
                    if f.tag.isdigit():
                        used_tags.add(f.tag)
                    else:
                        has_invalid_tag = True
                if has_invalid_tag and on("fix_invalid_tags"):
                    rec_encoding = "utf-8" if rec.leader[9:10] == "a" else "latin-1"
                    pending_tag_fixes.append((i, offset, len(assembled), rec_encoding))

            for assembled in additional_004_assembled:
                additional_004_fh.write(assembled)

    if pending_tag_fixes:
        replacement_tag = pick_unused_9xx_tag(used_tags)
        fix_ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if replacement_tag is None:
            _rewrite_stripping_invalid_tags(
                output_path, pending_tag_fixes, log_entries, fix_ts, append_004=True,
            )
        else:
            with open(output_path, "r+b") as fixup_fh:
                for record_idx, offset, length, rec_encoding in pending_tag_fixes:
                    fixup_fh.seek(offset)
                    raw = fixup_fh.read(length)
                    rec = read_intact_record(raw.decode(rec_encoding))
                    rec_id = record_identifier(rec)
                    rec_004 = ", ".join(
                        f.content for f in rec.fields if f.tag == "004" and f.content
                    )
                    if rec_id and rec_004:
                        rec_id = join_004(rec_id, rec_004)
                    for detail in fix_invalid_tags(rec, replacement_tag):
                        log_entries.append(
                            LogEntry("invalid_tag", True, fix_ts, record_idx, rec_id, detail)
                        )
                    fixed_bytes = assemble_marc(rec)
                    assert len(fixed_bytes) == length, (
                        "tag rename must not change a record's total byte length"
                    )
                    fixup_fh.seek(offset)
                    fixup_fh.write(fixed_bytes)

    # The suggestions need the whole file's $c statistics, so they're
    # appended now rather than while the records were being read.
    for entry, key in pending_c_suggestions:
        entry.detail += location_suggester.suggestion(key)

    dup_ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if on("check_duplicate_identifiers"):
        dup_entries = find_duplicate_identifiers(id_records, dup_ts, id_004)
        for entry in dup_entries:
            suffix = id_004.get(entry.record_idx)
            if suffix:
                entry.record_id = join_004(entry.record_id, suffix)
        log_entries.extend(dup_entries)

    active_categories = set(_HOLDINGS_ALWAYS_ACTIVE_CATEGORIES) | {"duplicate_identifier"}
    if fix_missing_852c:
        active_categories.add("added_missing_852c")
    if switches is not None:
        active_categories -= inactive_categories(switches, "holdings")
    resolved_full_categories = _ALWAYS_FULL_CATEGORIES | (full_categories or set())
    count_notes = {}
    if n_new_holdings_records:
        count_notes["split_holdings_multiple_852"] = (
            f"{n_new_holdings_records} new holdings record(s) added"
        )
    if n_additional_004_written:
        count_notes["holdings_multiple_004"] = (
            f"{n_additional_004_written} additional record(s) written to "
            f"{os.path.basename(additional_004_path)}"
        )
    if n_deleted:
        count_notes["deleted_record"] = (
            f"all REMOVED from the repaired file; copied unchanged to "
            f"{os.path.basename(deleted_path)}"
        )
    count_notes = count_notes or None
    _write_run_timing_header(
        log_path, run_started, datetime.now(timezone.utc),
        input_path, output_path,
        error_path if os.path.exists(error_path) else None,
        source_count=n_total, repaired_count=n_written, problem_count=n_unfixable,
        extra_lines=header_lines,
        deleted_path=deleted_path if n_deleted else None, deleted_count=n_deleted,
    )
    write_log(
        log_path, log_entries, active_categories=active_categories,
        full_categories=resolved_full_categories, count_notes=count_notes,
        include_zero=include_zero,
        list_clean_checks=list_clean_checks,
    )
    n_not_fixed = sum(1 for e in log_entries if _section_for(e)[1] == "NOT FIXED")
    return {
        "total": n_total,
        "written": n_written,
        "unfixable": n_unfixable,
        "log_lines": len(log_entries),
        "not_fixed": n_not_fixed,
        "additional_004_written": n_additional_004_written,
        "deleted": n_deleted,
    }


# ---------------------------------------------------------------------------
# Run profiles: named sets of switches kept as JSON files (see profiles/)
# ---------------------------------------------------------------------------

DEFAULT_PROFILE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "profiles")


# Per-run paths, one-shot modes, and the profile options themselves never go
# in a profile.
PROFILE_EXCLUDED_DESTS = frozenset({
    "help", "input", "out", "log", "count", "mrk", "overrides",
    "sample_problems", "sample_log",
    "profile", "profile_dir", "no_profile", "list_profiles",
})


_PROFILE_TOP_LEVEL_KEYS = frozenset({"name", "description", "options"})


class ProfileError(Exception):
    """A profile file is unreadable or holds options that don't validate."""


def profile_option_actions(parser: argparse.ArgumentParser) -> dict:
    """dest -> argparse action, for every option a profile may set."""
    return {
        a.dest: a for a in parser._actions
        if a.option_strings and a.dest not in PROFILE_EXCLUDED_DESTS
        and a.dest not in GROUP_DESTS
    }


def profile_value_kind(action: argparse.Action) -> str:
    """'bool', 'list', 'int' or 'str' -- the JSON type a profile must use for this option."""
    if isinstance(action, (
        argparse._StoreTrueAction, argparse._StoreFalseAction, argparse.BooleanOptionalAction,
        ToggleAction,
    )):
        return "bool"
    if isinstance(action, argparse._AppendAction):
        return "list"
    if action.type is int:
        return "int"
    return "str"


def validate_profile_options(parser: argparse.ArgumentParser, options: dict, source: str) -> dict:
    """Check a profile's options against the real parser; raise ProfileError on the first one."""
    actions = profile_option_actions(parser)
    unknown = sorted(set(options) - set(actions))
    if unknown:
        raise ProfileError(
            f"{source}: unknown option(s) {', '.join(unknown)} -- keys are the long option "
            f"names without dashes, e.g. \"fix_mojibake\" (see --help)"
        )
    for dest, value in options.items():
        action = actions[dest]
        kind = profile_value_kind(action)
        ok = {
            "bool": isinstance(value, bool),
            "list": isinstance(value, list) and all(isinstance(v, str) for v in value),
            "int": isinstance(value, int) and not isinstance(value, bool),
            "str": value is None or isinstance(value, str),
        }[kind]
        if not ok:
            raise ProfileError(f"{source}: option {dest!r} must be a {kind}, got {value!r}")
        if action.choices and value is not None and kind == "str" and value not in action.choices:
            raise ProfileError(
                f"{source}: option {dest!r} must be one of {', '.join(map(str, action.choices))}, "
                f"got {value!r}"
            )
    return dict(options)


def load_profile_file(path: str, parser: argparse.ArgumentParser) -> dict:
    """Read and validate one profile file: {"name", "description", "path", "options"}."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as exc:
        raise ProfileError(f"{path}: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("options"), dict):
        raise ProfileError(f"{path}: expected a JSON object with an \"options\" object")
    extra = sorted(set(data) - _PROFILE_TOP_LEVEL_KEYS)
    if extra:
        raise ProfileError(f"{path}: unknown top-level key(s) {', '.join(extra)}")
    name = data.get("name") or os.path.splitext(os.path.basename(path))[0]
    description = data.get("description") or ""
    if not isinstance(name, str) or not isinstance(description, str):
        raise ProfileError(f"{path}: \"name\" and \"description\" must be strings")
    return {
        "name": name,
        "description": description,
        "path": path,
        "options": validate_profile_options(parser, data["options"], path),
    }


def resolve_profile_dir(requested: str | None) -> str:
    """--profile-dir if it is a readable directory, else the profiles/ dir next to the script."""
    if requested:
        if os.path.isdir(requested) and os.access(requested, os.R_OK):
            return requested
        print(
            f"warning: --profile-dir {requested!r} is not a readable directory; "
            f"using {DEFAULT_PROFILE_DIR}",
            file=sys.stderr,
        )
    return DEFAULT_PROFILE_DIR


def discover_profiles(directory: str, parser: argparse.ArgumentParser) -> list[dict]:
    """Every valid *.json profile in directory, sorted by file name; invalid ones are
    skipped with a warning on stderr."""
    if not os.path.isdir(directory):
        return []
    profiles = []
    for filename in sorted(os.listdir(directory)):
        if not filename.lower().endswith(".json"):
            continue
        try:
            profiles.append(load_profile_file(os.path.join(directory, filename), parser))
        except ProfileError as exc:
            print(f"warning: skipping invalid profile -- {exc}", file=sys.stderr)
    return profiles


def _choose_profile_interactively(profiles: list[dict], parser: argparse.ArgumentParser):
    print("Multiple profiles found:")
    for i, p in enumerate(profiles, 1):
        print(f"  {i}. {p['name']}" + (f" -- {p['description']}" if p["description"] else ""))
    print("  0. none (use the built-in defaults)")
    while True:
        try:
            answer = input(f"Which profile? [0-{len(profiles)}]: ").strip()
        except EOFError:
            parser.error("no profile chosen")
        if answer == "0":
            return None
        if answer.isdigit() and 1 <= int(answer) <= len(profiles):
            return profiles[int(answer) - 1]
        for p in profiles:
            if answer and answer.lower() == p["name"].lower():
                return p
        print(f"{answer!r} is not a choice -- try again, or Ctrl-C to quit", file=sys.stderr)


def select_profile(parser: argparse.ArgumentParser, args: argparse.Namespace) -> dict | None:
    """The profile to run with, or None. --no-profile: none. --profile NAME|PATH: that one.
    Otherwise discover: none found -> None, one -> it, several -> ask (error if not a terminal)."""
    if args.no_profile:
        return None
    if args.profile and os.path.isfile(args.profile):
        try:
            return load_profile_file(args.profile, parser)
        except ProfileError as exc:
            parser.error(str(exc))
    profiles = discover_profiles(resolve_profile_dir(args.profile_dir), parser)
    if args.profile:
        for p in profiles:
            stem = os.path.splitext(os.path.basename(p["path"]))[0]
            if args.profile.lower() in (p["name"].lower(), stem.lower()):
                return p
        found = ", ".join(p["name"] for p in profiles) or "none"
        parser.error(f"no profile {args.profile!r} found (available: {found})")
    if not profiles:
        return None
    if len(profiles) == 1:
        return profiles[0]
    if not sys.stdin.isatty():
        parser.error(
            "multiple profiles found and stdin is not a terminal -- pass --profile NAME "
            "or --no-profile (found: " + ", ".join(p["name"] for p in profiles) + ")"
        )
    return _choose_profile_interactively(profiles, parser)


def list_profiles_command(parser: argparse.ArgumentParser, args: argparse.Namespace) -> int:
    directory = resolve_profile_dir(args.profile_dir)
    profiles = discover_profiles(directory, parser)
    if not profiles:
        print(f"no profiles found in {directory}")
        return 0
    print(f"{len(profiles)} profile(s) in {directory}:")
    for p in profiles:
        print(f"  {p['name']} ({os.path.basename(p['path'])})"
              + (f" -- {p['description']}" if p["description"] else ""))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "input", nargs="?", default=None,
        help="MARC file (.mrc) or pasted-text file with one or more records "
        "-- prompted for interactively if omitted",
    )
    parser.add_argument(
        "-o", "--out", help="output .mrc file (default: INPUT_repaired.mrc beside the input file)"
    )
    parser.add_argument(
        "--count",
        action="store_true",
        help="print the number of records in the input file and exit "
        "immediately -- counts raw record-terminator (0x1D) bytes in "
        "big binary chunks without parsing or repairing anything, for "
        "speed on large files. No output file is written",
    )
    parser.add_argument(
        "--split-bib-holdings",
        action="store_true",
        help="split the input into separate bib and holdings files by each "
        "record's leader byte 6 (type of record) first -- no repair is "
        "done as part of the split step itself. Output: INPUT_bib.EXT "
        "and INPUT_holdings.EXT next to the input; a record whose leader "
        "byte 6 isn't a recognized bib or holdings code (or is "
        "missing/corrupted) is never guessed at -- it's written "
        "instead to INPUT_unclassified.EXT (only created if needed) "
        "and reported on stderr. Both resulting files are then "
        "automatically repaired: holdings records via "
        "repair_holdings_records() -- the same categories of "
        "structural/content fix already applied to bib records (bad "
        "length, bad directory, missing 008 [a holdings-specific "
        "32-byte placeholder, not bib's], bad indicators, invalid "
        "subfield codes, mojibake, smart characters, invalid tags), "
        "except MARC-8-to-UTF-8 transcoding (skipped for holdings for "
        "now) and the bib-specific tag-list fixes (245/required-$a/"
        "duplicate-field, which don't apply to holdings semantics; see "
        "also --no-fix-missing-852c to disable the one holdings-"
        "specific content fix) -- output INPUT_holdings_repaired.EXT, "
        "logged to INPUT_holdings_log_TIMESTAMP.log; bib records via "
        "this same pipeline, as if separately run as "
        "`marc_repair.py INPUT_bib.EXT` with this invocation's other "
        "switches and profile (except -o, --log, which are derived "
        "from the bib output) -- output "
        "INPUT_bib_repaired.EXT, logged to "
        "INPUT_bib_repaired_log_TIMESTAMP.log. Either side's own "
        "unfixable records are diverted, byte-for-byte unchanged, to a "
        "separate _error file, same as the main bib pipeline",
    )
    parser.add_argument(
        "--repair-holdings",
        action="store_true",
        help="treat the input as an already-holdings-only MARC file (e.g. "
        "one of --split-bib-holdings' own INPUT_holdings.EXT outputs) and "
        "repair it directly, then exit immediately -- the exact same "
        "repair --split-bib-holdings applies to its holdings output (see "
        "repair_holdings_records()), without re-splitting anything or "
        "touching bib records. Useful when the bib/holdings split was "
        "already done in an earlier run (or by some other tool) and only "
        "the holdings side needs (re-)repairing. Output: INPUT_repaired.EXT "
        "next to the input (or -o/--out); log: INPUT_log_TIMESTAMP.log (or "
        "--log). See --no-fix-missing-852c to disable the one "
        "holdings-specific content fix",
    )
    parser.add_argument(
        "--no-fix-missing-852c",
        dest="fix_missing_852c",
        action="store_false",
        default=True,
        help="(holdings records only, used by --split-bib-holdings and "
        "--repair-holdings) do NOT add a "
        f"placeholder $c (shelving location) subfield -- content "
        f"{DEFAULT_852_C_CONTENT!r} -- to any 852 (Location) field missing "
        "one in an OCLC WMS-sourced record (identified by its own 004; see "
        "_is_wms_holdings_record) -- the one convention where $c is always "
        "the live location subfield. By default one is inserted there, "
        "same as the 008/245 placeholders elsewhere -- 852 $c is real "
        "location data this tool has no way to know, but leaving it out "
        "entirely is worse than a clearly-flagged placeholder; a non-WMS "
        "record missing $c is left untouched, since that system's "
        "location convention may simply be $b instead; each insertion is "
        "logged (see --log) as a placeholder, not a real value",
    )
    parser.add_argument(
        "--allow-single-digit-852b",
        action="store_true",
        default=False,
        help="(holdings records only) do NOT treat a single-digit 852 $b "
        "(Sublocation) -- e.g. $b0 -- as suspect content; leave it "
        "untouched instead of replacing it with "
        f"{DEFAULT_852_LOCATION_CONTENT!r}. By default a single digit is "
        "treated the same as any other purely-numeric $b (see "
        "holdings_852_b_suspect_content): almost always a piece/copy "
        "number miscoded into the wrong subfield, not a real location "
        "code, but pass this flag if your data genuinely uses bare "
        "single-digit location codes",
    )
    parser.add_argument(
        "--mrk",
        nargs="?",
        const="",
        default=None,
        metavar="PATH",
        help="also write a mnemonic .mrk text file; not written unless this "
        "flag is given. PATH is optional -- bare --mrk defaults to OUT.mrk "
        "next to the .mrc output",
    )
    parser.add_argument("--overrides", help="JSON file with manual subfield splits (Mode 2 only)")
    parser.add_argument(
        "--ensure-field",
        action="append",
        default=[],
        metavar="TAG:INDICATORS:CODE=VALUE",
        help="add this field to any record missing TAG (repeatable), "
        "e.g. --ensure-field \"245:00:a=No title\"; for a control field "
        "(tag < 010, e.g. 008), use TAG:CONTENT instead, e.g. "
        "--ensure-field \"008:780615s19uu    xx a                    d\"",
    )
    parser.add_argument(
        "--no-recode-title-only-7xx",
        dest="recode_title_only_7xx",
        action="store_false",
        default=True,
        help="do NOT recode a 700/710/711 that has a $t (title) but no "
        "name in $a as a 730 (Added Entry--Uniform Title, $t moved to "
        "$a). By default this runs BEFORE --strip-missing-required-a, "
        "so the title is kept instead of the field being removed; pass "
        "this flag to leave such fields for that removal instead. The "
        "--log gives one detail line per record: the first field "
        "recoded, plus 'and N more' if there were others",
    )
    parser.add_argument(
        "--no-recode-6xx-b-to-a",
        dest="recode_6xx_b_to_a",
        action="store_false",
        default=True,
        help="do NOT recode a 650/651/655 that has no $a but starts with "
        "a $b so that the $b becomes $a. By default this runs BEFORE "
        "--strip-missing-required-a, so the heading is kept instead of "
        "the field being removed; pass this flag to leave such fields "
        "for that removal instead. Every recoded record is listed in "
        "the --log",
    )
    parser.add_argument(
        "--no-strip-missing-required-a",
        dest="strip_missing_required_a",
        action="store_false",
        default=True,
        help="do NOT remove fields (from the tag list in "
        "--required-a-tags-file) that lack a required, non-empty $a "
        "subfield. By default such fields ARE removed; fields with other "
        "non-empty content are logged (see --log) before being "
        "discarded, empty ones are dropped silently",
    )
    parser.add_argument(
        "--required-a-tags-file",
        default=DEFAULT_REQUIRED_A_TAGS_FILE,
        help=f"tag list for the default $a-required-fields removal (see "
        f"--no-strip-missing-required-a), one tag per line "
        f"(default: {DEFAULT_REQUIRED_A_TAGS_FILE})",
    )
    parser.add_argument(
        "--no-merge-duplicate-040",
        dest="merge_duplicate_040",
        action="store_false",
        default=True,
        help="do NOT merge a second (or later) 040 into the first (a later "
        "$c/$d/$e is added, a later different $a/$c becomes a $d, a "
        "mistagged language-code 040 is recoded as a 041). By default this "
        "runs BEFORE the duplicate-non-repeatable-field removal, so the "
        "agency information is kept instead of removed. Logged in full as "
        "merged_duplicate_040",
    )
    parser.add_argument(
        "--no-move-duplicate-240-to-730",
        dest="move_duplicate_240_to_730",
        action="store_false",
        default=True,
        help="do NOT recode a second (or later) 240 as a 730 (or a 246 "
        "when it's just part of the 245 title). Frequency statements "
        "keyed as a 240 are always left for the removal. Logged in full as "
        "moved_duplicate_to_added_entry",
    )
    parser.add_argument(
        "--no-recode-misfiled-duplicate-245",
        dest="recode_misfiled_duplicate_245",
        action="store_false",
        default=True,
        help="do NOT fix the second (or later) 245s that are not plain "
        "variant titles: a near-duplicate is dropped, a real title that "
        "follows a mistagged uniform-title/series 245 takes its place (the "
        "first becomes a 240/730/490), a publication statement becomes a "
        "260, an edition statement a 250, and a further volume/part title "
        "a 740. Anything else is left for the removal. Logged in full as "
        "moved_duplicate_to_added_entry",
    )
    parser.add_argument(
        "--no-move-duplicate-100-to-700",
        dest="move_duplicate_100_to_700",
        action="store_false",
        default=True,
        help="do NOT recode a second (or later) 100 as a 700 (Added Entry--"
        "Personal Name). By default this runs BEFORE the duplicate-non-"
        "repeatable-field removal (see --no-strip-duplicate-non-"
        "repeatable-fields), so the name is kept instead of removed; pass "
        "this flag to leave it for that removal. Logged in full as "
        "moved_duplicate_to_added_entry",
    )
    parser.add_argument(
        "--no-move-duplicate-245-to-246",
        dest="move_duplicate_245_to_246",
        action="store_false",
        default=True,
        help="do NOT recode a second (or later) 245 that is a plain variant "
        "title (no $c, $6, edition statement, ...) as a 246. By default "
        "this runs BEFORE the duplicate-non-repeatable-field removal, so "
        "the title is kept instead of removed; anything that doesn't look "
        "like a clean variant title is left for that removal. Logged in "
        "full as moved_duplicate_to_added_entry",
    )
    parser.add_argument(
        "--no-strip-duplicate-non-repeatable-fields",
        dest="strip_duplicate_non_repeatable_fields",
        action="store_false",
        default=True,
        help="do NOT remove later occurrences of a Not-Repeatable field "
        "(from the tag list in --non-repeatable-tags-file, e.g. a "
        "second 245) that appears more than once. By default all but "
        "the first occurrence ARE removed -- a strict importer like "
        "FOLIO can reject or mishandle the duplicate otherwise -- and "
        "every removed field's exact content is logged in full under "
        "FIXED/REQUIRES ATTENTION (see --log)",
    )
    parser.add_argument(
        "--non-repeatable-tags-file",
        default=DEFAULT_NON_REPEATABLE_TAGS_FILE,
        help=f"tag list for the default duplicate-non-repeatable-field "
        f"removal (see --no-strip-duplicate-non-repeatable-fields), one "
        f"tag per line (default: {DEFAULT_NON_REPEATABLE_TAGS_FILE})",
    )
    parser.add_argument(
        "--fix-misaligned-008",
        dest="fix_misaligned_008",
        action="store_true",
        default=True,
        help="realign an 008 whose fixed fields after date1 are shifted "
        "so the language code (\"eng\") is not at 35-37 -- blanks at "
        "008/11 are removed/added, nothing else is discarded. Runs "
        "before the 008 length fix. On by default; pass "
        "--no-fix-misaligned-008 to leave them. Header + count only in "
        "the log (INFORMATIONAL)",
    )
    parser.add_argument(
        "--no-fix-008-length",
        dest="fix_008_length",
        action="store_false",
        default=True,
        help="do NOT pad/truncate an 008 field that isn't exactly 40 "
        "characters. By default this IS done -- a wrong-length 008 "
        "can make a record unloadable in strict importers -- and "
        "logged in full under FIXED/REQUIRES ATTENTION (see --log)",
    )
    parser.add_argument(
        "--no-fix-mojibake",
        dest="fix_mojibake",
        action="store_false",
        default=True,
        help="do NOT fix double-encoded UTF-8 (\"mojibake\", e.g. text "
        "read once as UTF-8 then mis-read again as Latin-1) in "
        "records already declaring UTF-8. By default this IS fixed "
        "and logged (see --log); only applied when re-decoding the "
        "text as UTF-8 actually succeeds, which is effectively "
        "impossible by coincidence for text that wasn't genuinely "
        "double-encoded",
    )
    parser.add_argument(
        "--b2-lexicon",
        metavar="PATH",
        default=None,
        help="JSON word list built by tools/context_probe/lang_lexicon_probe.py "
        "`trim`; enables filling a destroyed German umlaut vowel (escape junk "
        "+ byte 0xB2) in records with German 008/041 evidence, only for words "
        "the list confirms (logged as fixed_marc8_b2_umlaut). A "
        "lexicon-backed guess, not a verified fix. ON BY DEFAULT if "
        f"{DEFAULT_B2_LEXICON_PATH} exists; pass a PATH here to use a "
        "different lexicon file, or --no-b2-lexicon to turn it off",
    )
    parser.add_argument(
        "--no-b2-lexicon",
        dest="no_b2_lexicon",
        action="store_true",
        default=False,
        help="force the 0xB2 lexicon-gated umlaut fixer OFF, even if "
        f"{DEFAULT_B2_LEXICON_PATH} exists or --b2-lexicon was given",
    )
    parser.add_argument(
        "--no-fix-marc8-diacritic-escapes",
        dest="fix_marc8_diacritic_escapes",
        action="store_false",
        default=True,
        help="do NOT recover a MARC-8 diacritic mark lost to a bogus "
        "script-switching escape wrapped around it (e.g. \"Haure\" + "
        "<escape> + \"au\" -> \"Hauréau\"), for the confirmed high-"
        "volume escape payloads in _MARC8_DIACRITIC_PAYLOADS, or to a "
        "bare un-escaped byte standing in for an Arabic "
        "transliteration mark (dot-below/hamza/ayn -- see "
        "_MARC8_BARE_COMBINING_BYTES/_MARC8_BARE_STANDALONE_BYTES). By "
        "default this IS fixed and logged (see --log) as "
        "fixed_marc8_diacritic; anything not covered still falls "
        "through to suspect_marc8_escape for human review",
    )
    parser.add_argument(
        "--log-full",
        dest="log_full",
        action="append",
        default=[],
        metavar="CATEGORY",
        help="list every matching record for CATEGORY (e.g. "
        "\"removed_null_identifier\" -- the machine-readable name in "
        "the log's own \"=== SECTION: category ===\" headers, also in "
        "docs/REPAIR_CATEGORIES.md) instead of just the header + count "
        "every check that ran always gets (see --log). Repeatable. A "
        "curated set of categories -- real data loss, or the kind of "
        "content problem (e.g. a broken URL) a cataloger would "
        "plausibly want to go fix one-by-one -- are already listed in "
        "full without needing this; use it for anything else you need "
        "the per-record detail on. Has no effect on a category "
        "currently in the INFORMATIONAL section, which is never "
        "listed in full",
    )
    parser.add_argument(
        "--log-zero",
        dest="log_zero",
        action="store_true",
        help="also write a header block for every check that ran but "
        "found nothing (0 records). By default the log is trimmed to "
        "categories with at least one finding (see --log-clean-checks to "
        "also list the checks that found nothing)",
    )
    parser.add_argument(
        "--log-clean-checks",
        dest="log_clean_checks",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="list, in a closing \"CHECKS PERFORMED WITH NO FINDINGS\" block, "
        "every check that ran but found nothing (default off, so the log "
        "shows only what was found). --no-log-clean-checks restates the "
        "default. Has no effect with --log-zero, which writes a "
        "header for every check instead",
    )
    parser.add_argument(
        "--pdf-log",
        dest="pdf_log",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="also write each log as a PDF next to it (same name, .pdf): a "
        "clickable table of contents, a heading per section and page "
        "numbers. On by default; --no-pdf-log skips it. Needs reportlab -- "
        "if that is missing the PDF is skipped with a warning and the run "
        "still succeeds",
    )
    parser.add_argument(
        "--update-check",
        dest="update_check",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="at startup, print a one-line status for an install.sh "
        "installation: a newer commit exists on GitHub, it is up to date, "
        "or the check was skipped because GitHub was unreachable. On by "
        "default; --no-update-check skips it. Silent for a git checkout or "
        "an install with no version record",
    )
    parser.add_argument(
        "--self-update",
        dest="self_update",
        action="store_true",
        help="if a newer commit exists, run the installer against this "
        "installation and then restart the same command line with the new "
        "code. A git checkout is never touched (use git pull). If the update "
        "fails the run continues with the installed version",
    )
    parser.add_argument(
        "--sample-problems",
        nargs="?",
        const="",
        default=None,
        metavar="PATH",
        help="write the raw, original bytes of up to --sample-limit "
        "records that triggered at least one not-fixed finding (e.g. "
        "unfixable, transcode_marc8_failed, suspect_marc8_escape, "
        "suspect_hex_encoded_marc8 -- "
        "anything that would show up under REQUIRES ATTENTION in --log) "
        "to PATH as a small standalone .mrc file -- meant for handing a "
        "compact, representative sample of a file's actual problems to "
        "someone (or something) else for analysis, without sending the "
        "whole file. Records with only auto-fixed findings (e.g. "
        "padded_indicators) don't count -- those aren't problems "
        "needing a second look. PATH is optional -- bare --sample-problems "
        "defaults to sampled_problems.mrc next to the output file",
    )
    parser.add_argument(
        "--sample-limit",
        type=int,
        default=25,
        metavar="N",
        help="max number of records to write to --sample-problems "
        "(default: 25); has no effect without --sample-problems",
    )
    parser.add_argument(
        "--sample-log",
        nargs="?",
        const="",
        default=None,
        metavar="PATH",
        help="write a full log file to PATH documenting every check/"
        "category this tool can log -- one header + description per "
        "category, exactly as --log would produce if every check ran "
        "and found nothing -- then exit immediately. No input is read "
        "or repaired; every count is 0 and there are no per-record "
        "findings. Meant as a reference/template of the log's full "
        "structure, e.g. for building something that parses it. PATH "
        "is optional -- bare --sample-log defaults to "
        "sample_log_TIMESTAMP.log",
    )
    parser.add_argument(
        "--no-fix-misplaced-subfield-codes",
        dest="fix_misplaced_subfield_codes",
        action="store_false",
        default=True,
        help="do NOT recover a subfield whose code is a single stray "
        "space immediately followed by its real, still-present code "
        "(e.g. raw \"\\x1f c2000.\" -- code ' ', data 'c2000.' -- really "
        "meant $c \"c2000.\"; a real, high-volume defect in some source "
        "data). By default this runs BEFORE --strip-invalid-subfield-"
        "codes so these are recovered rather than discarded; pass this "
        "flag to leave such subfields for --strip-invalid-subfield-codes "
        "to remove instead. Header + count always logged (see --log); "
        "not listed per-record by default (see --log-full) since this "
        "can be a large fraction of a file with this defect",
    )
    parser.add_argument(
        "--no-strip-empty-fields",
        dest="strip_empty_fields",
        action="store_false",
        default=True,
        help="do NOT remove a data field where every subfield's data is "
        "empty (e.g. a bare \"$a\" with nothing after it), for any tag. "
        "By default such fields ARE removed -- unlike "
        "--no-strip-missing-required-a this isn't scoped to a tag list, "
        "since a field with zero non-empty subfields holds no "
        "information under any tag. Nothing is discarded (there's "
        "nothing there), so this isn't logged either way",
    )
    parser.add_argument(
        "--no-fix-bad-indicators",
        dest="fix_bad_indicators",
        action="store_false",
        default=True,
        help="do NOT pad a data field's indicators with space(s) when 0 "
        "or 1 characters precede its first subfield delimiter instead of "
        "the required 2 (a common corruption). By default such fields "
        "ARE padded and logged (see --log); with this flag such a field "
        "fails Mode 1 instead and the whole record falls back to Mode "
        "2/UNRESOLVED",
    )
    parser.add_argument(
        "--no-fix-invalid-leader-bytes",
        dest="fix_invalid_leader_bytes",
        action="store_false",
        default=True,
        help="do NOT default leader bytes 05/06/08/17 (record status, type "
        "of record, type of control, encoding level) when they hold a "
        "value outside their valid MARC21 code set. By default each is "
        "reset to a fixed default (see fix_invalid_leader_bytes()) and "
        "logged (see --log); pass this flag to leave them as-is instead",
    )
    parser.add_argument(
        "--no-reattach-orphaned-fields",
        dest="reattach_orphaned_fields",
        action="store_false",
        default=True,
        help="do NOT reattach a trailing field that's physically present "
        "in the file but missing its own directory entry (so excluded "
        "from its record's own declared length) -- a real defect seen "
        "in production data, always shaped like a personal name heading "
        "(see reattach_orphaned_trailing_fields). By default such a "
        "field is reattached to the record right before it as a new =700 "
        "and logged under FIXED/REQUIRES ATTENTION (see --log), since the "
        "tag is a guess (however confident); with this flag it's left "
        "unfixable instead -- diverted to the _error output file like any "
        "other record neither mode can resolve",
    )
    parser.add_argument(
        "--no-add-default-245",
        dest="add_default_245",
        action="store_false",
        default=True,
        help="do NOT insert a placeholder 245 ($a \"No title\") for a "
        "record with no 245 at all. By default one is inserted and "
        "logged (see --log) -- many real-world imports outright reject a "
        "record with no title -- rather than leaving such records with "
        "no 245; --ensure-field \"245:...\" for a specific record takes "
        "priority over this default. Pass this flag to instead divert "
        "such records, byte-for-byte unchanged, to a _needs_review file "
        "alongside the main output (logged under NOT FIXED, category "
        "diverted_for_review) rather than inserting a placeholder or "
        "leaving them without a title in the main output. --guarantee-"
        "importable implies this flag too, for the same reason it diverts "
        "an oversized record instead of leaving it in the main output",
    )
    parser.add_argument(
        "--no-fix-invalid-tags",
        dest="fix_invalid_tags",
        action="store_false",
        default=True,
        help="do NOT rename fields whose tag isn't 3 numeric digits (e.g. "
        "\"ABC\" from directory corruption) to an unused tag in the "
        "900-999 locally-defined-field range. By default this is done "
        "and logged (see --log); pass this flag to leave such fields "
        "with their invalid tag instead. The replacement tag is chosen "
        "from tags seen during the normal single pass over the file, so "
        "this adds no extra full pass -- only records with an invalid "
        "tag (rare) get a second, targeted look afterward",
    )
    parser.add_argument(
        "--remap-999-to-945",
        dest="remap_999_to_945",
        action="store_true",
        default=False,
        help="retag 999 fields to 945 (indicators forced to \"ff\"). "
        "999 (Sierra's internal item-linking field, not part of MARC21) "
        "is left as-is by default; pass this flag to have every one "
        "retagged instead to 945, a locally-defined field other "
        "systems will actually accept. Off by default since it's not a "
        "structural defect and not every source is Sierra-originated. "
        "Header + count always logged when this runs (see --log); not "
        "listed per-record by default (see --log-full) since this "
        "remap is typically extremely high-volume -- multiple 999s per "
        "record",
    )
    parser.add_argument(
        "--move-999-to-949",
        dest="move_999_to_949",
        action="store_true",
        default=True,
        help="retag every 999 field that does not have indicators \"ff\" "
        "to 949 (indicators and subfields unchanged). FOLIO reserves "
        "999 ff for its own record identifiers ($i/$s), so a source "
        "system's own 999 (e.g. Sirsi/Sierra item data) conflicts with "
        "it and makes Data Import reject the record. A genuine 999 ff "
        "is never touched. On by default (999 is normally only a Sirsi "
        "Dynix item field); pass --no-move-999-to-949 to leave them. "
        "Never done with --source-system sirsi (the 999s stay as they are). "
        "Header + count only in the log (INFORMATIONAL)",
    )
    parser.add_argument(
        "--check-008-language",
        dest="check_008_language",
        action="store_true",
        default=True,
        help="detect a bibliographic 008 whose language code (35-37) is "
        "not an approved MARC language code (approved_language_codes.txt; "
        "blank and \"|||\" are also fine). Detect-only, no change; logged "
        "in full as invalid_008_language_code under NEEDS REVIEW. On by "
        "default; --no-check-008-language to skip",
    )
    parser.add_argument(
        "--split-041-language-codes",
        dest="split_041_language_codes",
        action="store_true",
        default=True,
        help="split a 041 language subfield holding several codes "
        "separated by spaces (\"fre eng\") into one repeated subfield per "
        "code, when every piece is an approved MARC language code (case "
        "ignored). Nothing is lost. On by default; "
        "--no-split-041-language-codes to leave them. Header + count only "
        "in the log (INFORMATIONAL)",
    )
    parser.add_argument(
        "--fix-language-code-case",
        dest="fix_language_code_case",
        action="store_true",
        default=True,
        help="lowercase a language code that is only wrong by case "
        "(\"ENG\", \"Heb\") in 008/35-37 and in 041 language subfields, "
        "when the lowercase form is an approved MARC code. Nothing is "
        "lost. On by default; --no-fix-language-code-case to leave them. "
        "Header + count only in the log (INFORMATIONAL)",
    )
    parser.add_argument(
        "--check-041-area-code",
        dest="check_041_area_code",
        action="store_true",
        default=True,
        help="detect a 041 language subfield holding a geographic area "
        "code (\"n-us\", \"s-cl---\") -- those belong in 043 $a. "
        "Detect-only; logged in full as area_code_in_041 under NEEDS "
        "REVIEW. On by default; --no-check-041-area-code to skip",
    )
    parser.add_argument(
        "--check-041-language",
        dest="check_041_language",
        action="store_true",
        default=True,
        help="detect a 041 language subfield ($a $b $d $e $f $g $h $j $k "
        "$m $n) that is not an approved MARC language code (several "
        "codes run together are checked 3 characters at a time; fields "
        "coded in another scheme -- indicator 2 = 7 or a $2 -- are "
        "skipped). Detect-only; logged in full as invalid_041_language_code "
        "under NEEDS REVIEW. On by default; --no-check-041-language to skip",
    )
    parser.add_argument(
        "--check-isbn-issn-checksum",
        action="store_true",
        help="detect a 020 (ISBN) or 022 (ISSN) $a whose check digit "
        "fails the standard checksum for its length. Off by default "
        "since it's a detect-only, no-fix check on data that's often "
        "already correct; pass this flag to have it run and be logged "
        "as invalid_isbn_issn_checksum -- INFORMATIONAL, so only a "
        "header + count, never the full per-record list",
    )
    parser.add_argument(
        "--check-dangling-880-links",
        action="store_true",
        help="detect an 880 field whose $6 linking subfield references "
        "a tag that doesn't exist elsewhere in the record. Off by "
        "default since it's a detect-only, no-fix check; pass this "
        "flag to have it run and be logged as dangling_880_link -- "
        "INFORMATIONAL, so only a header + count, never the full "
        "per-record list",
    )
    parser.add_argument(
        "--no-check-non-standard-fields",
        dest="check_non_standard_fields",
        action="store_false",
        default=True,
        help="do NOT report fields whose tag isn't in "
        "--standard-marc-fields-file. By default this report-only check "
        "runs (bib records only; 9XX never reported) and writes every "
        "occurrence to a separate <log>_non_standard_fields.txt report "
        "(not the main log); nothing is changed or removed",
    )
    parser.add_argument(
        "--standard-marc-fields-file",
        default=DEFAULT_STANDARD_MARC_FIELDS_FILE,
        help="accepted/obsolete tag list for the non-standard-field "
        f"check, editable (default: {DEFAULT_STANDARD_MARC_FIELDS_FILE})",
    )
    parser.add_argument(
        "--instance-mapped-fields-file",
        default=DEFAULT_INSTANCE_MAPPED_FIELDS_FILE,
        help="tags FOLIO maps to the instance record, for the unmapped-fields "
        "information (regenerate from your tenant's mapping rules with "
        "tools/build_instance_mapped_marc_fields.py "
        f"(default: {DEFAULT_INSTANCE_MAPPED_FIELDS_FILE})",
    )
    parser.add_argument(
        "--allow-oversized-sentinel",
        action="store_true",
        default=False,
        help="allow a record that needs MARC21's oversized-length leader "
        "sentinel (true length > 99999 bytes) to stay in the main output, "
        "logged as oversized_sentinel_fixed (spec-valid MARC21; the real "
        "end is still found from the record terminator, nothing lost). "
        "Off by default: such a record is instead diverted to the _error "
        "file and logged as unfixable, because FOLIO Data Import "
        "(confirmed in practice) aborts the entire batch with no job log "
        "at all on a record like this, rather than rejecting just that "
        "one record -- so the main/repaired output is importable by "
        "default, not something you have to opt into. Pass this flag "
        "only if you know your import target handles the sentinel "
        "correctly and specifically want the record kept instead",
    )
    parser.add_argument(
        "--trim-oversized-record",
        dest="trim_oversized_record",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="shrink a record over 99999 bytes by removing whole fields "
        "until it fits: 9xx (never 999 ff) first, then 5xx with their "
        "linked 880s, then 6xx, largest first; logged as "
        "trimmed_oversized_record. On by default; --no-trim-oversized-record "
        "instead diverts such a record to the _error file (or keeps it with "
        "the sentinel, see --allow-oversized-sentinel)",
    )
    parser.add_argument(
        "--source-system",
        choices=SOURCE_SYSTEMS,
        default=None,
        help="source system of the bib records: 'sierra' requires a 907 $a on "
        "every record (no fallback to 001), 'wms' and 'other' require a 001 "
        "('wms' also treats the [wms] tags in standard_marc_fields.txt as "
        "standard, 'sirsi' the [sirsi] tag 596, library ownership); 'sirsi' requires a "
        "001 too, but builds a missing one from the first 035 $a containing "
        "'Sirsi', else a 914 $a, else an OCLC/other 035 $a, else a hash of "
        "the record's data (logged as added_001_from_sirsi_035). Asked for "
        "interactively when not given; skipped when stdin isn't a terminal.",
    )
    parser.add_argument(
        "--guarantee-importable",
        action="store_true",
        default=False,
        help="also divert a record with no 245 to the _needs_review file "
        "instead of getting a guessed placeholder title (implies --no-"
        "add-default-245), for the same \"don't leave a guess in the main "
        "output\" reasoning --allow-oversized-sentinel's absence already "
        "applies by default. Off by default: a missing 245 still gets a "
        "real title (backfilled from 130/240/246/242/222/880, or a "
        "placeholder) so the record imports normally. With this flag, "
        "the main output ends up split three ways -- records that break "
        "an import target entirely (_error, always the case for an "
        "oversized record unless --allow-oversized-sentinel is given), "
        "records a human should look at before deciding what to do with "
        "them (_needs_review), and records safe to import as they are "
        "(the main output)",
    )
    parser.add_argument(
        "--no-normalize-smart-characters",
        dest="normalize_smart_characters",
        action="store_false",
        default=True,
        help="do NOT replace typographic \"smart\" Unicode punctuation "
        "(curly quotes, em/en dashes, ellipsis -- see SMART_CHAR_MAP) with "
        "plain ASCII equivalents. By default this normalization runs on "
        "every subfield and control field and is logged (see --log); pass "
        "this flag to leave smart characters as-is instead",
    )
    parser.add_argument(
        "--log",
        help="single combined log file for every removal, warning, and "
        "pass-through-unchanged notice from this run (default: "
        "OUT_log_TIMESTAMP.log). The run timestamp is always inserted "
        "before the extension -- even when this is given explicitly -- so "
        "repeat runs never overwrite or blend into a prior run's log",
    )
    parser.add_argument(
        "--no-transcode-marc8",
        dest="transcode_marc8",
        action="store_false",
        default=True,
        help="do NOT convert MARC-8/ANSEL encoded records to UTF-8. By "
        "default such records ARE converted (leader's encoding byte "
        "flipped accordingly; records already declaring Unicode are "
        "left alone); header + count always logged, not listed "
        "per-record by default (see --log-full) since this can be "
        "nearly every record in a legacy file. Requires pymarc (pip "
        "install -r "
        "requirements.txt) -- if it's not installed, the run fails "
        "immediately rather than silently producing non-UTF-8 output; "
        "pass this flag to skip transcoding deliberately instead",
    )
    parser.add_argument(
        "--no-marc8-corpus-lookup",
        dest="marc8_corpus_lookup",
        action="store_false",
        default=True,
        help="do NOT build the same-file MARC-8 corpus index used to "
        "sharpen suspect_marc8_escape suggestions (see "
        "build_marc8_corpus_index) -- looks up a finding's surrounding "
        "text against every correctly-encoded accented word elsewhere "
        "in this same file, naming the specific word (e.g. "
        "\"Tubingen\") instead of a generic \"could be accented\" hint "
        "when exactly one match is found. On by default; on a large "
        "legacy MARC-8 file this costs one extra full read of the "
        "input, held in memory as a single decoded string, on top of "
        "this tool's normal streaming pass -- pass this flag to skip "
        "that and keep the generic hint for every finding instead",
    )
    parser.add_argument(
        "--profile",
        metavar="NAME|PATH",
        help="run with a saved profile -- a JSON file of options (see profiles/examples/ and "
        "marc_repair_profile.py) -- instead of choosing one. NAME is matched against the "
        "profiles in the profile directory; PATH is a profile file. Without this flag the "
        "profile directory is searched: one profile is used automatically (its name is "
        "printed), several are offered as a menu, none leaves the built-in defaults. "
        "Switches given on the command line override the profile (a repeatable switch such "
        "as --log-full adds to the profile's list)",
    )
    parser.add_argument(
        "--profile-dir",
        metavar="DIR",
        help=f"directory to search for profiles (default: {DEFAULT_PROFILE_DIR}); if DIR "
        "is not a readable directory a warning is printed and the default is used",
    )
    parser.add_argument(
        "--no-profile",
        action="store_true",
        help="ignore all profiles and run with the built-in defaults plus the switches given",
    )
    parser.add_argument(
        "--list-profiles",
        action="store_true",
        help="list the profiles found in the profile directory and exit",
    )
    add_switch_arguments(parser)
    # None = not said on the command line or in a profile: asked interactively
    # (see resolve_remove_deleted_records)
    parser.set_defaults(remove_deleted_records=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args, _ = parser.parse_known_args(argv)
    mismatch = self_update.venv_mismatch_message()
    if mismatch:
        print(f"error: {mismatch}", file=sys.stderr)
        return 2
    self_update.handle(args, argv)
    if args.list_profiles:
        return list_profiles_command(parser, args)
    if not (args.count or args.sample_log is not None):
        profile = select_profile(parser, args)
        if profile:
            print(f"Using profile: {profile['name']} ({profile['path']})")
            parser.set_defaults(**profile["options"])
    args = parser.parse_args(argv)
    return run(parser, args)


def resolve_source_system(args: argparse.Namespace) -> None:
    """Ask for the source system if none was given (terminal only), then always say what
    this run will use, so it is never a silent default. Runs once per invocation: the bib
    half of --split-bib-holdings inherits the answer."""
    if getattr(args, "_source_system_resolved", False):
        return
    args._source_system_resolved = True
    if args.source_system is None and sys.stdin.isatty():
        print("Source system of these records:")
        for i, name in enumerate(SOURCE_SYSTEMS, 1):
            print(f"  {i}. {name} ({_SOURCE_SYSTEM_IDENTIFIER[name]} required)")
        while args.source_system is None:
            answer = input(f"Which source system? [1-{len(SOURCE_SYSTEMS)}]: ").strip().lower()
            if answer.isdigit() and 1 <= int(answer) <= len(SOURCE_SYSTEMS):
                args.source_system = SOURCE_SYSTEMS[int(answer) - 1]
            elif answer in SOURCE_SYSTEMS:
                args.source_system = answer
            else:
                print(f"please enter a number from 1 to {len(SOURCE_SYSTEMS)}", file=sys.stderr)
    set_source_system(args.source_system)
    set_sierra_bib_format(getattr(args, "normalize_sierra_bib_number", True))
    if args.source_system == "sierra":
        print("Source system: sierra (every bib record needs a 907 $a)")
    elif args.source_system == "wms":
        print("Source system: wms (every bib record needs a 001)")
    elif args.source_system == "other":
        print("Source system: other (every bib record needs a 001)")
    elif args.source_system == "sirsi":
        print(
            "Source system: sirsi (every bib record needs a 001; a missing one is "
            "built from the first 035 $a containing 'Sirsi'; 999 fields are left in place, "
            "not moved to 949)"
        )
    else:
        print(
            "Source system: NOT SET -- the required-identifier check is skipped "
            "(pass --source-system sierra|wms|sirsi|other, or run from a terminal to be asked)"
        )


def resolve_remove_deleted_records(args: argparse.Namespace) -> None:
    """Ask whether deleted records (leader byte 05 = 'd', bibs and holdings) should be
    removed, if neither the command line nor a profile said (terminal only; otherwise the
    answer is no). Leaves args.remove_deleted_records a plain bool."""
    if getattr(args, "remove_deleted_records", None) is None:
        args.remove_deleted_records = False
        if sys.stdin.isatty():
            while True:
                answer = input(
                    "Remove deleted records (leader byte 05 = 'd') from the repaired file? "
                    "They are copied to a separate _deleted file first. [y/N]: "
                ).strip().lower()
                if answer in ("", "n", "no"):
                    break
                if answer in ("y", "yes"):
                    args.remove_deleted_records = True
                    break
                print("please answer y or n", file=sys.stderr)
    if args.remove_deleted_records:
        print("Deleted records (LDR/05 = 'd') will be removed and copied to a _deleted file")


def _offer_merged_checkin_split(parser: argparse.ArgumentParser,
                                args: argparse.Namespace) -> int | None:
    """Look at the first records of the input; if bib and check-in records are merged into
    one record, say so and (from a terminal) offer to split the file with
    split_merged_checkins and repair both outputs. Returns the exit code when it did that,
    None to carry on with the normal run."""
    looked = merged = 0
    for parsed, _text in itertools.islice(iter_repair_stream(args.input), 500):
        if parsed.unresolved or len(parsed.leader) < 7 or parsed.leader[6] not in "uvxy":
            continue
        looked += 1
        if find_merged_bib_holdings(parsed):
            merged += 1
    if not merged:
        return None
    try:
        import split_merged_checkins as smc
    except ImportError:
        smc = None
    print(
        f"NOTE: {merged} of the first {looked} holdings-type record(s) in {args.input} look like "
        "a bib and a holdings (check-in) record MERGED into one record (a 245 plus several "
        "008s). Repairing them as plain holdings keeps the bib fields on every holdings "
        "record.",
        file=sys.stderr,
    )
    if smc is None:
        print("      split_merged_checkins.py is not installed next to marc_repair.py -- run "
              "install.sh again (a second time if it just updated itself) to get it.",
              file=sys.stderr)
        return None
    if not sys.stdin.isatty():
        print(f"      To split them first, run: split_merged_checkins {args.input}",
              file=sys.stderr)
        return None
    while True:
        answer = input(
            "Split them with split_merged_checkins, then repair the holdings and bib files? "
            "[Y/n]: ").strip().lower()
        if answer in ("", "y", "yes"):
            break
        if answer in ("n", "no"):
            return None
        print("please answer y or n", file=sys.stderr)
    result = smc.split_interactively(args.input)
    code = 0
    paths = result["paths"]
    for key, repair in (("holdings", True), ("bibs", False)):
        count = result["holdings"] if repair else result["bibs"]
        if not count:
            print(f"no {key} records were written -- nothing to repair there")
            continue
        sub_args = argparse.Namespace(**vars(args))
        sub_args.input = paths[key]
        sub_args.out = None
        sub_args.log = None
        sub_args.run_dir = None
        sub_args.repair_holdings = repair
        sub_args.split_bib_holdings = False
        sub_args.mrk = None if args.mrk is None else ""
        sub_args.sample_problems = None if args.sample_problems is None else ""
        sub_args._merged_checkin_handled = True
        print(f"--- repairing the {key} file: {paths[key]}")
        code = max(code, run(parser, sub_args))
    return code


def run(parser: argparse.ArgumentParser, args: argparse.Namespace) -> int:
    """Everything main() does once the arguments (command line plus any profile) are final."""
    if args.sample_log is not None:
        run_ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        log_path = (
            _timestamped_log_path(args.sample_log, run_ts) if args.sample_log
            else f"sample_log_{run_ts}.log"
        )
        now = datetime.now(timezone.utc)
        _write_run_timing_header(
            log_path, now, now,
            "(none -- --sample-log, no input read)",
            "(none -- --sample-log, no input read)",
            "(none -- --sample-log, no input read)",
        )
        write_log(log_path, [], active_categories=set(_CHECK_DESCRIPTIONS), include_zero=True)
        print(
            f"sample log ({len(_CHECK_DESCRIPTIONS)} category header(s), "
            f"all 0 record(s)) written to {log_path}"
        )
        return 0

    if args.input and not os.path.isfile(args.input):
        # a path given on the command line gets the same check as a typed one
        if not sys.stdin.isatty():
            parser.error(f"input file {args.input!r} is not a file")
        print(f"{args.input!r} is not a file -- enter another path", file=sys.stderr)
        args.input = None

    while not args.input:
        try:
            args.input = input("Input MARC file: ").strip()
        except EOFError:
            parser.error("no input file given")
        if not args.input:
            print("no input file given -- try again, or Ctrl-C to quit", file=sys.stderr)
            continue
        if not os.path.isfile(args.input):
            print(f"{args.input!r} is not a file -- try again", file=sys.stderr)
            args.input = None

    if args.count:
        print(f"{count_records(args.input)} record(s) in {args.input}")
        return 0

    resolve_remove_deleted_records(args)  # asked up front, like the source system
    if getattr(args, "check_merged_checkin_records", True) \
            and not getattr(args, "_merged_checkin_handled", False):
        args._merged_checkin_handled = True
        handed_off = _offer_merged_checkin_split(parser, args)
        if handed_off is not None:
            return handed_off
    # One folder per run holds every output (.mrc, logs, PDFs, text reports). The
    # bib half of --split-bib-holdings re-enters run() and inherits this folder.
    if not getattr(args, "run_dir", None):
        args.run_ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        args.run_dir = run_dir_for(args.input, args.run_ts)
    if args.split_bib_holdings:
        resolve_source_system(args)  # asked before the long split, used by the bib half
        base, ext = os.path.splitext(args.input)
        base = os.path.join(args.run_dir, os.path.basename(base))
        bib_path = f"{base}_bib{ext}"
        holdings_path = f"{base}_holdings{ext}"
        unclassified_path = f"{base}_unclassified{ext}"
        authority_split_path = f"{base}_authority{ext}"
        split_start = time.perf_counter()
        split_progress = ProgressReporter(total_bytes=os.path.getsize(args.input))
        counts = split_bib_holdings(
            args.input,
            bib_path,
            holdings_path,
            unclassified_path,
            authority_path=authority_split_path,
            on_progress=split_progress.on_progress,
            on_record=split_progress.maybe_print,
        )
        split_progress.finish()
        print(f"{counts['bib']} bib record(s) written to {bib_path}")
        print(f"{counts['holdings']} holdings record(s) written to {holdings_path}")
        if counts.get("authority"):
            print(
                f"{counts['authority']} authority record(s) written, unchanged, to "
                f"{authority_split_path} (authority records are not repaired yet)"
            )
        if counts["unclassified"]:
            print(
                f"{counts['unclassified']} record(s) could not be classified as "
                f"bib or holdings from leader byte 6 -- written unchanged to "
                f"{unclassified_path} instead of being guessed at or dropped",
                file=sys.stderr,
            )
        if counts["holdings"]:
            orig_base, _ = os.path.splitext(args.input)
            holdings_repaired_path = f"{orig_base}_holdings_repaired.mrc"
            run_ts = args.run_ts
            holdings_log_path = _default_log_path(
                args.run_dir, holdings_repaired_path, run_ts)
            holdings_progress = ProgressReporter(total_bytes=os.path.getsize(holdings_path))
            result = repair_holdings_records(
                holdings_path,
                holdings_repaired_path,
                holdings_log_path,
                fix_missing_852c=args.fix_missing_852c,
                allow_single_digit_852b=args.allow_single_digit_852b,
                allow_oversized_sentinel=args.allow_oversized_sentinel,
                trim_oversized_record_enabled=args.trim_oversized_record,
                switches=switch_values(args),
                header_lines=describe_switches(parser, args, "holdings"),
                full_categories=set(args.log_full),
                include_zero=args.log_zero,
                list_clean_checks=args.log_clean_checks,
                on_progress=holdings_progress.on_progress,
                on_record=holdings_progress.maybe_print,
                on_estimate=holdings_progress.maybe_print_estimate,
            )
            holdings_progress.finish()
            print(
                f"{result['written']} holdings record(s) repaired from "
                f"{result['total']} input record(s) and written to "
                f"{holdings_repaired_path} "
                f"({result['total'] - result['unfixable']} corrected/passed clean, "
                f"{result['unfixable']} diverted to "
                f"{_error_output_path(holdings_repaired_path)})"
            )
            print(
                "holdings log (findings only; --log-clean-checks lists the clean ones; "
                f"--log-zero for all headers) written to {holdings_log_path} "
                f"({result['log_lines']} record-level finding(s): "
                f"{result['not_fixed']} not fixed, "
                f"{result['log_lines'] - result['not_fixed']} fixed)",
                file=sys.stderr,
            )
            if args.pdf_log:
                write_pdf_log_safe(holdings_log_path)
            if result["additional_004_written"]:
                print(
                    f"{result['additional_004_written']} additional holdings record(s) "
                    "(one per 004 past a record's first) written to "
                    f"{_additional_004_output_path(holdings_repaired_path)}",
                    file=sys.stderr,
                )
        if counts["bib"]:
            bib_repaired_path = f"{os.path.splitext(args.input)[0]}_bib_repaired.mrc"
            # Re-enters run() for the bib side with this invocation's own
            # resolved arguments (command line + profile), as if the user
            # separately ran `marc_repair.py bib_path -o bib_repaired_path`
            # with the same switches -- reuses the whole bib pipeline below
            # rather than duplicating it. It must not go back through
            # main(): that would select a profile again, and a profile that
            # sets split_bib_holdings would split the bib file forever.
            # Per-run output paths are not shared with the holdings side:
            # --log is left to its default (derived from the bib output),
            # and a bare --mrk / --sample-problems is kept bare so each
            # derives its path from the bib output.
            bib_args = argparse.Namespace(**vars(args))
            bib_args.input = bib_path
            bib_args.out = bib_repaired_path
            bib_args.split_bib_holdings = False
            bib_args.log = None
            bib_args.mrk = None if args.mrk is None else ""
            bib_args.sample_problems = None if args.sample_problems is None else ""
            run(parser, bib_args)
        elapsed = time.perf_counter() - split_start
        print(f"done in {elapsed:.2f}s")
        return 0

    if args.repair_holdings:
        base, _ext = os.path.splitext(args.input)
        out_path = args.out or f"{base}_repaired.mrc"
        run_ts = args.run_ts
        log_path = (
            _timestamped_log_path(args.log, run_ts) if args.log
            else _default_log_path(args.run_dir, out_path, run_ts)
        )
        repair_start = time.perf_counter()
        progress = ProgressReporter(total_bytes=os.path.getsize(args.input))
        result = repair_holdings_records(
            args.input,
            out_path,
            log_path,
            fix_missing_852c=args.fix_missing_852c,
            allow_single_digit_852b=args.allow_single_digit_852b,
            allow_oversized_sentinel=args.allow_oversized_sentinel,
            trim_oversized_record_enabled=args.trim_oversized_record,
            switches=switch_values(args),
            header_lines=describe_switches(parser, args, "holdings"),
            full_categories=set(args.log_full),
            include_zero=args.log_zero,
            list_clean_checks=args.log_clean_checks,
            on_progress=progress.on_progress,
            on_record=progress.maybe_print,
            on_estimate=progress.maybe_print_estimate,
        )
        progress.finish()
        elapsed = time.perf_counter() - repair_start
        print(
            f"Wrote {result['written']} holdings record(s) from "
            f"{result['total']} input record(s) to {out_path} "
            f"({result['total'] - result['unfixable']} corrected/passed clean, "
            f"{result['unfixable']} diverted to {_error_output_path(out_path)}) "
            f"in {elapsed:.2f}s"
        )
        print(
            "log (findings only; --log-clean-checks lists the clean ones; "
            f"--log-zero for all headers) written to {log_path} "
            f"({result['log_lines']} record-level finding(s): {result['not_fixed']} not "
            f"fixed, {result['log_lines'] - result['not_fixed']} fixed)",
            file=sys.stderr,
        )
        if args.pdf_log:
            write_pdf_log_safe(log_path)
        if result["deleted"]:
            list_path = write_deleted_list(_deleted_output_path(out_path), args.run_dir)
            print(
                f"{result['deleted']} deleted holdings record(s) (LDR/05 = 'd') removed from "
                f"{out_path}; copied unchanged to {_deleted_output_path(out_path)}; "
                f"list (001, 245) in {list_path}",
                file=sys.stderr,
            )
        if result["additional_004_written"]:
            print(
                f"{result['additional_004_written']} additional holdings record(s) "
                "(one per 004 past a record's first) written to "
                f"{_additional_004_output_path(out_path)}",
                file=sys.stderr,
            )
        if result["unfixable"]:
            print(
                f"{result['unfixable']} record(s) could not be auto-repaired at all -- "
                f"written, byte-for-byte unchanged, to {_error_output_path(out_path)} "
                "instead.",
                file=sys.stderr,
            )
            return 1
        return 0

    # The default pipeline below applies bib-specific fixes unconditionally
    # (e.g. forcing every 008 to exactly 40 bytes) -- silently correct for a
    # bib record, but actively destructive for a holdings one, whose 008 is
    # 32 bytes with a completely different fixed-field layout. A real run
    # against a holdings-only file with no --repair-holdings/--split-bib-
    # holdings flag did exactly this: force-padded every record's 008,
    # corrupting all of them. A cheap probe (see _sniff_record_types) of
    # this file's own leaders -- not a guess -- catches that mistake before
    # any output is written, rather than after.
    n_bib_sample, n_holdings_sample = _sniff_record_types(args.input)
    if n_holdings_sample and not n_bib_sample:
        print(
            f"error: {args.input} looks like a holdings-only file (leader "
            "byte 6 identifies every sampled record as holdings, not "
            "bibliographic) -- this default pipeline applies bib-specific "
            "fixes (e.g. forcing every 008 to exactly 40 bytes) that would "
            "corrupt a holdings record's own 32-byte 008 and other "
            "holdings-specific structure. Use --repair-holdings instead "
            "(or --split-bib-holdings if this file actually mixes bib and "
            "holdings records).",
            file=sys.stderr,
        )
        return 2

    resolve_source_system(args)

    if args.transcode_marc8:
        try:
            import pymarc.marc8  # noqa: F401
        except ImportError:
            # UTF-8 output is a hard requirement -- silently skipping
            # the one thing that makes MARC-8 records comply with it
            # would leave the output non-conformant without the user
            # ever explicitly choosing that. Fail loudly instead;
            # --no-transcode-marc8 remains available for anyone who
            # explicitly wants non-UTF-8 output preserved as-is.
            print(
                "pymarc not installed, but MARC-8-to-UTF-8 transcoding runs "
                "by default so this run's output would not be all UTF-8 -- "
                "install it (pip install -r requirements.txt) or pass "
                "--no-transcode-marc8 if you explicitly want non-UTF-8 "
                "records left as-is. If Python was recently upgraded, the "
                "venv may need rebuilding: "
                + self_update.rebuild_command(),
                file=sys.stderr,
            )
            return 1

    if args.no_b2_lexicon:
        b2_lexicon_path = None
    elif args.b2_lexicon is not None:
        b2_lexicon_path = args.b2_lexicon
    elif os.path.isfile(DEFAULT_B2_LEXICON_PATH):
        b2_lexicon_path = DEFAULT_B2_LEXICON_PATH
    else:
        b2_lexicon_path = None

    _banner = "*" * 78
    print(_banner, file=sys.stderr)
    if b2_lexicon_path:
        print(
            f"*** 0xB2 LEXICON MODE: ON  -- using {b2_lexicon_path} "
            "(--no-b2-lexicon to disable)",
            file=sys.stderr,
        )
    else:
        print(
            "*** 0xB2 LEXICON MODE: OFF -- German umlaut-vowel guessing "
            "disabled (--b2-lexicon PATH to enable)",
            file=sys.stderr,
        )
    print(_banner, file=sys.stderr)

    start_time = time.perf_counter()
    run_started = datetime.now(timezone.utc)

    out_path = args.out or _default_output_path(args.input, args.run_dir)
    # --guarantee-importable implies the same treatment --no-add-default-245
    # gives a missing 245 (divert to _needs_review, same as the
    # oversized-sentinel case diverts to _error) rather than inventing a
    # placeholder title -- the whole point of --guarantee-importable is
    # that nothing in the main output has an uncertain fate FOLIO might
    # reject without a human looking at it first, and a guessed "No
    # title" is exactly that kind of guess. An explicit --no-add-
    # default-245 has the same effect either way, so this is a no-op if
    # both are given together.
    add_default_245_effective = args.add_default_245 and not args.guarantee_importable
    run_ts = args.run_ts
    required_a_tags = (
        load_tag_list(args.required_a_tags_file)
        if args.strip_missing_required_a
        else set()
    )
    non_repeatable_tags = (
        load_tag_list(args.non_repeatable_tags_file)
        if args.strip_duplicate_non_repeatable_fields
        else set()
    )
    non_standard_tally = (
        NonStandardFieldTally(
            *load_standard_marc_fields(args.standard_marc_fields_file, args.source_system),
            hints=load_field_hints(args.standard_marc_fields_file),
        )
        if args.check_non_standard_fields
        else None
    )
    unmapped_tally = (
        UnmappedFieldTally(*load_instance_mapped_fields(args.instance_mapped_fields_file))
        if args.check_unmapped_fields
        else None
    )
    sirsi_002 = Sirsi002Tally() if args.source_system == "sirsi" and args.add_002_from_001 else None
    ensure_specs = [parse_ensure_field_spec(s) for s in args.ensure_field]

    overrides = _load_overrides(args.overrides) if args.overrides else {}

    # repair_record's overrides param expects int -> (indicators, subfields) tuples
    normalized_overrides = {
        rec_idx: {fi: spec for fi, spec in fields.items()}
        for rec_idx, fields in overrides.items()
    }

    encoding_used = detect_encoding(args.input)
    if args.marc8_corpus_lookup and encoding_used == "latin-1":
        # build_marc8_corpus_index is a full pass over the whole input file
        # that runs before the first progress line prints -- on a big file
        # this is a real, if bounded, multi-second gap with no output at
        # all otherwise (see HANDOFF.md).
        print("Scanning input file for MARC-8 corpus lookup...", file=sys.stderr)
    marc8_corpus_index = (
        build_marc8_corpus_index(args.input, encoding_used)
        if args.marc8_corpus_lookup
        else ({}, {})
    )
    b2_lexicon = load_b2_lexicon(b2_lexicon_path) if b2_lexicon_path else None
    marker_index = {}
    if args.fix_marc8_marker_accents and args.transcode_marc8 and encoding_used == "latin-1":
        print("Scanning input file for lost-accent evidence...", file=sys.stderr)
        marker_index = build_marker_accent_index(args.input, encoding_used)
    misread_counts = {}
    if args.fix_misread_marc8_accents and encoding_used == "utf-8":
        print("Scanning input file for misread-accent evidence...", file=sys.stderr)
        misread_counts = build_misread_accent_index(args.input, encoding_used)
    mrk_path = None
    if args.mrk is not None:
        mrk_path = args.mrk or os.path.splitext(out_path)[0] + ".mrk"
    sample_problems_path = None
    if args.sample_problems is not None:
        sample_problems_path = args.sample_problems or os.path.join(
            os.path.dirname(out_path), "sampled_problems.mrc"
        )

    # Invalid-tag fixing (see fix_invalid_tags) needs to know every tag
    # used anywhere in the file before it can safely pick a 9XX
    # replacement that won't collide with a real field elsewhere -- but
    # that's only knowable once the whole file's been read, and this
    # tool otherwise makes exactly one streaming pass over the input. So
    # any record found with an invalid tag during the main pass below is
    # written out UNCHANGED for now and remembered here (by its exact
    # byte offset + length in the output, both fixed once written -- a
    # tag rename never changes a record's total length); `used_tags`
    # accumulates every valid tag seen along the way. Only if this ends
    # up non-empty does a second, targeted pass run afterward -- seeking
    # directly to just those few byte ranges and overwriting them in
    # place, not re-reading the whole file again.
    used_tags: set[str] = set()
    pending_tag_fixes: list[tuple[int, int, int, str]] = []

    # One pass over the input: each record is repaired, patched, and
    # written out immediately, then discarded -- memory use stays bounded
    # by the streaming buffer (see iter_repair_stream) plus one record's
    # worth of parsed data at a time, never by the total number of
    # records. Log lines are the exception: they're buffered in memory for
    # the whole run so they can be reordered before writing (not-fixable
    # first, fixed second, each clearly labeled -- see below), but even a
    # pathological run where every single record has something to log is
    # nowhere near the size of holding every record itself would be.
    n_total = 0
    n_unfixable = 0
    n_diverted_review = 0
    resolve_source_system(args)  # normally already done up front; a no-op then
    source_system = args.source_system
    error_path = _error_output_path(out_path)
    review_path = _needs_review_output_path(out_path)
    deleted_path = _deleted_output_path(out_path)
    authority_path = _authority_output_path(out_path)
    remove_deleted = bool(args.remove_deleted_records)
    n_deleted = 0
    n_authority = 0
    # Only accumulated until the one-time early estimate fires (see
    # ProgressReporter.maybe_print_estimate) -- cheap to compute (just
    # len() on text already in hand) but no reason to keep paying it for
    # the rest of a long run once it's no longer needed.
    bytes_consumed_for_estimate = 0
    language_counts: dict[str, int] = {}
    pending_language_hints: list[tuple[LogEntry, str]] = []
    log_entries: list[LogEntry] = []
    # (record_idx, identifier, declared_length) for every record that has a
    # usable identifier -- used after the full pass to find identifiers
    # reused across more than one record (see find_duplicate_identifiers).
    # Tiny compared to holding the records themselves: two short strings
    # per record, not the parsed record data.
    id_records: list[tuple[int, str, str]] = []
    # --source-system sirsi: classifies repeated 001s as item carriers or true duplicates
    # (see SirsiDuplicateTracker) instead of the plain find_duplicate_identifiers check
    sirsi_dups = (
        SirsiDuplicateTracker()
        if source_system == "sirsi" and args.check_duplicate_identifiers else None
    )
    progress = ProgressReporter(total_bytes=os.path.getsize(args.input))
    n_sampled = 0

    def log(category: str, fixed: bool, record_idx: int, rec_id: str, detail: str) -> None:
        log_entries.append(LogEntry(category, fixed, ts, record_idx, rec_id, detail))

    with open(out_path, "wb") as out_fh, \
            (
                open(mrk_path, "w", encoding="utf-8", errors="surrogateescape")
                if mrk_path else _null_writer()
            ) as mrk_fh, \
            _LazyBinaryWriter(error_path) as error_fh, \
            _LazyBinaryWriter(review_path) as review_fh, \
            _LazyBinaryWriter(deleted_path) as deleted_fh, \
            _LazyBinaryWriter(authority_path) as authority_fh, \
            (
                _LazyBinaryWriter(sample_problems_path)
                if sample_problems_path else _null_writer()
            ) as sample_fh:
        record_stream = iter_repair_stream(
            args.input,
            normalized_overrides,
            on_progress=progress.on_progress,
            fix_bad_indicators=args.fix_bad_indicators,
            collapse_oversized_fields=args.collapse_oversized_field_escapes,
            truncate_oversized_fields=args.truncate_oversized_field,
        )
        if args.reattach_orphaned_fields:
            record_stream = reattach_orphaned_trailing_fields(record_stream)
        for i, (parsed, rec_text) in enumerate(record_stream):
            n_total += 1
            # errors="surrogateescape" here and below: rec_text is the raw,
            # untouched original text, so it can still carry a
            # surrogate-escaped byte from a source-file corruption that
            # wasn't valid UTF-8 (see iter_repair_stream) -- round-tripping
            # it back to that same original byte, rather than raising, is
            # exactly what "passed through unchanged" already means here.
            if not progress.estimate_shown:
                bytes_consumed_for_estimate += len(
                    rec_text.encode(encoding_used, errors="surrogateescape")
                )
                progress.maybe_print_estimate(n_total, bytes_consumed_for_estimate)
            else:
                # keep counting (len of text in hand, no encode) so the % and
                # ETA follow records processed, not the reader's read-ahead
                bytes_consumed_for_estimate += len(rec_text)
            progress.bytes_consumed = bytes_consumed_for_estimate
            progress.maybe_print(n_total)
            ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            log_entries_before_record = len(log_entries)

            if source_system == "sirsi" and not parsed.unresolved:
                # Sirsi: build a missing 001 from the first 035 $a containing
                # 'Sirsi' *before* the identifier check below, so a record
                # this can repair is not diverted as UNFIXABLE.
                for detail in add_001_from_sirsi_035(parsed):
                    log("added_001_from_sirsi_035", True, i, record_identifier(parsed), detail)

            if parsed.unresolved:
                reason = parsed.unresolved[0][3]
                print(
                    f"record {i}: UNFIXABLE ({reason}) -- writing to {error_path} instead",
                    file=sys.stderr,
                )
                log("unfixable", False, i, "", f"written to {error_path} unchanged: {reason}")
                error_fh.write(rec_text.encode(encoding_used, errors="surrogateescape"))
                if mrk_fh:
                    mrk_fh.write(
                        f"=UNFIXABLE  (written to {os.path.basename(error_path)} instead)\n\n"
                    )
                n_unfixable += 1
            elif remove_deleted and find_deleted_record(parsed):
                # copied unchanged to the _deleted file, left out of the repaired file,
                # and reported like any deleted_record -- with a note saying it was removed
                log(
                    "deleted_record", False, i, record_identifier(parsed),
                    "LDR/05 is 'd' (record marked deleted) -- REMOVED from the repaired "
                    f"file; copied unchanged to {deleted_path}",
                )
                deleted_fh.write(rec_text.encode(encoding_used, errors="surrogateescape"))
                if mrk_fh:
                    mrk_fh.write(
                        f"=DELETED  (removed; copied to {os.path.basename(deleted_path)})\n\n"
                    )
                n_deleted += 1
            elif args.check_authority_records and parsed.leader[6:7] == "z":
                # Authority record (leader/06 z). This tool repairs bibliographic and
                # holdings records only; run through the bib repairs it would be damaged
                # (leader/07 changed, a placeholder 245 added). Set aside unchanged.
                # TO DO: decide how authority records should be handled.
                log(
                    "authority_record_not_repaired", False, i, record_identifier(parsed),
                    f"authority record (leader/06 z): this tool repairs bibliographic and "
                    f"holdings records only -- written to {authority_path} unchanged",
                )
                authority_fh.write(rec_text.encode(encoding_used, errors="surrogateescape"))
                if mrk_fh:
                    mrk_fh.write(
                        f"=AUTHORITY  (written to {os.path.basename(authority_path)} instead)\n\n"
                    )
                n_authority += 1
            elif (id_reason := missing_identifier_reason(parsed, source_system)):
                # No usable identifier for this source system (907 $a for
                # Sierra, 001 otherwise): the record can't be loaded --
                # diverted to the _error file, unchanged, like any other
                # UNFIXABLE record.
                reason = f"record has no identifier: {id_reason}"
                print(
                    f"record {i}: UNFIXABLE ({reason}) -- writing to {error_path} instead",
                    file=sys.stderr,
                )
                log(
                    "record_identifier_required", False, i, "",
                    f"written to {error_path} unchanged: {reason}",
                )
                error_fh.write(rec_text.encode(encoding_used, errors="surrogateescape"))
                if mrk_fh:
                    mrk_fh.write(
                        f"=UNFIXABLE  (written to {os.path.basename(error_path)} instead)\n\n"
                    )
                n_unfixable += 1
            else:
                if sirsi_dups is not None:
                    field_001 = next(f for f in parsed.fields if f.tag == "001")
                    new_001 = sirsi_dups.track(
                        i, field_001.content, rec_text[:5], record_fingerprint_below_900(parsed)
                    )
                    if new_001:
                        field_001.content = new_001
                if sirsi_002 is not None:
                    for detail in sirsi_002.apply(parsed):
                        log("removed_existing_002", True, i, record_identifier(parsed), detail)
                for tag, spaces_added, original_indicators, preview in parsed.indicator_fixes:
                    rec_id = record_identifier(parsed)
                    log(
                        "padded_indicators", True, i, rec_id,
                        f"padded {spaces_added} space(s) into short indicators on ={tag} "
                        f"(was {original_indicators!r}, first subfield {preview!r})",
                    )
                for tag, detail in parsed.reattached_orphaned_fields:
                    rec_id = record_identifier(parsed)
                    log("reattached_orphaned_field", True, i, rec_id, detail)
                for tag, before, after, stripped, preview in parsed.collapsed_oversized_fields:
                    rec_id = record_identifier(parsed)
                    log(
                        "collapsed_oversized_field_escapes", True, i, rec_id,
                        f"={tag} was {before} bytes, over ISO 2709's 9999-byte "
                        f"directory length limit -- collapsed to {after} bytes "
                        f"({stripped} spurious escape pair(s) removed; "
                        f"preview: {preview!r})",
                    )
                for tag, before, after, tail in parsed.truncated_oversized_fields:
                    rec_id = record_identifier(parsed)
                    log(
                        "truncated_oversized_field", True, i, rec_id,
                        f"={tag} was {before} bytes, over ISO 2709's 9999-byte "
                        f"directory length limit -- truncated to {after} bytes "
                        f"(dropped tail starts: {tail!r})",
                    )
                if args.fix_record_encoding:
                    outcome = reinterpret_utf8_record(parsed, encoding_used)
                    if outcome == "relabelled":
                        log(
                            "relabelled_utf8_record", True, i, record_identifier(parsed),
                            "leader/09 said MARC-8 but every non-ASCII byte is valid UTF-8; "
                            "read as UTF-8 and leader/09 set to a",
                        )
                if args.fix_marc8_diacritic_escapes:
                    rec_id = record_identifier(parsed)
                    for detail in fix_marc8_diacritic_escapes(parsed):
                        log("fixed_marc8_diacritic", True, i, rec_id, detail)
                if b2_lexicon is not None:
                    rec_id = record_identifier(parsed)
                    for detail in fix_marc8_b2_umlaut(parsed, b2_lexicon):
                        log("fixed_marc8_b2_umlaut", True, i, rec_id, detail)
                if args.check_suspect_marc8_escape:
                    for category, detail in find_suspect_marc8_escapes(
                        parsed, corpus_index=marc8_corpus_index,
                    ):
                        rec_id = record_identifier(parsed)
                        log(category, False, i, rec_id, detail)
                if args.check_suspect_hex_encoded_marc8:
                    for category, detail in find_suspect_hex_encoded_marc8(parsed):
                        rec_id = record_identifier(parsed)
                        log(category, False, i, rec_id, detail)
                if args.check_dangling_marc8_accent and args.transcode_marc8:
                    rec_id = record_identifier(parsed)
                    for detail in find_dangling_marc8_accents(parsed):
                        log("dropped_dangling_marc8_accent", True, i, rec_id, detail)
                if args.transcode_marc8:
                    try:
                        utf8_subfields: list[str] = []
                        transcoded, removed_untranscodable = transcode_marc8_to_utf8(
                            parsed,
                            utf8_per_field=bool(args.fix_record_encoding)
                            and encoding_used == "latin-1",
                            utf8_fields=utf8_subfields,
                        )
                    except (UnicodeDecodeError, RuntimeError) as exc:
                        # transcode_marc8_to_utf8 leaves `parsed`
                        # untouched on failure (see its own docstring) --
                        # only a *control* field's content can still
                        # raise this far; a data field's own failure is
                        # isolated internally and surfaces via
                        # `removed_untranscodable` instead. Safe to just
                        # skip this fix and let every other one continue
                        # -- important now that this runs by default, so
                        # one genuinely malformed MARC-8 field can't
                        # crash the whole run over records that never
                        # asked for this.
                        rec_id = record_identifier(parsed)
                        log(
                            "transcode_marc8_failed", False, i, rec_id,
                            f"could not transcode MARC-8 -> UTF-8: {exc}",
                        )
                    else:
                        rec_id = record_identifier(parsed)
                        if misread_counts:
                            for detail in fix_misread_marc8_accents(parsed, misread_counts):
                                log("fixed_misread_marc8_accent", True, i, rec_id, detail)
                        if marker_index:
                            for detail in fix_marc8_marker_accents(parsed, marker_index):
                                log("restored_marc8_marker_accent", True, i, rec_id, detail)
                        if utf8_subfields:
                            log(
                                "relabelled_utf8_record", True, i, rec_id,
                                f"{len(utf8_subfields)} subfield(s) "
                                f"({', '.join(utf8_subfields[:8])}"
                                f"{', ...' if len(utf8_subfields) > 8 else ''}) were valid "
                                "UTF-8 inside a MARC-8 record (it has escape sequences in "
                                "other fields); read those as UTF-8 and the rest as MARC-8",
                            )
                        for detail in removed_untranscodable:
                            category = _untranscodable_category(detail)
                            if category == "cut_off_in_hex_field":
                                # The hex finding for this very subfield is
                                # the one entry to look at: note the
                                # cut-off there instead of listing it twice.
                                label = cut_off_label(detail)
                                host = next((
                                    e for e in reversed(log_entries)
                                    if e.record_idx == i
                                    and e.category == "suspect_hex_encoded_marc8"
                                    and e.detail.startswith(label + ":")
                                ), None)
                                if host is not None:
                                    host.detail += HEX_CUT_OFF_NOTE
                                    continue
                                category = "recovered_untranscodable_subfield"
                            log(category, True, i, rec_id, detail)
                        if transcoded:
                            log("transcoded_marc8", True, i, rec_id, "transcoded MARC-8 -> UTF-8")
                if args.fix_mojibake:
                    rec_id = record_identifier(parsed)
                    for detail in find_and_fix_mojibake(parsed):
                        log("fixed_mojibake", True, i, rec_id, detail)
                if args.check_deleted_records:
                    rec_id = record_identifier(parsed)
                    for detail in find_deleted_record(parsed):
                        log("deleted_record", False, i, rec_id, detail)
                if args.fix_invalid_leader_bytes:
                    rec_id = record_identifier(parsed)
                    for detail in fix_invalid_leader_bytes(parsed):
                        log("leader_byte_defaulted", True, i, rec_id, detail)
                if args.remap_999_to_945:
                    rec_id = record_identifier(parsed)
                    for detail in remap_999_to_945(parsed):
                        log("remapped_999_to_945", True, i, rec_id, detail)
                if args.move_999_to_949 and args.source_system != "sirsi":
                    rec_id = record_identifier(parsed)
                    for detail in move_999_to_949(parsed):
                        log("moved_999_to_949", True, i, rec_id, detail)
                if args.remove_nonuuid_subfield_9:
                    # before normalize_subfield_9: a non-UUID $9 in a field FOLIO maps
                    # to authorityId is dropped, not rewritten to a meaningless $0
                    rec_id = record_identifier(parsed)
                    for detail in remove_nonuuid_subfield_9(parsed):
                        log("removed_nonuuid_subfield_9", True, i, rec_id, detail)
                if args.normalize_subfield_9:
                    rec_id = record_identifier(parsed)
                    for detail in normalize_subfield_9_to_0(parsed):
                        log("normalized_subfield_9_to_0", True, i, rec_id, detail)
                if args.normalize_smart_characters:
                    rec_id = record_identifier(parsed)
                    for detail in normalize_smart_characters(parsed):
                        log("normalized_smart_characters", True, i, rec_id, detail)
                if args.strip_control_chars:
                    rec_id = record_identifier(parsed)
                    for detail in strip_control_chars(parsed):
                        log("stripped_control_chars", True, i, rec_id, detail)
                if args.fix_misplaced_subfield_codes:
                    rec_id = record_identifier(parsed)
                    for detail in fix_misplaced_subfield_codes(parsed):
                        log("fixed_misplaced_subfield_code", True, i, rec_id, detail)
                rec_id = record_identifier(parsed)
                if args.recode_miscoded_subfields:
                    for detail in recover_invalid_subfield_codes(parsed):
                        log("recovered_miscoded_subfield", True, i, rec_id, detail)
                for detail in strip_invalid_subfield_codes(parsed):
                    log("removed_invalid_subfield", True, i, rec_id, detail)
                if args.remove_null_identifiers:
                    for detail in strip_null_identifiers(parsed):
                        log("removed_null_identifier", True, i, rec_id, detail)
                if args.recode_title_only_7xx:
                    rec_id = record_identifier(parsed)
                    for detail in recode_title_only_7xx_to_730(parsed):
                        log("recoded_title_only_7xx_to_730", True, i, rec_id, detail)
                if args.recode_6xx_b_to_a:
                    rec_id = record_identifier(parsed)
                    for detail in recode_6xx_b_to_a(parsed):
                        log("recoded_6xx_b_to_a", True, i, rec_id, detail)
                if args.recode_miscoded_subfields:
                    rec_id = record_identifier(parsed)
                    for detail in recover_missing_a(parsed, required_a_tags):
                        log("recovered_miscoded_subfield", True, i, rec_id, detail)
                if args.remove_1xx_without_name:
                    rec_id = record_identifier(parsed)
                    for detail in remove_1xx_without_name(parsed):
                        log("removed_1xx_without_name", True, i, rec_id, detail)
                if args.strip_missing_required_a:
                    rec_id = record_identifier(parsed)
                    for detail in strip_missing_required_a(
                            parsed, required_a_tags & REMOVE_IF_MISSING_A_TAGS,
                            keep_with_name_text=True):
                        log(_missing_a_category(detail), True, i, rec_id, detail)
                    for detail in strip_unusable_1xx_a(parsed):
                        log("removed_unusable_1xx_a", True, i, rec_id, detail)
                    for detail in flag_missing_required_a(parsed, required_a_tags):
                        log("missing_required_a_flagged", False, i, rec_id, detail)
                rec_id = record_identifier(parsed)
                if args.remove_010_whitespace_a:
                    for detail in strip_whitespace_only_010_a(parsed):
                        log("removed_010_whitespace_a", True, i, rec_id, detail)
                if args.remove_identifier_whitespace_a:
                    for detail in strip_whitespace_only_identifier_a(parsed):
                        log(_identifier_ws_category(detail), True, i, rec_id, detail)
                if args.remove_whitespace_only_subfields:
                    for detail in strip_whitespace_only_subfields(parsed):
                        log("removed_whitespace_only_subfield", True, i, rec_id, detail)
                if args.merge_duplicate_010:
                    rec_id = record_identifier(parsed)
                    for detail in dedupe_010_fields(parsed):
                        log("deduped_010_lccn", True, i, rec_id, detail)
                if args.check_880_missing_6:
                    rec_id = record_identifier(parsed)
                    for detail in flag_880_missing_6(parsed):
                        log("flagged_880_missing_6", False, i, rec_id, detail)
                if args.strip_empty_fields:
                    strip_empty_fields(parsed)
                if args.merge_duplicate_040:
                    rec_id = record_identifier(parsed)
                    for detail in merge_duplicate_040(parsed):
                        log(_merged_040_category(detail), True, i, rec_id, detail)
                if args.move_duplicate_100_to_700:
                    rec_id = record_identifier(parsed)
                    for detail in move_duplicate_100_to_700(parsed):
                        log(_moved_category(detail), True, i, rec_id, detail)
                if args.move_duplicate_245_to_246:
                    rec_id = record_identifier(parsed)
                    for detail in move_duplicate_245_to_246(parsed):
                        log(_moved_category(detail), True, i, rec_id, detail)
                # after the clean 245 -> 246 move above: this takes what's left
                if args.recode_misfiled_duplicate_245:
                    rec_id = record_identifier(parsed)
                    for detail in recode_misfiled_duplicate_245(parsed):
                        log(_moved_category(detail), True, i, rec_id, detail)
                if args.move_duplicate_240_to_730:
                    rec_id = record_identifier(parsed)
                    for detail in move_duplicate_240_to_730(parsed):
                        log(_moved_category(detail), True, i, rec_id, detail)
                if args.strip_duplicate_non_repeatable_fields:
                    rec_id = record_identifier(parsed)
                    for detail in strip_duplicate_non_repeatable_fields(
                        parsed, non_repeatable_tags
                    ):
                        log("removed_non_repeatable_duplicate", True, i, rec_id, detail)
                for tag, indicators, subfields in ensure_specs:
                    if ensure_field(parsed, tag, indicators, subfields):
                        rec_id = record_identifier(parsed)
                        log("added_field", True, i, rec_id, f"added missing {tag} field")
                if add_default_245_effective:
                    rec_id = record_identifier(parsed)
                    had_245 = any(f.tag == "245" for f in parsed.fields)
                    for detail in add_default_245(parsed):
                        log("added_245_a_to_existing_245" if had_245 else "added_default_245",
                            True, i, rec_id, detail)
                elif not any(f.tag == "245" for f in parsed.fields):
                    # only a record with no 245 FIELD is diverted: a 245 that
                    # merely lacks $a loads in FOLIO as delivered
                    rec_id = record_identifier(parsed)
                    try:
                        assemble_marc(parsed)
                    except RepairError as exc:
                        # A genuinely unfixable record (e.g. a field over
                        # 9999 bytes -- see ks-oversized-bad in the
                        # kitchen-sink fixture, which has neither a 245
                        # nor a field ISO 2709 can represent) takes
                        # priority over missing-245 diversion -- both can
                        # coexist on the same record, and without this
                        # check the `continue` below would short-circuit
                        # before the record ever reached the real
                        # UNFIXABLE check further down, silently
                        # misclassifying "can't be safely included in a
                        # bulk import at all" as merely "needs review".
                        print(
                            f"record {i}: {exc} -- writing to {error_path} instead",
                            file=sys.stderr,
                        )
                        log(
                            "unfixable", False, i, rec_id,
                            f"written to {error_path} unchanged: {exc}",
                        )
                        error_fh.write(rec_text.encode(encoding_used, errors="surrogateescape"))
                        if mrk_fh:
                            mrk_fh.write(
                                f"=UNFIXABLE  (written to {os.path.basename(error_path)} "
                                "instead)\n\n"
                            )
                        n_unfixable += 1
                        if rec_id:
                            id_records.append((i, rec_id, rec_text[:5]))
                        continue
                    # --no-add-default-245 (or --guarantee-importable,
                    # which implies it): rather than leave this record
                    # with no 245 at all, pull it out of the main output
                    # entirely and divert it, byte-for-byte unchanged, to
                    # the review file instead (see `_divert_to_review`) --
                    # the `continue` below skips every remaining fix and
                    # the final assemble/write for this record, same as
                    # the UNFIXABLE branch above skips them by being in
                    # the other half of this if/else.
                    reason = (
                        "record has no 245 (title statement) and "
                        + (
                            "--guarantee-importable is set (implies --no-add-default-245)"
                            if args.guarantee_importable
                            else "--no-add-default-245 is set"
                        )
                    )
                    _divert_to_review(
                        log, review_fh, review_path, rec_text, encoding_used, i, rec_id, reason,
                    )
                    if mrk_fh:
                        mrk_fh.write(
                            f"=NOT_FIXED  (copied to {os.path.basename(review_path)} "
                            "for review)\n\n"
                        )
                    n_diverted_review += 1
                    continue
                rec_id = record_identifier(parsed)
                if args.add_008_date_from_773:
                    for detail in derive_008_date_from_773(parsed):
                        log("added_default_008", True, i, rec_id, detail)
                if args.add_default_008:
                    for detail in add_default_008(parsed):
                        log("added_default_008", True, i, rec_id, detail)
                if args.fix_misaligned_008:
                    rec_id = record_identifier(parsed)
                    for detail in fix_008_trailing_shift(parsed):
                        log("fixed_misaligned_008", True, i, rec_id, detail)
                    for detail in fix_misaligned_008(parsed):
                        log("fixed_misaligned_008", True, i, rec_id, detail)
                if args.fix_008_length:
                    rec_id = record_identifier(parsed)
                    for detail in fix_008_length(parsed):
                        log(_008_length_category(detail), True, i, rec_id, detail)
                if args.split_041_language_codes:
                    rec_id = record_identifier(parsed)
                    for detail in split_041_language_codes(parsed):
                        log("split_041_language_codes", True, i, rec_id, detail)
                if args.fix_language_code_case:
                    rec_id = record_identifier(parsed)
                    for detail in fix_language_code_case(parsed):
                        log("fixed_language_code_case", True, i, rec_id, detail)
                rec_id = record_identifier(parsed)
                if args.fix_invalid_bibliographic_level:
                    for detail in fix_invalid_bibliographic_level(parsed):
                        log("invalid_bibliographic_level", True, i, rec_id, detail)
                extra_detect_only_findings = []
                if args.check_dangling_880_links:
                    extra_detect_only_findings += find_dangling_880_links(parsed)
                if args.check_008_language:
                    count_008_languages(parsed, language_counts)
                    extra_detect_only_findings += find_invalid_008_language(parsed)
                if args.check_041_area_code:
                    extra_detect_only_findings += find_area_code_in_041(parsed)
                if args.check_041_language:
                    count_041_languages(parsed, language_counts)
                    extra_detect_only_findings += find_invalid_041_language(parsed)
                if args.check_isbn_issn_checksum:
                    extra_detect_only_findings += find_invalid_isbn_issn_checksums(parsed)
                if args.remove_whitespace_only_subfields:
                    extra_detect_only_findings += find_punctuation_only_subfields(parsed)
                for category, detail in (
                    (
                        find_invalid_indicator_values(parsed)
                        if args.check_invalid_indicator_values else []
                    )
                    + extra_detect_only_findings
                ):
                    rec_id = record_identifier(parsed)
                    log(category, False, i, rec_id, detail)
                    if category in ("invalid_008_language_code", "invalid_041_language_code"):
                        pending_language_hints.append((log_entries[-1], detail.split("'")[1]))
                if args.fix_856_missing_u:
                    for detail in recode_856_missing_u(parsed):
                        rec_id = record_identifier(parsed)
                        log("bib_856_missing_u", True, i, rec_id,
                            f"{detail} -- NO DATA LOSS")
                    for detail in find_856_missing_u(parsed):
                        rec_id = record_identifier(parsed)
                        log("bib_856_missing_u", False, i, rec_id,
                            f"{detail} -- DATA LOSS")
                if unmapped_tally is not None:
                    unmapped_tally.check(parsed)
                if non_standard_tally is not None:
                    rec_id = record_identifier(parsed)
                    for detail in non_standard_tally.check(parsed, i, rec_id):
                        log(NON_STANDARD_FIELD_CATEGORY, False, i, rec_id, detail)
                for category, detail in find_suspicious_fields(parsed):
                    # unfixed_non_numeric_tag is suppressed here when
                    # --fix-invalid-tags is on (the default): it's
                    # deferred and fixed (or, in the rare case no 9XX
                    # slot is free, flagged for real) after the main
                    # pass -- see pending_tag_fixes below.
                    if category == "unfixed_non_numeric_tag" and args.fix_invalid_tags:
                        continue
                    if category == "doubled_proxy_url" and not args.check_doubled_proxy_url:
                        continue
                    rec_id = record_identifier(parsed)
                    log(category, False, i, rec_id, detail)
                if parsed.leader[20:24] != "4500":
                    rec_id = record_identifier(parsed)
                    log(
                        "leader_entry_map_fixed", True, i, rec_id,
                        f"leader bytes 20-23 were {parsed.leader[20:24]!r}, always "
                        "a fixed constant in MARC21; corrected to '4500'",
                    )
                if args.trim_oversized_record:
                    trim_detail = trim_oversized_record(parsed)
                    if trim_detail:
                        rec_id = record_identifier(parsed)
                        log("trimmed_oversized_record", True, i, rec_id, trim_detail)
                try:
                    assembled = assemble_marc(parsed)
                except RepairError as exc:
                    # e.g. a single field or the base address too large for
                    # ISO 2709's fixed-width fields to represent at all --
                    # can't write a valid leader/directory for it, so this
                    # is UNFIXABLE the same as a record with no consistent
                    # directory at all. (Total record length alone has a
                    # documented sentinel and doesn't hit this -- see
                    # assemble_marc.)
                    print(
                        f"record {i}: {exc} -- writing to {error_path} instead",
                        file=sys.stderr,
                    )
                    log("unfixable", False, i, "", f"written to {error_path} unchanged: {exc}")
                    error_fh.write(rec_text.encode(encoding_used, errors="surrogateescape"))
                    if mrk_fh:
                        mrk_fh.write(
                            f"=UNFIXABLE  (written to {os.path.basename(error_path)} instead)\n\n"
                        )
                    n_unfixable += 1
                    rec_id = record_identifier(parsed)
                    if rec_id:
                        id_records.append((i, rec_id, rec_text[:5]))
                else:
                    if len(assembled) > 99999 and not args.allow_oversized_sentinel:
                        # Default behavior: this record is spec-valid
                        # MARC21, but empirically makes FOLIO Data Import
                        # abort the whole job with no log at all -- same
                        # practical effect on the batch as a genuinely
                        # UNFIXABLE record, so it's diverted to the same
                        # _error file instead of leaving the main output
                        # with a record other importers might choke on.
                        # --allow-oversized-sentinel opts back into the
                        # old behavior for an import target confirmed to
                        # handle the sentinel correctly.
                        rec_id = record_identifier(parsed)
                        print(
                            f"record {i}: {len(assembled)} bytes, requires the MARC21 "
                            f"oversized-length sentinel -- writing to {error_path} "
                            "instead",
                            file=sys.stderr,
                        )
                        log(
                            "unfixable", False, i, rec_id,
                            f"record is {len(assembled)} bytes, requiring the leader's "
                            "MARC21 oversized-length sentinel (99999) -- known to make "
                            "FOLIO Data Import abort the whole job with no log -- "
                            f"written to {error_path} unchanged instead of the main "
                            "output",
                        )
                        error_fh.write(assembled)
                        if mrk_fh:
                            mrk_fh.write(
                                f"=UNFIXABLE  (written to {os.path.basename(error_path)} "
                                "instead)\n\n"
                            )
                        n_unfixable += 1
                        if rec_id:
                            id_records.append((i, rec_id, assembled[:5].decode("ascii")))
                    else:
                        if len(assembled) > 99999:
                            rec_id = record_identifier(parsed)
                            log(
                                "oversized_sentinel_fixed", True, i, rec_id,
                                f"record is {len(assembled)} bytes; leader declares the "
                                "MARC21 sentinel 99999 instead (real end is still found "
                                "from the record terminator, nothing lost) -- kept in the "
                                "main output only because --allow-oversized-sentinel is set",
                            )
                        offset = out_fh.tell()
                        out_fh.write(assembled)
                        if mrk_fh:
                            mrk_fh.write(to_mrk(parsed))
                            mrk_fh.write("\n")
                        rec_id = record_identifier(parsed)
                        if rec_id:
                            id_records.append((i, rec_id, assembled[:5].decode("ascii")))
                        if args.fix_invalid_tags:
                            has_invalid_tag = False
                            for f in parsed.fields:
                                if f.tag.isdigit():
                                    used_tags.add(f.tag)
                                else:
                                    has_invalid_tag = True
                            if has_invalid_tag:
                                rec_encoding = "utf-8" if parsed.leader[9:10] == "a" else "latin-1"
                                pending_tag_fixes.append((i, offset, len(assembled), rec_encoding))

            # --sample-problems: this record counts as a "problem" if
            # anything logged for it above was NOT auto-fixed -- the same
            # set of findings that'd show up under REQUIRES ATTENTION in
            # --log. Checked against log_entries_before_record rather than
            # a running per-record flag so nothing above needs to know
            # this feature exists. Misses the rare case where a tag gets
            # renamed instead of stripped (pending_tag_fixes, logged only
            # after this whole loop ends) or a duplicate identifier
            # (found only after a full pass) -- both acceptable gaps for
            # a best-effort sample, not a guaranteed-complete one.
            if (
                sample_problems_path
                and n_sampled < args.sample_limit
                and any(
                    not entry.fixed and entry.category != NON_STANDARD_FIELD_CATEGORY
                    for entry in log_entries[log_entries_before_record:]
                )
            ):
                sample_fh.write(rec_text.encode(encoding_used, errors="surrogateescape"))
                n_sampled += 1

    progress.finish()

    if pending_tag_fixes:
        # Now that the whole file's been read, we finally know every tag
        # actually in use -- pick the replacement and go fix just these
        # few records, by seeking directly to their known byte offsets
        # rather than re-reading the whole output file. If every 9XX
        # slot is somehow already taken, there's nowhere left to rename
        # to -- strip the invalid-tag field(s) out entirely instead
        # (see `strip_invalid_tags`), which needs a full second pass
        # over the file rather than an in-place patch, since removing a
        # field changes the record's byte length.
        replacement_tag = pick_unused_9xx_tag(used_tags)
        fix_ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if replacement_tag is None:
            _rewrite_stripping_invalid_tags(out_path, pending_tag_fixes, log_entries, fix_ts)
        else:
            with open(out_path, "r+b") as fixup_fh:
                for record_idx, offset, length, rec_encoding in pending_tag_fixes:
                    fixup_fh.seek(offset)
                    raw = fixup_fh.read(length)
                    rec = read_intact_record(raw.decode(rec_encoding))
                    rec_id = record_identifier(rec)
                    for detail in fix_invalid_tags(rec, replacement_tag):
                        log_entries.append(
                            LogEntry("invalid_tag", True, fix_ts, record_idx, rec_id, detail)
                        )
                    fixed_bytes = assemble_marc(rec)
                    assert len(fixed_bytes) == length, (
                        "tag rename must not change a record's total byte length"
                    )
                    fixup_fh.seek(offset)
                    fixup_fh.write(fixed_bytes)

    dup_ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if sirsi_dups is not None:
        log_entries.extend(sirsi_dups.entries(dup_ts))
    elif args.check_duplicate_identifiers:
        log_entries.extend(find_duplicate_identifiers(id_records, dup_ts))
    # the suggestions' tie-break needs the whole file's language counts
    for entry, bad_code in pending_language_hints:
        entry.detail += language_hint(bad_code, language_counts)

    # Every category this run's flags actually allow to fire -- used so
    # `write_log` can print a header (with a real count, even zero) for
    # every check that ran, not just the ones that found something. A
    # category left out here because its flag is off must genuinely
    # never be logged this run (see each `log(...)` call site above).
    active_categories = {
        "unfixable", "record_identifier_required", "authority_record_not_repaired",
        "added_default_008", "doubled_proxy_url", "removed_invalid_subfield",
        "unfixed_non_numeric_tag", "invalid_indicator_value", "invalid_bibliographic_level",
        "leader_entry_map_fixed", "oversized_sentinel_fixed", "duplicate_identifier",
        "removed_null_identifier", "suspect_marc8_escape", "suspect_hex_encoded_marc8",
        "removed_010_whitespace_a", "flagged_880_missing_6", "truncated_oversized_field",
        "collapsed_oversized_field_escapes",
        "trimmed_oversized_record", "bib_856_missing_u", "deleted_record",
    }
    if args.remove_identifier_whitespace_a:
        active_categories.update(("removed_identifier_whitespace_a", "removed_035_whitespace_a"))
    if args.remove_whitespace_only_subfields:
        active_categories.update(
            {"removed_whitespace_only_subfield", "punctuation_only_subfield"})
    if args.fix_bad_indicators:
        active_categories.add("padded_indicators")
    if args.reattach_orphaned_fields:
        active_categories.add("reattached_orphaned_field")
    if args.transcode_marc8:
        active_categories |= {
            "transcoded_marc8", "transcode_marc8_failed", "removed_untranscodable_subfield",
            "recovered_untranscodable_subfield",
        }
    if args.fix_mojibake:
        active_categories.add("fixed_mojibake")
    if args.fix_marc8_diacritic_escapes:
        active_categories.add("fixed_marc8_diacritic")
    if b2_lexicon_path:
        active_categories.add("fixed_marc8_b2_umlaut")
    if args.fix_marc8_marker_accents:
        active_categories.add("restored_marc8_marker_accent")
    if args.fix_misread_marc8_accents:
        active_categories.add("fixed_misread_marc8_accent")
    if args.fix_invalid_leader_bytes:
        active_categories.add("leader_byte_defaulted")
    if args.source_system == "sirsi":
        active_categories.add("added_001_from_sirsi_035")
        if args.check_duplicate_identifiers:
            active_categories.add(CARRIER_CATEGORY)
        if args.add_002_from_001:
            active_categories.update(("added_002_from_001", "removed_existing_002"))
    if args.remap_999_to_945:
        active_categories.add("remapped_999_to_945")
    if args.move_999_to_949 and args.source_system != "sirsi":
        active_categories.add("moved_999_to_949")
    if args.remove_nonuuid_subfield_9:
        active_categories.add("removed_nonuuid_subfield_9")
    if args.normalize_subfield_9:
        active_categories.add("normalized_subfield_9_to_0")
    if args.normalize_smart_characters:
        active_categories.add("normalized_smart_characters")
    if args.strip_control_chars:
        active_categories.add("stripped_control_chars")
    if args.fix_record_encoding:
        active_categories.add("relabelled_utf8_record")
    if args.check_dangling_marc8_accent and args.transcode_marc8:
        active_categories.add("dropped_dangling_marc8_accent")
    if args.fix_misplaced_subfield_codes:
        active_categories.add("fixed_misplaced_subfield_code")
    if args.recode_title_only_7xx:
        active_categories.add("recoded_title_only_7xx_to_730")
    if args.recode_6xx_b_to_a:
        active_categories.add("recoded_6xx_b_to_a")
    if args.recode_miscoded_subfields:
        active_categories.add("recovered_miscoded_subfield")
    if args.remove_1xx_without_name:
        active_categories.add("removed_1xx_without_name")
    if args.strip_missing_required_a:
        active_categories.update(("field_removed_because_missing_a", "removed_7xx_missing_a",
                                  "missing_required_a_flagged", "removed_unusable_1xx_a"))
    if (args.move_duplicate_100_to_700 or args.move_duplicate_245_to_246
            or args.recode_misfiled_duplicate_245 or args.move_duplicate_240_to_730):
        active_categories.update(("moved_duplicate_to_added_entry", "moved_duplicate_dropped_subfield"))
    if args.merge_duplicate_040:
        active_categories.update(("merged_duplicate_040", "merged_duplicate_040_dropped_data"))
    if args.strip_duplicate_non_repeatable_fields:
        active_categories.add("removed_non_repeatable_duplicate")
    if ensure_specs:
        active_categories.add("added_field")
    if add_default_245_effective:
        active_categories.update(("added_default_245", "added_245_a_to_existing_245"))
    else:
        active_categories.add("diverted_for_review")
    if args.fix_misaligned_008:
        active_categories.add("fixed_misaligned_008")
    if args.fix_008_length:
        active_categories.update(("fixed_008_length", "truncated_008"))
    if args.check_dangling_880_links:
        active_categories.add("dangling_880_link")
    if args.check_008_language:
        active_categories.add("invalid_008_language_code")
    if args.check_041_language:
        active_categories.add("invalid_041_language_code")
    if args.check_041_area_code:
        active_categories.add("area_code_in_041")
    if args.fix_language_code_case:
        active_categories.add("fixed_language_code_case")
    if args.split_041_language_codes:
        active_categories.add("split_041_language_codes")
    if args.check_isbn_issn_checksum:
        active_categories.add("invalid_isbn_issn_checksum")
    if args.fix_invalid_tags:
        active_categories.add("invalid_tag")
    if args.check_non_standard_fields:
        active_categories.add(NON_STANDARD_FIELD_CATEGORY)
    if unmapped_tally is not None:
        active_categories.add(UNMAPPED_FIELD_CATEGORY)

    active_categories -= inactive_categories(switch_values(args), "bib")
    resolved_full_categories = _ALWAYS_FULL_CATEGORIES | set(args.log_full)

    # Not-fixable/not-fixed-in-this-run issues first (still need your
    # attention in the output), fixed ones last; within each, grouped
    # by category with a header and count, so e.g. all 375 missing-008
    # findings sit together instead of scattered by record order.
    log_path = (
        _timestamped_log_path(args.log, run_ts) if args.log
        else _default_log_path(args.run_dir, out_path, run_ts)
    )
    _write_run_timing_header(
        log_path, run_started, datetime.now(timezone.utc),
        args.input, out_path,
        error_path if os.path.exists(error_path) else None,
        source_count=n_total,
        repaired_count=n_total - n_unfixable - n_diverted_review - n_deleted - n_authority,
        problem_count=n_unfixable,
        review_path=review_path if os.path.exists(review_path) else None,
        review_count=n_diverted_review,
        deleted_path=deleted_path if n_deleted else None, deleted_count=n_deleted,
        extra_lines=describe_switches(parser, args, "bib"),
    )
    n_default_008 = sum(1 for e in log_entries if e.category == "added_default_008")
    separate_file_notes = {}
    count_lines = {}
    if unmapped_tally is not None and unmapped_tally.instances:
        count_lines[UNMAPPED_FIELD_CATEGORY], separate_file_notes[UNMAPPED_FIELD_CATEGORY] = (
            unmapped_tally.summary()
        )
        log_entries.append(LogEntry(
            UNMAPPED_FIELD_CATEGORY, False,
            datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), 0, "", "see summary",
        ))
    if sirsi_002 is not None and sirsi_002.records:
        count_lines[SIRSI_002_CATEGORY], separate_file_notes[SIRSI_002_CATEGORY] = (
            sirsi_002.summary()
        )
        log_entries.append(LogEntry(
            SIRSI_002_CATEGORY, True,
            datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), 0, "", "see summary",
        ))
    if sirsi_dups is not None:
        n_carrier_ids, n_carrier_recs, carrier_ids = sirsi_dups.carrier_summary()
        if n_carrier_ids:
            shown = ", ".join(carrier_ids[:CARRIER_ID_LIST_LIMIT])
            rest = n_carrier_ids - CARRIER_ID_LIST_LIMIT
            count_lines[CARRIER_CATEGORY] = (
                f"{n_carrier_ids:,} identifier(s) on {n_carrier_recs:,} record(s)")
            separate_file_notes[CARRIER_CATEGORY] = (
                "\t" + shown + (f" and {rest:,} others" if rest > 0 else ""))
            log_entries.append(LogEntry(
                CARRIER_CATEGORY, False,
                datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), 0, "", "see summary",
            ))
    if n_default_008:
        separate_file_notes["added_default_008"] = (
            f"{n_default_008} records were missing the required 008. "
            f"This was added: {DEFAULT_008_CONTENT!r} (with --add-008-date-from-773, the date "
            "is taken from the 773 $d where there is exactly one year). "
            "A complete list of impacted records is available upon request."
        )
    removed_9 = [e.detail for e in log_entries if e.category == "removed_nonuuid_subfield_9"]
    if removed_9:
        removed_9_path = os.path.splitext(log_path)[0] + "_removed_nonuuid_subfield_9.txt"
        separate_file_notes["removed_nonuuid_subfield_9"] = (
            f"{len(removed_9):,} $9 subfield(s) holding something other than a UUID were removed: "
            f"{summarize_removed_subfield_9(removed_9)}. FOLIO maps $9 in these fields to an "
            "authority id, which must be a UUID: on authority-linkable fields its Data Import "
            "drops the value anyway, and on the others (e.g. 246) it rejects the whole record. "
            "A $9 holding a UUID is kept. Every removed value is listed in "
            f"{os.path.basename(removed_9_path)}."
        )
    write_log(
        log_path, log_entries, active_categories=active_categories,
        full_categories=resolved_full_categories,
        include_zero=args.log_zero,
        list_clean_checks=args.log_clean_checks,
        separate_file_notes=separate_file_notes,
        count_lines=count_lines,
        count_notes=(
            {"deleted_record": f"all REMOVED from the repaired file; copied unchanged to "
                               f"{os.path.basename(deleted_path)}"}
            if n_deleted else None
        ),
    )
    if n_default_008:
        detail_path = os.path.splitext(log_path)[0] + "_added_default_008.txt"
        if write_category_detail_file(detail_path, log_entries, "added_default_008"):
            print(f"added_default_008 record list written to {detail_path}", file=sys.stderr)
    if removed_9 and write_category_detail_file(
            removed_9_path, log_entries, "removed_nonuuid_subfield_9"):
        print(f"removed_nonuuid_subfield_9 list written to {removed_9_path}", file=sys.stderr)
    if args.pdf_log:
        write_pdf_log_safe(log_path)
    if non_standard_tally is not None:
        supplement_path = os.path.splitext(log_path)[0] + "_non_standard_fields.txt"
        if write_non_standard_supplement(supplement_path, non_standard_tally):
            print(
                f"all non-standard field occurrences written to {supplement_path}",
                file=sys.stderr,
            )
            if args.pdf_log:
                write_pdf_supplement_safe(supplement_path)
        non_standard_tally.close()
    n_log_lines = len(log_entries)
    # Based on which section an entry actually lands in, not the raw
    # `fixed` flag -- INFORMATIONAL can now include detect-only findings
    # (e.g. invalid_indicator_value) logged with fixed=False for correct
    # section placement, which would otherwise inflate this "not fixed"
    # count. UNFIXABLE counts as not fixed too -- it's the same "still
    # needs a human" idea, just urgent enough to also be diverted out of
    # the main output.
    n_not_fixed = sum(
        1 for e in log_entries if _section_for(e)[1] in ("NOT FIXED", "UNFIXABLE")
    )
    n_info_only = sum(
        1 for e in log_entries
        if e.category in (NON_STANDARD_FIELD_CATEGORY, UNMAPPED_FIELD_CATEGORY)
    )
    n_fixed = n_log_lines - n_not_fixed - n_info_only
    print(
        "log (findings only; --log-clean-checks lists the clean ones; "
        f"--log-zero for all headers) written to {log_path} "
        f"({n_log_lines} record-level finding(s): {n_not_fixed} not fixed, "
        f"{n_fixed} fixed"
        + (f", {n_info_only} information only" if n_info_only else "")
        + ")",
        file=sys.stderr,
    )

    elapsed = time.perf_counter() - start_time
    n_clean = n_total - n_unfixable - n_diverted_review - n_deleted - n_authority
    print(f"Wrote {n_clean}/{n_total} record(s) to {out_path} in {elapsed:.2f}s")
    if n_deleted:
        list_path = write_deleted_list(deleted_path, args.run_dir)
        print(
            f"{n_deleted} deleted record(s) (LDR/05 = 'd') removed from {out_path}; "
            f"copied unchanged to {deleted_path}; list (001, 245) in {list_path}",
            file=sys.stderr,
        )
    if n_authority:
        print(
            f"{n_authority} authority record(s) (leader/06 z) set aside, byte-for-byte unchanged, "
            f"in {authority_path} instead of {out_path}; authority records are not handled yet.",
            file=sys.stderr,
        )
    if sample_problems_path:
        print(f"{n_sampled} problem record(s) sampled to {sample_problems_path}")
    if n_diverted_review:
        print(
            f"{n_diverted_review} record(s) diverted, byte-for-byte unchanged, to "
            f"{review_path} instead of {out_path} for manual review (see --log).",
            file=sys.stderr,
        )
    if n_unfixable:
        print(
            f"{n_unfixable} record(s) could not be auto-repaired at all -- written, "
            f"byte-for-byte unchanged, to {error_path} instead of {out_path} (see "
            "stderr above for why each one); supply overrides via --overrides and "
            "re-run to fix them too.",
            file=sys.stderr,
        )
    if n_unfixable or n_diverted_review:
        return 1
    return 0
