"""Build a small FOLIO load-test file: one defect per record.

Each record is otherwise valid (001, 907 $a, 008, 245), so a FOLIO Data Import
failure points at exactly one defect. Used to confirm which defects keep a
record from loading (the UNLOADABLE WITHOUT REMEDIATION label in the log).

Outputs, in sample_files/:
    folio_loadability_test.mrc          one defect per record, loads batch-safe
    folio_loadability_test_oversized.mrc  record > 99999 bytes (leader sentinel);
                                        kept apart because FOLIO aborts the
                                        WHOLE batch on it
    folio_loadability_test_manifest.txt  record id -> defect

Legacy five-part builder; loadability_tests/build.py re-cuts its records by category.
"""

from __future__ import annotations

import itertools
import os
import sys
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # repo root
sys.path.insert(0, ROOT)

import marc_repair as m  # noqa: E402

OUT_DIR = os.path.join(ROOT, "sample_files")
LEADER = "00000nam a2200000 a 4500"
GOOD_008 = "210101s2021    xxu           000 0 eng d"


def _rec(rid: str, *, drop=(), extra=(), leader: str = LEADER, **replace) -> bytes:
    """A valid baseline record; `drop` removes tags, `replace` swaps a tag's
    field ("t245" -> Field_), `extra` appends more fields."""
    fields = {
        "001": m.Field_("001", None, None, content=rid),
        "008": m.Field_("008", None, None, content=GOOD_008),
        "245": m.Field_("245", "00", [("a", f"Title of {rid}.")]),
        "907": m.Field_("907", "  ", [("a", ".b" + str(zlib.crc32(rid.encode()) % 10**7).zfill(7) + "x")]),
    }
    for tag in drop:
        fields.pop(tag)
    for key, field in replace.items():
        fields[key[1:]] = field
    ordered = [fields[t] for t in sorted(fields)] + list(extra)
    return m.assemble_marc(m.ParsedRecord(leader=leader, entries=[], fields=ordered))


def _standard_tags(lo: int, hi: int) -> list[str]:
    """Standard data-field tags lo..hi from standard_marc_fields.txt."""
    tags, in_standard = [], False
    with open(os.path.join(ROOT, "standard_marc_fields.txt"), encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line.startswith("["):
                in_standard = line == "[standard]"
            elif in_standard and line and not line.startswith("#"):
                tag = line.split("|")[0].strip()
                if tag.isdigit() and lo <= int(tag) <= hi:
                    tags.append(tag)
    return tags


def build() -> tuple[list[tuple[str, str, bytes]], bytes]:
    F = m.Field_
    cases: list[tuple[str, str, bytes]] = [
        ("lt-control", "no defect (control)", _rec("lt-control")),
        ("lt-no245", "no 245", _rec("lt-no245", drop=("245",))),
        ("lt-245-no-a", "245 present, no $a (only $b)",
         _rec("lt-245-no-a", t245=F("245", "00", [("b", "Subtitle only")]))),
        ("lt-245-ws-a", "245 with whitespace-only $a",
         _rec("lt-245-ws-a", t245=F("245", "00", [("a", " "), ("c", "by X")]))),
        ("lt-245-punct-a", "245 with punctuation-only $a (not yet detected)",
         _rec("lt-245-punct-a", t245=F("245", "00", [("a", ".")]))),
        ("lt-245-no-a-has-246", "245 with no $a, usable 246 exists (fallback)",
         _rec("lt-245-no-a-has-246", t245=F("245", "00", [("c", "by X")]),
              extra=[F("246", "3 ", [("a", "Varying title")])])),
        ("lt-no008", "no 008", _rec("lt-no008", drop=("008",))),
        ("lt-short008", "008 only 30 characters", _rec(
            "lt-short008", t008=F("008", None, None, content=GOOD_008[:30]))),
        ("lt-long008-41", "008 41 characters (one over the standard 40)", _rec(
            "lt-long008-41", t008=F("008", None, None, content=GOOD_008 + "x"))),
        ("lt-long008-60", "008 60 characters (20 over the standard 40)", _rec(
            "lt-long008-60", t008=F("008", None, None, content=GOOD_008 + "x" * 20))),
        ("lt-badtag", "non-numeric tag (FMT)", _rec(
            "lt-badtag", extra=[F("FMT", "00", [("a", "Odd tag")])])),
        ("lt-010-ws-a", "010 with whitespace-only $a", _rec(
            "lt-010-ws-a", extra=[F("010", "  ", [("a", " ")])])),
        ("lt-010-z-only", "010 with only $z (no $a at all)", _rec(
            "lt-010-z-only", extra=[F("010", "  ", [("z", "2001001234")])])),
        ("lt-010-a-only", "010 with $a only (expected to load)", _rec(
            "lt-010-a-only", extra=[F("010", "  ", [("a", "   2001001234")])])),
        ("lt-010-a-and-z", "010 with $a and $z (expected to load)", _rec(
            "lt-010-a-and-z", extra=[F(
                "010", "  ", [("a", "   2001001234"), ("z", "   2001005678")])])),
        ("lt-020-ws-a", "020 with whitespace-only $a", _rec(
            "lt-020-ws-a", extra=[F("020", "  ", [("a", " ")])])),
        ("lt-035-ws-a", "035 with whitespace-only $a", _rec(
            "lt-035-ws-a", extra=[F("035", "  ", [("a", " ")])])),
        ("lt-600-no-a", "600 with no $a", _rec(
            "lt-600-no-a", extra=[F("600", "10", [("d", "1900-1980")])])),
        ("lt-650-no-a", "650 with no $a", _rec(
            "lt-650-no-a", extra=[F("650", " 0", [("x", "History")])])),
        ("lt-700-no-a", "700 with no $a", _rec(
            "lt-700-no-a", extra=[F("700", "1 ", [("e", "author")])])),
        ("lt-710-no-a", "710 with no $a", _rec(
            "lt-710-no-a", extra=[F("710", "2 ", [("e", "publisher")])])),
        ("lt-019-ws-a", "019 with whitespace-only $a", _rec(
            "lt-019-ws-a", extra=[F("019", "  ", [("a", " ")])])),
        ("lt-022-ws-a", "022 with whitespace-only $a", _rec(
            "lt-022-ws-a", extra=[F("022", "  ", [("a", " ")])])),
        ("lt-024-ws-a", "024 with whitespace-only $a", _rec(
            "lt-024-ws-a", extra=[F("024", "  ", [("a", " ")])])),
        ("lt-028-ws-a", "028 with whitespace-only $a", _rec(
            "lt-028-ws-a", extra=[F("028", "  ", [("a", " ")])])),
        ("lt-074-ws-a", "074 with whitespace-only $a", _rec(
            "lt-074-ws-a", extra=[F("074", "  ", [("a", " ")])])),
        ("lt-100-no-a", "100 with no $a", _rec(
            "lt-100-no-a", extra=[F("100", "1 ", [("x", "Subdivision")])])),
        ("lt-110-no-a", "110 with no $a", _rec(
            "lt-110-no-a", extra=[F("110", "2 ", [("x", "Subdivision")])])),
        ("lt-611-no-a", "611 with no $a", _rec(
            "lt-611-no-a", extra=[F("611", "2 ", [("x", "Subdivision")])])),
        ("lt-651-no-a", "651 with no $a", _rec(
            "lt-651-no-a", extra=[F("651", " 0", [("x", "Subdivision")])])),
        ("lt-711-no-a", "711 with no $a", _rec(
            "lt-711-no-a", extra=[F("711", "2 ", [("x", "Subdivision")])])),
        ("lt-730-no-a", "730 with no $a", _rec(
            "lt-730-no-a", extra=[F("730", "0 ", [("x", "Subdivision")])])),
        ("lt-020-z-only", "020 with only $z (no $a)", _rec(
            "lt-020-z-only", extra=[F("020", "  ", [("z", "123456")])])),
        ("lt-022-z-only", "022 with only $z (no $a)", _rec(
            "lt-022-z-only", extra=[F("022", "  ", [("z", "123456")])])),
        ("lt-024-z-only", "024 with only $z (no $a)", _rec(
            "lt-024-z-only", extra=[F("024", "  ", [("z", "123456")])])),
        ("lt-028-b-only", "028 with only $b (no $a)", _rec(
            "lt-028-b-only", extra=[F("028", "  ", [("b", "123456")])])),
        ("lt-035-z-only", "035 with only $z (no $a)", _rec(
            "lt-035-z-only", extra=[F("035", "  ", [("z", "123456")])])),
        ("lt-074-z-only", "074 with only $z (no $a)", _rec(
            "lt-074-z-only", extra=[F("074", "  ", [("z", "123456")])])),
        ("lt-020-ws-a-and-z", "020 whitespace $a plus a real $z (repair leaves $z only)", _rec(
            "lt-020-ws-a-and-z", extra=[F("020", "  ", [("a", " "), ("z", "9780000000002")])])),
        ("lt-dup100", "two 100 fields (non-repeatable)", _rec(
            "lt-dup100", extra=[F("100", "1 ", [("a", "Smith, Ann")]),
                                F("100", "1 ", [("a", "Jones, Bob")])])),
        ("lt-dup245", "two 245 fields (non-repeatable)", _rec(
            "lt-dup245", extra=[F("245", "00", [("a", "Second title.")])])),
        ("lt-dup008", "two 008 fields (non-repeatable)", _rec(
            "lt-dup008", extra=[F("008", None, None, content=GOOD_008)])),
        ("lt-no907a", "no 907 $a (Sierra only; has 001)", _rec(
            "lt-no907a", drop=("907",))),
    ]
    F2 = m.Field_
    have = {c[0] for c in cases}
    # every standard 1xx/6xx/7xx/8xx tag with no $a (only an $x), skipping ones above
    for tag in _standard_tags(100, 199) + _standard_tags(600, 899):
        rid = f"lt-{tag}-no-a"
        if rid not in have:
            cases.append((rid, f"{tag} with no $a (sweep)", _rec(
                rid, extra=[F2(tag, "  ", [("x", "Subdivision")])])))
    more = [
        ("lt-880-no-6", "880 with no $6", _rec(
            "lt-880-no-6", extra=[F2("880", "  ", [("a", "Alternate text")])])),
        ("lt-856-no-u", "856 with no $u (only $y)", _rec(
            "lt-856-no-u", extra=[F2("856", "40", [("y", "Link text")])])),
        ("lt-650-empty-a", "650 with an empty $a plus $x", _rec(
            "lt-650-empty-a", extra=[F2("650", " 0", [("a", ""), ("x", "History")])])),
        ("lt-020-empty-a", "020 with an empty $a", _rec(
            "lt-020-empty-a", extra=[F2("020", "  ", [("a", "")])])),
        ("lt-245-empty-a", "245 with an empty $a plus $c", _rec(
            "lt-245-empty-a", t245=F2("245", "00", [("a", ""), ("c", "by X")]))),
        ("lt-bad-indicator", "650 with a non-standard indicator (x)", _rec(
            "lt-bad-indicator", extra=[F2("650", "x0", [("a", "Topic")])])),
        ("lt-bad-biblevel", "leader/07 bibliographic level 'z'", _rec(
            "lt-bad-biblevel", leader=LEADER[:7] + "z" + LEADER[8:])),
        ("lt-bad-status", "leader/05 record status 'x'", _rec(
            "lt-bad-status", leader=LEADER[:5] + "x" + LEADER[6:])),
        ("lt-no001", "no 001 (has 907 $a)", _rec("lt-no001", drop=("001",))),
        ("lt-dup001", "two 001 fields", _rec(
            "lt-dup001", extra=[F2("001", None, None, content="lt-dup001-second")])),
        ("lt-041-bad-lang", "041 $a with an invalid language code", _rec(
            "lt-041-bad-lang", extra=[F2("041", "0 ", [("a", "abc")])])),
        ("lt-008-bad-lang", "008 language code 'abc' (not a MARC code)", _rec(
            "lt-008-bad-lang", t008=F2(
                "008", None, None, content=GOOD_008[:35] + "abc" + GOOD_008[38:]))),
        ("lt-600-empty-a-d", "600 empty $a plus $d", _rec(
            "lt-600-empty-a-d", extra=[F2("600", "10", [('a', ''), ('d', '1900-1980')])])),
        ("lt-600-ws-a-d", "600 whitespace $a plus $d", _rec(
            "lt-600-ws-a-d", extra=[F2("600", "10", [('a', ' '), ('d', '1900-1980')])])),
        ("lt-650-ws-a-x", "650 whitespace $a plus $x", _rec(
            "lt-650-ws-a-x", extra=[F2("650", " 0", [('a', ' '), ('x', 'History')])])),
        ("lt-650-punct-a-x", "650 punctuation-only $a plus $x", _rec(
            "lt-650-punct-a-x", extra=[F2("650", " 0", [('a', '.'), ('x', 'History')])])),
        ("lt-700-empty-a-e", "700 empty $a plus $e", _rec(
            "lt-700-empty-a-e", extra=[F2("700", "1 ", [('a', ''), ('e', 'author')])])),
        ("lt-700-ws-a-de", "700 whitespace $a plus $d and $e", _rec(
            "lt-700-ws-a-de", extra=[F2(
                "700", "1 ", [('a', ' '), ('d', '1900-'), ('e', 'author')])])),
        ("lt-700-empty-a-t", "700 empty $a plus $t (title)", _rec(
            "lt-700-empty-a-t", extra=[F2("700", "1 ", [('a', ''), ('t', 'A title')])])),
        ("lt-700-punct-a-e", "700 punctuation-only $a plus $e", _rec(
            "lt-700-punct-a-e", extra=[F2("700", "1 ", [('a', '.'), ('e', 'author')])])),
        ("lt-710-empty-a-e", "710 empty $a plus $e", _rec(
            "lt-710-empty-a-e", extra=[F2("710", "2 ", [('a', ''), ('e', 'publisher')])])),
        ("lt-710-ws-a-e", "710 whitespace $a plus $e", _rec(
            "lt-710-ws-a-e", extra=[F2("710", "2 ", [('a', ' '), ('e', 'publisher')])])),
    ]
    # 7xx with an empty $a plus exactly ONE other subfield: which ones count as a name?
    # every valid subfield of each tag except $a, one at a time
    matrix = {"700": ("1 ", "bcdeqngfjklmoprstux04"), "710": ("2 ", "bcdefgklmnoprstux04"),
              "711": ("2 ", "cdefgjklnpqstux04")}
    for tag, (ind, codes) in matrix.items():
        for code in codes:
            rid = f"lt-{tag}-empty-a-plus-{code}"
            more.append((rid, f"{tag} empty $a plus only ${code}", _rec(
                rid, extra=[F2(tag, ind, [("a", ""), (code, "Test")])])))
    cases.extend(more)
    big = m.assemble_marc(m.ParsedRecord(leader=LEADER, entries=[], fields=[
        F("001", None, None, content="lt-oversized"),
        F("008", None, None, content=GOOD_008),
        F("245", "00", [("a", "Oversized record.")]),
        F("907", "  ", [("a", ".b9999999x")]),
    ] + [F(f"5{i:02d}", "  ", [("a", "x" * 9000)]) for i in range(12)]))
    return cases, big


def _swap(raw: bytes, old: bytes, new: bytes) -> bytes:
    """Replace exactly one occurrence of `old` by `new` (callers keep the lengths equal)."""
    assert raw.count(old) == 1, old
    return raw.replace(old, new)


def _set_len(raw: bytes, n: int) -> bytes:
    """Rewrite the 5-digit record length in the leader."""
    return b"%05d" % n + raw[5:]


def build_extra() -> list[tuple[str, str, bytes]]:
    """Extra one-defect records: 008/001 edge cases, encoding, odd subfield structure, non-blank identifiers."""
    F = m.Field_
    cases: list[tuple[str, str, bytes]] = []

    def add(rid: str, why: str, raw: bytes) -> None:
        cases.append((rid, why, raw))

    # 008 edge cases (long 008s are lt-long008-* in build())
    for rid, why, content in (
            ("lt-empty008", "008 present but zero-length", ""),
            ("lt-blank008", "008 of 40 spaces", " " * 40),
            ("lt-short008-39", "008 39 characters (one short)", GOOD_008[:39]),
            ("lt-nonascii008", "008 with a non-ASCII character (e-acute) in the date area",
             GOOD_008[:7] + "\u00e9" + GOOD_008[8:])):
        add(rid, why, _rec(rid, t008=F("008", None, None, content=content)))
    # 001 edge cases
    for rid, why, content in (
            ("lt-empty001", "001 present but zero-length", ""),
            ("lt-blank001", "001 of one space", " "),
            ("lt-space001", "001 containing spaces", "lt space 001"),
            ("lt-long001", "001 of 500 characters", "x" * 500)):
        add(rid, why, _rec(rid, t001=F("001", None, None, content=content)))
    for suffix in ("a", "b"):
        rid = f"lt-dupid-{suffix}"
        add(rid, "two records in the file share one 001 (lt-dupid-shared)",
            _rec(rid, t001=F("001", None, None, content="lt-dupid-shared")))
    # encoding
    rid = "lt-enc-badutf8"
    add(rid, "invalid UTF-8 bytes (ff fe c3 28) at the start of the title",
        _swap(_rec(rid), b"Title of ", b"\xff\xfe\xc3\x28 bad "))
    rid = "lt-enc-marc8-leader-utf8-bytes"
    raw = _rec(rid, t245=F("245", "00", [("a", f"Title of {rid}. Caf\u00e9")]))
    add(rid, "leader/09 blank (MARC-8) but the title holds UTF-8 bytes", raw[:9] + b" " + raw[10:])
    rid = "lt-enc-latin1-leader-blank"
    add(rid, "leader/09 blank and the title holds a Latin-1 e-acute byte (e9)", _rec(
        rid, leader=LEADER[:9] + " " + LEADER[10:], t245=F("245", "00", [("a", f"Title of {rid}. Caf\u00e9")])))
    for rid, why, text in (
            ("lt-enc-nul-in-title", "NUL (0x00) inside the title", "Title of lt-enc-nul-in-title. A\x00B"),
            ("lt-enc-esc-in-title", "ESC (0x1b) inside the title", "Title of lt-enc-esc-in-title. A\x1b(BB"),
            ("lt-enc-emoji", "4-byte UTF-8 character in the title", "Title of lt-enc-emoji. \U0001F600"),
            ("lt-enc-combining", "combining accent in the title", "Title of lt-enc-combining. Cafe\u0301")):
        add(rid, why, _rec(rid, t245=F("245", "00", [("a", text)])))
    # odd subfield structure
    add("lt-struct-650-no-subfields", "650 with indicators but no subfields",
        _rec("lt-struct-650-no-subfields", extra=[F("650", " 0", [])]))
    add("lt-struct-245-no-subfields", "245 with indicators but no subfields",
        _rec("lt-struct-245-no-subfields", t245=F("245", "00", [])))
    for rid, why, code in (
            ("lt-struct-650-code-1", "650 with a numeric subfield code ($1)", "1"),
            ("lt-struct-650-code-upper", "650 with an uppercase subfield code ($A)", "A")):
        add(rid, why, _rec(rid, extra=[F("650", " 0", [(code, "Topic")])]))
    add("lt-struct-245-many-subfields", "245 with $a and 300 repeated $x subfields", _rec(
        "lt-struct-245-many-subfields",
        t245=F("245", "00", [("a", "Title of lt-struct-245-many-subfields.")] + [("x", "v")] * 300)))
    # identifiers whose $a is not blank but unusual
    for rid, why, tag, ind, subs in (
            ("lt-020-invalid", "020 $a is text, not an ISBN", "020", "  ", [("a", "not-an-isbn")]),
            ("lt-020-long", "020 $a of 2000 characters", "020", "  ", [("a", "9" * 2000)]),
            ("lt-020-two-a", "020 with two $a subfields, the second blank", "020", "  ",
             [("a", "9780000000002"), ("a", " ")]),
            ("lt-022-invalid", "022 $a is text, not an ISSN", "022", "  ", [("a", "ABCD-EFGH")]),
            ("lt-035-long", "035 $a of 3000 characters", "035", "  ", [("a", "x" * 3000)]),
            ("lt-010-long", "010 $a of 1000 characters", "010", "  ", [("a", "1" * 1000)]),
            ("lt-024-nonascii", "024 $a with non-ASCII characters", "024", "  ",
             [("a", "\u00dcn\u00efc\u00f6d\u00e9-123")])):
        add(rid, why, _rec(rid, extra=[F(tag, ind, subs)]))
    return cases


def build_malformed() -> list[tuple[str, str, bytes]]:
    """Structurally damaged records (not valid ISO 2709), each followed by a valid sentinel record so the log
    shows whether the records after a damaged one still load. Loaded last and alone, like the oversized record."""
    cases: list[tuple[str, str, bytes]] = []
    n = [0]

    def sentinel() -> tuple[str, str, bytes]:
        n[0] += 1
        rid = f"lt-mal-ok-{n[0]}"
        return rid, "valid sentinel record (should load)", _rec(rid)

    def dir_end(b: bytes) -> int:
        return b.index(b"\x1e")

    mutations = [
        ("length-short", "leader length 10 bytes too small", lambda b: _set_len(b, len(b) - 10)),
        ("length-long", "leader length 10 bytes too large", lambda b: _set_len(b, len(b) + 10)),
        ("length-nonnumeric", "leader length is not numeric (0000x)", lambda b: b"0000x" + b[5:]),
        ("base-high", "leader base address 5 too high",
         lambda b: b[:12] + b"%05d" % (int(b[12:17]) + 5) + b[17:]),
        ("base-low", "leader base address 5 too low",
         lambda b: b[:12] + b"%05d" % (int(b[12:17]) - 5) + b[17:]),
        ("dir-length-overrun", "first directory entry claims a field length of 9999",
         lambda b: b[:27] + b"9999" + b[31:]),
        ("dir-start-wrong", "first directory entry starts at position 99999",
         lambda b: b[:31] + b"99999" + b[36:]),
        ("dir-extra-byte", "one extra byte inside the directory",
         lambda b: _set_len(b[:dir_end(b)] + b" " + b[dir_end(b):], len(b) + 1)),
        ("no-record-terminator", "record terminator (0x1d) missing",
         lambda b: _set_len(b[:-1], len(b) - 1)),
        ("no-field-terminator", "last field terminator (0x1e) replaced by a space",
         lambda b: b[:-2] + b" " + b[-1:]),
        ("leader-only", "leader and terminator only (no directory, no fields)",
         lambda b: _set_len(b[:24] + b"\x1d", 25)),
        ("trailing-junk", "valid record followed by 27 junk bytes before the next record",
         lambda b: b + b"junk bytes between records\n"),
    ]
    cases.append(sentinel())
    for key, why, fn in mutations:
        rid = f"lt-mal-{key}"
        cases.append((rid, why, fn(_rec(rid))))
        cases.append(sentinel())
    # a symbol subfield code makes the importer's MARC parser (marc4j) throw "Invalid code"; the job log then loses
    # entries for other records of the same load, so it must not share a file with the one-defect records
    rid = "lt-struct-650-code-sym"
    cases.append((rid, "650 with a symbol subfield code ($!): parser error, damages the job log",
                  _rec(rid, extra=[m.Field_("650", " 0", [("!", "Topic")])])))
    cases.append(sentinel())
    rid = "lt-mal-truncated"
    raw = _rec(rid)
    cases.append((rid, "record cut off halfway (end of file)", raw[:len(raw) // 2]))
    return cases


#: Part 2: 1xx and 2xx matrices, plus every standard 010-599 tag with no $a.
_MATRIX2 = {
    "100": ("1 ", "bcdefgjklnpqtu04"), "110": ("2 ", "bcdefgklnptu04"),
    "111": ("2 ", "cdefgjklnpqtu04"), "130": ("0 ", "dfghklmnoprst0"),
    "240": ("10", "dfghklmnoprs0"), "242": ("10", "bchnpy"),
    "245": ("00", "bcfghknps"), "246": ("3 ", "bfghinp"),
    "210": ("0 ", "b"), "222": (" 0", "b"), "247": ("10", "bfghnpx"),
}
_ALREADY_SWEPT = {"010", "019", "020", "022", "024", "028", "035", "074", "245", "880"}


def build_part2() -> list[tuple[str, str, bytes]]:
    F = m.Field_
    cases: list[tuple[str, str, bytes]] = []
    for tag, (ind, codes) in _MATRIX2.items():
        for code in codes:
            rid = f"lt2-{tag}-empty-a-plus-{code}"
            fld = F(tag, ind, [("a", ""), (code, "Test")])
            if tag == "245":
                cases.append((rid, f"245 empty $a plus only ${code}", _rec(rid, t245=fld)))
            else:
                cases.append((rid, f"{tag} empty $a plus only ${code}", _rec(rid, extra=[fld])))
    for tag in _standard_tags(10, 599):
        if tag in _ALREADY_SWEPT or tag in _MATRIX2:
            continue
        rid = f"lt2-{tag}-no-a"
        cases.append((rid, f"{tag} with no $a (only $8)", _rec(
            rid, extra=[F(tag, "  ", [("8", "1.1")])])))
    # subfields that FAIL alone (empty $a plus just that one): do any pairs, or all of
    # them together, load?
    fail_alone = {"700": ("1 ", "emorsx04"), "710": ("2 ", "emorsx04"),
                  "711": ("2 ", "ejqsx04")}
    for tag, (ind, codes) in fail_alone.items():
        groups = list(itertools.combinations(codes, 2)) + [tuple(codes)]
        for grp in groups:
            rid = f"lt2-{tag}-empty-a-combo-{''.join(grp)}"
            subs = [("a", "")] + [(c, "Test") for c in grp]
            cases.append((rid, f"{tag} empty $a plus ${' $'.join(grp)} (each fails alone)",
                          _rec(rid, extra=[F(tag, ind, subs)])))
    # more subfields not in the first matrix ($h $i and the control/link ones 1 2 3 5 6 7 8),
    # one at a time, then ALL non-name candidates together (if that loads, bisect it)
    more_codes = {"700": ("1 ", "hi1235678"), "710": ("2 ", "hi1235678"),
                  "711": ("2 ", "i1235678")}
    for tag, (ind, codes) in more_codes.items():
        for code in codes:
            rid = f"lt2-{tag}-empty-a-plus-{code}"
            cases.append((rid, f"{tag} empty $a plus only ${code}", _rec(
                rid, extra=[F(tag, ind, [("a", ""), (code, "Test")])])))
        everything = fail_alone[tag][1] + codes
        rid = f"lt2-{tag}-empty-a-ALL-non-name"
        subs = [("a", "")] + [(c, "Test") for c in everything]
        cases.append((rid, f"{tag} empty $a plus every non-name subfield: {everything}",
                      _rec(rid, extra=[F(tag, ind, subs)])))
    return cases


#: Part 3: the SAME subfield matrices with $a ABSENT, whitespace-only and punctuation-only
#: (part 2 only used an empty $a), for 1xx/2xx, plus 7xx with $a absent.
_MATRIX3_7XX = {
    "700": ("1 ", "bcdeqngfjklmoprstux04" + "hi1235678"),
    "710": ("2 ", "bcdefgklmnoprstux04" + "hi1235678"),
    "711": ("2 ", "cdefgjklnpqstux04" + "i1235678"),
}


def build_part3() -> list[tuple[str, str, bytes]]:
    F = m.Field_
    cases: list[tuple[str, str, bytes]] = []
    variants = (("absent", None), ("ws", " "), ("punct", "."))
    for tag, (ind, codes) in _MATRIX2.items():
        for vname, aval in variants:
            for code in codes:
                subs = ([] if aval is None else [("a", aval)]) + [(code, "Test")]
                rid = f"lt3-{tag}-a-{vname}-plus-{code}"
                fld = F(tag, ind, subs)
                raw = _rec(rid, t245=fld) if tag == "245" else _rec(rid, extra=[fld])
                cases.append((rid, f"{tag} $a {vname} plus only ${code}", raw))
    for tag, (ind, codes) in _MATRIX3_7XX.items():
        for code in codes:
            rid = f"lt3-{tag}-a-absent-plus-{code}"
            cases.append((rid, f"{tag} $a absent plus only ${code}", _rec(
                rid, extra=[F(tag, ind, [(code, "Test")])])))
    return cases


#: What counts as "blank": whitespace kinds beyond the plain space already
#: tested (part 4), keyed by a short label for the record id.
_BLANKS = {
    "tab": "\t", "newline": "\n", "nbsp": "\u00a0", "ideographic-space": "\u3000",
    "zero-width-space": "\u200b", "mixed-ws": " \t ",
}
_IDENT_TAGS = ("010", "019", "020", "022", "024", "028", "035", "074")


def build_part4() -> list[tuple[str, str, bytes]]:
    """Edge cases from the 2026-12-18 import: empty `$a` in every identifier
    tag (only 020 was tested), other whitespace kinds, and the boundary of
    a 'usable' contributor name."""
    F = m.Field_
    cases: list[tuple[str, str, bytes]] = []

    def add(rid: str, why: str, fld=None, **kw) -> None:
        cases.append((rid, why, _rec(rid, extra=[fld] if fld else [], **kw)))

    for tag in _IDENT_TAGS:
        add(f"lt4-{tag}-empty-a", f"{tag} with only an empty $a", F(tag, "  ", [("a", "")]))
        add(f"lt4-{tag}-empty-a-z", f"{tag} empty $a plus real $z",
            F(tag, "  ", [("a", ""), ("z", "123")]))
        add(f"lt4-{tag}-ws-a-z", f"{tag} space-only $a plus real $z",
            F(tag, "  ", [("a", " "), ("z", "123")]))
        add(f"lt4-{tag}-punct-a", f"{tag} punctuation-only $a", F(tag, "  ", [("a", ".")]))
        for name, ch in _BLANKS.items():
            add(f"lt4-{tag}-{name}-a", f"{tag} $a only {name}", F(tag, "  ", [("a", ch)]))
    # contributor-name boundary: what is "usable text" in a 7xx / 1xx
    for tag, ind, name_code in (("700", "1 ", "d"), ("710", "2 ", "b"), ("711", "2 ", "c"),
                                ("720", "1 ", "a")):
        for label, val in (("dash", "-"), ("comma", ","), ("paren", "()"), ("digit", "1"),
                           ("zero", "0"), ("tab", "\t"), ("nbsp", "\u00a0"),
                           ("zero-width-space", "\u200b"), ("x", "x")):
            add(f"lt4-{tag}-a-{label}", f"{tag} $a only '{label}', no other subfield",
                F(tag, ind, [("a", val)]))
        for label, val in (("dot", "."), ("space", " "), ("nbsp", "\u00a0"), ("1", "1")):
            if tag == "720":
                continue
            add(f"lt4-{tag}-{name_code}-{label}", f"{tag} no $a, ${name_code} only '{label}'",
                F(tag, ind, [(name_code, val)]))
        add(f"lt4-{tag}-ws-a-real-{name_code}", f"{tag} space-only $a plus real ${name_code}",
            F(tag, ind, [("a", " "), (name_code, "Test")]) if tag != "720"
            else F(tag, ind, [("a", " ")]))
    for tag, ind in (("100", "1 "), ("110", "2 "), ("111", "2 ")):
        for name, ch in _BLANKS.items():
            add(f"lt4-{tag}-a-{name}", f"{tag} $a only {name}, no name subfield",
                F(tag, ind, [("a", ch)]))
        add(f"lt4-{tag}-a-digit", f"{tag} $a only '1'", F(tag, ind, [("a", "1")]))
    for name, ch in _BLANKS.items():
        cases.append((f"lt4-245-a-{name}", f"245 $a only {name}",
                      _rec(f"lt4-245-a-{name}", t245=F("245", "00", [("a", ch)]))))
    return cases


#: Control characters safe inside a MARC subfield (not the 1D/1E/1F delimiters, NUL
#: or ESC). FOLIO's trim() removes everything <= U+0020; DEL (U+007F) is above it.
_CONTROLS = {"soh": "\x01", "bs": "\x08", "vt": "\x0b", "ff": "\x0c", "cr": "\x0d",
             "dle": "\x10", "del": "\x7f"}
#: Trailing punctuation for the contributor-name strip test ("." and "," are known).
_PUNCT = {"semicolon": ";", "colon": ":", "slash": "/", "equals": "=", "plus": "+",
          "bang": "!", "question": "?", "rparen": ")", "lparen": "(", "rbracket": "]",
          "lbracket": "[", "dquote": '"', "squote": "'", "star": "*", "amp": "&",
          "at": "@", "hash": "#", "percent": "%", "tilde": "~", "underscore": "_",
          "pipe": "|", "backslash": "\\", "lt": "<", "gt": ">", "caret": "^",
          "dollar": "$", "backtick": "`", "dot-dot": "..", "dot-comma": ".,",
          "dot-space-comma": ". ,", "dash-dot": "-.", "space-comma-space": " , "}


def build_part5() -> list[tuple[str, str, bytes]]:
    """Open items from the part 4 load: control characters other than tab/newline,
    the 024 `$a`(space)+`$z` oddity, and which trailing punctuation FOLIO strips."""
    F = m.Field_
    cases: list[tuple[str, str, bytes]] = []

    def add(rid: str, why: str, fld) -> None:
        cases.append((rid, why, _rec(rid, extra=[fld])))

    for tag, ind in (("010", "  "), ("020", "  "), ("024", "8 "), ("100", "1 "),
                     ("700", "1 "), ("720", "1 ")):
        for name, ch in _CONTROLS.items():
            add(f"lt5-{tag}-{name}-a", f"{tag} $a only control char {name}",
                F(tag, ind, [("a", ch)]))
        add(f"lt5-{tag}-space-soh-a", f"{tag} $a only space + control char soh",
            F(tag, ind, [("a", " \x01 ")]))
    # 024: space-only $a + $z loaded in part 4 while 010/019/020/022/028/074 failed
    for i1 in "01234578":
        sub2 = [("2", "ismn")] if i1 == "7" else []
        add(f"lt5-024-i{i1}-ws-a-z", f"024 ind1={i1} space-only $a plus real $z",
            F("024", i1 + " ", [("a", " "), ("z", "123")] + sub2))
        add(f"lt5-024-i{i1}-ws-a", f"024 ind1={i1} space-only $a alone",
            F("024", i1 + " ", [("a", " ")] + sub2))
    for code in "cdq":
        add(f"lt5-024-ws-a-{code}", f"024 space-only $a plus ${code}",
            F("024", "8 ", [("a", " "), (code, "Test")]))
    for tag, code in (("020", "q"), ("020", "c"), ("022", "y"), ("028", "b"),
                      ("028", "q"), ("010", "b"), ("074", "z")):
        add(f"lt5-{tag}-ws-a-{code}", f"{tag} space-only $a plus ${code}",
            F(tag, "  ", [("a", " "), (code, "123")]))
    for tag, ind in (("100", "1 "), ("700", "1 ")):
        for name, ch in _PUNCT.items():
            add(f"lt5-{tag}-a-{name}", f"{tag} $a only '{ch}' ({name})",
                F(tag, ind, [("a", ch)]))
    for name, ch in (("semicolon", ";"), ("colon", ":"), ("slash", "/"), ("equals", "="),
                     ("plus", "+")):
        add(f"lt5-700-d-{name}", f"700 no $a, $d only '{ch}' ({name})",
            F("700", "1 ", [("d", ch)]))
    return cases


def main() -> None:
    os.makedirs(OUT_DIR, exist_ok=True)
    cases, big = build()
    with open(os.path.join(OUT_DIR, "folio_loadability_test.mrc"), "wb") as fh:
        for _rid, _why, raw in cases:
            fh.write(raw)
    with open(os.path.join(OUT_DIR, "folio_loadability_test_oversized.mrc"), "wb") as fh:
        fh.write(big)
    with open(os.path.join(OUT_DIR, "folio_loadability_test_manifest.txt"), "w") as fh:
        fh.write("record 001\tdefect\n")
        for rid, why, _raw in cases:
            fh.write(f"{rid}\t{why}\n")
        fh.write("lt-oversized\tover 99999 bytes (separate file; aborts the whole batch)\n")
    part2 = build_part2()
    with open(os.path.join(OUT_DIR, "folio_loadability_test_part2.mrc"), "wb") as fh:
        for _rid, _why, raw in part2:
            fh.write(raw)
    with open(os.path.join(OUT_DIR, "folio_loadability_test_part2_manifest.txt"), "w") as fh:
        fh.write("record 001\tdefect\n")
        for rid, why, _raw in part2:
            fh.write(f"{rid}\t{why}\n")
    part3 = build_part3()
    with open(os.path.join(OUT_DIR, "folio_loadability_test_part3.mrc"), "wb") as fh:
        for _rid, _why, raw in part3:
            fh.write(raw)
    with open(os.path.join(OUT_DIR, "folio_loadability_test_part3_manifest.txt"), "w") as fh:
        fh.write("record 001\tdefect\n")
        for rid, why, _raw in part3:
            fh.write(f"{rid}\t{why}\n")
    part4 = build_part4()
    with open(os.path.join(OUT_DIR, "folio_loadability_test_part4.mrc"), "wb") as fh:
        for _rid, _why, raw in part4:
            fh.write(raw)
    with open(os.path.join(OUT_DIR, "folio_loadability_test_part4_manifest.txt"), "w") as fh:
        fh.write("record 001\tdefect\n")
        for rid, why, _raw in part4:
            fh.write(f"{rid}\t{why}\n")
    part5 = build_part5()
    with open(os.path.join(OUT_DIR, "folio_loadability_test_part5.mrc"), "wb") as fh:
        for _rid, _why, raw in part5:
            fh.write(raw)
    with open(os.path.join(OUT_DIR, "folio_loadability_test_part5_manifest.txt"), "w") as fh:
        fh.write("record 001\tdefect\n")
        for rid, why, _raw in part5:
            fh.write(f"{rid}\t{why}\n")
    print(f"wrote {len(part4)} (part 4) + {len(part5)} (part 5) records")
    print(f"wrote {len(cases)} + {len(part2)} (part 2) + {len(part3)} (part 3) records "
          f"+ 1 oversized to {OUT_DIR}")


if __name__ == "__main__":
    main()
