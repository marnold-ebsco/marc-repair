"""A note-only 852 next to a real one must not get a 'Migration' placeholder
and must not lose its $z note."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from marc_repair_lib.common import Field_, ParsedRecord  # noqa: E402
from marc_repair_lib.patching import (  # noqa: E402
    fix_missing_852_location,
    split_holdings_multiple_852,
)


def _record():
    return ParsedRecord(leader="0" * 24, entries=[], fields=[
        Field_("001", None, None, content=".c10240433"),
        Field_("852", "  ", [("z", "MOST CURRENT ISSUE ON 1ST FLOOR")]),
        Field_("852", "  ", [("a", " "), ("b", "apene"), ("z", "PUBLISHED TUE-SAT")]),
    ])


def test_no_placeholder_when_another_852_has_location():
    parsed = _record()
    assert fix_missing_852_location(parsed) == []
    assert ("b", "Migration") not in parsed.fields[1].subfields


def test_split_keeps_note_and_real_location():
    parsed = _record()
    fix_missing_852_location(parsed)
    records, details = split_holdings_multiple_852(parsed)
    assert len(records) == 1 and len(details) == 1
    f852 = [f for f in records[0].fields if f.tag == "852"]
    assert len(f852) == 1
    assert ("b", "apene") in f852[0].subfields
    zs = [d for c, d in f852[0].subfields if c == "z"]
    assert zs == ["PUBLISHED TUE-SAT", "MOST CURRENT ISSUE ON 1ST FLOOR"]


def test_two_note_only_852s_one_real_gives_one_record():
    """`.c10116886`: two $z-only 852s plus one real -> ONE holding."""
    parsed = ParsedRecord(leader="0" * 24, entries=[], fields=[
        Field_("001", None, None, content=".c10116886"),
        Field_("852", "  ", [("z", "See bib")]),
        Field_("852", "  ", [("z", "SOME VOLS ARE INCOMPLETE")]),
        Field_("852", "  ", [("a", " "), ("b", "apene"), ("z", "own")]),
    ])
    fix_missing_852_location(parsed)
    records, details = split_holdings_multiple_852(parsed)
    assert len(records) == 1 and len(details) == 2
    f852 = [f for f in records[0].fields if f.tag == "852"]
    assert len(f852) == 1 and ("b", "apene") in f852[0].subfields
    zs = [d for c, d in f852[0].subfields if c == "z"]
    assert zs == ["own", "See bib", "SOME VOLS ARE INCOMPLETE"]
    assert not any(f.content and f.content.endswith("-2") for f in records[0].fields)


def test_single_852_without_location_still_gets_placeholder():
    parsed = ParsedRecord(leader="0" * 24, entries=[], fields=[
        Field_("852", "  ", [("z", "note")]),
    ])
    assert fix_missing_852_location(parsed)
    assert ("b", "Migration") in parsed.fields[0].subfields
