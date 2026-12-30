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
    records, details, merged = split_holdings_multiple_852(parsed)
    assert len(records) == 1 and details == [] and len(merged) == 1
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
    records, details, merged = split_holdings_multiple_852(parsed)
    assert len(records) == 1 and details == [] and len(merged) == 2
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


def _f852(records):
    return [f for f in records[0].fields if f.tag == "852"]


def test_x_and_z_notes_both_carried():
    parsed = ParsedRecord(leader="0" * 24, entries=[], fields=[
        Field_("852", "  ", [("x", "nonpublic"), ("z", "public")]),
        Field_("852", "  ", [("b", "main")]),
    ])
    fix_missing_852_location(parsed)
    records, details, merged = split_holdings_multiple_852(parsed)
    assert details == [] and len(merged) == 1
    assert _f852(records)[0].subfields == [("b", "main"), ("x", "nonpublic"), ("z", "public")]


def test_notes_go_to_nearest_preceding_location_852():
    parsed = ParsedRecord(leader="0" * 24, entries=[], fields=[
        Field_("001", None, None, content="r1"),
        Field_("852", "  ", [("b", "one")]),
        Field_("852", "  ", [("z", "after one")]),
        Field_("852", "  ", [("b", "two")]),
        Field_("852", "  ", [("z", "after two")]),
    ])
    records, details, merged = split_holdings_multiple_852(parsed)
    assert len(records) == 2 and details == [] and len(merged) == 2
    assert ("z", "after one") in _f852([records[0]])[0].subfields
    assert ("z", "after two") in _f852([records[1]])[0].subfields


def test_multi_852_without_any_location_gets_one_migration_852():
    parsed = ParsedRecord(leader="0" * 24, entries=[], fields=[
        Field_("004", None, None, content="123"),
        Field_("852", "  ", [("z", "note one")]),
        Field_("852", "  ", [("x", "note two"), ("z", "note three")]),
    ])
    details = fix_missing_852_location(parsed)
    assert len(details) == 1
    # the existing note-only 852s are not given a $b
    assert [f.subfields for f in parsed.fields if f.tag == "852"][1:] == [
        [("z", "note one")], [("x", "note two"), ("z", "note three")]]
    records, incomplete, merged = split_holdings_multiple_852(parsed)
    assert len(records) == 1 and incomplete == [] and len(merged) == 2
    f852 = _f852(records)
    assert len(f852) == 1
    assert f852[0].subfields == [
        ("b", "Migration"), ("z", "note one"), ("x", "note two"), ("z", "note three")]


def test_record_with_no_852_gets_one():
    parsed = ParsedRecord(leader="0" * 24, entries=[], fields=[
        Field_("004", None, None, content="123"),
        Field_("866", "  ", [("a", "v.1")]),
    ])
    details = fix_missing_852_location(parsed)
    assert len(details) == 1
    tags = [f.tag for f in parsed.fields]
    assert tags == ["004", "852", "866"]
    assert parsed.fields[1].subfields == [("b", "Migration")]


def test_wms_record_gets_c_not_b():
    for fields in (
        [Field_("004", None, None, content="ocn123")],
        [Field_("004", None, None, content="ocn123"),
         Field_("852", "  ", [("z", "n1")]), Field_("852", "  ", [("z", "n2")])],
    ):
        parsed = ParsedRecord(leader="0" * 24, entries=[], fields=fields)
        assert fix_missing_852_location(parsed)
        new = [f for f in parsed.fields if f.tag == "852" and ("c", "Migration") in f.subfields]
        assert len(new) == 1
        assert not any(c == "b" for f in parsed.fields if f.tag == "852" for c, _ in f.subfields)


def test_other_incomplete_852_still_dropped_as_incomplete():
    parsed = ParsedRecord(leader="0" * 24, entries=[], fields=[
        Field_("852", "  ", [("b", "main")]),
        Field_("852", "  ", [("a", "Somewhere"), ("h", "GHI789")]),
    ])
    records, details, merged = split_holdings_multiple_852(parsed)
    assert len(records) == 1 and len(details) == 1 and merged == []


def test_multi_852_with_only_a_gets_b_on_the_a_852():
    parsed = ParsedRecord(leader="0" * 24, entries=[], fields=[
        Field_("004", None, None, content="123"),
        Field_("852", "  ", [("z", "note")]),
        Field_("852", "  ", [("a", "Main Library"), ("h", "ABC")]),
    ])
    details = fix_missing_852_location(parsed)
    assert len(details) == 1 and "only $a" in details[0]
    assert [f.subfields for f in parsed.fields if f.tag == "852"] == [
        [("z", "note")], [("b", "Migration"), ("a", "Main Library"), ("h", "ABC")]]
    records, incomplete, merged = split_holdings_multiple_852(parsed)
    assert len(records) == 1 and incomplete == [] and len(merged) == 1
    assert _f852(records)[0].subfields == [
        ("b", "Migration"), ("a", "Main Library"), ("h", "ABC"), ("z", "note")]


def test_multi_852_with_a_and_real_b_leaves_a_852_alone():
    parsed = ParsedRecord(leader="0" * 24, entries=[], fields=[
        Field_("852", "  ", [("b", "main")]),
        Field_("852", "  ", [("a", "Somewhere"), ("h", "X")]),
    ])
    assert fix_missing_852_location(parsed) == []
