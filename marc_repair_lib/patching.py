"""Content patching for marc_repair: add or fix required fields, dedupe, recode,
and the non-standard-field tally. Imports the modules before it."""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
import unicodedata
from collections.abc import Mapping
from array import array
from collections import Counter
from dataclasses import replace
from difflib import SequenceMatcher
from typing import Iterator

from .common import (
    record_label,
    subfield_content_kind,
    CONTROL_TAG_LIMIT,
    FIELDTERM,
    Field_,
    LogEntry,
    join_004,
    ParsedRecord,
    SUBFIELD,
)
from .qa import (
    VALID_SUBFIELD_CODE_CHARS,
    record_identifier,
    sirsi_id_from_035,
)
from .core import (
    assemble_marc,
    read_intact_record,
)
from .marc8 import (
    UNICODE_ENCODING_BYTE,
)


# ---------------------------------------------------------------------------
# Content patching: add a required field where it's missing
# ---------------------------------------------------------------------------

def ensure_field(
    parsed: ParsedRecord,
    tag: str,
    indicators: str | None,
    subfields_or_content: list[tuple[str, str]] | str,
) -> bool:
    """Insert a new field into `parsed` if `tag` isn't already present,
    keeping fields in the conventional ascending-tag order. Returns True if a
    field was added, False if `tag` was already there (left untouched).

    For a control field (tag < "010", e.g. 008 -- no indicators/subfields),
    pass `indicators=None` and `subfields_or_content` as the raw content
    string. For a data field, pass a 2-char `indicators` string and
    `subfields_or_content` as a list of (code, data) tuples.
    """
    if any(f.tag == tag for f in parsed.fields):
        return False
    insert_at = len(parsed.fields)
    for i, f in enumerate(parsed.fields):
        # a non-numeric tag (not yet fixed, e.g. --no-fix-invalid-tags was
        # passed) has no defined position in tag order -- treat it as
        # sorting after every real tag rather than crashing on int()
        existing = int(f.tag) if f.tag.isdigit() else 1000
        if existing > int(tag):
            insert_at = i
            break
    if indicators is None:
        new_field = Field_(tag, None, None, content=subfields_or_content)
    else:
        new_field = Field_(tag, indicators, list(subfields_or_content))
    parsed.fields.insert(insert_at, new_field)
    return True


#: Placeholder 008 content for records missing one entirely, matching a
#: widely-used site cleanup script's own blanket default byte-for-byte.
#: This is a real trade-off, not a correction: 008 is material-type- and
#: date-specific, so this placeholder (single known date 1978-06-15,
#: unknown publication date/place, language eng, "d"/serial-ish trailing
#: byte) will be wrong for most records it's applied to -- it exists so a
#: record has *a* syntactically valid 008 (many downstream systems choke
#: on a record with none at all) rather than none whatsoever, not because
#: it's the correct value. See `add_default_008`.
DEFAULT_008_CONTENT = "780615s19uu    xx a                    d"


def add_default_008(parsed: ParsedRecord) -> list[str]:
    """Insert `DEFAULT_008_CONTENT` for a record with no 008 field at all.
    No-op if 008 is already present (e.g. supplied correctly via
    --ensure-field, which runs before this). Logged (category
    "added_default_008") since the inserted value is a placeholder, not a
    real one. Unconditional -- every MARC21 record must have an 008, so
    unlike most of this tool's other placeholder insertions there's no
    --no- flag to leave one out; supply a real value per-record instead
    via --ensure-field, which always takes priority over this default."""
    if ensure_field(parsed, "008", None, DEFAULT_008_CONTENT):
        return [f"added default 008 (was missing): {DEFAULT_008_CONTENT!r}"]
    return []


_SIRSI_LABEL_914 = re.compile(r"\(?\s*sirsi\s*\)?", re.IGNORECASE)
_OCLC_035 = re.compile(r"^\(\s*ocolc\s*\)\s*(o(?:cm|cn|n)?\s*\d+|\d+)\s*$", re.IGNORECASE)
_PAREN_LABEL = re.compile(r"[()]")


def _subfield_values(parsed: ParsedRecord, tag: str, code: str) -> list[str]:
    return [
        data for f in parsed.fields
        if f.tag == tag and f.subfields is not None
        for c, data in f.subfields if c == code
    ]


def _id_from_914(parsed: ParsedRecord) -> tuple[str, str] | None:
    """Fallback 1: the first 914 $a with data once the 'Sirsi' label and all
    spaces are removed (same cleanup as the 035 path). (identifier, raw)."""
    for data in _subfield_values(parsed, "914", "a"):
        ident = "".join(_SIRSI_LABEL_914.sub("", data).split())
        if ident:
            return ident, data
    return None


def _id_from_other_035(parsed: ParsedRecord) -> tuple[str, str, str] | None:
    """Fallback 2: an OCLC number from an 035 $a ('(OCoLC)ocm12345' ->
    'ocm12345', prefix kept), else the first other 035 $a with its
    '(Source)' parentheses dropped but the source name kept, so it cannot
    collide with a bare Sirsi id ('(DLC)2001012345' -> 'DLC2001012345').
    (identifier, raw, kind) with kind 'OCLC number' or 'other 035 $a'."""
    values = _subfield_values(parsed, "035", "a")
    for data in values:
        m = _OCLC_035.match(data.strip())
        if m:
            return "".join(m.group(1).split()), data, "OCLC number"
    for data in values:
        ident = "".join(_PAREN_LABEL.sub("", data).split())
        if ident:
            return ident, data, "other 035 $a"
    return None


def _synthetic_id(parsed: ParsedRecord) -> str:
    """Last resort: 'sirsi-' + the first 12 hex digits of a SHA-1 over the
    normalized 245 $a$b, first 1XX, 250 $a, 260/264 $b$c and 300 $a. A record
    with none of those hashes everything except 001 and the 9XX fields.
    Deterministic: the same record data always yields the same 001."""
    def norm(text: str) -> str:
        text = unicodedata.normalize("NFKD", text).lower()
        return "".join(ch for ch in text if ch.isalnum())

    wanted = (("245", "ab"), ("250", "a"), ("260", "bc"), ("264", "bc"), ("300", "a"))
    parts: list[str] = []
    first_1xx = next((f for f in parsed.fields if f.tag.startswith("1")
                      and f.subfields is not None), None)
    if first_1xx is not None:
        parts.append("1xx:" + norm("".join(d for _, d in first_1xx.subfields)))
    for tag, codes in wanted:
        for f in parsed.fields:
            if f.tag == tag and f.subfields is not None:
                parts.append(tag + ":" + norm("".join(d for c, d in f.subfields if c in codes)))
    if not any(p.split(":", 1)[1] for p in parts):
        parts = []
        for f in parsed.fields:
            if f.tag == "001" or f.tag.startswith("9"):
                continue
            body = (f.content if f.subfields is None
                    else "".join(f"{c}{d}" for c, d in f.subfields))
            parts.append(f"{f.tag}:{f.indicators or ''}:{norm(body or '')}")
    digest = hashlib.sha1("\n".join(parts).encode("utf-8")).hexdigest()
    return "sirsi-" + digest[:12]


def add_001_from_sirsi_035(parsed: ParsedRecord) -> list[str]:
    """--source-system sirsi: a record with no 001 (or a blank one) gets one,
    from the first of these that yields a value (the detail line says which):
      1. its first 035 $a containing 'Sirsi' in any casing, label and all
         spaces removed ('(Sirsi) a445304' -> 'a445304');
      2. its first 914 $a, same cleanup;
      3. an OCLC number in an 035 $a, else the first other 035 $a (see
         `_id_from_other_035`);
      4. a deterministic 'sirsi-<hash>' built from the record's own data
         (see `_synthetic_id`).
    The source field itself is left as it was. No-op if a non-blank 001
    exists, so the record is never UNFIXABLE for a missing Sirsi identifier.
    All four are logged as "added_001_from_sirsi_035"."""
    existing = next((f for f in parsed.fields if f.tag == "001"), None)
    if existing is not None and (existing.content or "").strip():
        return []
    found = sirsi_id_from_035(parsed)
    if found is not None:
        ident, source, others = found
        detail = f"001 set to {ident!r} from 035 $a"
        if others:
            detail += f" (first of {others + 1} Sirsi 035 $a values; the others were ignored)"
    elif (from_914 := _id_from_914(parsed)) is not None:
        ident, source = from_914
        detail = f"001 set to {ident!r} from 914 $a (fallback 1: no Sirsi 035 $a)"
    elif (from_035 := _id_from_other_035(parsed)) is not None:
        ident, source, kind = from_035
        detail = (f"001 set to {ident!r} from 035 $a (fallback 2: {kind}; no Sirsi "
                  f"035 $a or 914 $a; check it is unique)")
    else:
        ident = _synthetic_id(parsed)
        detail = (f"001 set to {ident!r}, a hash of the record's own data (fallback 3: "
                  f"no Sirsi 035 $a, 914 $a or other 035 $a)")
    if existing is not None:
        existing.content = ident
    else:
        ensure_field(parsed, "001", None, ident)
    return [detail]


#: --source-system sirsi: a Sierra-style 001 (b, c, i, o or v plus exactly 8
#: digits). The transform/load drops the last digit of such an id, so the
#: 002 carries it without the letter.
_SIRSI_PREFIXED_001 = re.compile(r"^[bciov](\d{8})$", re.IGNORECASE)

#: Category for `Sirsi002Tally`'s one summary entry.
SIRSI_002_CATEGORY = "added_002_from_001"

#: At most this many changed record ids are listed in the log; the rest are
#: summarised as "and N others".
SIRSI_002_ID_LIST_LIMIT = 25


def sirsi_002_value(id_001: str) -> str:
    """The 002 for an 001: 'o12345678' -> '12345678'; anything else unchanged."""
    m = _SIRSI_PREFIXED_001.match(id_001)
    return m.group(1) if m else id_001


class Sirsi002Tally:
    """--source-system sirsi: give every record a 002 copied from its 001
    (letter stripped from a b/c/i/o/v + 8 digits id) and drop any 002 it
    already had. Counts every record; remembers the ids of those actually
    changed (002 differs from the 001, or replaced a different existing 002)."""

    def __init__(self) -> None:
        self.records = 0
        self.changed: list[str] = []

    def apply(self, parsed: ParsedRecord) -> list[str]:
        """Rewrite the record's 002. Returns one detail per discarded existing
        002 whose value differs from the new one (that is data loss)."""
        f001 = next((f for f in parsed.fields if f.tag == "001"), None)
        if f001 is None or not (f001.content or "").strip():
            return []
        id_001 = f001.content.strip()
        new = sirsi_002_value(id_001)
        old = [f for f in parsed.fields if f.tag == "002"]
        parsed.fields = [f for f in parsed.fields if f.tag != "002"]
        ensure_field(parsed, "002", None, new)
        self.records += 1
        lost = []
        for f in old:
            text = f.content if f.is_control() else "".join(
                f"${c}{v}" for c, v in f.subfields)
            if (text or "").strip() != new:
                lost.append(f"existing 002 {text!r} removed; 002 is now {new!r}")
        if new != id_001 or lost:
            self.changed.append(id_001)
        return lost

    def summary(self) -> tuple[str, str]:
        """(count line, body text) for the log section."""
        n = len(self.changed)
        count = f"{self.records:,} record(s)"
        lines = [f"\t{n:,} record(s) actually changed (letter stripped from the 001, or a "
                 "different existing 002 replaced)"]
        if n:
            shown = ", ".join(self.changed[:SIRSI_002_ID_LIST_LIMIT])
            rest = n - SIRSI_002_ID_LIST_LIMIT
            lines.append("\t" + shown + (f" and {rest:,} others" if rest > 0 else ""))
        return count, "\n".join(lines)


_YEAR_773D = re.compile(r"(?<!\d)(1[5-9]\d\d|20[0-2]\d)(?!\d)")


def derive_008_date_from_773(parsed: ParsedRecord) -> list[str]:
    """For a record with no 008, build one from `DEFAULT_008_CONTENT` with
    the date filled in from the 773 $d (the host item's date, e.g. a
    newspaper issue date for a clipping/article record): Date Type `s`,
    Date 1 = the year, Date 2 blank. Everything else stays the placeholder.

    Deliberately conservative: only when every 773 $d in the record yields
    exactly ONE distinct four-digit year (1500-2029). No 773 $d, no year,
    or more than one distinct year (a range, or conflicting hosts) leaves
    the record alone so `add_default_008` supplies the plain placeholder.
    No-op if an 008 is already present. Must run before `add_default_008`.
    Off by default (--add-008-date-from-773) -- see the `_s` registry entry."""
    if any(f.tag == "008" for f in parsed.fields):
        return []
    texts = [
        value
        for f in parsed.fields
        if not f.is_control() and f.tag == "773"
        for code, value in f.subfields
        if code == "d"
    ]
    years = {y for t in texts for y in _YEAR_773D.findall(t)}
    if len(years) != 1:
        return []
    year = years.pop()
    content = DEFAULT_008_CONTENT[:6] + "s" + year + "    " + DEFAULT_008_CONTENT[15:]
    if not ensure_field(parsed, "008", None, content):
        return []
    return [f"added 008 with date {year} taken from 773 $d {texts[0]!r}: {content!r}"]


#: MARC21's Holdings format 008 is a different, shorter fixed field
#: than the bibliographic/authority 008 (32 bytes, not 40 --
#: https://www.loc.gov/marc/holdings/hd008.html; confirmed against real
#: data, where every 008 in a real Bucknell holdings export is exactly
#: 32 bytes). See `fix_008_length`'s `expected_len` for the structural
#: (pad/truncate) side of this; this constant is only the content used
#: when a holdings record has no 008 at all.
HOLDINGS_008_LENGTH = 32


#: Placeholder 008 content for a holdings record missing one entirely.
#: Unlike DEFAULT_008_CONTENT (bibliographic 008, matching a widely-used
#: site cleanup script's own blanket default byte-for-byte), no
#: equivalent holdings-specific default is available -- the 008's
#: content (receipt/acquisition status, expected frequency, completeness,
#: retention policy, etc.) is genuinely institution- and
#: collection-specific, so inventing plausible-looking values for
#: positions this tool can't actually determine would be exactly the
#: kind of silent guess this tool avoids everywhere else. This is a
#: fully blank placeholder instead -- syntactically valid (right length,
#: which is what a strict importer like FOLIO actually enforces) but
#: informationally empty -- logged the same way as the bibliographic
#: placeholder (see `add_default_holdings_008`) so every occurrence is
#: easy to find and review.
DEFAULT_HOLDINGS_008_CONTENT = " " * HOLDINGS_008_LENGTH


#: Placeholder content for an 852 (Location) with no usable location in
#: $a, $b, or $c at all -- see `fix_missing_852_location`. Unlike
#: `add_missing_852c` below (which only ever adds $c, and can be
#: disabled via --no-fix-missing-852c), this always runs, no opt-out
#: flag, and is logged under FIXED/REQUIRES ATTENTION rather than
#: INFORMATIONAL -- a record with no usable location anywhere is a
#: bigger problem than one merely missing a shelving detail.
DEFAULT_852_LOCATION_CONTENT = "Migration"


#: Placeholder content for a missing 852 (Location) $c (shelving
#: location) -- see `add_missing_852c`. Like the 008/245 placeholders
#: above, this deliberately flags itself as inserted rather than
#: guessing a real shelving location, which this tool has no way to
#: know.
DEFAULT_852_C_CONTENT = "Migration"


#: OCLC control-number prefixes ("on"/"ocn"/"ocm" + digits, e.g.
#: "ocm12345678") -- a holdings record's 004 (the linked bib record's
#: control number) starting with one of these means the record came
#: from OCLC WMS, the one common convention where 852's location lives
#: in $c instead of $b (see `_is_wms_holdings_record`,
#: `fix_missing_852_location`).
_WMS_004_PREFIXES = ("on", "ocn", "ocm")


def _is_wms_holdings_record(parsed: ParsedRecord) -> bool:
    """True if this holdings record's 004 starts with a WMS/OCLC
    control-number prefix (see `_WMS_004_PREFIXES`)."""
    return any(
        f.tag == "004" and f.is_control() and f.content
        and f.content.lower().startswith(_WMS_004_PREFIXES)
        for f in parsed.fields
    )


def fix_missing_852_location(parsed: ParsedRecord) -> list[str]:
    """Ensure every 852 (Location) field has a usable location in $b
    (sublocation) or $c (shelving location) -- the only two subfields
    FOLIO's holdings mapping reads, so an 852 with just $a (even a good
    one) will not load and gets a placeholder too, $a left as it is
    (user, 2026-12-30: do whatever it takes to load, change as little as
    possible). Which of $b/$c actually
    carries the location code is source-system-dependent, not
    standardized: Alma and Sierra/Millennium primarily use $b (library/
    location code) with $c as secondary context; Koha, FOLIO, and
    Symphony/Horizon primarily use $c (shelving location/collection
    code) with $b as secondary context; OCLC WMS uses $c only, never
    $b. Real production data confirms $a itself is essentially unused:
    one entire 71.6MB export had $b carrying the location on nearly
    every record instead.

    Only when NEITHER $b nor $c has usable (non-empty, non-punctuation-
    only -- see `_is_punctuation_only`, the same "no real content" rule
    `strip_missing_required_a` uses for bib heading fields' $a) content
    does this insert a placeholder -- never into $a, since none of the
    systems above treat it as the live location subfield. The target is
    $c for a record `_is_wms_holdings_record` identifies as WMS-sourced
    (matching that system's own convention exactly), $b otherwise (the
    subfield every *other* listed system above treats as location-
    bearing, primary or secondary) -- so the placeholder always matches
    the convention the rest of a given file already uses rather than
    introducing a subfield code that convention never touches.
    Always runs (no opt-out flag, unlike --no-fix-missing-852c): a location
    this tool can't find in any of $a/$b/$c is missing, not just
    missing a shelving detail. Logged (category
    "added_missing_852_location") every time it runs, since it's adding
    content -- not just correcting structure -- and a placeholder
    rather than a value recovered from the record's own data. A
    punctuation-only target subfield is replaced in place (keeping its
    position); a missing one is prepended. No-op for an 852 that
    already has a usable $a, $b, or $c.
    """
    target_code = "c" if _is_wms_holdings_record(parsed) else "b"
    details = []
    f852s = [f for f in parsed.fields if f.tag == "852" and not f.is_control()]
    if not f852s:
        # no 852 at all: the record would not load -- build one
        if ensure_field(parsed, "852", "  ", [(target_code, DEFAULT_852_LOCATION_CONTENT)]):
            details.append(
                f"record had no 852 at all; added one with ${target_code}: "
                f"{DEFAULT_852_LOCATION_CONTENT!r}"
            )
        return details
    if len(f852s) > 1 and not any(
        code == "b" or (code == "c" and data.strip() and not _is_punctuation_only(data))
        for f in f852s for code, data in f.subfields
    ):
        # several 852s and none has a $b/$c -- the only subfields the FOLIO
        # holdings mapping reads as the location, so $a alone would not load
        # and the split would drop every 852.
        a_bearing = [
            f for f in f852s
            if any(code == "a" and data.strip() and not _is_punctuation_only(data)
                   for code, data in f.subfields)
        ]
        if a_bearing:
            # the $a-only 852s are the real holdings: give each a $b/$c
            # placeholder (the note-only ones fold into them at split time)
            for f in a_bearing:
                f.subfields = [(target_code, DEFAULT_852_LOCATION_CONTENT)] + list(f.subfields)
                details.append(
                    f"added missing 852 ${target_code}: {DEFAULT_852_LOCATION_CONTENT!r} "
                    "(only $a present; FOLIO reads the location from $b/$c)"
                )
            return details
        # all note-only: leave them untouched -- placeholders on each would
        # split into N copies. Insert ONE new 852 ahead of the first; the
        # split folds the notes in.
        first = next(i for i, f in enumerate(parsed.fields) if f.tag == "852")
        parsed.fields.insert(
            first, Field_("852", "  ", [(target_code, DEFAULT_852_LOCATION_CONTENT)])
        )
        details.append(
            f"record had {len(f852s)} 852s and none with a location; added one new 852 "
            f"with ${target_code}: {DEFAULT_852_LOCATION_CONTENT!r} for the existing "
            "852s' notes to be merged into"
        )
        return details
    for f in f852s:
        if any(
            code in ("b", "c") and data and not _is_punctuation_only(data)
            for code, data in f.subfields
        ):
            continue
        if any(
            g is not f and any(
                code in ("b", "c") and data and not _is_punctuation_only(data)
                for code, data in g.subfields
            )
            for g in f852s
        ):
            # another 852 on this record carries the real location --
            # never invent a placeholder for this one (it is a note-only
            # 852; `split_holdings_multiple_852` folds its notes into the
            # real one).
            continue
        if any(code == target_code for code, _ in f.subfields):
            f.subfields = [
                (code, DEFAULT_852_LOCATION_CONTENT) if code == target_code else (code, data)
                for code, data in f.subfields
            ]
            details.append(
                f"replaced empty/punctuation-only 852 ${target_code} with: "
                f"{DEFAULT_852_LOCATION_CONTENT!r}"
            )
        else:
            f.subfields = [(target_code, DEFAULT_852_LOCATION_CONTENT)] + list(f.subfields)
            details.append(
                f"added missing 852 ${target_code}: {DEFAULT_852_LOCATION_CONTENT!r}"
            )
    return details


def fix_852_call_number(
    parsed: ParsedRecord, remove_bad: bool = True,
) -> tuple[list[str], list[str]]:
    """Handle 852 (Location)'s $h (Classification part -- the call
    number) two different ways depending on what's actually wrong,
    returning (removed_details, missing_details) for the caller to log
    under two different categories:

      * $h present but unusable (empty or nothing but punctuation --
        see `_is_punctuation_only`) is a genuinely bad subfield, so it
        alone is removed -- same "remove just the bad part, leave the
        rest of the field alone" treatment `strip_invalid_subfield_codes`
        gives an invalid subfield code -- and returned in
        `removed_details` (category "removed_bad_call_number", FIXED/
        REQUIRES ATTENTION: real data was discarded).
      * $h missing entirely isn't something to fix at all -- there's no
        bad subfield to remove, just nothing there -- so the field is
        left completely untouched (not even its other subfields), and
        returned in `missing_details` instead (category
        "missing_call_number", INFORMATIONAL; header+count only --
        INFORMATIONAL categories are never listed in full).

    No-op (in both lists) for an 852 that already has a usable $h.
    """
    removed_details = []
    missing_details = []
    for f in parsed.fields:
        if f.tag != "852" or f.is_control():
            continue
        h_subfields = [(code, data) for code, data in f.subfields if code == "h"]
        if any(data and not _is_punctuation_only(data) for _, data in h_subfields):
            continue
        if not h_subfields:
            body = "".join(f"${code}{data}" for code, data in f.subfields)
            missing_details.append(f"={f.tag}  {f.indicators}{body} has no $h subfield")
            continue
        if not remove_bad:
            continue
        f.subfields = [(code, data) for code, data in f.subfields if code != "h"]
        removed = "".join(f"${code}{data}" for code, data in h_subfields)
        preview = h_subfields[0][1][:10]
        removed_details.append(
            f"={f.tag} $h{preview} -- removed unusable $h subfield(s) "
            f"{removed!r} (empty or punctuation-only; rest of the field "
            "left as-is)"
        )
    return removed_details, missing_details


#: Matches a $b (Sublocation) subfield's content that looks like an LC
#: cutter number/call-number fragment rather than a real location code
#: -- either the standard cutter-number shape (optional leading period,
#: one uppercase letter, then a digit -- e.g. ".K487", "A96 1983") or a
#: bare classification-style token with no spaces (e.g. "KGL104"). Real
#: location codes in production data are textual department/collection
#: abbreviations (e.g. "OFC Main", "B.REF", "LAW REF") that never take
#: this shape -- see `_is_852_b_non_location`.
_852_CUTTER_OR_CLASS_PATTERN = re.compile(r"^\.?[A-Z]\d|^[A-Z]{1,4}\d+(\.\d+)?$")


def _is_852_b_non_location(data: str) -> bool:
    """True if a $b (Sublocation) subfield's own content looks like
    something OTHER than a location code: empty/punctuation-only (see
    `_is_punctuation_only`), or matching `_852_CUTTER_OR_CLASS_PATTERN`.
    Used only to pick which of an 852's multiple $b's to discard when
    neither one's position (before/after $h) already settles it -- see
    `fix_852_multiple_b`.
    """
    return not data or _is_punctuation_only(data) or bool(
        _852_CUTTER_OR_CLASS_PATTERN.match(data)
    )


def fix_852_multiple_b(
    parsed: ParsedRecord, recode: bool = True, remove: bool = True,
) -> tuple[list[str], list[str]]:
    """Fix an 852 (Location) field with more than one $b (Sublocation)
    subfield -- $b isn't meant to repeat, so this is always some kind
    of miscoding. Four cases, tried in order:

      1. All of the $b's have the exact same content (e.g.
         `$bOFC Main$bOFC Main...`) -- a plain duplicate, not two
         competing candidates, so this is the one case where there's no
         real ambiguity at all: every extra copy is removed, keeping
         just the first.
      2. Exactly two *distinct* $b's, $h is present, one $b comes
         before $h (the real sublocation) and the other comes after
         it, and there's no $i (Item part) already -- the second $b is
         actually the cutter number/date/copy note that goes with $h's
         classification, just miscoded, e.g.
         `$bOFC Main$hZ678.9 A2$bA96 1983` -- recoded to $i instead of
         removed, since it's real, recoverable data (a real, common
         defect: 63 of 114 852s with multiple $b in one 79,853-record
         export had exactly this shape; none of them were also
         case 1's plain-duplicate shape, so recoding never risks
         turning a duplicated location into a fake item part).
      3. Otherwise, if exactly one of the remaining distinct $b's looks
         like something other than a location code (see
         `_is_852_b_non_location`) -- e.g. the trailing `.K487` in
         `$bOFC PER$hMicrofilm:$i1981-1982$zQA76.5$b.K487` -- that one
         specifically is removed, keeping the real location.
      4. Otherwise -- every $b looks equally location-like (e.g.
         `$bLAW$bLAW REF...`) or none does -- there's no principled way
         to pick a winner, so the LAST $b is removed as an arbitrary
         fallback; no worse than leaving an 852 with two, and flagged
         for a human either way.

    Returns (recoded_details, removed_details) for the caller to log
    under two different categories: case 2 (the only one that recodes
    rather than discards) goes in `recoded_details` (category
    "recoded_852_b_to_i"); cases 1, 3, and 4 (all removals, just for
    different reasons) go in `removed_details` (category
    "removed_extra_852_b") -- both FIXED/REQUIRES ATTENTION: real data
    was reinterpreted or discarded either way, worth a second look. The
    detail string itself says which of the four actually happened
    (case 1 is worded distinctly from case 4: "duplicate" rather than
    "no way to tell", since case 1 is actually certain, not a guess).
    No-op (in both lists) for an 852 with at most one $b.
    """
    recoded_details = []
    removed_details = []
    for f in parsed.fields:
        if f.tag != "852" or f.is_control():
            continue
        codes = [code for code, _ in f.subfields]
        if codes.count("b") <= 1:
            continue
        body = "".join(f"${code}{data}" for code, data in f.subfields)
        b_indices = [idx for idx, (code, _) in enumerate(f.subfields) if code == "b"]
        b_values = {f.subfields[idx][1] for idx in b_indices}
        if len(b_values) == 1:
            if not remove:
                continue
            dup_value = next(iter(b_values))
            keep_first = b_indices[0]
            f.subfields = [
                sf for idx, sf in enumerate(f.subfields)
                if idx == keep_first or idx not in b_indices
            ]
            removed_details.append(
                f"removed duplicate 852 $b {dup_value!r} from "
                f"={f.tag}  {f.indicators}{body} "
                "(identical to another $b already in this field)"
            )
            continue
        h_idx = codes.index("h") if "h" in codes else -1
        b_before_h = h_idx >= 0 and codes[:h_idx].count("b")
        b_after_h = h_idx >= 0 and codes[h_idx + 1:].count("b")
        if (
            codes.count("b") == 2 and "i" not in codes
            and b_before_h == 1 and b_after_h == 1
        ):
            if not recode:
                continue
            seen_h = False
            renamed_value = None
            new_subfields = []
            for code, data in f.subfields:
                if code == "h":
                    seen_h = True
                    new_subfields.append((code, data))
                elif code == "b" and seen_h:
                    renamed_value = data
                    new_subfields.append(("i", data))
                else:
                    new_subfields.append((code, data))
            f.subfields = new_subfields
            recoded_details.append(
                f"recoded 852 $b {renamed_value!r} (after $h, no existing $i) as $i"
            )
            continue
        if not remove:
            continue
        non_location = [idx for idx in b_indices if _is_852_b_non_location(f.subfields[idx][1])]
        if len(non_location) == 1:
            drop_idx = non_location[0]
            reason = "doesn't look like a location code"
        else:
            drop_idx = b_indices[-1]
            reason = "no way to tell which $b is the real location; removed the last one"
        dropped_value = f.subfields[drop_idx][1]
        f.subfields = [sf for idx, sf in enumerate(f.subfields) if idx != drop_idx]
        removed_details.append(
            f"removed extra 852 $b {dropped_value!r} from ={f.tag}  {f.indicators}{body} "
            f"({reason})"
        )
    return recoded_details, removed_details


def split_holdings_multiple_852(
    parsed: ParsedRecord,
) -> tuple[list[ParsedRecord], list[str], list[str]]:
    """Split a holdings record with more than one 852 (Location) field
    into one record per 852 -- FOLIO (like every other holdings-
    consuming ILS) expects a single location per holdings record, so
    a source record that packs several 852s together (flagged NOT
    FIXED as "holdings_multiple_852" -- see `repair_holdings_records`)
    isn't representable as one record at all; this is what actually
    resolves it, by producing several.

    An 852 with neither a $b (Sublocation) nor a usable $c (shelving
    location) has no location to split out in the first place --
    rather than duplicating it into a copy of its own, it's dropped
    entirely and returned in the second list (category
    "incomplete_852", NOT FIXED: there's no data here to fix, just a
    location this tool can't use). A $c-only 852 (OCLC WMS, Koha,
    FOLIO and Symphony carry the location there, never in $b) is
    kept and split out like any other.

    Every other field is duplicated into every copy verbatim, and
    each copy keeps exactly one of the record's remaining ($b-bearing)
    852s, in its original relative position. This deliberately does
    NOT try to figure out which 853-868/856/etc. field belongs with
    which 852 -- some source systems link that via 852 $8, others
    don't consistently -- so those fields end up duplicated across
    every copy along with everything else; sorting that out is a
    separate, harder problem.

    The first copy keeps field 001's content exactly as it was on the
    source record; every copy after that gets "-2", "-3", etc.
    appended to it (see `_suffix_holdings_identifier`) -- otherwise
    every copy would share the exact same identifier, which is itself
    a real defect this tool flags elsewhere (`find_duplicate_identifiers`).

    Returns `([parsed], [])` unchanged (as a one-element list, so a
    caller can always iterate the first return value the same way
    whether or not a split happened) for a record with at most one
    852 to begin with -- nothing to split, and the $b check above
    doesn't apply either: a record with only one 852 isn't ambiguous
    about which location is "the" location, regardless of which
    subfield ($a/$b/$c -- see `fix_missing_852_location`) actually
    carries it, so it's left alone here for that fix to handle
    generically.
    """
    indices_852 = [i for i, f in enumerate(parsed.fields) if f.tag == "852"]
    if len(indices_852) <= 1:
        return [parsed], [], []
    incomplete_details: list[str] = []
    merged_details: list[str] = []
    valid_indices = []
    dropped: list[int] = []
    for i in indices_852:
        f = parsed.fields[i]
        if any(
            code == "b" or (code == "c" and data.strip() and not _is_punctuation_only(data))
            for code, data in f.subfields
        ):
            valid_indices.append(i)
        else:
            dropped.append(i)
    # fold each dropped 852's $x/$z notes into the nearest preceding
    # location 852, else the first one -- nothing is lost
    for i in dropped:
        f = parsed.fields[i]
        body = "".join(f"${code}{data}" for code, data in f.subfields)
        notes = [(c, d) for c, d in f.subfields if c in ("x", "z") and d.strip()]
        note_only = bool(notes) and all(c in ("x", "z") for c, _ in f.subfields)
        target = None
        if valid_indices and notes:
            preceding = [v for v in valid_indices if v < i]
            target = preceding[-1] if preceding else valid_indices[0]
            parsed.fields[target].subfields = list(parsed.fields[target].subfields) + notes
        if note_only and target is not None:
            merged_details.append(
                f"merged note-only 852 into the 852 with location: ={f.tag}  {f.indicators}{body}"
            )
        else:
            incomplete_details.append(
                f"removed 852 with no $b (Sublocation) or $c (Shelving location): "
                f"={f.tag}  {f.indicators}{body}"
                + (" -- its $x/$z note(s) were moved to a location 852" if target is not None
                   else "")
            )
    other_fields = [(i, f) for i, f in enumerate(parsed.fields) if f.tag != "852"]
    if len(valid_indices) <= 1:
        fields = [f for _, f in other_fields]
        if valid_indices:
            keep_idx = valid_indices[0]
            insert_at = sum(1 for i, _ in other_fields if i < keep_idx)
            fields.insert(insert_at, parsed.fields[keep_idx])
        record = ParsedRecord(leader=parsed.leader, entries=list(parsed.entries), fields=fields)
        return [record], incomplete_details, merged_details
    copies = []
    for copy_num, keep_idx in enumerate(valid_indices, start=1):
        insert_at = sum(1 for i, _ in other_fields if i < keep_idx)
        fields = [f for _, f in other_fields]
        fields.insert(insert_at, parsed.fields[keep_idx])
        if copy_num > 1:
            fields = _suffix_holdings_identifier(fields, f"-{copy_num}")
        copies.append(
            ParsedRecord(leader=parsed.leader, entries=list(parsed.entries), fields=fields)
        )
    return copies, incomplete_details, merged_details


def _suffix_holdings_identifier(fields: list[Field_], suffix: str) -> list[Field_]:
    """Return `fields` with field 001's content suffixed -- used by
    `split_holdings_multiple_852` and `split_holdings_multiple_004` to
    give each additional holdings record its own distinct identifier
    rather than sharing the source record's 001 verbatim with every
    other copy. Builds a new Field_ (via `dataclasses.replace`) rather
    than mutating in place, since the 001 Field_ instance being
    replaced here is the SAME object shared across every copy's own
    `fields` list -- mutating it would change every other copy's 001
    too. No-op if there's no 001 field at all."""
    return [
        replace(f, content=(f.content or "") + suffix) if f.tag == "001" else f
        for f in fields
    ]


def split_holdings_multiple_004(parsed: ParsedRecord) -> tuple[ParsedRecord, list[ParsedRecord]]:
    """Resolve a holdings record with more than one 004 (Control
    Number -- the linked bib record's own control number) the same
    structural way `split_holdings_multiple_852` resolves multiple
    852s: a holdings record is meant to link to exactly one bib
    record, so one that packs several 004s together isn't
    representable as a single, unambiguous record either.

    Returns `(main_record, additional_records)`. `main_record` is
    `parsed` with every 004 past the first dropped -- i.e. it keeps
    the original record's own identity and every other field
    untouched, just with its linkage narrowed to the first 004.
    `additional_records` has one entry per remaining 004: a full copy
    of `main_record` (every field, including its kept first 004,
    duplicated verbatim) with just that one 004's content swapped in
    for the copy's own 004 -- so each additional record differs from
    `main_record` only in which bib record it links to. Each gets
    "-2", "-3", etc. appended to field 001 (see
    `_suffix_holdings_identifier`), same reasoning as
    `split_holdings_multiple_852`: otherwise every copy would share
    `main_record`'s own identifier.

    This is deliberately NOT a "fix" for a defect -- a holdings record
    legitimately linking to more than one bib record isn't wrong (see
    "holdings_multiple_004"'s own INFORMATIONAL/NO DATA LOSS
    classification) -- just reshaped into the one-004-per-record form
    every downstream consumer expects. The caller
    (`repair_holdings_records`) is responsible for routing
    `additional_records` to a separate "_additional004s" file rather
    than the main output (see `_additional_004_output_path`) --
    unlike `split_holdings_multiple_852`'s own extra copies, which
    belong in the same output file, these shouldn't silently inflate
    the main output's record count for the (overwhelmingly common)
    case where this never happens.

    Returns `(parsed, [])` unchanged for a record with at most one
    004 -- nothing to split."""
    indices_004 = [i for i, f in enumerate(parsed.fields) if f.tag == "004"]
    if len(indices_004) <= 1:
        return parsed, []
    extra_contents = [parsed.fields[i].content for i in indices_004[1:]]
    seen_first = False
    main_fields = []
    for f in parsed.fields:
        if f.tag == "004":
            if seen_first:
                continue
            seen_first = True
        main_fields.append(f)
    main_record = ParsedRecord(
        leader=parsed.leader, entries=list(parsed.entries), fields=main_fields,
    )
    additional_records = []
    for copy_num, content in enumerate(extra_contents, start=2):
        dup_fields = [
            replace(f, content=content) if f.tag == "004" else f for f in main_fields
        ]
        dup_fields = _suffix_holdings_identifier(dup_fields, f"-{copy_num}")
        additional_records.append(
            ParsedRecord(leader=parsed.leader, entries=list(parsed.entries), fields=dup_fields)
        )
    return main_record, additional_records


def strip_empty_852_subfields(parsed: ParsedRecord) -> list[str]:
    """Remove a subfield within an 852 (Location) field that has no
    data at all -- e.g. a bare `$2` with nothing after it. Excludes
    $h (Classification part): that's already handled specifically by
    `fix_852_call_number`, which distinguishes "present but empty"
    (removed, its own more specific "removed_bad_call_number" message)
    from "missing entirely" (left alone, just flagged
    "missing_call_number") -- this generic pass touching $h too would
    blur that distinction for no benefit, since `fix_852_call_number`
    already leaves no empty $h behind it. Meant to run after
    `fix_852_multiple_b`/`fix_852_call_number`/`fix_missing_852_location`
    (see `repair_holdings_records`) so those more specific fixes see
    each field's original shape first; this only mops up whatever
    they left behind. Returns one detail string per affected field
    (category "removed_empty_852_subfield" -- FIXED/REQUIRES
    ATTENTION, same as the rest of this file's 852 content fixes).
    """
    details = []
    for f in parsed.fields:
        if f.tag != "852" or f.is_control():
            continue
        removed_codes = [code for code, data in f.subfields if not data and code != "h"]
        if not removed_codes:
            continue
        body = "".join(f"${code}{data}" for code, data in f.subfields)
        f.subfields = [(code, data) for code, data in f.subfields if data or code == "h"]
        removed = ", ".join(f"${c}" for c in removed_codes)
        details.append(
            f"removed empty subfield(s) {removed} from ={f.tag}  {f.indicators}{body}"
        )
    return details


#: 852 (Location) subfield codes the LC MARC 21 holdings spec defines
#: as Not Repeatable (https://www.loc.gov/marc/holdings/hd852.html) --
#: unlike $b/$c (both officially Repeatable there, though real
#: production data shows this file only ever misuses that
#: repeatability -- see `fix_852_multiple_b`), more than one occurrence
#: of any of these in the same 852 is a genuine structural violation,
#: not just an institutional-convention one.
_852_NON_REPEATABLE_CODES = frozenset({
    "a", "h", "j", "l", "n", "p", "q", "t", "2", "3", "6", "8",
})


def strip_852_duplicate_non_repeatable_subfields(parsed: ParsedRecord) -> list[str]:
    """Remove every occurrence after the first of an 852 (Location)
    subfield the spec defines as Not Repeatable (see
    `_852_NON_REPEATABLE_CODES`) -- e.g. a second $h (Classification
    part). No occurrences of this were found in a real 79,853-record
    holdings export, but the check exists because the violation is
    unambiguous by spec regardless of what any one file happens to
    contain.

    Which occurrence is kept is just the first -- there's no principled
    way to pick otherwise, unlike `_DUPLICATE_FIELD_RESOLVERS`' tag-
    specific rules for a whole duplicated field. This discards real
    data (the kept copy may not be the "right" one), so it's logged
    under FIXED/REQUIRES ATTENTION (category
    "holdings_852_duplicate_nr_subfield" -- see
    `repair_holdings_records`) with the full removed subfield content,
    same treatment `strip_duplicate_non_repeatable_fields` gives a
    duplicated whole field.
    """
    details = []
    for f in parsed.fields:
        if f.tag != "852" or f.is_control():
            continue
        codes = [code for code, _ in f.subfields]
        offending = {code for code in _852_NON_REPEATABLE_CODES if codes.count(code) > 1}
        if not offending:
            continue
        body = "".join(f"${c}{d}" for c, d in f.subfields)
        seen: set[str] = set()
        kept = []
        removed = []
        for code, data in f.subfields:
            if code in offending:
                if code in seen:
                    removed.append((code, data))
                    continue
                seen.add(code)
            kept.append((code, data))
        f.subfields = kept
        removed_str = ", ".join(f"${c}{d}" for c, d in removed)
        details.append(
            f"removed duplicate Not-Repeatable subfield(s) {removed_str} from "
            f"={f.tag}  {f.indicators}{body}"
        )
    return details


def move_extra_852_c_to_z(parsed: ParsedRecord) -> list[str]:
    """Move every 852 (Location) $c (Shelving location) after the first to
    a $z (Public note), appended at the end of that 852 in their original
    order. $c is Repeatable in the MARC 21 spec, but a downstream system
    (FOLIO) reads only one $c as the location and silently drops the rest;
    a second $c is in practice a note ("Shelved as: ..."), so $z keeps the
    text instead of losing it. Empty $c's are left alone (see
    `strip_empty_852_subfields`). Nothing is discarded, but the tool is
    guessing that the extra $c is a note, so it is logged under NEEDS REVIEW
    (category "moved_extra_852_c_to_z"), listed in full.
    """
    details = []
    for f in parsed.fields:
        if f.tag != "852" or f.is_control():
            continue
        c_positions = [n for n, (code, data) in enumerate(f.subfields)
                       if code == "c" and data.strip()]
        if len(c_positions) < 2:
            continue
        body = "".join(f"${c}{d}" for c, d in f.subfields)
        extras = set(c_positions[1:])
        moved = [data for n, (code, data) in enumerate(f.subfields) if n in extras]
        f.subfields = [sf for n, sf in enumerate(f.subfields) if n not in extras]
        f.subfields += [("z", data) for data in moved]
        moved_str = ", ".join(f"$c{d}" for d in moved)
        details.append(
            f"moved extra 852 {moved_str} to $z (only the first $c is a shelving "
            f"location) in ={f.tag}  {f.indicators}{body}"
        )
    return details


#: Matches an 852 $b (Sublocation) that's nothing but digits -- a real
#: location code in production data is always a textual department/
#: collection abbreviation (see `_852_CUTTER_OR_CLASS_PATTERN`'s own
#: docstring for examples); a bare number has no such meaning and is a
#: strong sign this $b is actually a piece/copy number that landed in
#: the wrong subfield. Used only by `fix_852_b_suspect_content`.
_852_B_NUMERIC_PATTERN = re.compile(r"^\d+$")


def fix_852_b_suspect_content(
    parsed: ParsedRecord, allow_single_digit_852b: bool = False,
) -> list[str]:
    """Fix an 852 (Location) $b (Sublocation) whose content doesn't
    look like a real location code at all:

      * purely numeric (see `_852_B_NUMERIC_PATTERN`) -- e.g. `$b0` --
        rather than a textual department/collection abbreviation --
        unless `allow_single_digit_852b` is set and this $b is exactly
        one digit, in which case it's left untouched (some data
        genuinely uses bare single-digit location codes)
      * contains two or more literal "#" characters -- e.g.
        `$b#8 0 #a 1` -- a strong sign that what should have been
        separate subfields (a real MARC subfield delimiter is byte
        0x1F, not the printable character "#") got flattened into
        this one $b as plain text by whatever exported the record

    Both are real defects seen in production holdings exports, not
    hypothetical: the "#"-flattened case is confirmed data corruption
    (subfields collapsed into one), and the purely-numeric case is a
    piece/copy number miscoded as a location. There's no way to
    recover the real location code, so the suspect $b is replaced
    wholesale with `DEFAULT_852_LOCATION_CONTENT` -- the same
    placeholder used elsewhere for 852 content this tool must
    guess at -- and the original content is logged as-is before
    being overwritten (category "holdings_852_b_suspect_content",
    FIXED/REQUIRES ATTENTION: real data discarded).
    """
    details = []
    for f in parsed.fields:
        if f.tag != "852" or f.is_control():
            continue
        new_subfields = []
        for code, data in f.subfields:
            if code != "b":
                new_subfields.append((code, data))
                continue
            if allow_single_digit_852b and _852_B_NUMERIC_PATTERN.match(data) and len(data) == 1:
                new_subfields.append((code, data))
                continue
            if _852_B_NUMERIC_PATTERN.match(data):
                reason = "is purely numeric, not a location code"
            elif data.count("#") >= 2:
                reason = "contains multiple '#' characters"
            else:
                new_subfields.append((code, data))
                continue
            details.append(
                f"=852  {f.indicators}${code}{data} {reason} -- replaced with "
                f"placeholder {DEFAULT_852_LOCATION_CONTENT!r}"
            )
            new_subfields.append((code, DEFAULT_852_LOCATION_CONTENT))
        f.subfields = new_subfields
    return details


class Location852cSuggester:
    """Learns, from the holdings records of the file being processed
    that DO have an 852 $c, which shelving location goes with which
    record context, so a record missing $c can be reported with
    "(perhaps should be <location>)". Nothing here is ever written to a
    record -- the placeholder stays. Nothing is hardcoded per client:
    the context is (852 $b, 007 type/form, has serial holdings fields
    853/863/866, has a non-empty $h) and the suggestion is that
    context's most common $c, offered only when it has at least
    `MIN_RECORDS` examples and wins at least `MIN_SHARE` of them."""

    MIN_RECORDS = 30
    MIN_SHARE = 0.9

    def __init__(self) -> None:
        self._counts: dict[tuple, Counter] = {}

    @staticmethod
    def _key(parsed: ParsedRecord, f852: Field_) -> tuple:
        subs = f852.subfields
        b = next((d.strip() for code, d in subs if code == "b"), "")
        f007 = next((f.content or "" for f in parsed.fields if f.tag == "007"), "")
        serial = any(f.tag in ("853", "863", "866") for f in parsed.fields)
        has_h = any(code == "h" and d.strip() for code, d in subs)
        return (b, f007[:2], serial, has_h)

    def observe(self, parsed: ParsedRecord) -> None:
        """Count each 852 that already has a real $c."""
        for f in parsed.fields:
            if f.tag != "852" or f.is_control():
                continue
            c = next((d.strip() for code, d in f.subfields if code == "c"), "")
            if c and c != DEFAULT_852_C_CONTENT:
                self._counts.setdefault(self._key(parsed, f), Counter())[c] += 1

    def keys_missing_c(self, parsed: ParsedRecord) -> list[tuple]:
        """The context of each 852 with no $c, in field order -- the
        same order `add_missing_852c` reports them in."""
        return [
            self._key(parsed, f) for f in parsed.fields
            if f.tag == "852" and not f.is_control()
            and not any(code == "c" for code, _ in f.subfields)
        ]

    def suggestion(self, key: tuple) -> str:
        """" (perhaps should be 'X': 96% of 2,301 similar records with a
        $c)", or "" when the evidence is too thin or too mixed."""
        counts = self._counts.get(key)
        if not counts:
            return ""
        total = sum(counts.values())
        location, n = counts.most_common(1)[0]
        if total < self.MIN_RECORDS or n / total < self.MIN_SHARE:
            return ""
        return (
            f" (perhaps should be {location!r}: {n / total:.0%} of {total:,} "
            "similar records with a $c)"
        )


def add_missing_852c(parsed: ParsedRecord) -> list[str]:
    """Append subfield $c (shelving location) to every 852 (Location)
    field that's missing it, with placeholder content
    `DEFAULT_852_C_CONTENT`, but only for a record `_is_wms_holdings_record`
    identifies as OCLC WMS-sourced -- the one convention where $c is the
    live location subfield every record is expected to carry (see
    `fix_missing_852_location`). A non-WMS record missing $c isn't
    necessarily missing anything: that system may simply keep its
    location in $b instead, so inserting a $c placeholder there would be
    adding a subfield the record's own convention never uses. On by
    default (see --no-fix-missing-852c); logged (category
    "added_missing_852c") every time it runs, since it's adding content
    -- not just correcting structure -- and a placeholder rather than a
    value recovered from the record's own data. No-op for a non-WMS
    record, or for an 852 that already has a $c, however placed.
    """
    if not _is_wms_holdings_record(parsed):
        return []
    details = []
    for f in parsed.fields:
        if f.tag != "852" or f.is_control():
            continue
        if any(code == "c" for code, _ in f.subfields):
            continue
        f.subfields = list(f.subfields) + [("c", DEFAULT_852_C_CONTENT)]
        details.append(f"added missing 852 $c: {DEFAULT_852_C_CONTENT!r}")
    return details


def add_default_holdings_008(parsed: ParsedRecord) -> list[str]:
    """Insert `DEFAULT_HOLDINGS_008_CONTENT` for a holdings record with
    no 008 field at all. No-op if 008 is already present. Logged
    (category "added_default_008") since the inserted value is
    a blank placeholder, not a real one -- see
    `DEFAULT_HOLDINGS_008_CONTENT`.
    """
    if ensure_field(parsed, "008", None, DEFAULT_HOLDINGS_008_CONTENT):
        return [
            "added blank placeholder holdings 008 (was missing): "
            f"{DEFAULT_HOLDINGS_008_CONTENT!r}"
        ]
    return []


def find_merged_bib_holdings(parsed: ParsedRecord) -> list[str]:
    """A holdings-type record (leader/06 u v x y) that also holds a bib description (245) and
    several 008s: a Sierra bib and check-in record merged into one. Detect only."""
    tags = [f.tag for f in parsed.fields]
    if len(parsed.leader) > 6 and parsed.leader[6] in "uvxy" and "245" in tags \
            and "852" in tags and tags.count("008") >= 2:
        return [
            f"holdings record also carries a bib description (245) and {tags.count('008')} 008s "
            "-- a bib and a holdings record merged into one; run split_merged_checkins on the "
            "file to split them"
        ]
    return []


#: 008/06 and 008/07 of a HOLDINGS 008 (receipt/acquisition status, acquisition
#: method). A bibliographic 008 has a date type there (b c d e i k m n p q r s t
#: u |) and a digit or blank in 07, so the two layouts rarely overlap.
_HOLDINGS_008_STATUS = frozenset("012345u|")
_HOLDINGS_008_METHOD = frozenset("cdefghmnpquz|")


def _looks_like_holdings_008(content: str) -> bool:
    return len(content) >= 8 and content[6] in _HOLDINGS_008_STATUS \
        and content[7] in _HOLDINGS_008_METHOD


def drop_non_holdings_008(parsed: ParsedRecord) -> list[str]:
    """A holdings record with several 008s, exactly one of which has a
    holdings layout (see `_looks_like_holdings_008`): drop the others (a
    bibliographic 008 copied in by the source system). Does nothing when
    there is not exactly one holdings-style 008, so an ambiguous record is
    left for the length fix as before. The removed 008 is quoted in full
    (category "removed_non_holdings_008")."""
    f008 = [f for f in parsed.fields if f.tag == "008" and f.is_control()]
    if len(f008) < 2:
        return []
    keep = [f for f in f008 if _looks_like_holdings_008(f.content or "")]
    if len(keep) != 1:
        return []
    details = []
    for f in f008:
        if f is not keep[0]:
            details.append(
                f"removed 008 {f.content!r} (not holdings layout); kept the "
                f"holdings 008 {keep[0].content!r}"
            )
    parsed.fields = [f for f in parsed.fields if f is keep[0] or f not in f008]
    return details


#: Placeholder 245 (title statement) for records missing one entirely --
#: a real ILS import will often outright reject a record with no title at
#: all, so a placeholder that flags itself as such ("No title") is safer
#: than leaving the record unimportable, even though a title is never
#: actually invented. See `add_default_245`.
DEFAULT_245_INDICATORS = "00"


DEFAULT_245_SUBFIELDS = [("a", "No title")]


#: Tags checked, in priority order, for a usable stand-in title when a
#: record has no 245 $a of its own. See `resolve_245_fallback`.
_245_FALLBACK_TAGS = ("130", "240", "246", "242", "222")


def resolve_245_fallback(parsed: ParsedRecord) -> tuple[str, list[tuple[str, str]]] | None:
    """Look for a real title value elsewhere in the record to use instead
    of the bare "No title" placeholder, for a record with no 245 (or a
    245 with no $a).

    Checks `_245_FALLBACK_TAGS` in order -- 130/240 (uniform title), 246
    (varying title), 242 (translated title), 222 (key title) -- and
    returns the first one found with a non-empty $a, as
    `(tag, [("a", <value>)])`. Only $a is copied, deliberately: the
    caller is building a minimal placeholder, not reconstructing the
    whole field, so $b/$n/$p etc. from the source field are left behind.

    Failing that, looks for an 880 (Alternate Graphic Representation)
    field linked via $6 to 245 itself, or to one of `_245_FALLBACK_TAGS`
    (same priority order, 245 first since that's the record's own
    directly-paired 880), with a non-empty $a. Returns
    `(f"880 linked to {tag}", [("a", <value>)])` for the first match.

    Returns None if nothing usable was found either way.
    """
    for tag in _245_FALLBACK_TAGS:
        for field in parsed.fields:
            if field.tag != tag or field.is_control():
                continue
            value = next((d for c, d in field.subfields if c == "a" and d.strip()), None)
            if value:
                return tag, [("a", value)]

    for tag in ("245",) + _245_FALLBACK_TAGS:
        prefix = f"{tag}-"
        for f in parsed.fields:
            if f.tag != "880" or f.is_control():
                continue
            if not any(c == "6" and d.startswith(prefix) for c, d in f.subfields):
                continue
            value = next((d for c, d in f.subfields if c == "a" and d.strip()), None)
            if value:
                return f"880 linked to {tag}", [("a", value)]
    return None


#: Tags excluded when counting a record's "substantive" fields for
#: `looks_like_abandoned_record` -- control fields that every record
#: carries regardless of how much real cataloging was ever done to it.
_ABANDONED_HEURISTIC_CONTROL_TAGS = {"001", "003", "005", "006", "007", "008"}


def _substantive_field_count(parsed: ParsedRecord) -> int:
    """How many fields on `parsed` aren't one of
    `_ABANDONED_HEURISTIC_CONTROL_TAGS`. Used by
    `looks_like_abandoned_record`."""
    return sum(1 for f in parsed.fields if f.tag not in _ABANDONED_HEURISTIC_CONTROL_TAGS)


def looks_like_abandoned_record(parsed: ParsedRecord) -> bool:
    """Heuristic (not exact science -- just a judgment call worth
    surfacing to a human, never one this tool acts on) guess that a
    record with no title anywhere (see `resolve_245_fallback`) is an
    abandoned or test stub rather than a genuine record that simply lost
    its 245: very few substantive fields, no author access point (1xx),
    no subject or added-entry access point (6xx/7xx), and no 300/500
    carrying real content either. Only used to annotate
    `add_default_245`'s "No title" placeholder log line -- it never
    changes what gets written to the record.
    """
    substantive = [f for f in parsed.fields if f.tag not in _ABANDONED_HEURISTIC_CONTROL_TAGS]
    if len(substantive) > 3:
        return False
    for f in substantive:
        if f.tag in ("100", "110", "111", "130") or f.tag[:1] in ("6", "7"):
            return False
        if f.tag in ("300", "500") and not f.is_control() and any(d for _, d in f.subfields):
            return False
    return True


def record_missing_245(parsed: ParsedRecord) -> bool:
    """True if `parsed` has no 245 field, or a 245 with no non-blank $a
    (absent, empty or whitespace-only; punctuation-only is still left alone) --
    the same condition `add_default_245` itself fixes. Pulled out as its
    own predicate so a caller that wants to know *whether* a record would
    need fixing, without actually fixing it (e.g. --no-add-default-245
    diverting such a record to a review file instead), shares the exact
    same definition of "missing" rather than re-deriving it -- see
    `main`'s bib loop."""
    field245 = next((f for f in parsed.fields if f.tag == "245"), None)
    return field245 is None or not any(
        code == "a" and data.strip() for code, data in field245.subfields
    )


def add_default_245(parsed: ParsedRecord) -> list[str]:
    """Ensure every record has a 245 with a non-empty $a.

    245 is mandatory in every MARC21 record, unlike the heading fields
    `strip_missing_required_a` strips when they lack $a (245 itself is
    deliberately excluded from required_a_tags.txt for this reason) --
    so a 245 that already exists but lacks $a (e.g. one with only
    $h[electronic resource]) is patched in place: $a is inserted at the
    front of its existing subfields, keeping the rest, rather than
    stripping the field and rebuilding it from scratch. Only a record
    with no 245 field at all gets a brand new one. No-op if 245 already
    has a non-empty $a (e.g. supplied correctly via --ensure-field, which
    runs before this).

    When a real $a is genuinely missing, `resolve_245_fallback` is tried
    first, so a record that has a usable title elsewhere (130/240/246/
    242/222, or a linked 880) gets that instead of the bare "No title"
    placeholder. Only when that also finds nothing does this fall back
    to "No title" -- and in that case, `looks_like_abandoned_record` is
    also checked, adding a note to the log detail (not a new log
    category) when the record looks like a minimal/test stub rather than
    a genuine title loss, so a human reviewing the log can tell the two
    apart. All cases log the same category ("added_default_245") since
    the net effect is the same: a placeholder title where a real one was
    missing.
    """
    if not record_missing_245(parsed):
        return []
    field245 = next((f for f in parsed.fields if f.tag == "245"), None)

    def _patch_or_insert(subfields: list[tuple[str, str]]) -> None:
        if field245 is None:
            ensure_field(parsed, "245", DEFAULT_245_INDICATORS, subfields)
        else:
            # drop any $a that's present but empty, so the new $a doesn't
            # end up alongside a second, empty $a
            other_subfields = [
                (c, d) for c, d in field245.subfields if not (c == "a" and not d.strip())
            ]
            field245.subfields = list(subfields) + other_subfields

    fallback = resolve_245_fallback(parsed)
    if fallback is not None:
        source_tag, subfields = fallback
        value = subfields[0][1]
        _patch_or_insert(subfields)
        return [f"populated missing 245 from {source_tag}: $a{value!r}"]

    # checked before inserting the placeholder 245 itself, so a brand
    # new 245 (field245 is None) doesn't inflate its own substantive
    # field count
    abandoned = looks_like_abandoned_record(parsed)
    n = _substantive_field_count(parsed)

    _patch_or_insert(DEFAULT_245_SUBFIELDS)
    if field245 is None:
        detail = "added placeholder 245 (was missing): 00 $aNo title"
    else:
        detail = "added placeholder $aNo title to existing 245 (had no $a)"
    if abandoned:
        detail += (
            f" (heuristic: looks like an abandoned/test record -- {n} substantive "
            "field(s), no author/subject access points)"
        )
    return [detail]


def parse_ensure_field_spec(
    spec: str,
) -> tuple[str, str | None, list[tuple[str, str]] | str]:
    """Parse a CLI --ensure-field spec. Two forms:

      * Control field (tag < "010"): "TAG:CONTENT" -- e.g.
        "008:780615s19uu    xx a                    d". No indicators or
        subfields exist for these, so the rest of the spec after the tag
        is used verbatim as the field's content.
      * Data field: "TAG:INDICATORS:CODE=VALUE[|CODE=VALUE...]" -- e.g.
        "245:00:a=No title" or "500:  :a=Note one|a=Note two".

    Returns (tag, indicators, subfields) for a data field, or
    (tag, None, content) for a control field.
    """
    try:
        tag, rest = spec.split(":", 1)
    except ValueError:
        raise ValueError(f"--ensure-field spec must start with TAG:..., got {spec!r}")
    if not tag.isdigit() or len(tag) != 3:
        raise ValueError(f"tag must be 3 digits, got {tag!r}")
    if int(tag) < CONTROL_TAG_LIMIT:
        return tag, None, rest
    try:
        indicators, subfields_str = rest.split(":", 1)
    except ValueError:
        raise ValueError(
            f"--ensure-field spec must be TAG:INDICATORS:CODE=VALUE, got {spec!r}"
        )
    if len(indicators) != 2:
        raise ValueError(f"indicators must be exactly 2 characters, got {indicators!r}")
    subfields = []
    for part in subfields_str.split("|"):
        code, sep, value = part.partition("=")
        if not sep:
            raise ValueError(f"subfield spec must be CODE=VALUE, got {part!r}")
        subfields.append((code, value))
    return tag, indicators, subfields


DEFAULT_REQUIRED_A_TAGS_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "required_a_tags.txt"
)


DEFAULT_NON_REPEATABLE_TAGS_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "non_repeatable_tags.txt"
)


DEFAULT_HOLDINGS_REQUIRED_A_TAGS_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "holdings_required_a_tags.txt"
)


#: Holdings 853/854/855 (Captions and Pattern -- Basic/Supplementary/
#: Index) get their own required-content check, separate from
#: holdings_required_a_tags.txt's plain $a-only tags -- see
#: `strip_missing_required_a`'s `valid_codes` param.
HOLDINGS_CAPTION_PATTERN_TAGS = {"853", "854", "855"}


HOLDINGS_CAPTION_PATTERN_VALID_CODES = frozenset({"a", "g", "i"})


#: Holdings 863/864/865 (Enumeration and Chronology) with no usable $a are
#: kept when they still carry chronology in $i (e.g. `$i1886-1889$j07-04`):
#: real holdings data, same reasoning as 853/854/855 above. Only a field
#: with neither $a nor $i (just $8/$w/$z, or empty) is removed.
#: (Not yet confirmed by a live FOLIO import -- see HANDOFF.)
HOLDINGS_ENUM_CHRON_TAGS = {"863", "864", "865"}


HOLDINGS_ENUM_CHRON_VALID_CODES = frozenset({"a", "i"})


DEFAULT_STANDARD_MARC_FIELDS_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "standard_marc_fields.txt"
)


#: Category for `NonStandardFieldTally`'s findings, and how many of each
#: tag's occurrences get a detailed log entry (the rest are only counted).
NON_STANDARD_FIELD_CATEGORY = "non_standard_marc_fields"


NON_STANDARD_FIELD_DETAIL_LIMIT = 5


_NON_STANDARD_PREVIEW_CHARS = 20


def load_field_hints(path: str) -> dict[str, str]:
    """Load the optional `[hints]` section of standard_marc_fields.txt:
    `TAG | text` lines giving a per-tag label for the non-standard fields
    report. For an obsolete tag the text is the suggested replacement
    ("020 $c"); for any other tag it is the whole label."""
    hints: dict[str, str] = {}
    current = None
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("["):
                current = line[1:-1]
            elif current == "hints" and "|" in line:
                tag, text = line.split("|", 1)
                hints[tag.strip()] = text.strip()
    return hints


_LANG_CODE_RE = re.compile(r"^[a-z]{3}$")


_DEWEY_RE = re.compile(r"^\d{3}(\.\d+)?\s*$")


def content_hint(f: Field_) -> str:
    """A label for one non-standard field judged from its data (empty
    when nothing is suggested). Report only."""
    if f.is_control() or not f.subfields:
        return ""
    if f.tag == "014" and all(_LANG_CODE_RE.match(d.strip()) for _, d in f.subfields):
        return "Should this be 041 (language codes)?"
    if f.tag == "592" and _DEWEY_RE.match(f.subfields[0][1]):
        return "Looks like a call number; should this be 092?"
    if f.tag == "509" and re.match(r"^\d{10,}", f.subfields[0][1].strip()):
        return "Looks like an item barcode; should this be item data?"
    return ""


def tag_hint(tag: str, obsolete: bool, hints: dict[str, str]) -> str:
    """The per-tag label line text for the report, or ''."""
    text = hints.get(tag)
    if obsolete:
        return f"Obsolete tag, consider moving to {text}." if text else ""
    return text or ""


def load_standard_marc_fields(
    path: str, source_system: str | None = None
) -> tuple[set[str], set[str]]:
    """Load standard_marc_fields.txt: returns (standard, obsolete) tag
    sets. One `TAG | TITLE` per line under a `[standard]`, `[obsolete]` or
    `[wms]` or `[sirsi]` heading; blank lines and lines starting with # are
    ignored. The `[wms]` tags (standard in OCLC WMS only) count as standard
    only when `source_system` is "wms", and the `[sirsi]` tags (local fields
    Sirsi uses, e.g. 596 for library ownership) only when it is "sirsi". A
    tag in no standard section is non-standard."""
    sections: dict[str, set[str]] = {
        "standard": set(), "obsolete": set(), "wms": set(), "sirsi": set(),
        "hints": set(),
    }
    current = None
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line in ("[standard]", "[obsolete]", "[wms]", "[sirsi]", "[hints]"):
                current = line[1:-1]
                continue
            if current is None:
                raise ValueError(f"{path}: tag {line!r} appears before a [section] heading")
            sections[current].add(line.split("|", 1)[0].strip())
    standard = sections["standard"]
    if source_system in ("wms", "sirsi"):
        standard = standard | sections[source_system]
    return standard, sections["obsolete"]


def field_preview(f: Field_, max_chars: int = _NON_STANDARD_PREVIEW_CHARS) -> str:
    """Human-readable start of a field's data: no delimiters or
    end-of-field marker, each subfield as "$<code> <data>", cut to
    `max_chars` characters (plus "..." if cut). Indicators are not
    shown."""
    if f.is_control():
        text = f.content or ""
    else:
        text = " ".join(f"${code} {data}" for code, data in f.subfields)
    text = text.replace(FIELDTERM, "").replace(SUBFIELD, "$")
    return text[:max_chars] + "..." if len(text) > max_chars else text


class NonStandardFieldTally:
    """Detect-only check for fields whose tag isn't in
    standard_marc_fields.txt (or is listed there as obsolete); 9XX tags
    and non-numeric tags are never reported. Counts every occurrence per
    tag but only hands back detail lines for the first
    `NON_STANDARD_FIELD_DETAIL_LIMIT` of each tag -- `write_log` uses the
    counts for each tag's heading and its "and N more" line."""

    def __init__(self, standard: set[str], obsolete: set[str],
                 limit: int = NON_STANDARD_FIELD_DETAIL_LIMIT,
                 hints: dict[str, str] | None = None):
        self.hints = hints or {}
        self.standard = standard
        self.obsolete = obsolete - standard
        self.limit = limit
        self.instances: dict[str, int] = {}
        self.records: dict[str, int] = {}
        self.listed: dict[str, int] = {}
        self.records_with_any = 0
        #: every occurrence (not just the first `limit`) is streamed to
        #: one temp file, one line each; `_offsets` holds each tag's
        #: line start offsets so the supplemental file can be built
        #: grouped by tag without keeping the text in memory
        self._spool = tempfile.TemporaryFile("w+", encoding="utf-8", newline="\n")
        self._offsets: dict[str, array] = {}

    def spooled_lines(self, tag: str) -> Iterator[str]:
        """Yield tag's spooled "record ...<TAB>detail" lines, in order."""
        self._spool.flush()
        for off in self._offsets.get(tag, ()):
            self._spool.seek(off)
            yield self._spool.readline().rstrip("\n")

    def close(self) -> None:
        self._spool.close()

    def check(self, parsed: ParsedRecord, record_idx: int = 0,
              rec_id: str = "") -> list[str]:
        """Count this record's non-standard fields; returns the detail
        text ("=<tag> <preview>") for those still under the per-tag
        limit. Every occurrence is also kept in `all_details` for
        `write_non_standard_supplement`. Never modifies the record."""
        details = []
        tags_seen: set[str] = set()
        for f in parsed.fields:
            tag = f.tag
            if len(tag) != 3 or not tag.isdigit() or tag[0] == "9" or tag in self.standard:
                continue
            self.instances[tag] = self.instances.get(tag, 0) + 1
            if tag not in tags_seen:
                tags_seen.add(tag)
                self.records[tag] = self.records.get(tag, 0) + 1
            detail = f"={tag} {field_preview(f)}"
            rec = record_label(record_idx, rec_id or "", rec_id or "")
            self._spool.seek(0, os.SEEK_END)
            self._offsets.setdefault(tag, array("Q")).append(self._spool.tell())
            label = content_hint(f)
            line = f"{rec}\t{detail}" + (f"  <== {label}" if label else "")
            self._spool.write(line.replace("\n", " ") + "\n")
            if self.listed.get(tag, 0) < self.limit:
                self.listed[tag] = self.listed.get(tag, 0) + 1
                details.append(detail)
        if tags_seen:
            self.records_with_any += 1
        return details


def write_non_standard_toc(fh, tally: NonStandardFieldTally) -> None:
    """A "table of contents" line per tag (with its instance count), in
    tag order, for the top of the non-standard-fields report."""
    fh.write("\nTags found:\n")
    for tag in sorted(tally.instances):
        obsolete = " [OBSOLETE]" if tag in tally.obsolete else ""
        fh.write(f"\t{tag}{obsolete}: {tally.instances[tag]:,} instance(s)\n")


def write_non_standard_supplement(path: str, tally: NonStandardFieldTally) -> bool:
    """Write every non-standard field occurrence, grouped by tag, in the
    same layout as the log's non_standard_marc_fields section but with
    no "and N more" cut-off. Returns False (and writes nothing) if there
    were none."""
    if not tally.instances:
        return False
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(
            f"=== non_standard_marc_fields: all occurrences ===\n"
            f"=== {sum(tally.instances.values()):,} instance(s) in "
            f"{tally.records_with_any:,} record(s), {len(tally.instances)} tag(s) ===\n"
        )
        write_non_standard_toc(fh, tally)
        for tag in sorted(tally.instances):
            obsolete = " [OBSOLETE]" if tag in tally.obsolete else ""
            fh.write(
                f"\n--- {tag}{obsolete}: {tally.instances[tag]:,} instance(s) "
                f"in {tally.records[tag]:,} record(s) ---\n"
            )
            label = tag_hint(tag, tag in tally.obsolete, tally.hints)
            if label:
                fh.write(f"\t>> {label}\n")
            for line in tally.spooled_lines(tag):
                fh.write(f"\t{line}\n")
    return True


DEFAULT_INSTANCE_MAPPED_FIELDS_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "instance_mapped_marc_fields.txt"
)


#: Category for `UnmappedFieldTally`'s one summary entry.
UNMAPPED_FIELD_CATEGORY = "unmapped_marc_fields"


#: Tags (as a prefix) starred in the unmapped-fields list: the local-use ranges.
UNMAPPED_LOCAL_RANGE_PREFIXES = ("59", "69", "79")


def load_instance_mapped_fields(path: str) -> tuple[set[str], set[str]]:
    """Load instance_mapped_marc_fields.txt: returns (mapped, ignored) tag sets.
    `[mapped]` holds the tags FOLIO's default MARC-bib-to-instance rules map
    (one `TAG | targets` line each). `[ignored]` holds tags never listed as
    unmapped: one `TAG` or `FIRST-LAST` range (e.g. `300-399`) per line,
    optionally followed by `| comment`. Blank lines and lines starting with #
    are skipped."""
    sections: dict[str, set[str]] = {"mapped": set(), "ignored": set()}
    current = None
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line in ("[mapped]", "[ignored]"):
                current = line[1:-1]
                continue
            if current is None:
                raise ValueError(f"{path}: {line!r} appears before a [section] heading")
            spec = line.split("|", 1)[0].strip()
            if current == "ignored" and "-" in spec:
                first, last = (p.strip() for p in spec.split("-", 1))
                sections[current].update(f"{n:03d}" for n in range(int(first), int(last) + 1))
            else:
                sections[current].add(spec)
    return sections["mapped"], sections["ignored"]


class UnmappedFieldTally:
    """Information-only check: counts, per tag, the fields whose tag has no
    rule in FOLIO's default MARC-bib-to-instance mapping (so they stay on the
    MARC record but never show in the instance record). 00X, 9XX and
    non-numeric tags, and the `ignored` tags, are never counted. Never
    modifies a record."""

    def __init__(self, mapped: set[str], ignored: set[str] | frozenset[str] = frozenset()):
        self.mapped = mapped
        self.ignored = ignored
        self.instances: dict[str, int] = {}
        self.records: dict[str, int] = {}
        self.records_with_any = 0

    def check(self, parsed: ParsedRecord) -> None:
        seen: set[str] = set()
        for f in parsed.fields:
            tag = f.tag
            if (len(tag) != 3 or not tag.isdigit() or tag[0] == "9" or tag[:2] == "00"
                    or tag in self.mapped or tag in self.ignored):
                continue
            self.instances[tag] = self.instances.get(tag, 0) + 1
            if tag not in seen:
                seen.add(tag)
                self.records[tag] = self.records.get(tag, 0) + 1
        if seen:
            self.records_with_any += 1

    def summary(self) -> tuple[str, str]:
        """(count line, body text) for the log section: one line per tag."""
        total = sum(self.instances.values())
        count = (
            f"{total:,} instance(s) in {self.records_with_any:,} record(s), "
            f"{len(self.instances)} tag(s)"
        )
        lines = []
        starred = False
        for tag in sorted(self.instances):
            star = "*" if tag.startswith(UNMAPPED_LOCAL_RANGE_PREFIXES) else ""
            starred = starred or bool(star)
            lines.append(
                f"\t{tag}{star}: {self.instances[tag]:,} instance(s) in "
                f"{self.records[tag]:,} record(s)"
            )
        if starred:
            lines.append("\t* Local-use field range (59x, 69x, 79x).")
        return count, "\n".join(lines)


def find_853_missing_8(parsed: ParsedRecord) -> list[str]:
    """Detect (never fix) an 853 (Captions and Pattern -- Basic) field
    with no $8 (Field link and sequence number) -- the subfield that
    links it to its corresponding 863 (Enumeration and Chronology --
    Basic) field(s). Without it, an 863 has no reliable way to find the
    caption/pattern that defines its structure -- a real issue flagged
    by this institution's own downstream FOLIO/transform validation
    ("853 subfield 8 not in field"). Flagged only, one detail line per
    offending field (category "holdings_853_missing_8", NOT FIXED:
    this tool has no way to invent a real, correct link/sequence
    number).
    """
    details = []
    for f in parsed.fields:
        if f.tag != "853" or f.is_control():
            continue
        if any(code == "8" for code, _ in f.subfields):
            continue
        body = "".join(f"${code}{data}" for code, data in f.subfields)
        details.append(f"={f.tag}  {f.indicators}{body} has no $8 subfield")
    return details


def find_856_missing_u(parsed: ParsedRecord) -> list[str]:
    """Detect (never fix) an 856 (Electronic Location and Access)
    field with no $u (URI) -- without one, there's no actual link for
    the electronic access this field claims to describe. A real issue
    this institution's own downstream FOLIO/transform validation
    already flags ("Missing one or more required property in entity
    electronicAccess (['uri'])"). Flagged only, one detail line per
    offending field (NOT FIXED: this tool has no way to invent a real
    URL); applies equally to bib and holdings records -- logged under
    category "bib_856_missing_u" or "holdings_856_missing_u" by the
    caller depending on which pipeline is running.
    """
    details = []
    for f in parsed.fields:
        if f.tag != "856" or f.is_control():
            continue
        if any(code == "u" for code, _ in f.subfields):
            continue
        body = _subfield_preview(f.subfields)
        details.append(f"={f.tag}  {f.indicators}{body} (has no $u subfield)")
    return details


_STRAY_U_URL_RE = re.compile(r"\$?u\s+(https?://\S+)\s*")


_BARE_URL_RE = re.compile(r"\s*((?:https?://|www\.)\S+)\s*")


def recode_856_missing_u(parsed: ParsedRecord) -> list[str]:
    """Recode the URL in an 856 with no $u to $u, when that's
    unambiguous: (1) the "u" subfield code was lost into another
    subfield's data -- `$a` "u http://..." / "$u http://...", or `$a` "u"
    followed by `$h` "ttps://..." (the code and first letter shifted) --
    or (2) exactly one subfield (any code) holds nothing but a bare http(s) URL,
    or a scheme-less "www...." address (https:// is added, and the log
    detail says so). Text with a URL embedded in it is left alone for
    `find_856_missing_u` to flag. Returns one detail
    string per field recoded (category "bib_856_missing_u", fixed)."""
    details = []
    for f in parsed.fields:
        if f.tag != "856" or f.is_control():
            continue
        if any(code == "u" for code, _ in f.subfields):
            continue
        subs = list(f.subfields)
        what = None
        for n, (code, data) in enumerate(subs):
            m = _STRAY_U_URL_RE.fullmatch(data)
            if m:
                subs[n] = ("u", m.group(1))
                what = f"${code} recoded to $u, stray 'u' removed"
                break
            if (
                code == "a" and data == "u" and n + 1 < len(subs)
                and subs[n + 1][0] == "h" and subs[n + 1][1].startswith("ttp")
            ):
                subs[n:n + 2] = [("u", "h" + subs[n + 1][1])]
                what = "$a 'u' + $h recombined into $u"
                break
        if what is None:
            # a URL whose first letter was read as the subfield code
            # ("$https://x" = code "h" + "ttps://x"; "$www.x" = "w" + "ww.x")
            # is rebuilt as code + data
            texts = [
                data if _BARE_URL_RE.fullmatch(data)
                else (code + data if code in "hw" and _BARE_URL_RE.fullmatch(code + data)
                      else None)
                for code, data in subs
            ]
            urls = [n for n, t in enumerate(texts) if t is not None]
            if len(urls) != 1:
                continue
            code, data = subs[urls[0]]
            url = texts[urls[0]].strip()
            what = f"${code} recoded to $u"
            if url != data.strip():
                what += ", lost first letter restored"
            if url.startswith("www."):
                url = "https://" + url
                what += ", https:// scheme added"
            subs[urls[0]] = ("u", url)
        details.append(
            f"={f.tag}  {f.indicators}{_subfield_preview(subs)} ({what})"
        )
        f.subfields = subs
    return details


def _choose_kept_001(fields_for_tag: list[Field_], is_sirsi: bool) -> Field_:
    """A duplicated 001 in a Sierra/Symphony-sourced record (003
    content "SIRSI", case-insensitive) keeps whichever occurrence
    starts with "u" -- that's this system's own real bib-id convention
    (e.g. "u508261"), so a duplicate 001 there is far more likely to be
    a stray *other* identifier (an OCLC number, a barcode) that ended
    up in 001 by mistake than the record's actual id. Falls back to
    the first occurrence if not SIRSI, or if none of them start with
    "u"."""
    if is_sirsi:
        preferred = next(
            (f for f in fields_for_tag
             if f.content and f.content.strip().lower().startswith("u")),
            None,
        )
        if preferred is not None:
            return preferred
    return fields_for_tag[0]


def _choose_kept_005(fields_for_tag: list[Field_], is_sirsi: bool) -> Field_:
    """005 (date/time of latest transaction) is a fixed-width,
    zero-padded YYYYMMDDHHMMSS.F string with a 4-digit year, so plain
    string comparison IS chronological comparison, no parsing needed.
    Keeps the most recent; ties keep the first occurrence."""
    best = fields_for_tag[0]
    for f in fields_for_tag[1:]:
        if (f.content or "") > (best.content or ""):
            best = f
    return best


def _choose_kept_008(fields_for_tag: list[Field_], is_sirsi: bool) -> Field_:
    """008 bytes 0-5 (date entered on file, YYMMDD) compared as a
    plain string -- keeps the most recent; ties keep the first
    occurrence."""
    best = fields_for_tag[0]
    best_key = (best.content or "")[:6]
    for f in fields_for_tag[1:]:
        key = (f.content or "")[:6]
        if key > best_key:
            best, best_key = f, key
    return best


_ORG_CODE_RE = re.compile(r"[A-Za-z][A-Za-z0-9-]*")


def _choose_kept_003(fields_for_tag: list[Field_], is_sirsi: bool) -> Field_:
    """003 (MARC organization code, e.g. "OCoLC") keeps the occurrence
    that looks like one -- letters/digits/hyphens starting with a letter,
    a capital preferred -- over junk such as an OCLC number or a stray
    note ("301198", "WITDRAWN AS PER C.E.D. 11-04") that ended up in 003
    ahead of the real code. Falls back to the first occurrence if none
    looks like a code."""
    codes = [f for f in fields_for_tag if _ORG_CODE_RE.fullmatch((f.content or "").strip())]
    return max(codes, key=lambda f: f.content.strip()[0].isupper(), default=fields_for_tag[0])


#: Per-tag tiebreakers for which occurrence of a duplicated
#: non-repeatable field to keep -- anything not listed here just keeps
#: the first occurrence (see `strip_duplicate_non_repeatable_fields`).
_DUPLICATE_FIELD_RESOLVERS = {
    "001": _choose_kept_001,
    "003": _choose_kept_003,
    "005": _choose_kept_005,
    "008": _choose_kept_008,
}


#: How much of a removed duplicate field's own content (indicators +
#: subfields, or control content) `strip_duplicate_non_repeatable_fields`
#: shows in its log detail -- a duplicate 245 can carry a full title
#: statement, and the log only needs enough of it to recognize the
#: field, not the whole thing (real example: a record with the same
#: 245 $a repeated verbatim produced a single log line over 150
#: characters long for what is, by definition, an exact duplicate).
_DUPLICATE_FIELD_BODY_TRUNCATE_LEN = 25


def strip_duplicate_non_repeatable_fields(
    parsed: ParsedRecord, non_repeatable_tags: set[str]
) -> list[str]:
    """A record must be loadable even when it's genuinely broken --
    MARC21 designates some fields Not Repeatable (see
    non_repeatable_tags.txt), and a second occurrence of one (e.g. two
    245s) is exactly the kind of thing a strict importer like FOLIO can
    reject outright or handle unpredictably. Keeps one occurrence of
    each tag in `non_repeatable_tags`, removes every other one.

    Which occurrence is kept is normally just the first, with tag-
    specific exceptions in `_DUPLICATE_FIELD_RESOLVERS`: 001 prefers a
    "u"-prefixed value on Sierra/Symphony records, 003 prefers a value
    that looks like an organization code over junk, 005 and 008 keep
    the most recent by date.

    This discards real data, so unlike this tool's routine removals
    (an empty field, an unusable subfield code) it's deliberately NOT
    filed as an ordinary "fixed" entry -- see FIXED/REQUIRES ATTENTION
    in `main`, which logs the exact removed field content so a human
    can decide whether it needed to go somewhere else instead (real
    example found in production data: a second "245" containing only
    $a "2nd ed." -- almost certainly a mistagged 250, not a genuine
    second title).
    """
    occurrences: dict[str, list[Field_]] = {}
    for f in parsed.fields:
        if f.tag in non_repeatable_tags:
            occurrences.setdefault(f.tag, []).append(f)

    is_sirsi = any(
        f.tag == "003" and f.content and f.content.strip().lower() == "sirsi"
        for f in parsed.fields
    )
    keep: dict[str, Field_] = {}
    # A duplicated 005 normally means two records were merged into one,
    # each contributing a parallel set of fields. Whichever 005 is the
    # most recent identifies the winning record, so any other duplicated
    # tag with the same number of occurrences keeps the occurrence at
    # that same position (its data came from the same source record).
    winner_index = None
    dup_005 = occurrences.get("005", [])
    if len(dup_005) > 1:
        winner = _choose_kept_005(dup_005, is_sirsi)
        winner_index = next(i for i, f in enumerate(dup_005) if f is winner)
        keep["005"] = winner
    for tag, fields_for_tag in occurrences.items():
        if len(fields_for_tag) <= 1 or tag in keep:
            continue
        # 001/003 keep their own rules (identifier / org code quality)
        if (winner_index is not None and tag not in ("001", "003")
                and len(fields_for_tag) == len(dup_005)):
            keep[tag] = fields_for_tag[winner_index]
            continue
        resolver = _DUPLICATE_FIELD_RESOLVERS.get(tag)
        keep[tag] = resolver(fields_for_tag, is_sirsi) if resolver else fields_for_tag[0]

    details = []
    kept_fields = []
    for f in parsed.fields:
        duplicates = occurrences.get(f.tag)
        if duplicates and len(duplicates) > 1:
            if f is keep[f.tag]:
                kept_fields.append(f)
            else:
                def _body(fld: Field_) -> str:
                    if fld.is_control():
                        text = fld.content or ""
                    else:
                        text = fld.indicators + "".join(f"${c}{d}" for c, d in fld.subfields)
                    if len(text) > _DUPLICATE_FIELD_BODY_TRUNCATE_LEN:
                        text = text[:_DUPLICATE_FIELD_BODY_TRUNCATE_LEN] + "..."
                    return text

                detail = (f"removed duplicate ={f.tag}  {_body(f)}"
                          f"\tkept ={f.tag}  {_body(keep[f.tag])}")
                original = duplicates[0]
                if f is not original and _fields_content_equal(f, original):
                    detail += " -- NO DATA LOSS - fields are exact duplicates"
                else:
                    detail += " -- POSSIBLE DATA LOSS"
                details.append(detail)
            continue
        kept_fields.append(f)
    parsed.fields = kept_fields
    return details


#: Role words that cataloging sometimes leaves in parentheses after a
#: name in $a (e.g. "Daly, Pat (editor)"), mapped to the relator term
#: that belongs in $e instead.
_ROLE_IN_A_TERMS = {
    "editor": "editor", "ed.": "editor", "author": "author",
    "translator": "translator", "compiler": "compiler",
    "illustrator": "illustrator", "contributor": "contributor",
    "preface": "writer of preface", "foreword": "writer of foreword",
    "foreward": "writer of foreword", "introduction": "writer of introduction",
}


_ROLE_IN_A_RE = re.compile(
    r"^(?P<name>.*\S)\s*\((?P<role>" + "|".join(
        re.escape(r) for r in _ROLE_IN_A_TERMS) + r")\)\.?\s*$",
    re.IGNORECASE,
)


#: Subfields a 246 carries -- everything else on a 245 ($c, $k, $s, ...)
#: is dropped when a duplicate 245 is moved to a 246.
_246_CODES = frozenset("abfghinp568")


#: A 245 that's really an edition statement ("Abridged ed", "2nd rev. ed.")
#: -- belongs in a 250, not a 246.
_EDITION_ONLY_RE = re.compile(r"\b(ed\.?|edition|rev\.?|reprint)\s*$", re.IGNORECASE)


def _insert_after_tag(fields: list[Field_], new: list[Field_], tag: str) -> list[Field_]:
    """`fields` with `new` inserted after any existing `tag` fields,
    ahead of the next higher tag."""
    at = next((i for i, f in enumerate(fields) if f.tag > tag), len(fields))
    return fields[:at] + new + fields[at:]


def move_duplicate_100_to_700(parsed: ParsedRecord) -> list[str]:
    """A second (or later) 100 on one record -- 100 is Not Repeatable --
    is another person's name in practice (co-author, editor,
    contributor), so it's recoded as a 700 (Added Entry--Personal Name)
    instead of being removed by `strip_duplicate_non_repeatable_fields`.
    The first 100 stays where it is.

    Left alone (so the generic removal still handles it) when it's an
    exact copy of the first 100, or has no real $a. Indicator 1 is kept
    if 0/1/3, otherwise 1 when $a has a comma and 0 if not; indicator 2
    is blank. A trailing "(editor)"-style role on $a moves to $e. $6 is
    dropped (its occurrence number names the old tag and the paired 880
    would need rewriting too). A move whose 700 is already on the record
    just drops the extra 100.

    Returns a list of detail strings, one per field handled (category
    "moved_duplicate_to_added_entry" -- see `main`)."""
    firsts = [f for f in parsed.fields if f.tag == "100" and not f.is_control()]
    if len(firsts) < 2:
        return []
    first = firsts[0]
    existing_700 = [f for f in parsed.fields if f.tag == "700" and not f.is_control()]
    details = []
    new_fields = []
    kept = []
    for f in parsed.fields:
        if f is first or f.tag != "100" or f.is_control():
            kept.append(f)
            continue
        if _fields_content_equal(f, first) or not _has_real_a(f):
            kept.append(f)
            continue
        subs = [(c, d) for c, d in f.subfields if c != "6" and d]
        dropped_6 = len(subs) != len(f.subfields)
        notes = ["dropped $6 link"] if dropped_6 else []
        a_val = next(d for c, d in subs if c == "a")
        role = _ROLE_IN_A_RE.match(a_val)
        if role and not any(c == "e" for c, _ in subs):
            subs = [("a", role.group("name").rstrip(" ,") + ",") if c == "a" and d == a_val
                    else (c, d) for c, d in subs]
            at = max(i for i, (c, _) in enumerate(subs) if c in "abcdq")
            subs.insert(at + 1, ("e", _ROLE_IN_A_TERMS[role.group("role").lower()] + "."))
            notes.append("role moved from $a to $e")
        ind1 = f.indicators[0] if f.indicators[:1] in ("0", "1", "3") else (
            "1" if "," in a_val else "0")
        new = Field_("700", ind1 + " ", subs)
        shown = f"={f.tag}  {f.indicators}{_subfield_preview(f.subfields)}"
        if any(x.subfields == subs and x.indicators == new.indicators for x in existing_700):
            details.append(f"removed duplicate {shown} -- already "
                           "present as a 700 -- NO DATA LOSS")
            continue
        new_fields.append(new)
        existing_700.append(new)
        tail = f" ({'; '.join(notes)})" if notes else ""
        details.append(
            f"moved duplicate {shown} to ={new.tag}  {new.indicators}"
            f"{_subfield_preview(subs)}{tail} -- "
            f"{'DATA LOSS' if dropped_6 else 'NO DATA LOSS'}"
        )
    if details:
        parsed.fields = _insert_after_tag(kept, new_fields, "700")
    return details


def _normalized_title(text: str) -> str:
    return re.sub(r"\W+", "", text.casefold())


def move_duplicate_245_to_246(parsed: ParsedRecord) -> list[str]:
    """A second (or later) 245 on one record -- 245 is Not Repeatable --
    that is really a variant of the title (shortened, alternate,
    cover-style) is recoded as a 246 (Varying Form of Title, indicator 1
    = 3 "no note, added entry", indicator 2 blank) instead of being
    removed by `strip_duplicate_non_repeatable_fields`. The first 245
    stays where it is.

    Deliberately conservative -- the extra 245 is moved only when ALL of
    these hold, anything else is left for the generic removal:
      * it has a real $a and no $6 (the paired 880 would need rewriting)
        and no $c: a statement of responsibility means it's a separate
        title (another volume, a part, a series item), not a variant;
      * its $a doesn't look like an edition statement ("Abridged ed" is a
        250) or start with a stray "0 " (a leaked indicator);
      * the FIRST 245 has no $l, $v, $t or $6: one of those means the
        first 245 is itself a mistagged uniform title or series, so
        which one is the real title can't be told from here;
      * it isn't a normalized copy of a 246 already on the record.
    Subfields a 246 can't carry ($k, $s, ...) are dropped, noted in the
    log line.

    Returns a list of detail strings, one per field moved (category
    "moved_duplicate_to_added_entry" -- see `main`)."""
    firsts = [f for f in parsed.fields if f.tag == "245" and not f.is_control()]
    if len(firsts) < 2:
        return []
    first = firsts[0]
    if any(c in "lvt6" for c, _ in first.subfields):
        return []
    existing = {
        _normalized_title("".join(d for c, d in f.subfields if c in "ab"))
        for f in parsed.fields if f.tag == "246" and not f.is_control()
    }
    details = []
    new_fields = []
    kept = []
    for f in parsed.fields:
        if f is first or f.tag != "245" or f.is_control():
            kept.append(f)
            continue
        codes = {c for c, d in f.subfields if d}
        a_val = next((d for c, d in f.subfields if c == "a" and d), "")
        if (
            _fields_content_equal(f, first) or not _has_real_a(f)
            or "6" in codes or "c" in codes
            or (codes <= {"a"} and _EDITION_ONLY_RE.search(a_val.strip()))
            or re.match(r"0\s", a_val)
        ):
            kept.append(f)
            continue
        subs = [(c, d) for c, d in f.subfields if c in _246_CODES and d]
        dropped = sorted({c for c, d in f.subfields if d and c not in _246_CODES})
        new = Field_("246", "3 ", subs)
        shown = f"={f.tag}  {f.indicators}{_subfield_preview(f.subfields)}"
        key = _normalized_title("".join(d for c, d in subs if c in "ab"))
        if key in existing:
            details.append(f"removed duplicate {shown} -- already "
                           "present as a 246 -- NO DATA LOSS")
            continue
        existing.add(key)
        new_fields.append(new)
        tail = f" (dropped ${', $'.join(dropped)})" if dropped else ""
        details.append(
            f"moved duplicate {shown} to ={new.tag}  {new.indicators}"
            f"{_subfield_preview(subs)}{tail} -- "
            f"{'DATA LOSS' if dropped else 'NO DATA LOSS'}"
        )
    if details:
        parsed.fields = _insert_after_tag(kept, new_fields, "246")
    return details


def _place(fields: list[Field_], new: list[Field_]) -> list[Field_]:
    """`fields` with each of `new` inserted after any existing field of
    its own tag, ahead of the next higher tag."""
    for f in new:
        fields = _insert_after_tag(fields, [f], f.tag)
    return fields


def _is_mistagged_041(f: Field_) -> bool:
    """A 040 that is really a 041 (language codes): it has an $h, or its
    $a is nothing but lowercase three-letter language codes ("eng",
    "gereng")."""
    a = next((d for c, d in f.subfields if c == "a"), "")
    return any(c == "h" for c, _ in f.subfields) or (
        re.fullmatch(r"(?:[a-z]{3})+", a) is not None
    )


def _is_non_agency_040(f: Field_) -> bool:
    """A 040 that isn't a cataloging source at all -- a call number
    ("BS1430.52", with a $b cutter) or an ISBN in $a, or a $b that isn't
    a three-letter language code."""
    a = next((d for c, d in f.subfields if c == "a"), "")
    return (
        (a != "" and not re.fullmatch(r"[A-Za-z][A-Za-z0-9-]*", a))
        or any(c == "b" and not re.fullmatch(r"[A-Za-z0-9-]+", d) for c, d in f.subfields)
    )


def _valid_nonfiling(ind: str, text: str) -> str:
    """`ind` (a nonfiling-character count copied from another field) if the
    characters it would skip in `text` end at a word boundary (a space,
    apostrophe or hyphen -- "The ", "L'"), else "0": a count that cuts
    into a word is a cataloging error that shouldn't be copied along."""
    n = int(ind) if ind.isdigit() else 0
    return str(n) if n == 0 or (n < len(text) and text[n - 1] in " '-") else "0"


def merge_duplicate_040(parsed: ParsedRecord) -> list[str]:
    """040 (Cataloging Source) is Not Repeatable, and a later 040 on a
    record is almost always a modifying agency's stamp ($d) or the
    transcribing agency ($c) the first one lacks -- so its subfields are
    merged into the first 040 instead of being removed along with it.

    Merge rules: $a/$b/$c keep the first value seen (a later, different
    $a or $c is demoted to a $d, a later different $b is dropped); $d and
    $e are added if not already there (a $d naming the same agency as
    $a/$c is redundant and skipped); $6/$8 are ignored. Result order is
    $a $b $c $d... $e. A 040 that is really a 041 (see
    `_is_mistagged_041`, e.g. "1  $aeng$hgrc$dUtOrBLW") has its language
    subfields moved to a new 041 (when the record has none) and its
    agency subfields merged like any other; with a 041 already present
    it is left alone. When every extra 040 is an exact copy of the first,
    nothing is done here (the generic removal summarizes those).

    Returns a list of detail strings, one per record (category
    "merged_duplicate_040" -- see `main`)."""
    f40 = [f for f in parsed.fields if f.tag == "040" and not f.is_control()]
    if len(f40) < 2:
        return []
    odd = [f for f in f40 if _is_mistagged_041(f)]
    rest = [f for f in f40 if not any(f is o for o in odd)]
    junk = [f for f in rest if _is_non_agency_040(f)]
    real = [f for f in rest if not any(f is j for j in junk)]
    if not real:
        return []
    convert = [] if any(f.tag == "041" for f in parsed.fields) else odd
    extras = real[1:]
    if not convert and not junk and all(_fields_content_equal(x, real[0]) for x in extras):
        return []
    base = real[0]
    cur: dict[str, str] = {}
    d_list: list[str] = []
    e_list: list[str] = []
    lost: list[str] = []
    demoted: list[str] = []

    def add_d(value: str, skip_redundant: bool) -> None:
        if value not in d_list and not (skip_redundant and value in (cur.get("a"), cur.get("c"))):
            d_list.append(value)

    def absorb(subs: list[tuple[str, str]], is_base: bool) -> None:
        for c, d in subs:
            if not d:
                continue
            if c in "abc":
                if c not in cur:
                    cur[c] = d
                elif cur[c] != d:
                    if c == "b":
                        lost.append(f"$b{d}")
                    else:
                        demoted.append(f"${c}{d}")
                        add_d(d, False)
            elif c == "d":
                add_d(d, not is_base)
            elif c == "e":
                if d not in e_list:
                    e_list.append(d)
            elif c not in "68":
                lost.append(f"${c}{d}")

    absorb(base.subfields, True)
    for x in extras:
        absorb(x.subfields, False)
    new_041 = []
    for o in convert:
        lang = []
        for c, d in o.subfields:
            if c == "a" and d:
                lang += [("a", d[i:i + 3]) for i in range(0, len(d), 3)]
            elif c == "h" and d:
                lang.append((c, d))
        new_041.append(Field_("041", ("1" if any(c == "h" for c, _ in lang) else "0") + " ", lang))
        absorb([(c, d) for c, d in o.subfields if c in "cde"], False)
        lost.extend(f"${c}{d}" for c, d in o.subfields if c not in "ahcde68" and d)
    lost.extend(
        f"non-agency =040 {j.indicators}{_subfield_preview(j.subfields)}" for j in junk)
    merged = (
        [(c, cur[c]) for c in "abc" if c in cur]
        + [("d", d) for d in d_list] + [("e", e) for e in e_list]
    )
    gone = [id(x) for x in extras + convert + junk]
    before = f"={base.tag}  {base.indicators}{_subfield_preview(base.subfields)}"
    joined = " + ".join(
        f"={x.tag}  {x.indicators}{_subfield_preview(x.subfields)}"
        for x in extras + convert + junk)
    parsed.fields = [f for f in parsed.fields if id(f) not in gone]
    base.subfields = merged
    parsed.fields = _place(parsed.fields, new_041)
    notes = [f"demoted {', '.join(demoted)} to $d"] if demoted else []
    notes += [f"dropped {', '.join(lost)}"] if lost else []
    notes += [f"{len(new_041)} mistagged 041 recoded"] if new_041 else []
    return [
        f"merged {joined} into {before} -> "
        f"={base.tag}  {base.indicators}{_subfield_preview(merged)}"
        f"{' (' + '; '.join(notes) + ')' if notes else ''} -- "
        f"{'DATA LOSS' if lost else 'NO DATA LOSS'}"
    ]


#: Something a serial's cataloger put in a 240 that is really its
#: frequency (310), e.g. "two no. a year from 1998".
_FREQUENCY_RE = re.compile(
    r"\b(?:(?:no|issues?)\.?\s+(?:a|per)\s+(?:year|month|week)|(?:a|per)\s+"
    r"(?:year|month|week)|(?:semi|bi|tri)?(?:monthly|weekly|annual(?:ly)?)|quarterly)\b",
    re.IGNORECASE,
)


_730_FROM_240_CODES = frozenset("adfghklmnoprs012")


def move_duplicate_240_to_730(parsed: ParsedRecord) -> list[str]:
    """A second (or later) 240 -- Not Repeatable -- is another uniform
    title for the record, so it's recoded as a 730 (Added Entry--Uniform
    Title; indicator 1 = the 240's nonfiling count, indicator 2 blank)
    instead of being removed. When its text is simply a part of the 245's
    title it is a variant title and becomes a 246 (`3 0`, "portion of
    title") instead. $6 is dropped.

    Left alone (for the generic removal): an exact copy of the first 240,
    one with no real $a, or one that reads as a frequency statement
    ("three no. a year" -- really a 310). A recode already present on
    the record as a 730/246 just drops the extra.

    Returns a list of detail strings, one per field handled (category
    "moved_duplicate_to_added_entry" -- see `main`)."""
    f240 = [f for f in parsed.fields if f.tag == "240" and not f.is_control()]
    if len(f240) < 2:
        return []
    first = f240[0]
    title_245 = _normalized_title("".join(
        d for f in parsed.fields if f.tag == "245" and not f.is_control()
        for c, d in f.subfields[:6] if c in "ab"
    ))
    seen = {
        _normalized_title(next((d for c, d in f.subfields if c == "a"), ""))
        for f in parsed.fields if f.tag in ("730", "246") and not f.is_control()
    }
    details = []
    new_fields = []
    gone = []
    for f in f240[1:]:
        a_val = next((d for c, d in f.subfields if c == "a" and d), "")
        if _fields_content_equal(f, first) or not _has_real_a(f) or _FREQUENCY_RE.search(a_val):
            continue
        key = _normalized_title(a_val)
        shown = f"={f.tag}  {f.indicators}{_subfield_preview(f.subfields)}"
        gone.append(f)
        if key in seen:
            details.append(f"removed duplicate {shown} -- already "
                           "present as a 730/246 -- NO DATA LOSS")
            continue
        seen.add(key)
        if key and key in title_245:
            new = Field_("246", "30", [(c, d) for c, d in f.subfields if c in "abfghinp" and d])
        else:
            nf = _valid_nonfiling(f.indicators[1:2], a_val)
            new = Field_("730", nf + " ", [
                (c, d) for c, d in f.subfields if c in _730_FROM_240_CODES and d])
        kept_codes = {x for x, _ in new.subfields}
        dropped = sorted({c for c, d in f.subfields if d and c not in kept_codes})
        new_fields.append(new)
        details.append(
            f"moved duplicate {shown} to ={new.tag}  {new.indicators}"
            f"{_subfield_preview(new.subfields)}"
            f"{' (dropped $' + ', $'.join(dropped) + ')' if dropped else ''} -- "
            f"{'DATA LOSS' if dropped else 'NO DATA LOSS'}"
        )
    if details:
        parsed.fields = _place([f for f in parsed.fields if not any(f is g for g in gone)],
                               new_fields)
    return details


_TRAILING_ISBD_RE = re.compile(r"[\s/:;,.]+$")


_PUBLICATION_YEAR_RE = re.compile(r"^\s*c?\[?\s*(?:ca\.\s*)?\d{4}\]?\.?\s*$")


def _strip_isbd(text: str) -> str:
    return _TRAILING_ISBD_RE.sub("", text)


def _ascii_alnum(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.casefold())


def _is_near_duplicate_245(extra: Field_, first: Field_) -> bool:
    """True if `extra` is the first 245 again with different encoding,
    spacing or punctuation (or a corrupted tail): the same non-empty $b
    and $c, or at least 80% similar once reduced to ASCII letters/digits."""
    def text(f: Field_) -> str:
        # a stray leading "0 " is an indicator digit that leaked into $a
        return _ascii_alnum(re.sub(
            r"^0\s+", "", "".join(d for c, d in f.subfields if c in "abc")))

    def sub(f: Field_, code: str) -> str:
        return next((d for c, d in f.subfields if c == code), "")

    if (sub(extra, "b") and sub(extra, "b") == sub(first, "b")
            and sub(extra, "c") == sub(first, "c")):
        return True
    a, b = text(extra), text(first)
    if not (a and b):
        return False
    return (
        len(os.path.commonprefix([a, b])) >= 40
        or SequenceMatcher(None, a, b).ratio() >= 0.8
    )


def recode_misfiled_duplicate_245(parsed: ParsedRecord) -> list[str]:
    """What's left of the duplicate 245s once `move_duplicate_245_to_246`
    has taken the clean variant titles. For each extra 245, the first
    that applies:
      * it is the first 245 again (see `_is_near_duplicate_245`) -- removed,
        no data lost;
      * the FIRST 245 is itself a mistagged uniform title ($l) or series
        ($v) with no $c and the extra is the real title (has $a and $c, no
        $6) -- the extra takes the first 245's place and the first is
        recoded as a 240 (or a 730 if the record has a 130 or 240), or as a
        490 `0 ` (dropped when the series is already on the record);
      * it is a publication statement ($a ending ":", $b, year-only $c) --
        recoded as a 260;
      * it is only an edition statement ("Abridged ed") -- recoded as a
        250, if the record has none;
      * it is a further volume/part title: $n/$p only (the first 245's $a
        is borrowed) or $a plus its own $c -- recoded as a 740 `x2`
        (analytical added entry; $h is kept, $c and any other subfield the 740
        can't carry is dropped and listed).
    Anything else is left for the generic removal.

    Returns a list of detail strings, one per extra 245 handled (category
    "moved_duplicate_to_added_entry", or "moved_duplicate_dropped_subfield"
    when a subfield was dropped -- see `main`).

    Before the volume/part rule: when the FIRST 245 is only a bare $a (no
    $b/$c/$h -- typically an alternate or English title exported ahead of
    the real one) and an extra 245 has $a and $c, the extra is the real
    title and takes the first's place; the first becomes a 246 (or is
    just dropped when the record already has that 246). Nothing is lost."""
    f245 = [f for f in parsed.fields if f.tag == "245" and not f.is_control()]
    if len(f245) < 2:
        return []
    fields = list(parsed.fields)
    tags = {f.tag for f in fields}
    series_keys = {
        _ascii_alnum(next((d for c, d in f.subfields if c == "a"), ""))
        for f in fields if f.tag in ("490", "830") and not f.is_control()
    }
    existing_246 = {
        _normalized_title("".join(d for c, d in f.subfields if c in "ab"))
        for f in fields if f.tag == "246" and not f.is_control()
    }
    existing_250 = [f for f in fields if f.tag == "250" and not f.is_control()]
    existing_26x = {
        _ascii_alnum(next((d for c, d in f.subfields if c == "b"), ""))
        for f in fields if f.tag in ("260", "264") and not f.is_control()
    }
    details = []
    added = []
    first = f245[0]

    def note(src: Field_, new: Field_ | None, why: str, dropped: list[str]) -> str:
        shown = f"={src.tag}  {src.indicators}{_subfield_preview(src.subfields)}"
        tail = f" (dropped ${', $'.join(dropped)})" if dropped else ""
        loss = "DATA LOSS" if dropped else "NO DATA LOSS"
        if new is None:
            return f"removed duplicate {shown} -- {why} -- {loss}"
        return (f"moved duplicate {shown} to ={new.tag}  {new.indicators}"
                f"{_subfield_preview(new.subfields)}{tail} -- {why} -- {loss}")

    for extra in f245[1:]:
        if _fields_content_equal(extra, first):
            continue
        codes = {c for c, d in extra.subfields if d}
        first_codes = {c for c, d in first.subfields if d}
        a_val = next((d for c, d in extra.subfields if c == "a" and d), "")
        b_val = next((d for c, d in extra.subfields if c == "b" and d), "")
        c_val = next((d for c, d in extra.subfields if c == "c" and d), "")
        if _is_near_duplicate_245(extra, first):
            fields = [f for f in fields if f is not extra]
            details.append(note(extra, None, "near-duplicate of the kept 245", []))
        elif first_codes == {"a"} and "a" in codes and "c" in codes and "6" not in codes \
                and _has_real_a(first):
            first_a = next((d for c, d in first.subfields if c == "a" and d), "")
            key = _normalized_title(first_a)
            lang = next((f.content[35:38] for f in parsed.fields
                         if f.tag == "008" and f.content and len(f.content) >= 38), "")
            full = "$c statement of responsibility" + (
                ", $h medium" if "h" in codes else "")
            why = (f"second 245 kept as the real title instead of the first -- it carries the "
                   f"full description ({full})"
                   + (f" and the record's language is '{lang}', not 'eng' (008/35-37)"
                      if lang.isalpha() and lang != "eng" else "")
                   + "; the first 245 was only a bare alternate title")
            idx = next(i for i, f in enumerate(fields) if f is first)
            fields = [f for f in fields if f is not extra]
            fields[idx] = extra
            if key in existing_246:
                details.append(note(first, None, why + ", already on the record as a 246", []))
            else:
                new = Field_("246", "3 ", [("a", _strip_isbd(first_a))])
                existing_246.add(key)
                added.append(new)
                details.append(note(first, new, why, []))
            first = extra
        elif "a" in codes and "c" in codes and "6" not in codes \
                and first_codes & set("lv") and "c" not in first_codes:
            ind2 = _valid_nonfiling(first.indicators[1:2], next(
                (d for c, d in first.subfields if c == "a"), ""))
            if "l" in first_codes:
                subs = [(c, d) for c, d in first.subfields if c in "adfghklmnoprs" and d]
                if tags & {"130", "240"}:
                    new = Field_("730", ind2 + " ", subs)
                else:
                    new = Field_("240", ("1" if tags & {"100", "110", "111"} else "0") + ind2,
                                 subs)
                    tags.add("240")
            else:
                subs = [(c, d) for c, d in first.subfields if c in "avx" and d]
                new = Field_("490", "0 ", subs)
            dropped = sorted({c for c, d in first.subfields if d} - {c for c, _ in new.subfields})
            key = _ascii_alnum(next((d for c, d in subs if c == "a"), ""))
            idx = next(i for i, f in enumerate(fields) if f is first)
            fields = [f for f in fields if f is not extra]
            fields[idx] = extra
            why = "second 245 is the real title and takes its place; first 245 was a mistagged "
            if new.tag == "490" and key and any(key in s or s in key for s in series_keys if s):
                details.append(note(first, None, why + "series already on the record", dropped))
            else:
                if new.tag == "490":
                    series_keys.add(key)
                added.append(new)
                details.append(note(first, new, why + ("uniform title" if "l" in first_codes
                                                       else "series"), dropped))
            first = extra
        elif codes <= {"a", "b", "c"} and {"a", "b", "c"} <= codes \
                and a_val.rstrip().endswith(":") and _PUBLICATION_YEAR_RE.match(c_val):
            year = c_val.strip().rstrip(".")
            new = Field_("260", "  ", [("a", a_val.strip()), ("b", _strip_isbd(b_val) + ","),
                                       ("c", year + ".")])
            fields = [f for f in fields if f is not extra]
            if _ascii_alnum(_strip_isbd(b_val)) in existing_26x:
                details.append(note(extra, None, "publication data already on the record", []))
            else:
                added.append(new)
                existing_26x.add(_ascii_alnum(_strip_isbd(b_val)))
                details.append(note(extra, new, "publication statement keyed as a title", []))
        elif codes == {"a"} and _EDITION_ONLY_RE.search(a_val.strip()) \
                and len(a_val.split()) <= 6 and (
                    not existing_250
                    or _ascii_alnum(a_val) == _ascii_alnum(
                        "".join(d for c, d in existing_250[0].subfields if c == "a"))):
            text = a_val.strip()
            new = Field_("250", "  ", [("a", text if text[-1] in ".]" else text + ".")])
            fields = [f for f in fields if f is not extra]
            if existing_250:
                details.append(note(extra, None, "edition already on the record as a 250", []))
            else:
                added.append(new)
                existing_250.append(new)
                details.append(note(extra, new, "edition statement keyed as a title", []))
        elif "6" not in codes and (
                (not a_val and codes and codes <= {"n", "p", "c"} and codes & {"n", "p"})
                or (a_val and "c" in codes)):
            nf = _valid_nonfiling(extra.indicators[1:2], a_val)
            subs = []
            if a_val:
                joined = a_val.strip() if not b_val else (
                    a_val.strip() + " " + _strip_isbd(b_val)
                    if a_val.rstrip().endswith(":") else _strip_isbd(a_val) + " : "
                    + _strip_isbd(b_val))
                subs.append(("a", _strip_isbd(joined) if not b_val else joined))
            else:
                first_a = _strip_isbd(next((d for c, d in first.subfields if c == "a"), ""))
                subs.append(("a", first_a + "."))
            subs += [(c, _strip_isbd(d) if c in "hp" else d)
                     for c, d in extra.subfields if c in "hnp" and d]
            new = Field_("740", nf + "2", subs)
            fields = [f for f in fields if f is not extra]
            added.append(new)
            same_c = c_val.strip() == next((d for c, d in first.subfields if c == "c"), "").strip()
            lost = sorted(codes - {c for c, _ in new.subfields} - {"b"}
                          - ({"c"} if same_c else set()))
            details.append(note(extra, new, "further volume/part title", lost))
    if details:
        parsed.fields = _place(fields, added)
    return details


def _fields_content_equal(a: Field_, b: Field_) -> bool:
    """True if `a` and `b` carry identical content -- same control
    content, or same indicators and subfields for a data field. Used
    by `strip_duplicate_non_repeatable_fields` to tell a real duplicate
    (safe to drop) from a removed field that merely shares a tag."""
    if a.is_control() or b.is_control():
        return a.is_control() == b.is_control() and (a.content or "") == (b.content or "")
    return a.indicators == b.indicators and a.subfields == b.subfields


def load_tag_list(path: str) -> set[str]:
    """Load a tag list from an external file (one tag per line; blank
    lines and lines starting with # are ignored) -- used for both
    `strip_missing_required_a` (see required_a_tags.txt) and
    `strip_duplicate_non_repeatable_fields` (see
    non_repeatable_tags.txt). Kept outside the script on purpose --
    both lists involve some judgment call, not something to hardcode."""
    tags = set()
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.split("#", 1)[0].strip()
            if line:
                tags.add(line)
    return tags


_PUNCTUATION_ONLY_A_RE = re.compile(r"^[^\w]*$", re.UNICODE)


def _is_punctuation_only(data: str) -> bool:
    """True if `data` has no letters or digits (unicode-aware), i.e. it's
    made up entirely of punctuation/symbols/whitespace -- a $a like "." or
    "--" that carries no actual content."""
    return bool(data) and bool(_PUNCTUATION_ONLY_A_RE.match(data))


#: "Blank" as FOLIO sees it: Java `String.trim()` removes only characters at or
#: below U+0020 (space, tab, newline, other controls). A no-break space, ideographic
#: space or zero-width space is NOT blank to FOLIO and loads (live test 2026-12-18,
#: part 4), so Python's Unicode `\s` is deliberately not used.
_WHITESPACE_ONLY_RE = re.compile(r"[\x00-\x20]+\Z")

#: FOLIO's contributor-name clean-up removes exactly ONE trailing "." "," or "\\" after
#: trimming (live tests 2026-12-18, parts 4-5). ".." ".," ". ," "-." keep a character and
#: load; "; : / = + - ( )" and the rest of the punctuation are not stripped and load.
_FOLIO_NAME_END_CHARS = ".,\\"
_FOLIO_NAME_TRIM = "".join(chr(c) for c in range(0x21))


def _folio_name_unusable(data: str) -> bool:
    """True if `data` leaves FOLIO no contributor-name text: trimmed
    (<= U+0020), then ONE trailing . , or backslash removed, nothing is left."""
    s = data.strip(_FOLIO_NAME_TRIM)
    if s and s[-1] in _FOLIO_NAME_END_CHARS:
        s = s[:-1].strip(_FOLIO_NAME_TRIM)
    return not s


def strip_whitespace_only_010_a(parsed: ParsedRecord) -> list[str]:
    """Remove a 010 (LCCN) $a that's present but made up entirely of
    whitespace (e.g. a single space) -- confirmed against a live FOLIO
    Data Import run (default "Create instance and SRS MARC Bib" job
    profile) to be the one 010 $a condition that actually breaks
    import: the mapping rules apply a `trim` to $a before setting
    identifiers.value, so a whitespace-only $a trims to "" and FOLIO's
    instance schema then rejects the record with "identifiers[0].value
    must not be null" -- the whole record is discarded, not just the
    $a.

    Deliberately narrow, and deliberately does NOT touch any of these
    (each one was tested the same way and confirmed to import
    successfully as-is, so "fixing" them would just be data loss for
    no import-safety benefit):

      * No $a at all (e.g. a 010 with only $z) -- FOLIO's mapper simply
        produces no LCCN identifier; the $z (Canceled/Invalid LCCN)
        still maps fine.
      * $a entirely empty (zero-length) -- same outcome as no $a at
        all; FOLIO doesn't even treat it as a mappable occurrence.
      * $a that's punctuation-only (e.g. "." or "--") but not
        whitespace -- `trim` only strips leading/trailing whitespace,
        so this survives trim and maps to a real (if junk-looking)
        LCCN identifier. Still worth flagging for data quality
        elsewhere, but it does not break import, so it's out of scope
        here.

    Only the $a subfield itself is removed -- not the whole 010 field,
    so a $z (Canceled/Invalid LCCN) riding along in the same field is
    always preserved. If removing $a leaves the field with no
    subfields at all, the now-empty field is dropped too."""
    details = []
    kept_fields = []
    for f in parsed.fields:
        if f.is_control() or f.tag != "010":
            kept_fields.append(f)
            continue
        if not any(
            code == "a" and _WHITESPACE_ONLY_RE.match(data)
            for code, data in f.subfields
        ):
            kept_fields.append(f)
            continue
        before = "".join(f"${code}{data}" for code, data in f.subfields)
        remaining = [
            (code, data)
            for code, data in f.subfields
            if not (code == "a" and _WHITESPACE_ONLY_RE.match(data))
        ]
        if remaining:
            f.subfields = remaining
            kept_fields.append(f)
            after = "".join(f"${code}{data}" for code, data in remaining)
            details.append(
                f"removed =010  {f.indicators}{before}\t(whitespace-only $a removed; "
                f"now {f.indicators}{after})"
            )
        else:
            details.append(
                f"removed =010  {f.indicators}{before}\t(whitespace-only $a removed; "
                "nothing else left in the field, so the field itself was dropped)"
            )
    parsed.fields = kept_fields
    return details


#: The other tags FOLIO's default MARC-bib-to-instance mapping rules turn into
#: identifiers.value (010 has its own function above). Same trim-then-null
#: failure as 010, so the same repair.
IDENTIFIER_TAGS_WITH_A = ("019", "020", "022", "024", "028", "035", "074")


def strip_whitespace_only_identifier_a(parsed: ParsedRecord) -> list[str]:
    """`strip_whitespace_only_010_a` for the remaining identifier tags
    (`IDENTIFIER_TAGS_WITH_A`: 019, 020, 022, 024, 028, 035, 074). A $a
    that's present but entirely whitespace trims to "" in FOLIO's mapper
    and the instance is rejected ("identifiers[N].value must not be
    null"), discarding the whole record. Only that $a is removed; any
    other subfield ($z, $q, $c, ...) stays, and the field is dropped only
    if nothing else was in it. Other subfield codes are deliberately left
    alone: only $a was confirmed to break import (on 010)."""
    details = []
    kept_fields = []
    for f in parsed.fields:
        if (f.is_control() or f.tag not in IDENTIFIER_TAGS_WITH_A
                or not any(code == "a" and _WHITESPACE_ONLY_RE.match(data)
                           for code, data in f.subfields)):
            kept_fields.append(f)
            continue
        before = "".join(f"${code}{data}" for code, data in f.subfields)
        remaining = [
            (code, data) for code, data in f.subfields
            if not (code == "a" and _WHITESPACE_ONLY_RE.match(data))
        ]
        if remaining:
            f.subfields = remaining
            kept_fields.append(f)
            after = "".join(f"${code}{data}" for code, data in remaining)
            details.append(
                f"removed ={f.tag}  {f.indicators}{before}\t(whitespace-only $a removed; "
                f"now {f.indicators}{after})"
            )
        else:
            details.append(
                f"removed ={f.tag}  {f.indicators}{before}\t(whitespace-only $a removed; "
                "nothing else left in the field, so the field itself was dropped)"
            )
    parsed.fields = kept_fields
    return details


_WHITESPACE_RUN_RE = re.compile(r"\s+")


def _normalize_010_value(value: str) -> str:
    """Strip ALL whitespace from a 010 subfield value (not just leading/
    trailing) -- used both to compare 010 $a/$z/$b values across a
    record's multiple 010 fields and as the actual stored form once
    `dedupe_010_fields` has decided which value survives. LCCNs are
    conventionally padded with leading spaces to a fixed width (e.g.
    "  2013008343"); that padding is formatting, not data, so the
    surviving value is always the stripped one."""
    return _WHITESPACE_RUN_RE.sub("", value)


#: Prefixes the LC "Structure of the LC Control Number" page
#: (https://www.loc.gov/marc/lccn_structure.html) gives for MARC records.
#: Bibliographic ones exist only in Structure A (pre-2001 numbers);
#: authority and classification ones (n, nb, ..., cf, ct) are valid in
#: both structures. Always lowercase in MARC.
_LCCN_AUTH_CLASS_PREFIXES = frozenset(
    "n nb nr no sh sj sp cf ct".split()
)


_LCCN_BIB_PREFIXES = frozenset(
    "a ac af afl agr bi br bs c ca cad cd clc cs cx cy d do e es f fi fia "
    "fie g gm gs h ha he hew hex it int j ja jx k kx l llh ltf m ma map med "
    "mic mid mie mif mm mp mpa ms mus ncn ne nex no ntc nuc or pa pho php "
    "phq po pp r ra rc re ru s sa sax sc sd sf sg sn ss su tb tmp um unk w "
    "war x z".split()
)


#: Structure A (1898-2000): prefix, 2-digit year, 6-digit serial, then
#: (bibliographic only) optional "/SUFFIX" identifiers and an optional
#: revision date: "//r74" with no suffix, "/r743" after one.
_LCCN_A_RE = re.compile(
    r"^([a-z]{0,3})(\d{2})(\d{6})(?:/[A-Z]+)*(?:/{1,2}r\d{2,3})?$"
)


#: Structure B (2001-): prefix of at most 2 letters, 4-digit year,
#: 6-digit serial, nothing after.
_LCCN_B_RE = re.compile(r"^([a-z]{0,2})(\d{4})(\d{6})$")


def _lccn_year_serial(norm: str) -> tuple[int, int] | None:
    """(year, serial) if `norm` -- a 010 $a with whitespace already
    stripped -- is a valid LCCN under the LC structure rules, else None.
    Strict: lowercase prefix, no hyphen (LC never stores it), 6-digit
    serial, and a prefix that the LC page lists for that structure. A
    2-digit year's century is decided by the serial, per the page's
    table (98 -> 18xx below 3000, 99 -> 18xx below 6000, 00 -> 19xx
    below 8000, otherwise 19xx; 00 at 8000+ is 2000)."""
    m = _LCCN_A_RE.match(norm)
    if m:
        prefix, yy, serial_s = m.groups()
        if prefix and prefix not in (
            _LCCN_BIB_PREFIXES | _LCCN_AUTH_CLASS_PREFIXES
        ):
            return None
        yy_i, serial = int(yy), int(serial_s)
        if yy_i == 98:
            year = 1898 if serial < 3000 else 1998
        elif yy_i == 99:
            year = 1899 if serial < 6000 else 1999
        elif yy_i == 0:
            year = 1900 if serial < 8000 else 2000
        else:
            year = 1900 + yy_i
        return year, serial
    m = _LCCN_B_RE.match(norm)
    if m:
        prefix, year_s, serial_s = m.groups()
        if prefix and prefix not in _LCCN_AUTH_CLASS_PREFIXES:
            return None
        year = int(year_s)
        if year < 2001:
            return None
        return year, int(serial_s)
    return None


def is_valid_lccn(value: str) -> bool:
    """True if a 010 $a value (whitespace ignored) is a valid LCCN under
    the LC structure rules -- see `_lccn_year_serial`."""
    return _lccn_year_serial(_normalize_010_value(value)) is not None


def _010_a_sort_key(norm: str) -> tuple[int, int, int]:
    """Sort key for a normalized 010 $a value, used by
    `dedupe_010_fields` to pick which of several genuinely different
    values survives as $a (the largest key wins):

      1. A valid LCCN (see `_lccn_year_serial`) always beats anything
         else -- a value that isn't a valid LCCN never takes $a from one
         that is, however new or large it looks.
      2. Among valid LCCNs, the newest year, then the highest serial.

    Among values that are not valid LCCNs, their digits read as one
    integer (-1 if there are none) just so the choice is deterministic."""
    ys = _lccn_year_serial(norm)
    if ys is None:
        digits = "".join(ch for ch in norm if ch.isdigit())
        return (0, int(digits) if digits else -1, 0)
    return (1, ys[0], ys[1])


def dedupe_010_fields(parsed: ParsedRecord) -> list[str]:
    """Collapse a record's multiple 010 (LCCN) fields -- or a single 010
    with more than one $a, which is rarer but does happen -- down to
    exactly one. MARC21 (and FOLIO) treat 010 as Not Repeatable, but
    duplicates show up in practice: almost always the same LCCN typed
    twice (sometimes with different padding), occasionally a genuinely
    different number, sometimes a $a on one occurrence and only a $z
    (Canceled/Invalid LCCN) or $b (NUCMC control number -- rare, and
    treated identically to $z here) on another.

    Deliberately its own repair rather than relying on
    `strip_duplicate_non_repeatable_fields`: that generic pass would
    just keep the first 010 and silently drop every other one whole --
    $z/$b included -- which is exactly the data this function exists to
    save. (non_repeatable_tags.txt deliberately excludes "010" for this
    reason, and this function must run before that one.)

    Must also run after `strip_whitespace_only_010_a`: a 010 $a that's
    nothing but whitespace needs to already be gone before this looks
    at what's left on the field.

    Rules:

      * Every $a across all of the record's 010 fields (including more
        than one within the same field) is compared with its whitespace
        fully stripped. If they all normalize the same, that's NO DATA
        LOSS -- only formatting differed -- and the stripped value is
        what's kept.
      * If two or more $a values normalize to genuinely different
        values, the best one (see `_010_a_sort_key`: normal-looking
        LCCN first, then newest year) is kept as $a and every other one is moved to a $z (nothing is
        lost, though a $z asserts "canceled/invalid", which hasn't been
        verified for these). Always logged in detail naming every
        value moved.
      * Every $z and $b from every 010 on the record is carried onto
        the single surviving field, each normalized the same way and
        de-duplicated (separately per code) -- so a $z or $b is never
        lost just because it happened to live on a different 010 than
        the $a that survived, or because another 010 had no $a at all.
        The exception is a $z that normalizes to the same value as the
        surviving $a: a Canceled/Invalid LCCN identical to the LCCN
        that's actually being kept is a contradiction, not useful
        data, so that $z is dropped too. ($b -- NUCMC control number --
        isn't an LCCN-cancellation marker, so it's kept even if it
        happens to match $a.)

    A record with only one 010, carrying only one $a, is untouched
    (the common case -- nothing to merge) unless that same field also
    carries a $z matching $a, which is still dropped as a
    contradiction."""
    tag_fields = [f for f in parsed.fields if f.tag == "010" and not f.is_control()]
    if not tag_fields:
        return []
    total_a = sum(1 for f in tag_fields for code, _ in f.subfields if code == "a")
    if len(tag_fields) == 1 and total_a <= 1:
        only_field = tag_fields[0]
        only_a = next((d for c, d in only_field.subfields if c == "a"), None)
        only_a_norm = _normalize_010_value(only_a) if only_a is not None else None
        has_z_matching_a = only_a_norm is not None and any(
            c == "z" and _normalize_010_value(d) == only_a_norm
            for c, d in only_field.subfields
        )
        if not has_z_matching_a:
            return []

    kept_field = tag_fields[0]
    tag_field_ids = {id(f) for f in tag_fields}

    a_values: list[str] = []
    zb_values: list[tuple[str, str]] = []
    for f in tag_fields:
        for code, data in f.subfields:
            if code == "a":
                a_values.append(data)
            elif code in ("z", "b"):
                zb_values.append((code, data))

    distinct_a_norms: list[str] = []
    for raw in a_values:
        norm = _normalize_010_value(raw)
        if norm not in distinct_a_norms:
            distinct_a_norms.append(norm)

    if distinct_a_norms:
        surviving_a = max(distinct_a_norms, key=_010_a_sort_key)
        dropped_a_norms = [n for n in distinct_a_norms if n != surviving_a]
    else:
        surviving_a = None
        dropped_a_norms = []

    seen_zb: dict[str, set[str]] = {"z": set(), "b": set()}
    kept_zb: list[tuple[str, str]] = []
    for code, raw in zb_values:
        norm = _normalize_010_value(raw)
        if code == "z" and norm == surviving_a:
            continue
        if norm in seen_zb[code]:
            continue
        seen_zb[code].add(norm)
        kept_zb.append((code, norm))

    # Every non-surviving $a is moved to $z rather than discarded, so no
    # LCCN is ever lost (appended after the existing $z/$b, de-duplicated
    # against the $z values already kept).
    for norm in dropped_a_norms:
        if norm not in seen_zb["z"]:
            seen_zb["z"].add(norm)
            kept_zb.append(("z", norm))

    new_subfields = ([("a", surviving_a)] if surviving_a is not None else []) + kept_zb

    before = "; ".join(
        f.indicators + "".join(f"${c}{d}" for c, d in f.subfields) for f in tag_fields
    )
    after = "".join(f"${c}{d}" for c, d in new_subfields)

    if dropped_a_norms:
        detail = (
            f"merged {len(tag_fields)} =010 field(s) [{before}] into one "
            f"({kept_field.indicators}{after}) -- kept $a{surviving_a}, "
            f"moved {', '.join(f'$a{a}' for a in dropped_a_norms)} to $z "
            "(different LCCN, status unverified) -- all values retained"
        )
    else:
        detail = (
            f"merged {len(tag_fields)} =010 field(s) [{before}] into one "
            f"({kept_field.indicators}{after}) -- NO DATA LOSS"
        )

    merged_field = Field_(tag="010", indicators=kept_field.indicators, subfields=new_subfields)

    new_fields: list[Field_] = []
    inserted = False
    for f in parsed.fields:
        if id(f) in tag_field_ids:
            if not inserted:
                new_fields.append(merged_field)
                inserted = True
            continue
        new_fields.append(f)
    parsed.fields = new_fields

    return [detail]


def flag_880_missing_6(parsed: ParsedRecord) -> list[str]:
    """Flag (detect-only, nothing is removed) every 880 (Alternate Graphic
    Representation) with no usable $6. The $6 is the only subfield an 880 requires: it carries the
    linking data (tag-occurrence/script) tying the 880 to the field it
    represents, so an 880 without one is orphaned and cannot be used.
    $a is NOT required (an 880 mirrors whatever subfields its linked
    field has). A $6 that is empty or whitespace-only counts as missing.

    A field with no non-empty subfield at all is not reported; otherwise a
    line describing the field is returned (category "flagged_880_missing_6"
    -- see `main`). The field is KEPT: a FOLIO load test showed the record
    imports fine with an orphan 880, so removing it only loses the
    vernacular text. NO DATA LOSS.
    """
    details = []
    for f in parsed.fields:
        if f.is_control() or f.tag != "880":
            continue
        if any(code == "6" and data.strip() for code, data in f.subfields):
            continue
        if any(data for code, data in f.subfields):
            body = _log_preview("".join(f"${code}{data}" for code, data in f.subfields))
            details.append(
                f"=880  {f.indicators}{body}	(missing required $6; field kept -- "
                "FOLIO loads it)"
            )
    return details


#: Longest run of a field's own text a log line may quote before it is
#: cut short with "..." -- a whole field (a long 505, a 700 $t that is a
#: full transcribed title) makes the log unreadable, and the first 40
#: characters are plenty to find the field again in the record.
_LOG_PREVIEW_CHARS = 40


def _log_preview(text: str) -> str:
    """`text` cut to its first `_LOG_PREVIEW_CHARS` characters (plus
    "..." if anything was cut), for quoting field content in a log line."""
    if len(text) <= _LOG_PREVIEW_CHARS:
        return text
    return text[:_LOG_PREVIEW_CHARS] + "..."


def _subfield_preview(subfields: list[tuple[str, str]]) -> str:
    """The "$a...$b..." text of `subfields`, cut by `_log_preview`."""
    return _log_preview("".join(f"${code}{data}" for code, data in subfields))


def strip_missing_required_a(
    parsed: ParsedRecord,
    required_a_tags: set[str],
    valid_codes: frozenset[str] = frozenset({"a"}),
    keep_with_name_text: bool = False,
) -> list[str]:
    """Remove data fields whose tag is in `required_a_tags` (see
    required_a_tags.txt) but that lack a non-empty, non-punctuation-only $a
    subfield, which is required there. A $a whose content is nothing but
    punctuation (e.g. "." or "--") carries no real data and is treated the
    same as a missing $a.

    `valid_codes` -- normally just {"a"} -- lets a caller widen this to a
    small set of interchangeable codes for the rare tag where $a has a
    recognized alternate: e.g. holdings 853/854/855 (Captions and
    Pattern), which traditionally require $a (or its alternate $g) but
    also allow $i alone for a chronology-only pattern with no
    enumeration captions at all (see `repair_holdings_records`, which
    passes {"a", "g", "i"} for exactly these three tags).

    A field that's entirely empty (no non-empty subfield at all, e.g. a bare
    "$a" with nothing after it and nothing else in the field) is removed
    silently -- there's nothing to lose. A field that has some other
    non-empty subfield data (including a punctuation-only $a) is also
    removed (per the same missing-required-$a rule) but is NOT silent: a
    line describing exactly what was discarded is returned (category
    "field_removed_because_missing_a" -- see `main`) so the caller can log it before the
    content is gone for good.

    The quoted field text in the log line is cut to its first 40
    characters (see `_log_preview`).
    """
    details = []
    kept = []
    code_label = "/".join(f"${c}" for c in sorted(valid_codes))
    for f in parsed.fields:
        if f.is_control() or f.tag not in required_a_tags:
            kept.append(f)
            continue
        usable = _folio_name_unusable if keep_with_name_text else _is_punctuation_only
        if any(
            code in valid_codes and data and not usable(data)
            for code, data in f.subfields
        ):
            kept.append(f)
            continue
        if keep_with_name_text and _has_name_text(f):
            kept.append(f)      # no usable $a, but FOLIO still gets a name: loads
            continue
        if any(data for code, data in f.subfields):
            body = "".join(f"${code}{data}" for code, data in f.subfields)
            body = _log_preview(body)
            reason = (
                f"{code_label} is punctuation only"
                if any(code in valid_codes and data for code, data in f.subfields)
                else f"missing required {code_label}"
            )
            details.append(
                f"removed ={f.tag}  {f.indicators}{body}\t({reason}; "
                "content discarded)"
            )
        # else: field was entirely empty -- drop it without logging
    parsed.fields = kept
    return details


#: The only required-$a tags whose field is REMOVED when $a is missing: a live
#: FOLIO import (2026-12-16) rejects the whole record over these. Every other
#: tag in required_a_tags.txt (1xx, 6xx, ...) loads without $a, so it is only
#: flagged -- see `flag_missing_required_a`.
REMOVE_IF_MISSING_A_TAGS = frozenset({"700", "710", "711", "720"})


#: Subfields that, with no usable $a, still give FOLIO name text for the contributor,
#: so the field loads. Measured by a live FOLIO import on 2026-12-16 with an empty $a
#: plus ONE other subfield at a time, every valid subfield per tag. Fails with only:
#: 700/710 e m o r s x 0 4; 711 e j q s x 0 4. 720 has no such subfield.
NAME_SUBFIELDS = {
    "700": frozenset("bcdfgjklnpqtu"),
    "710": frozenset("bcdfgklnptu"),
    "711": frozenset("cdfgklnptu"),
    "720": frozenset(),
    # 100/110/111 with a whitespace/punctuation-only $a fail the same way (live test 2026-12-16)
    "100": frozenset("bcdfgjklnpqtu"),
    "110": frozenset("bcdfgklnptu"),
    "111": frozenset("cdfgklnptu"),
}


def _has_name_text(f: Field_) -> bool:
    codes = NAME_SUBFIELDS.get(f.tag, frozenset())
    return any(
        code in codes and data and not _folio_name_unusable(data)
        for code, data in f.subfields
    )


def _has_folio_name_a(f: Field_) -> bool:
    """True if `f` has a $a FOLIO can build a contributor name from."""
    return any(code == "a" and data and not _folio_name_unusable(data)
               for code, data in f.subfields)


def strip_unusable_1xx_a(
    parsed: ParsedRecord, tags: frozenset[str] = frozenset({"100", "110", "111"})
) -> list[str]:
    """FOLIO rejects a 100/110/111 whose $a is present but only whitespace or
    punctuation (it tries to build a contributor name from it) unless another
    name-bearing subfield is there (`NAME_SUBFIELDS`); with the $a absent or
    empty the field loads. Remove just that junk $a, keep the rest of the field
    (category "removed_unusable_1xx_a"; nothing of value is lost)."""
    details = []
    for f in parsed.fields:
        if (f.is_control() or f.tag not in tags or _has_folio_name_a(f)
                or _has_name_text(f)):
            continue
        junk = [(code, data) for code, data in f.subfields
                if code == "a" and data and _folio_name_unusable(data)]
        if not junk:
            continue
        body = _log_preview("".join(f"${code}{data}" for code, data in f.subfields))
        f.subfields = [sf for sf in f.subfields if sf not in junk]
        details.append(
            f"=={f.tag}  {f.indicators}{body}\t(unusable $a {junk[0][1]!r} removed; no other "
            "name subfield, FOLIO rejects the field otherwise)")
    return details


def remove_1xx_without_name(
    parsed: ParsedRecord, tags: frozenset[str] = frozenset({"100", "110", "111"})
) -> list[str]:
    """Remove a 100/110/111 that has no name text FOLIO can use: the $a is absent,
    empty or unusable (`_folio_name_unusable`) AND no name-bearing subfield
    (`NAME_SUBFIELDS`) is left. Live Data Import loads, 2026-12-18: bugfest-sunflower
    silently drops the empty contributor and loads the record, bugfest-trillium
    rejects the WHOLE record (`must not be null [contributors[0].name]`), and an
    unusable $a is rejected by both. Only $e/$0/$4 (and $j/$q for a 111) can be
    lost, none of which names anyone. A field with no data at all is left to
    `strip_empty_fields` (category "removed_1xx_without_name")."""
    details = []
    kept = []
    for f in parsed.fields:
        if (f.is_control() or f.tag not in tags or _has_folio_name_a(f)
                or _has_name_text(f)
                or not any(data for _code, data in f.subfields)):
            kept.append(f)
            continue
        body = _log_preview("".join(f"${code}{data}" for code, data in f.subfields))
        details.append(
            f"removed ={f.tag}  {f.indicators}{body}\t(no usable name: $a absent, empty or "
            "unusable and no name-bearing subfield; content discarded)")
    parsed.fields = kept
    return details


def flag_missing_required_a(parsed: ParsedRecord, tags: set[str]) -> list[str]:
    """Detect-only counterpart of `strip_missing_required_a`: report each data
    field in `tags` that lacks a non-empty, non-punctuation-only $a but keep it
    (category "missing_required_a_flagged"). A field with no data at all is
    skipped; `strip_empty_fields` deals with those."""
    details = []
    for f in parsed.fields:
        if f.is_control() or f.tag not in tags or _has_real_a(f):
            continue
        if not any(data for _code, data in f.subfields):
            continue
        body = _log_preview("".join(f"${code}{data}" for code, data in f.subfields))
        details.append(
            f"=={f.tag}  {f.indicators}{body}\t(no usable $a; field kept -- FOLIO loads it)")
    return details


def _has_real_a(f: Field_) -> bool:
    """True if `f` has a $a with content that isn't punctuation only."""
    return any(
        code == "a" and data and not _is_punctuation_only(data)
        for code, data in f.subfields
    )


#: Tags `recode_title_only_7xx_to_730` looks at: a name-title added entry
#: whose name was never entered.
_TITLE_ONLY_7XX_TAGS = frozenset({"700", "710", "711"})


#: Subfields that mean the same thing in a 730 as in the 7XX name-title
#: field they came from -- the title-of-work subfields plus the
#: control/link ones. Deliberately excludes everything that describes the
#: (missing) name itself ($b $c $d $e $j $q $u $4, ...), and $6 (its
#: "700-01" occurrence number names the old tag, and the paired 880 would
#: need rewriting too).
_730_CODES = frozenset("tfghiklmnoprsx012358")


#: Leading English articles skipped in filing, as 730 indicator 1.
_ENGLISH_ARTICLES = ("the ", "an ", "a ")


def _nonfiling_count(title: str, english: bool) -> int:
    """Characters of a leading English article ("The ", "An ", "A ")
    in `title` that a 730 should skip in filing -- 0 unless the record's
    language is English (an "A " or "An " could be a word in another
    language)."""
    if not english:
        return 0
    low = title.lower()
    for article in _ENGLISH_ARTICLES:
        if low.startswith(article) and len(title) > len(article):
            return len(article)
    return 0


def recode_title_only_7xx_to_730(parsed: ParsedRecord) -> list[str]:
    """Recode a 700/710/711 that has a $t (title of a work) but no real $a
    (name) as a 730 (Added Entry--Uniform Title). Such a field is invalid
    as a name-title entry, and `strip_missing_required_a` would otherwise
    remove it, losing the title -- seen in the wild on bound collections of
    pamphlets, where the cataloger entered an analytical title for an
    anonymous work in the same 700 pattern as its attributed siblings.

    Only done when the field has exactly one non-empty $t and every other
    non-empty subfield is one a 730 also carries (`_730_CODES`, e.g. $f
    date of work); otherwise the field is left alone for
    `strip_missing_required_a`. A punctuation-only or empty $a is dropped
    in the conversion. The $t becomes the 730's $a; indicator 1 is the
    nonfiling count (leading English article, if the record is
    English -- 008/35-37 "eng"), indicator 2 is 2 (analytical entry).
    The new 730 is placed after any existing 730s, ahead of the next
    higher tag, the converted fields keeping their relative order.

    Returns at most one detail string per record: the first field
    recoded, plus " and N more" when there were others (category
    "recoded_title_only_7xx_to_730" -- see `main`)."""
    english = any(
        f.tag == "008" and f.is_control() and (f.content or "")[35:38] == "eng"
        for f in parsed.fields
    )
    details = []
    kept = []
    converted = []
    for f in parsed.fields:
        if f.is_control() or f.tag not in _TITLE_ONLY_7XX_TAGS or _has_real_a(f):
            kept.append(f)
            continue
        subs = [(code, data) for code, data in f.subfields if code != "a" and data]
        titles = [data for code, data in subs if code == "t"]
        if (
            len(titles) != 1
            or _is_punctuation_only(titles[0])
            or any(code not in _730_CODES for code, data in subs)
        ):
            kept.append(f)
            continue
        new_subs = [("a" if code == "t" else code, data) for code, data in subs]
        new = Field_(
            "730", f"{_nonfiling_count(titles[0], english)}2", new_subs
        )
        converted.append(new)
        details.append(
            f"={f.tag}  {f.indicators}: {_subfield_preview(subs)} recoded to "
            f"={new.tag}  {new.indicators}: {_subfield_preview(new_subs)}"
        )
    if converted:
        at = next((i for i, f in enumerate(kept) if f.tag > "730"), len(kept))
        parsed.fields = kept[:at] + converted + kept[at:]
    if len(details) > 1:
        details = [f"{details[0]} and {len(details) - 1} more"]
    return details


#: Tags `recode_6xx_b_to_a` looks at: topical/geographic/genre headings,
#: where $b is obsolete (it once held the term following a place-name
#: entry element) -- unlike 600/610/611, where $b is a real, different
#: part of the name.
_B_TO_A_6XX_TAGS = frozenset({"650", "651", "655"})


def recode_6xx_b_to_a(parsed: ParsedRecord) -> list[str]:
    """Recode a 650/651/655 that has no real $a, but starts with a single
    $b, so that $b becomes the $a -- the heading term was simply
    mis-coded (e.g. `650 0 $bPhilosophy$vEarly works to 1800`), and
    `strip_missing_required_a` would otherwise remove the whole field.
    A punctuation-only or empty $a is dropped in the conversion. Returns a
    list of detail strings, one per field recoded (category
    "recoded_6xx_b_to_a" -- see `main`)."""
    details = []
    for f in parsed.fields:
        if f.is_control() or f.tag not in _B_TO_A_6XX_TAGS or _has_real_a(f):
            continue
        subs = [(code, data) for code, data in f.subfields if code != "a" and data]
        if (
            not subs
            or subs[0][0] != "b"
            or _is_punctuation_only(subs[0][1])
            or sum(1 for code, _ in subs if code == "b") != 1
        ):
            continue
        new_subs = [("a", subs[0][1])] + subs[1:]
        details.append(
            f"={f.tag}  {f.indicators}: $b recoded to $a -- "
            f"{_subfield_preview(new_subs)}"
        )
        f.subfields = new_subs
    return details


#: --recover-miscoded-subfields: every recovery below is a GUESS (category
#: "recovered_miscoded_subfield", NEEDS REVIEW) that keeps content the
#: removal checks would otherwise discard. The parenthetical in each log
#: line is kept to <= 25 characters: what broke, then what was done.
_CTX_UPPERCASE = "uppercase code -> lower"
_CTX_DOUBLED = "doubled $ removed"
_CTX_VOLUME = "volume joined to $a"
_CTX_T_TO_A = "$t miscoded; now $a"
_CTX_SOLE_TEXT = "sole text; now $a"
_CTX_PIPE = "pipe restored in text"

#: Subfields that hold a control number or link, never running text.
_NON_TEXT_CODES = frozenset("012345678w")

_HEADING_6XX_TAGS = frozenset(
    {"600", "610", "611", "630", "647", "648", "650", "651", "655"}
)

#: A 6XX subdivision this short list names is a form subdivision ($v);
#: any other lost-code 6XX subdivision is guessed to be a general one ($x).
_FORM_SUBDIVISIONS = frozenset(
    {"fiction", "poetry", "textbooks", "study guides", "readers"}
)

#: Item-data field: 999, or 949 once --move-999-to-949 has renamed it.
_ITEM_TAGS = frozenset({"999", "949"})

#: ".P. Putnam" after a capital "G": initials, so the capital is text, not a code.
_INITIALS_RE = re.compile(r"\.[A-Z]\.")

#: Title-only fields whose $t is taken to be a miscoded $a.
_TITLE_A_TAGS = frozenset({"130", "240"})

#: Headings whose single text subfield is promoted to $a.
_SOLE_TEXT_A_TAGS = frozenset({"650", "651", "655"})


def _guess_lost_code(
    tag: str, out: list[tuple[str, str]], later: list[tuple[str, str]], text: str
) -> str | None:
    """The code a subfield most likely lost, given its field's `tag`, the
    subfields already kept (`out`), the ones after it (`later`) and the
    recovered `text` (code character plus data), or None when there is no
    sound guess."""
    has_a = any(c == "a" for c, _ in out + later)
    if not out and not has_a:
        return "a"
    prev = out[-1][1].rstrip() if out else ""
    if tag == "245":
        if prev.endswith("/"):
            return "c"
        if (re.match(r"\[[^\]]+\]\s*/?$", text)
                and not any(c == "h" for c, _ in out + later)):
            return "h"
    elif tag in _HEADING_6XX_TAGS:
        return "v" if text.lower().rstrip(". ") in _FORM_SUBDIVISIONS else "x"
    elif tag in ("050", "090"):
        if text.startswith("."):
            return "b"
    elif tag in ("260", "264"):
        if re.match(r"\[?\d", text):
            return "c"
        if has_a and not any(c == "b" for c, _ in out + later):
            return "b"
    elif tag in ("700", "710", "711"):
        if has_a and not any(c == "t" for c, _ in out + later):
            return "t"
    return None


def _is_pipe_split(
    code: str, data: str, out: list[tuple[str, str]]
) -> bool:
    """True when a subfield with a bad `code` looks like text that was cut by
    a literal "|" turned into a delimiter ("De" + "G Press," from "De|G
    Press,"). The text before ends on a letter (no closing punctuation or
    space), and what follows the bad code continues a word or phrase: it
    starts lowercase ("ense,"), with a space (" Press,") or with "," / ";" /
    ":". A capital-led word after the code (`$XRace relations`) or a digit
    before it (`$aPE1628` + `$B.L44`) is a real uppercase code instead."""
    if not out or not data or len(code) != 1 or not (code.isalpha() and code.isupper()):
        return False
    prev_code, prev_data = out[-1]
    if (prev_code in _NON_TEXT_CODES or not prev_code.isalpha()
            or not prev_data or not prev_data[-1].isalpha()):
        return False
    return data[0].islower() or data[0] in " ,;:"


def recover_invalid_subfield_codes(parsed: ParsedRecord) -> list[str]:
    """Recover a subfield whose code isn't a lowercase letter or digit
    instead of letting `strip_invalid_subfield_codes` discard its content.
    The first rule that fits wins:

    1. A doubled delimiter (`$$c2.95`): the real code follows -- `$c`.
    2. A 999 (or 949) `$V...` right after its `$a`: the volume of the call number
       ("PE1112 .E364 2016 " + "V.2") -- joined onto that `$a`.
    2b. An uppercase-led text cutting a word of the previous subfield
       (`$bDe` + `$G Press,`, `$bBrill` + `$Sense,`) where the field's
       structure predicts no missing subfield (`_guess_lost_code` has no
       answer): a literal "|" in the source was turned into a delimiter, so
       the two are joined back with "|" ("De|G Press,"). Where the structure
       does predict one (a 650 after `$z`, a 700 with no `$t`) it is taken as
       a lost code instead -- a real pipe there is indistinguishable. Runs
       before rule 3 so these are not mistaken for an uppercase code.
    3. An uppercase letter whose data does not start with a lowercase
       letter (`$B.L44 G4 2015`, `$XRace relations`): lowercased.
    4. Anything else with real text (`$Drama.`, `$[videorecording] /`): the
       code was lost and its first character was read as the code, so the
       text is rejoined and a code guessed from the tag and position
       (`_guess_lost_code`).

    What no rule fits is left for `strip_invalid_subfield_codes`. Must run
    after `fix_misplaced_subfield_codes` and before that removal. Returns
    one detail string per subfield recovered (category
    "recovered_miscoded_subfield" -- see `main`)."""
    details = []
    for f in parsed.fields:
        if f.is_control() or all(c in VALID_SUBFIELD_CODE_CHARS for c, _ in f.subfields):
            continue
        out: list[tuple[str, str]] = []
        for idx, (code, data) in enumerate(f.subfields):
            if code in VALID_SUBFIELD_CODE_CHARS:
                out.append((code, data))
                continue
            text = data.lstrip() if code.isspace() else code + data
            new = None
            before = [(code, data)]
            if code == "$" and data[:1] in VALID_SUBFIELD_CODE_CHARS and data[:1]:
                new, ctx = (data[0], data[1:]), _CTX_DOUBLED
            elif f.tag in _ITEM_TAGS and code == "V" and out and out[-1][0] == "a":
                before = [out.pop(), (code, data)]
                new, ctx = ("a", f"{before[0][1].rstrip()} {text}"), _CTX_VOLUME
            elif (_is_pipe_split(code, data, out)
                    and _guess_lost_code(f.tag, out, f.subfields[idx + 1:], text) is None):
                before = [out.pop(), (code, data)]
                new, ctx = (before[0][0], f"{before[0][1]}|{text}"), _CTX_PIPE
            elif (len(code) == 1 and "A" <= code <= "Z" and data
                    and not data[0].islower() and not _INITIALS_RE.match(data)
                    # a first subfield in a field with no $a is a lost $a, not a
                    # lowercase code ($DLC is "DLC", not $d "LC"): rule 4
                    and (out or any(c == "a" for c, _ in f.subfields[idx + 1:]))):
                new, ctx = (code.lower(), data), _CTX_UPPERCASE
            elif text and not _is_punctuation_only(text):
                guess = _guess_lost_code(f.tag, out, f.subfields[idx + 1:], text)
                if guess:
                    new, ctx = (guess, text), f"code lost; guessed ${guess}"
            if new is None:
                out.append((code, data))
                continue
            out.append(new)
            details.append(
                f"={f.tag}  {f.indicators}{_subfield_preview(before)} -> "
                f"{_subfield_preview([new])}\t({ctx})"
            )
        f.subfields = out
    return details


def recover_missing_a(parsed: ParsedRecord, required_a_tags: set[str]) -> list[str]:
    """Recover a heading that has no real $a instead of letting
    `strip_missing_required_a` remove it:

    - 130/240 with exactly one $t: the $t is a miscoded $a.
    - 650/651/655 with exactly one text subfield (any letter code, e.g.
      `650 0 $zUnited States.`): that subfield is promoted to $a. Two or
      more text subfields, or only control subfields ($2, $0 ...), are left
      for the removal.

    A punctuation-only or empty $a is dropped in the conversion. Must run
    before `strip_missing_required_a`. Returns one detail string per field
    recovered (category "recovered_miscoded_subfield" -- see `main`)."""
    details = []
    for f in parsed.fields:
        if (f.is_control() or f.tag not in required_a_tags
                or (f.tag not in _TITLE_A_TAGS and f.tag not in _SOLE_TEXT_A_TAGS)
                or _has_real_a(f)):
            continue
        subs = [(c, d) for c, d in f.subfields if c != "a" and d]
        if f.tag in _TITLE_A_TAGS:
            hits = [c for c, d in subs if c == "t" and not _is_punctuation_only(d)]
            ctx, take = _CTX_T_TO_A, "t"
        else:
            hits = [c for c, d in subs if c.isalpha() and not _is_punctuation_only(d)]
            ctx, take = _CTX_SOLE_TEXT, hits[0] if hits else ""
        if len(hits) != 1:
            continue
        new_subs = [("a" if c == take else c, d) for c, d in subs]
        details.append(
            f"={f.tag}  {f.indicators}{_subfield_preview(subs)} -> "
            f"{_subfield_preview(new_subs)}\t({ctx})"
        )
        f.subfields = new_subs
    return details


def fix_misplaced_subfield_codes(parsed: ParsedRecord) -> list[str]:
    """Fix a subfield whose code is a single stray space, immediately
    followed by what's unmistakably the REAL, intended code -- e.g. raw
    bytes "\\x1f c2000." parse (correctly, by the letter of the format)
    as code=" ", data="c2000.", when the actual intended subfield was
    $c "c2000." (a common AACR2-era copyright-date convention: "c" is
    literal data, not the code, but here one extra space got inserted
    between the delimiter and its real code). A real, high-volume defect
    in production data -- 199 of 203 removed_invalid_subfield hits in one
    71.6MB file were exactly this shape -- and unlike most invalid-code
    cases, this one isn't a guess: the intended code is simply the very
    next character, still physically present, so recovering it discards
    nothing (not even the stray space, which was never real data to
    begin with). Must run before `strip_invalid_subfield_codes`, which
    would otherwise discard every one of these outright. Returns a list
    of detail strings, one per subfield fixed (category
    "fixed_misplaced_subfield_code" -- see `main`)."""
    details = []
    for f in parsed.fields:
        if f.is_control():
            continue
        new_subfields = []
        for code, data in f.subfields:
            if code == " " and data and data[0] in VALID_SUBFIELD_CODE_CHARS:
                real_code, real_data = data[0], data[1:]
                details.append(
                    f"={f.tag}: subfield code was a stray space before "
                    f"${real_code} -- corrected to ${real_code}{real_data!r}"
                )
                new_subfields.append((real_code, real_data))
            else:
                new_subfields.append((code, data))
        f.subfields = new_subfields
    return details


def strip_invalid_subfield_codes(parsed: ParsedRecord) -> list[str]:
    """Remove subfields whose code isn't a lowercase letter or digit (see
    `VALID_SUBFIELD_CODE_CHARS`) -- a code that isn't one of those is
    unusable data (there's no way to know what it was supposed to be), so
    unlike `strip_missing_required_a` there's no "keep the field" branch:
    just the bad subfield is dropped. Each removal is returned as a detail
    string (category "removed_invalid_subfield" -- see `main`) since it
    discards whatever data it held. A field left with zero subfields
    afterward is removed entirely (silently, matching
    `strip_missing_required_a`'s "nothing left to keep" rule)."""
    details = []
    kept_fields = []
    for f in parsed.fields:
        if f.is_control():
            kept_fields.append(f)
            continue
        good = [(c, d) for c, d in f.subfields if c in VALID_SUBFIELD_CODE_CHARS]
        bad = [(c, d) for c, d in f.subfields if c not in VALID_SUBFIELD_CODE_CHARS]
        if bad:
            removed = _subfield_preview(bad)
            details.append(
                f"removed invalid subfield(s) {removed!r} from ={f.tag}"
                "\t(invalid subfield code; content discarded)"
            )
        if good:
            f.subfields = good
            kept_fields.append(f)
        # else: nothing valid left in this field -- drop it entirely
    parsed.fields = kept_fields
    return details


def strip_empty_fields(parsed: ParsedRecord) -> None:
    """Remove data fields where every subfield's data is empty (e.g. a
    bare "$a" with nothing after it and nothing else in the field) --
    regardless of tag, unlike `strip_missing_required_a` which only checks
    tags known to require $a specifically. This is unconditional and
    silent (no return value): a field with zero non-empty subfields holds
    no information under any tag, so removing it never discards anything,
    the same "nothing to lose" case `strip_missing_required_a` and
    `strip_invalid_subfield_codes` already drop silently when they empty a
    field out via their own tag/code-scoped rules."""
    parsed.fields = [
        f for f in parsed.fields
        if f.is_control() or any(data for code, data in f.subfields)
    ]


def strip_whitespace_only_subfields(parsed: ParsedRecord) -> list[str]:
    """General sweep, bib pipeline: remove every subfield, on any data
    field, whose data is present but entirely whitespace (zero-length
    ones are `strip_null_identifiers`' job, run just before this). A
    subfield with no content carries no information under any code,
    including $6/$8 (a blank linkage links nothing), so nothing is lost.
    Runs AFTER the tag-specific checks (010, the other identifier tags,
    ...) as a mop-up for whatever they did not cover, and BEFORE
    `flag_880_missing_6` so an 880 whose only $6 was blank is then
    removed by that check. A field left with no subfield at all is
    dropped; one left with only empty subfields is left for
    `strip_empty_fields`. Returns one detail string per field changed
    (category "removed_whitespace_only_subfield"). Punctuation-only
    subfields are NOT touched here -- see `find_punctuation_only_subfields`
    (report only).
    """
    details = []
    kept_fields = []
    for f in parsed.fields:
        if f.is_control() or not any(
                subfield_content_kind(data) == "whitespace" for code, data in f.subfields):
            kept_fields.append(f)
            continue
        codes = [code for code, data in f.subfields
                 if subfield_content_kind(data) == "whitespace"]
        before = _log_preview("".join(f"${code}{data}" for code, data in f.subfields))
        remaining = [(code, data) for code, data in f.subfields
                     if subfield_content_kind(data) != "whitespace"]
        what = ", ".join(f"${c}" for c in codes)
        if remaining:
            f.subfields = remaining
            kept_fields.append(f)
            after = _log_preview("".join(f"${code}{data}" for code, data in remaining))
            details.append(
                f"removed ={f.tag}  {f.indicators}{before}\t(whitespace-only {what} removed; "
                f"now {f.indicators}{after})"
            )
        else:
            details.append(
                f"removed ={f.tag}  {f.indicators}{before}\t(whitespace-only {what} removed; "
                "nothing else left in the field, so the field itself was dropped)"
            )
    parsed.fields = kept_fields
    return details


def strip_null_identifiers(parsed: ParsedRecord) -> list[str]:
    """Remove any subfield, on any field, that has no data at all (a
    "null identifier") -- e.g. a bare $8 with nothing after it, or an
    empty $a (first, last or in the middle of the field; seen in the
    wild in 035 fields as `$a$0<local number>`, where whatever
    produced the file split a single value across two subfields and
    left the first one empty). Used by both `main`'s default bib
    pipeline and `repair_holdings_records` as the general catch-all
    for every field -- on the holdings side, OTHER than 852
    (Location): that one already has its own, more specific fixes for
    the same underlying problem (`strip_empty_852_subfields`,
    `fix_852_call_number`'s $h handling) that run first and leave
    nothing empty behind for this to find. Returns one detail string
    per subfield removed (category "removed_null_identifier" -- see
    `repair_holdings_records` and `main`).
    """
    details = []
    for f in parsed.fields:
        if f.is_control():
            continue
        removed_codes = [code for code, data in f.subfields if not data]
        if not removed_codes:
            continue
        f.subfields = [(code, data) for code, data in f.subfields if data]
        for code in removed_codes:
            details.append(f"={f.tag}: removed subfield ${code} (null identifier, had no data)")
    return details


def normalize_subfield_9_to_0(parsed: ParsedRecord) -> list[str]:
    """Rewrite every $9 subfield code to $0, unconditionally, in every data
    field. $0 is MARC21's standard subfield for an authority record control
    number/URI; $9 is formally reserved for locally-defined data, but a
    long-standing convention in widely-used cleanup tooling (this mirrors
    a specific site's battle-tested "marcfix" script) treats $9 as that
    same link stored under a legacy/local code and unconditionally
    promotes it to the standard one. Because $9 is *reserved* rather than
    standardized, a $9 could in principle mean something unrelated in some
    other system's data -- run by default per that script's convention,
    and --no-normalize-subfield-9 is available to skip it. Returns one
    detail string per field changed (category "normalized_subfield_9_to_0"
    if the caller logs them); the CLI always logs a header + count for
    this, but doesn't list every record by default (see --log-full) --
    a file that uses $9 at all often has it on nearly every record.
    """
    details = []
    for f in parsed.fields:
        if f.is_control():
            continue
        if not any(code == "9" for code, _ in f.subfields):
            continue
        f.subfields = [("0" if code == "9" else code, data) for code, data in f.subfields]
        details.append(f"normalized $9 -> $0 in ={f.tag}")
    return details


#: Bib tags whose FOLIO mapping rules (GET /mapping-rules/marc-bib, identical on
#: bugfest sunflower and trillium) send $9 to an `authorityId` -- contributors
#: (1XX/7XX), subjects (6XX), alternative titles (130/240/246/247) and series
#: (8XX). FOLIO requires that id to be a UUID.
SUBFIELD_9_AUTHORITY_ID_TAGS = frozenset({
    "100", "110", "111", "130", "240", "246", "247",
    "600", "610", "611", "630", "647", "648", "650", "651", "653", "654", "655",
    "656", "657", "658", "662", "688",
    "700", "710", "711", "800", "810", "811", "830",
})

#: Category for `remove_subfield_9_authority_id`.
SUBFIELD_9_REMOVED_CATEGORY = "removed_subfield_9_authority_id"

_REMOVED_9_DETAIL = re.compile(r"^=(\d{3}) \$9 ")


def remove_subfield_9_authority_id(parsed: ParsedRecord) -> list[str]:
    """Remove every $9 from a field FOLIO maps $9 to an `authorityId` (see
    `SUBFIELD_9_AUTHORITY_ID_TAGS`), whatever its value. A $9 in a record
    from another system is local data (an old authority key, a vendor flag),
    or a UUID that can only be stale: FOLIO writes a heading's UUID into $9
    itself, when a cataloger links it in THAT tenant, so one arriving on a
    migrated record points at nothing (bugfest trillium: the authority app
    opens empty). Data Import already drops every $9, UUID or not, on the
    authority-linkable tags (1XX, 240, 6XX, 7XX, 8XX); on the others (246,
    247, the non-linkable 6XX) it keeps a UUID as a dangling `authorityId`
    and rejects the WHOLE record over a non-UUID ("must match ^[0-9a-f]{8}-
    ..." on `alternativeTitles[].authorityId`). Verified by loading test
    records on bugfest sunflower and trillium (loadability_tests/subfield9*).
    Every other tag is left alone (a $9 in a 245, 020, 035, 891 loads as
    written). Returns one detail per subfield removed (category
    "removed_subfield_9_authority_id") -- the value is lost, so the detail
    carries it."""
    details = []
    for f in parsed.fields:
        if f.is_control() or f.tag not in SUBFIELD_9_AUTHORITY_ID_TAGS:
            continue
        kept = []
        for code, data in f.subfields:
            if code == "9":
                details.append(f"={f.tag} $9 {data!r} removed")
            else:
                kept.append((code, data))
        f.subfields = kept
    return details


def summarize_removed_subfield_9(details: list[str]) -> str:
    """'246 x12, 650 x4,001' -- the removed-$9 details counted per tag, in tag order."""
    counts: dict[str, int] = {}
    for d in details:
        m = _REMOVED_9_DETAIL.match(d)
        if m:
            counts[m.group(1)] = counts.get(m.group(1), 0) + 1
    return ", ".join(f"{tag} \u00d7{n:,}" for tag, n in sorted(counts.items()))


def remap_999_to_945(parsed: ParsedRecord) -> list[str]:
    """Retag every 999 data field to 945, forcing its indicators to "ff".
    999 is not part of MARC21 at all -- it's Sierra's own internal
    item-linking field, meaningless (and often rejected outright) outside
    that system -- while 945 is a commonly-used locally-defined field for
    the same purpose that other systems (e.g. OCLC) will actually accept.
    Subfield content and order are left untouched -- only the tag and
    indicators change. Returns one detail string per field remapped
    (category "remapped_999_to_945" if the caller logs them); the CLI
    always logs a header + count for this, but doesn't list every
    record by default (see --log-full) -- a single record can carry
    many 999s (one per item copy) and listing each would dominate the
    log.
    """
    details = []
    for f in parsed.fields:
        if f.is_control() or f.tag != "999":
            continue
        f.tag = "945"
        f.indicators = "ff"
        details.append("remapped =999 to =945, indicators set to 'ff'")
    return details


DEFAULT_LANGUAGE_CODES_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "approved_language_codes.txt"
)

_008_LIT_TAIL = re.compile(r"[0-9 |] [0-9 |] ")
_language_codes_cache: dict[str, tuple[frozenset[str], frozenset[str]]] = {}


def _load_language_codes(path: str) -> tuple[frozenset[str], frozenset[str]]:
    if path not in _language_codes_cache:
        every, active = set(), set()
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line and not line.startswith("#"):
                    every.add(line.lstrip("-"))
                    if not line.startswith("-"):
                        active.add(line)
        _language_codes_cache[path] = (frozenset(every), frozenset(active))
    return _language_codes_cache[path]


def approved_language_codes(path: str = DEFAULT_LANGUAGE_CODES_FILE) -> frozenset[str]:
    """The MARC language codes in approved_language_codes.txt (obsolete ones,
    marked with a leading "-", included -- legacy data still carries them)."""
    return _load_language_codes(path)[0]


#: Tie-breaker for suggest_language_codes: when several codes are equally
#: close to a bad one, the commonly catalogued languages win.
_COMMON_LANGUAGE_CODES = frozenset(
    "eng spa fre ger ita por rus chi jpn lat ara heb dut pol swe dan nor fin gre tur "
    "kor hin hun cze lit grc yid ukr rum".split()
)


#: Two-letter ISO 639-1 codes sometimes typed in place of the MARC code.
_ISO639_1_TO_MARC = {
    "en": "eng", "fr": "fre", "de": "ger", "es": "spa", "it": "ita", "pt": "por",
    "ru": "rus", "zh": "chi", "ja": "jpn", "ko": "kor", "ar": "ara", "he": "heb",
    "la": "lat", "nl": "dut", "pl": "pol", "sv": "swe", "da": "dan", "no": "nor",
    "fi": "fin", "el": "gre", "tr": "tur", "hi": "hin", "hu": "hun", "cs": "cze",
    "ro": "rum", "uk": "ukr", "yi": "yid", "sa": "san", "fa": "per", "vi": "vie",
}

#: Common wrong spellings -> the MARC code.
_LANGUAGE_ALIASES = {"jap": "jpn"}

#: "No language" spelled out instead of coded -> zxx / und.
_NO_LANGUAGE_ALIASES = frozenset({"n/a", "n.a", "na", "---", "xx", "???"})


def suggest_language_codes(
    code: str, frequencies: Mapping[str, int] | None = None,
    path: str = DEFAULT_LANGUAGE_CODES_FILE,
) -> list[str]:
    """Up to 3 current (non-obsolete) MARC language codes close to `code`
    (two of three letters in place, or two letters swapped). Ranked by
    closeness (a swap first), then same first letter, then how often the
    candidate is a valid language code in `frequencies` (this file's own
    008s -- the language the cataloguers actually use wins a tie), then
    the commonly catalogued list, then alphabetical. Empty when nothing
    is close."""
    code = code.lower()
    if code.strip() in _NO_LANGUAGE_ALIASES:
        return ["zxx", "und"]
    if code.strip().lower() in _LANGUAGE_ALIASES:
        return [_LANGUAGE_ALIASES[code.strip().lower()]]
    if code.strip() in _ISO639_1_TO_MARC:
        return [_ISO639_1_TO_MARC[code.strip()]]
    freq = frequencies or {}
    core = "".join(ch for ch in code if ch not in " |")
    scored = []
    for cand in _load_language_codes(path)[1]:
        if len(core) == 3:
            hits = sum(a == b for a, b in zip(code, cand))
            swapped = any(
                code[:i] + code[i + 1] + code[i] + code[i + 2:] == cand for i in (0, 1)
            )
            if hits >= 2 or swapped:
                scored.append((
                    -(3 if swapped else hits), code[:1] != cand[:1], -freq.get(cand, 0),
                    cand not in _COMMON_LANGUAGE_CODES, cand,
                ))
        elif len(core) == 2 and len(code) == 3:
            # blank / "|" stands for any letter, or one letter was lost off
            # an end ("ng " -> eng, "|en" -> eng, "er " -> ger)
            in_place = all(c in " |" or c == d for c, d in zip(code, cand))
            if in_place or cand[:2] == core or cand[1:] == core:
                scored.append((
                    -2, False, -freq.get(cand, 0), cand not in _COMMON_LANGUAGE_CODES, cand,
                ))
    return [c[-1] for c in sorted(scored)[:3]]


def language_hint(code: str, frequencies: Mapping[str, int] | None = None) -> str:
    """"; perhaps a, b, c" for `code`, or "" when nothing is close."""
    near = suggest_language_codes(code, frequencies)
    return f"; perhaps {', '.join(near)}" if near else ""


def count_008_languages(parsed: ParsedRecord, counts: dict[str, int]) -> None:
    """Tally each real (approved, not blank/|||) 008/35-37 language code
    into `counts` -- feeds `language_hint` once the whole file is read."""
    codes = approved_language_codes()
    for f in parsed.fields:
        if f.tag == "008" and f.is_control() and len(f.content or "") >= 38:
            if f.content[35:38] in codes:
                counts[f.content[35:38]] = counts.get(f.content[35:38], 0) + 1


def _valid_008_language(code: str, codes: frozenset[str]) -> bool:
    return code in codes or code in ("   ", "|||")


def realign_008(value: str, codes: frozenset[str] | None = None) -> tuple[str | None, str]:
    """Realign a misaligned bibliographic 008 (one whose language code is
    not at 35-37) -- returns (new 40-byte 008, note), or (None, reason)
    when the value isn't a pattern this knows how to fix safely.

    Seen in a Carolina export: the run of blanks starting at 008/11 was
    one or more characters too long (or short), so everything after it --
    index, undefined, literary form, biography, language -- sat off
    position and the language code read as junk. The language is found by
    looking for exactly ONE approved MARC language code (see
    approved_language_codes.txt) preceded by the tail pattern
    "index, blank, lit form, biography" -- more than one candidate, or
    none, leaves the field alone. A trailing "en" at the very end of the
    field (cut off by an earlier length repair) is restored to "eng". The
    tail (31-37) is anchored to its correct place and blanks are removed
    from (or added to) the run at 008/11, so every token in between keeps
    its relative position. Nothing but blanks is ever discarded: if a
    non-blank character would be lost, the field is left alone.
    Date1 "n.d." becomes type "n" with dates "uuuu"/"uuuu"."""
    codes = codes or approved_language_codes()
    if len(value) not in (40, 41):
        return None, "length not 40/41"
    if _valid_008_language(value[35:38], codes):
        return None, "language already at 35-37"
    cands = [
        q for q in range(33, len(value) - 2)
        if q != 35 and value[q:q + 3] in codes and _008_LIT_TAIL.fullmatch(value[q - 4:q])
    ]
    inferred = False
    if not cands and value.endswith("en") and _008_LIT_TAIL.fullmatch(value[-6:-2]):
        cands, inferred = [len(value) - 2], True
    if len(cands) != 1:
        return None, "no unambiguous language code found"
    p = cands[0]
    code = "eng" if inferred else value[p:p + 3]
    rest = "" if inferred else value[p + 3:]
    if rest[2:].strip():
        return None, "non-blank data after language would be lost"
    trailing = rest[:2].ljust(2)
    mid = value[11:p - 4]
    delta = len(mid) - 20
    if delta > 0:
        if mid[:delta].strip():
            return None, f"cannot remove {delta} blanks at 11"
        mid = mid[delta:]
    elif delta < 0:
        mid = " " * (-delta) + mid
    head = value[:11]
    notes = [f"{delta:+d} blanks at 008/11"]
    if head[6:11] == "sn.d.":
        if mid[:4].strip():
            return None, "n.d. date with non-blank date2"
        head = head[:6] + "nuuuu"
        mid = "uuuu" + mid[4:]
        notes.append("n.d. -> type n, uuuu/uuuu")
    if inferred:
        notes.append("truncated en -> eng")
    new = head + mid + value[p - 4:p] + code + trailing
    if len(new) != 40 or new[35:38] != code:
        return None, "internal length error"
    return new, "; ".join(notes)


#: 041 subfields that hold MARC language codes ($2 is a source code, not one).
_041_LANGUAGE_SUBFIELDS = frozenset("abdefghjkmn")


def _041_language_fields(parsed: ParsedRecord):
    """041 fields whose codes are MARC language codes (not another scheme:
    second indicator 7 or a $2 means a different code source)."""
    for f in parsed.fields:
        if f.tag != "041" or f.is_control() or (f.indicators or "  ")[1:2] == "7":
            continue
        if any(code == "2" for code, _ in f.subfields):
            continue
        yield f


#: MARC geographic area code shape ("n-us---", "s-cl", "ac---", "e-uk-en"):
#: these belong in 043 $a, not in a 041 language subfield.
_AREA_CODE = re.compile(r"[a-z]{1,2}-[a-z-]*")


def find_area_code_in_041(parsed: ParsedRecord) -> list[tuple[str, str]]:
    """Detect-only: a 041 language subfield holding what looks like a
    geographic area code (belongs in 043 $a). Category "area_code_in_041"."""
    out = []
    for f in _041_language_fields(parsed):
        for sub_code, data in f.subfields:
            if sub_code in _041_LANGUAGE_SUBFIELDS and _AREA_CODE.fullmatch(data):
                out.append((
                    "area_code_in_041",
                    f"041 ${sub_code}: {data!r} looks like a geographic area code "
                    "(belongs in 043 $a), not a language code",
                ))
    return out


#: A subfield delimiter typed as text inside a 041 subfield ("eng $a chi $h eng").
_TYPED_DELIMITER = re.compile(r"\s*\$([a-z])(?:\s+|$)")


def _041_typed_segments(sub_code: str, data: str) -> list[tuple[str, str]] | None:
    """Split text holding typed "$x" markers into (code, text) segments, or
    None when there is no marker or a marker is not a language subfield."""
    parts = _TYPED_DELIMITER.split(data)
    if len(parts) < 3:
        return None
    segments = [(sub_code, parts[0])]
    segments += [(parts[k], parts[k + 1]) for k in range(1, len(parts) - 1, 2)]
    if any(c not in _041_LANGUAGE_SUBFIELDS for c, _ in segments):
        return None
    return segments


def split_041_language_codes(parsed: ParsedRecord) -> list[str]:
    """Split a 041 language subfield holding several codes separated by
    whitespace ("fre eng") into one repeated subfield per code ($a fre $a
    eng), keeping the subfield code and position. Subfield delimiters typed
    as text ("eng $a chi $h eng") become real subfields. Only when EVERY
    piece is an approved MARC code once lowercased (a piece may itself be
    several codes run together, "engfre" -> eng, fre), so nothing is lost;
    anything else is left for the invalid-code check. One detail per
    subfield changed (category "split_041_language_codes"; INFORMATIONAL)."""
    codes = approved_language_codes()

    def chunks_of(text: str) -> list[str] | None:
        pieces = text.lower().split()
        if not pieces or any(len(p) % 3 for p in pieces):
            return None
        chunks = [p[k:k + 3] for p in pieces for k in range(0, len(p), 3)]
        return chunks if all(c in codes for c in chunks) else None

    details = []
    for f in _041_language_fields(parsed):
        new_subfields = []
        for sub_code, data in f.subfields:
            if sub_code not in _041_LANGUAGE_SUBFIELDS:
                new_subfields.append((sub_code, data))
                continue
            typed = _041_typed_segments(sub_code, data)
            segments = typed or [(sub_code, data)]
            result = []
            for code, text in segments:
                chunks = chunks_of(text)
                if chunks is None or (not typed and len(text.split()) < 2):
                    result = None
                    break
                result.extend((code, c) for c in chunks)
            if result is None:
                new_subfields.append((sub_code, data))
                continue
            new_subfields.extend(result)
            details.append(
                f"041 ${sub_code} {data!r} -> " + ", ".join(f"${c} {v}" for c, v in result)
            )
        f.subfields = new_subfields
    return details


def fix_language_code_case(parsed: ParsedRecord) -> list[str]:
    """Lowercase a language code that is only wrong by case ("ENG", "Heb")
    in 008/35-37 and in 041 language subfields -- when the lowercased value
    is an approved MARC code (every 3-letter piece, for a 041 subfield).
    "n/a" / "N/A" becomes "und" (undetermined) in the same places.
    Nothing is lost. One detail per field changed (category
    "fixed_language_code_case"; INFORMATIONAL)."""
    codes = approved_language_codes()
    details = []
    for f in parsed.fields:
        if f.tag == "008" and f.is_control() and len(f.content or "") >= 38:
            cur = f.content[35:38]
            new = "und" if cur.lower() == "n/a" else cur.lower()
            if cur != new and new in codes:
                f.content = f.content[:35] + new + f.content[38:]
                details.append(f"008/35-37 {cur!r} -> {new!r}")
    for f in _041_language_fields(parsed):
        for k, (sub_code, data) in enumerate(f.subfields):
            if sub_code in _041_LANGUAGE_SUBFIELDS and data.lower() == "n/a" and "und" in codes:
                f.subfields[k] = (sub_code, "und")
                details.append(f"041 ${sub_code} {data!r} -> 'und'")
            elif (
                sub_code in _041_LANGUAGE_SUBFIELDS and data and len(data) % 3 == 0
                and data != data.lower()
                and all(data.lower()[j:j + 3] in codes for j in range(0, len(data), 3))
            ):
                f.subfields[k] = (sub_code, data.lower())
                details.append(f"041 ${sub_code} {data!r} -> {data.lower()!r}")
    return details


def count_041_languages(parsed: ParsedRecord, counts: dict[str, int]) -> None:
    """Tally each approved 3-letter code found in 041 language subfields."""
    codes = approved_language_codes()
    for f in _041_language_fields(parsed):
        for sub_code, data in f.subfields:
            if sub_code in _041_LANGUAGE_SUBFIELDS and len(data) % 3 == 0:
                for k in range(0, len(data), 3):
                    if data[k:k + 3] in codes:
                        counts[data[k:k + 3]] = counts.get(data[k:k + 3], 0) + 1


def find_invalid_041_language(
    parsed: ParsedRecord, codes: frozenset[str] | None = None,
) -> list[tuple[str, str]]:
    """Detect-only: a 041 language subfield ($a $b $d $e $f $g $h $j $k $m
    $n) holding something that is not an approved MARC language code. A
    subfield may hold several codes run together ("engfre"), so it is
    checked in 3-character pieces; one whose length isn't a multiple of 3
    is flagged whole. Fields coded in another scheme (indicator 2 = 7, or
    a $2) are skipped. Category "invalid_041_language_code"."""
    codes = codes or approved_language_codes()
    out = []
    for f in _041_language_fields(parsed):
        for sub_code, data in f.subfields:
            if sub_code not in _041_LANGUAGE_SUBFIELDS or not data.strip():
                continue
            if _AREA_CODE.fullmatch(data):
                continue  # reported by find_area_code_in_041
            if len(data) % 3:
                out.append((
                    "invalid_041_language_code",
                    f"041 ${sub_code}: {data!r} is not a whole number of 3-letter codes",
                ))
                continue
            for k in range(0, len(data), 3):
                chunk = data[k:k + 3]
                if chunk not in codes:
                    out.append((
                        "invalid_041_language_code",
                        f"041 ${sub_code}: {chunk!r} is not an approved MARC language code",
                    ))
    return out


def find_invalid_008_language(
    parsed: ParsedRecord, codes: frozenset[str] | None = None,
) -> list[tuple[str, str]]:
    """Detect-only: a bibliographic 008 whose language code (35-37) is not
    an approved MARC language code (nor blank or "|||"). Runs after
    `fix_misaligned_008`/`fix_008_length`, so what it reports is what is
    left in the output. Category "invalid_008_language_code"."""
    codes = codes or approved_language_codes()
    out = []
    for f in parsed.fields:
        if f.tag != "008" or not f.is_control() or len(f.content or "") < 38:
            continue
        code = f.content[35:38]
        if not _valid_008_language(code, codes):
            out.append((
                "invalid_008_language_code",
                f"008/35-37 is {code!r}, not an approved MARC language code",
            ))
    return out


#: Tail (008/35-38) of a bibliographic 008 whose last 4 bytes were cut off after its
#: fixed fields shifted 4 right: index, blank, literary form, biography.
_008_SHIFTED_TAIL = re.compile(r"[01|] [0-9A-Za-z|][ abcd|]")


def realign_008_trailing_shift(
    value: str, hints: list[tuple[str, str]], codes: frozenset[str] | None = None,
) -> tuple[str | None, str, str]:
    """Fix a bibliographic 008 (40 bytes) that has 4 extra blanks at 15-18 (where the place
    code belongs) and so has every later byte 4 positions too far right, with its last four
    bytes (language, modified record, cataloging source) cut off -- all that is left of the
    language is its first letter, at 39. Returns (new 008, language code, where the language
    came from), or (None, reason, "") when the value is not this pattern.

    The 4 blanks are removed. The language is the first of `hints` (approved codes from 041 $a,
    then 040 $b) that starts with the surviving letter; with none, "|||" (no attempt to code).
    The modified-record byte is set blank and the cataloging source to "|", since neither can
    be recovered. Nothing but blanks is discarded."""
    codes = codes or approved_language_codes()
    if len(value) != 40 or value[15:19] != "    " or not value[19:22].strip():
        return None, "not the trailing-shift pattern", ""
    if not value[39].isalpha() or _valid_008_language(value[35:38], codes):
        return None, "not the trailing-shift pattern", ""
    if not _008_SHIFTED_TAIL.fullmatch(value[35:39]):
        return None, "tail does not look shifted", ""
    lang, source = "|||", "not recoverable"
    for label, code in hints:
        if code in codes and code[0] == value[39]:
            lang, source = code, label
            break
    return value[:15] + value[19:39] + lang + " |", lang, source


def fix_008_trailing_shift(parsed: ParsedRecord) -> list[str]:
    """Apply `realign_008_trailing_shift` in place (category "fixed_misaligned_008";
    FIXED/REQUIRES ATTENTION, listed in full because the language is inferred). Must run
    BEFORE `fix_misaligned_008` and `fix_008_length`."""
    hints: list[tuple[str, str]] = []
    for f in _041_language_fields(parsed):
        for sub_code, data in f.subfields:
            if sub_code == "a" and len(data) >= 3:
                hints.append(("041 $a", data[:3]))
    for f in parsed.fields:
        if f.tag == "040" and not f.is_control():
            hints.extend(("040 $b", d) for c, d in f.subfields if c == "b")
    details = []
    for f in parsed.fields:
        if f.tag != "008" or not f.is_control() or not f.content:
            continue
        old = f.content
        new, lang, source = realign_008_trailing_shift(old, hints)
        if new is None:
            continue
        f.content = new
        details.append(
            f"008 had 4 extra blanks at 15-18 and its last 4 bytes cut off (was {old!r}); "
            f"blanks removed, language set to {lang!r} ({source}), modified-record byte set "
            "blank and cataloging source set to '|' (not recoverable)")
    return details


def fix_misaligned_008(parsed: ParsedRecord) -> list[str]:
    """Realign a misaligned 008 (see `realign_008`) in place. Returns one
    detail string per field fixed (category "fixed_misaligned_008";
    INFORMATIONAL, so only a header + count is logged). Must run BEFORE
    `fix_008_length`, which would otherwise truncate a 41-byte one and
    cut the last letter off "eng"."""
    details = []
    for f in parsed.fields:
        if f.tag != "008" or not f.is_control() or not f.content:
            continue
        new, note = realign_008(f.content)
        if new is None:
            continue
        f.content = new
        details.append(f"008 realigned so the language code is at 35-37 ({note})")
    return details


def move_999_to_949(parsed: ParsedRecord) -> list[str]:
    """Retag every 999 data field that does NOT have indicators "ff" to
    949, leaving its indicators, subfields and order untouched.
    FOLIO reserves 999 with indicators "ff" for its own use (the
    instance/record identifiers in $i and $s), so a source system's own
    999 -- e.g. Sirsi/Sierra's item field ($w $i $m $l $t $o), usually with
    blank indicators -- conflicts with it and makes Data Import fail the
    record. A real 999 ff is never touched. Returns one detail string
    per field moved (category "moved_999_to_949"; INFORMATIONAL, so only
    a header + count is logged, never a per-record listing)."""
    details = []
    for f in parsed.fields:
        if f.is_control() or f.tag != "999" or f.indicators == "ff":
            continue
        f.tag = "949"
        details.append("moved =999 to =949 (FOLIO reserves 999 ff)")
    return details


#: MARC21 tags are always 3 numeric digits; 900-999 is the block reserved
#: for locally-defined fields, so it's the natural place to park a tag
#: that's genuinely garbage (e.g. "ABC" from directory corruption) --
#: better than leaving a record with an unparseable tag, but still
#: clearly marked as "not a real MARC21 tag" by construction. See
#: `pick_unused_9xx_tag`.
_9XX_CANDIDATES = [str(n) for n in range(900, 1000)]


def pick_unused_9xx_tag(used_tags: set[str]) -> str | None:
    """First tag in 900-999 not present in `used_tags`, or None if all 100
    are somehow already in use (a caller should fall back to stripping
    the invalid-tag field(s) out entirely in that case -- see
    `strip_invalid_tags` -- since FOLIO can't load a non-numeric tag and
    there's nowhere left to rename it to)."""
    for candidate in _9XX_CANDIDATES:
        if candidate not in used_tags:
            return candidate
    return None


def fix_invalid_tags(parsed: ParsedRecord, replacement_tag: str) -> list[str]:
    """Rename every field whose tag isn't 3 numeric digits (e.g. "ABC"
    from directory corruption -- MARC21 tags are always numeric) to
    `replacement_tag`. Indicators/subfields/content are left untouched --
    only the tag changes. Logged (category "invalid_tag") since the
    replacement tag is a placeholder, not recovered from the record's own
    data; see `pick_unused_9xx_tag` for how it's chosen, and `main`'s
    deferred-fix pass for how the file's used tags are gathered without
    a separate full-file scan.
    """
    details = []
    for f in parsed.fields:
        if not f.tag.isdigit():
            details.append(f"Invalid tag {f.tag!r} renamed to ={replacement_tag}")
            f.tag = replacement_tag
    return details


def strip_invalid_tags(parsed: ParsedRecord) -> list[str]:
    """Remove every field whose tag isn't 3 numeric digits outright --
    the fallback for when `fix_invalid_tags` has nowhere left to rename
    one to (every 900-999 tag already used elsewhere in the file; see
    `pick_unused_9xx_tag`). FOLIO (like any strict MARC21 importer)
    can't load a non-numeric tag at all, so leaving it in place isn't
    actually safer than discarding it -- this is real content loss
    (category "unfixed_non_numeric_tag", NEEDS REVIEW,
    POSSIBLE DATA LOSS: this is the one path where the field's own
    content, not just its tag, is gone for good; logged with the full
    removed field so a human can decide whether it needed to go
    somewhere else instead). Unlike a rename, this changes the record's
    total assembled length, so a caller can't patch it in place the way
    `fix_invalid_tags` is -- see `main`'s deferred-fix pass for the
    full-file rewrite this actually requires.
    """
    details = []
    kept = []
    for f in parsed.fields:
        if f.tag.isdigit():
            kept.append(f)
            continue
        if f.is_control():
            body = f.content or ""
        else:
            body = f.indicators + "".join(f"${c}{d}" for c, d in f.subfields)
        details.append(
            f"removed =~{f.tag}  {body}\t(invalid tag, no free 9XX slot to rename to; "
            "content discarded)"
        )
    parsed.fields = kept
    return details


def _rewrite_stripping_invalid_tags(
    out_path: str,
    pending: list[tuple[int, int, int, str]],
    log_entries: list["LogEntry"],
    fix_ts: str,
    append_004: bool = False,
) -> None:
    """Full second pass over an already-written output file, for the
    rare case where every 900-999 tag is already taken and an invalid
    (non-numeric) tag can't be renamed out of the way -- see
    `pick_unused_9xx_tag`, and `main`'s/`repair_holdings_records`'s own
    deferred tag-fix passes, both of which call this. Unlike a rename
    (`fix_invalid_tags`, patched in place at each record's known byte
    offset), stripping the field (`strip_invalid_tags`) changes the
    record's byte length, so it can't be patched in place the same way
    -- every later record's offset in the file would shift too.
    Instead, every record in `out_path` is re-split on its record
    terminator (RECTERM, `\\x1d`) -- NOT trusted by its own leader-
    declared 5-byte length, which is a lie (the documented `99999`
    sentinel) for any record `oversized_sentinel_fixed` already caught
    -- and written to a temporary file: unchanged for every record
    whose index isn't in `pending`, with its invalid-tag field(s)
    stripped and the record reassembled for the ones that are. The
    temp file then atomically replaces `out_path`.

    `pending` is `(record_idx, offset, length, rec_encoding)` tuples --
    same shape the caller already built for the in-place rename path;
    only `record_idx` and `rec_encoding` are used here, since offsets
    into the *original* file are meaningless once record lengths start
    changing.
    """
    encodings = {record_idx: rec_encoding for record_idx, _, _, rec_encoding in pending}
    with open(out_path, "rb") as src:
        data = src.read()
    records_raw = data.split(b"\x1d")
    if records_raw and records_raw[-1] == b"":
        records_raw.pop()
    tmp_path = out_path + ".tagstrip.tmp"
    with open(tmp_path, "wb") as dst:
        for record_idx, body in enumerate(records_raw):
            raw = body + b"\x1d"
            rec_encoding = encodings.get(record_idx)
            if rec_encoding is None:
                dst.write(raw)
            else:
                rec = read_intact_record(raw.decode(rec_encoding))
                rec_id = record_identifier(rec)
                if append_004 and rec_id:
                    rec_004 = ", ".join(
                        f.content for f in rec.fields if f.tag == "004" and f.content
                    )
                    if rec_004:
                        rec_id = join_004(rec_id, rec_004)
                for detail in strip_invalid_tags(rec):
                    log_entries.append(
                        LogEntry(
                            "unfixed_non_numeric_tag", True, fix_ts, record_idx, rec_id, detail,
                        )
                    )
                dst.write(assemble_marc(rec))
    os.replace(tmp_path, out_path)


#: Typographic "smart" Unicode punctuation -> plain ASCII equivalent. These
#: characters are perfectly valid Unicode and not a structural defect on
#: their own (a record correctly declaring UTF-8 can contain them with no
#: problem), but some downstream MARC tooling flags them as suspect, and
#: some legacy/MARC-8-oriented systems mis-render them regardless of a
#: correct UTF-8 declaration.
SMART_CHAR_MAP: dict[str, str] = {
    "‘": "'", "’": "'", "‚": ",", "‛": "'",  # ' ' ‚ ‛
    "“": '"', "”": '"', "„": '"', "‟": '"',  # " " „ ‟
    "–": "-", "—": "--",  # – —
    "‐": "-", "‑": "-", "‒": "-",  # ‐ ‑ ‒
    "…": "...",  # …
    "′": "'", "″": '"',  # ′ ″
    " ": " ",  # non-breaking space
    "­": "",  # soft hyphen
}


#: `str.translate`-compatible table built once from SMART_CHAR_MAP. This
#: runs the substitution in C rather than the Python-level per-character
#: loop `_replace_smart_chars` used to do -- profiling a full run against
#: a real 91MB/48k-record file showed that loop alone (called on every
#: field's content, even fields with no smart characters at all) was
#: responsible for over 40% of total run time.
_SMART_CHAR_TABLE = str.maketrans(SMART_CHAR_MAP)


def _replace_smart_chars(text: str) -> tuple[str, int]:
    # Every SMART_CHAR_MAP key is non-ASCII, so ASCII text can never
    # match -- `isascii()` is an O(1) check on CPython's compact string
    # representation (it already knows its own max codepoint), while
    # `translate()`/`count()` are full O(len) scans. Real-world MARC
    # text is overwhelmingly ASCII, so this short-circuit skips those
    # scans for nearly every field instead of running them just to
    # discover nothing changed.
    if text.isascii():
        return text, 0
    new_text = text.translate(_SMART_CHAR_TABLE)
    if new_text == text:
        return text, 0
    count = sum(text.count(ch) for ch in SMART_CHAR_MAP)
    return new_text, count


def normalize_smart_characters(parsed: ParsedRecord) -> list[str]:
    """Replace typographic "smart" Unicode punctuation (see
    `SMART_CHAR_MAP`) with its plain-ASCII equivalent, in every subfield and
    control field. Runs by default; pass --no-normalize-smart-characters to
    skip it (some catalogers deliberately prefer proper typographic
    quotes/dashes in note fields, so leaving them alone needs to stay
    possible even though the default favors plain ASCII)."""
    details = []
    for f in parsed.fields:
        if f.is_control():
            if f.content:
                new_content, count = _replace_smart_chars(f.content)
                if count:
                    f.content = new_content
                    details.append(f"normalized {count} smart character(s) in ={f.tag}")
            continue
        total_count = 0
        codes_touched: list[str] = []
        new_subfields = []
        for code, data in f.subfields:
            new_data, count = _replace_smart_chars(data)
            if count:
                total_count += count
                codes_touched.append(code)
            new_subfields.append((code, new_data))
        if total_count:
            f.subfields = new_subfields
            codes = ",".join(f"${c}" for c in codes_touched)
            details.append(f"normalized {total_count} smart character(s) in ={f.tag} {codes}")
    return details


#: An ESC character-set designation as MARC-8 writes it (`ESC ( B`,
#: `ESC $ 1`, `ESC , 1` ...) -- removed whole so no "(B" residue is left --
#: or else a lone ESC. NUL is removed outright.
_CONTROL_CHAR_RE = re.compile(r"\x1b(?:\$[(),\-]?|[(),\-])[0-~]|\x1b|\x00")


def _strip_control_chars(text: str, strip_esc: bool = True) -> tuple[str, int, int]:
    """(cleaned text, NULs removed, ESCs removed). One ESC sequence counts as one."""
    if "\x00" not in text and (not strip_esc or "\x1b" not in text):
        return text, 0, 0
    nuls = escs = 0

    def _drop(match: re.Match) -> str:
        nonlocal nuls, escs
        if match.group() == "\x00":
            nuls += 1
        elif strip_esc:
            escs += 1
        else:
            return match.group()
        return ""
    return _CONTROL_CHAR_RE.sub(_drop, text), nuls, escs


def strip_control_chars(parsed: ParsedRecord, strip_esc: bool | None = None) -> list[str]:
    """Remove NUL (0x00) and ESC (0x1b) from subfield text. Must run AFTER the
    MARC-8 -> UTF-8 transcode, which consumes legitimate ESC sequences; any ESC
    left is stray and never valid in UTF-8. Control fields (001/008...) are left
    alone: removing a byte there would shift fixed positions.

    `strip_esc` defaults to "only when leader/09 is `a`" (UTF-8, i.e. already
    transcoded). Holdings pass False: that pipeline keeps ESC on purpose and
    flags it as `holdings_escape_sequence`."""
    if strip_esc is None:
        strip_esc = parsed.leader[9:10] == "a"
    details = []
    for f in parsed.fields:
        if f.is_control():
            continue
        nul_total = esc_total = 0
        codes_touched: list[str] = []
        new_subfields = []
        for code, data in f.subfields:
            new_data, nuls, escs = _strip_control_chars(data, strip_esc)
            if nuls or escs:
                nul_total += nuls
                esc_total += escs
                codes_touched.append(code)
            new_subfields.append((code, new_data))
        if nul_total or esc_total:
            f.subfields = new_subfields
            parts = []
            if nul_total:
                parts.append(f"{nul_total} NUL")
            if esc_total:
                parts.append(f"{esc_total} ESC")
            codes = ",".join(f"${c}" for c in codes_touched)
            details.append(f"removed {' and '.join(parts)} character(s) from ={f.tag} {codes}")
    return details


def _sloppy_cp1252_char(byte: int) -> str:
    """The character a Windows "ANSI" tool shows for `byte`. Python's
    cp1252 codec rejects the five bytes Microsoft left undefined (0x81,
    0x8D, 0x8F, 0x90, 0x9D), but real double-encoded text carries them
    through as the matching C1 control character (e.g. "A with acute" is
    UTF-8 C3 81, which shows up as "Ã" + U+0081) -- so fall back to that,
    the same "sloppy" mapping ftfy uses."""
    try:
        return bytes([byte]).decode("cp1252")
    except UnicodeDecodeError:
        return chr(byte)


_MOJIBAKE_BYTE_TO_CHAR = {b: _sloppy_cp1252_char(b) for b in range(0x80, 0x100)}
_MOJIBAKE_CHAR_TO_BYTE = {c: b for b, c in _MOJIBAKE_BYTE_TO_CHAR.items()}
#: Bytes 0x80-0x9F also arrive as the C1 control characters U+0080-U+009F
#: when a file was read as Latin-1 (see `detect_encoding`) rather than shown
#: through cp1252 -- e.g. a 4-byte emoji F0 9F 98 80. Genuine C1 controls
#: essentially never occur in real text, so mapping them back is safe.
_MOJIBAKE_CHAR_TO_BYTE.update({chr(b): b for b in range(0x80, 0xA0)})


def _mojibake_class(lo: int, hi: int) -> str:
    chars = []
    for b in range(lo, hi + 1):
        chars.append(_MOJIBAKE_BYTE_TO_CHAR[b])
        if b < 0xA0 and chr(b) != _MOJIBAKE_BYTE_TO_CHAR[b]:
            chars.append(chr(b))
    return "[" + "".join(re.escape(c) for c in chars) + "]"


_MOJIBAKE_CONT = _mojibake_class(0x80, 0xBF)

#: One UTF-8 multi-byte sequence as it looks once its bytes have each been
#: shown as a separate cp1252 character: a lead byte (C2-DF = 2-byte,
#: E0-EF = 3-byte, F0-F4 = 4-byte) followed by the right number of
#: continuation bytes (80-BF). E.g. "e-acute" is C3 A9 -> "Ã©"; a Cyrillic
#: letter is D0 xx -> "Ð" + a symbol; a Polish "l-stroke" is C5 82 -> "Å‚";
#: a smart quote is E2 80 99 -> "â€™".
_MOJIBAKE_SEQUENCE = re.compile(
    _mojibake_class(0xC2, 0xDF) + _MOJIBAKE_CONT
    + "|" + _mojibake_class(0xE0, 0xEF) + _MOJIBAKE_CONT + "{2}"
    + "|" + _mojibake_class(0xF0, 0xF4) + _MOJIBAKE_CONT + "{3}"
)


def _has_non_latin_letter(text: str) -> bool:
    """True if `text` has a letter or combining mark from a non-Latin
    script (Greek and beyond; Thaana vowel signs, Hebrew points, etc. are
    marks, not letters). Modifier letters (category Lm, e.g. the ayn/hamza
    marks used in transliteration) don't count."""
    return any(
        ord(c) >= 0x370 and unicodedata.category(c) in _LETTER_CATEGORIES
        and "LATIN" not in unicodedata.name(c, "")
        for c in text
    )


_LETTER_CATEGORIES = frozenset(("Lu", "Ll", "Lt", "Lo", "Mn", "Mc"))


def _fix_mojibake(text: str) -> str | None:
    """Return the corrected text if `text` contains UTF-8 that got
    double-encoded (UTF-8 bytes misread as Windows-1252 characters and
    saved again as UTF-8), or None if not (leave it alone).

    Works sequence by sequence rather than on the whole string: each
    lead-byte + continuation-bytes run is mapped back to its bytes (cp1252
    byte assignments, since real mojibake overwhelmingly comes from Windows
    "ANSI" tools like Excel, plus the five bytes cp1252 leaves undefined)
    and replaced only if those bytes are strictly valid UTF-8 -- an
    essentially impossible coincidence for text that wasn't really
    double-encoded, so a successful decode is strong confirmation, not a
    guess. Working per sequence means correctly-encoded characters sitting
    in the same subfield (a genuine "l-stroke" or em dash next to the
    damage) don't block the repair, and a second and third pass undo
    text that was double-encoded more than once.

    Guard: a run that decodes to a non-Latin letter/mark is left alone if the
    subfield also holds non-Latin letters that are not part of any run
    (i.e. text that is already correctly non-Latin). Real mojibake is
    uniformly damaged, so a lone valid-UTF-8 run inside already-correct
    Arabic/Hebrew/Cyrillic/etc. is far more likely junk that happens to
    decode (seen in real data: a garbled Arabic field where "Þ·" became a
    Thaana letter). A run that decodes to an unassigned code point is
    never repaired. Runs that decode to punctuation, symbols or Latin
    letters (smart quotes, accented Latin) are always repaired."""
    # Every mojibake sequence is non-ASCII, so this O(1) check skips the
    # regex for ordinary ASCII text, which is most of it.
    if text.isascii():
        return None
    fixed = text
    for _ in range(3):
        already_non_latin = None

        def repair(match: re.Match) -> str:
            nonlocal already_non_latin
            try:
                decoded = bytes(
                    _MOJIBAKE_CHAR_TO_BYTE[c] for c in match.group()
                ).decode("utf-8")
            except UnicodeDecodeError:
                return match.group()
            if any(unicodedata.category(c) == "Cn" for c in decoded):
                return match.group()  # unassigned code point: junk
            if _has_non_latin_letter(decoded):
                if already_non_latin is None:
                    already_non_latin = _has_non_latin_letter(
                        _MOJIBAKE_SEQUENCE.sub("", fixed)
                    )
                if already_non_latin:
                    return match.group()
            return decoded

        repaired = _MOJIBAKE_SEQUENCE.sub(repair, fixed)
        if repaired == fixed:
            break
        fixed = repaired
    return fixed if fixed != text else None


def find_and_fix_mojibake(parsed: ParsedRecord) -> list[str]:
    """Fix double-encoded UTF-8 (see `_fix_mojibake`) in every subfield
    and control field. Only meaningful for text that's actually meant
    to be UTF-8 already -- skipped entirely for a record still
    declaring MARC-8, where the same marker bytes can legitimately
    appear as raw ANSEL diacritic codes and "fixing" them would corrupt
    real content. Logged (category "fixed_mojibake") since it changes
    real content, but this is a genuine, verified recovery of the
    record's own original text (not a placeholder), so it's an
    ordinary FIXED entry, not FIXED/REQUIRES ATTENTION.
    """
    if parsed.leader[9:10] != UNICODE_ENCODING_BYTE:
        return []
    details = []
    for f in parsed.fields:
        if f.is_control():
            if f.content:
                fixed = _fix_mojibake(f.content)
                if fixed is not None:
                    details.append(
                        f"fixed double-encoded UTF-8 in ={f.tag}: {f.content!r} -> {fixed!r}"
                    )
                    f.content = fixed
        else:
            new_subfields = []
            changed_codes = []
            for code, data in f.subfields:
                fixed = _fix_mojibake(data)
                if fixed is not None:
                    changed_codes.append(code)
                    new_subfields.append((code, fixed))
                else:
                    new_subfields.append((code, data))
            if changed_codes:
                f.subfields = new_subfields
                codes = ",".join(f"${c}" for c in changed_codes)
                details.append(f"fixed double-encoded UTF-8 in ={f.tag} {codes}")
    return details
