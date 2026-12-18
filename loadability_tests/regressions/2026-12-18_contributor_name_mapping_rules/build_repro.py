"""Build repro_records.mrc for the contributor-without-name regression.

Run: .venv/bin/python loadability_tests/regressions/2026-12-18_contributor_name_mapping_rules/build_repro.py
Records reuse the suite's valid baseline (001, 008, 245, 907) with one 1xx field each.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(HERE, "..", "..", ".."))

import build_parts as bp  # noqa: E402

F = bp.m.Field_
OK = "loads"
DROPPED = "loads (no contributor stored)"
FAILS = "FAILS"
SAME = "FAILS (same error)"
IND1, IND2 = "1 ", "2 "
# id, description, extra field (None = control), sunflower, trillium, suite record of the same shape
CASES = [
    ("lt-reg-control", "no 1xx at all (control)", None, OK, OK, "lt-control"),
    ("lt-reg-100-ok", "100 with a real name in $a",
     F("100", IND1, [("a", "Smith, Jane,"), ("e", "author")]), OK, OK, "-"),
    ("lt-reg-100-absent-a-e", "100 with NO $a, only $e",
     F("100", IND1, [("e", "author")]), DROPPED, FAILS, "lt3-100-a-absent-plus-e"),
    ("lt-reg-100-empty-a-e", "100 with EMPTY $a plus $e",
     F("100", IND1, [("a", ""), ("e", "author")]), DROPPED, FAILS, "lt2-100-empty-a-plus-e"),
    ("lt-reg-100-empty-a-0", "100 with EMPTY $a plus $0",
     F("100", IND1, [("a", ""), ("0", "n 79021164")]), DROPPED, FAILS, "lt2-100-empty-a-plus-0"),
    ("lt-reg-100-ws-a-e", "100 with whitespace-only $a plus $e",
     F("100", IND1, [("a", " "), ("e", "author")]), SAME, SAME, "lt3-100-a-ws-plus-e"),
    ("lt-reg-100-dot-a-e", "100 with '.' only in $a plus $e",
     F("100", IND1, [("a", "."), ("e", "author")]), SAME, SAME, "lt3-100-a-punct-plus-e"),
    ("lt-reg-110-absent-a-4", "110 with NO $a, only $4",
     F("110", IND2, [("4", "pbl")]), DROPPED, FAILS, "lt3-110-a-absent-plus-4"),
    ("lt-reg-111-absent-a-j", "111 with NO $a, only $j",
     F("111", IND2, [("j", "Participant")]), DROPPED, FAILS, "lt3-111-a-absent-plus-j"),
    ("lt-reg-100-comma-a", "100 with ' , ' only in $a (the opposite direction)",
     F("100", IND1, [("a", " , ")]), FAILS, OK, "lt5-100-a-space-comma-space"),
]

with open(os.path.join(HERE, "repro_records.mrc"), "wb") as out, \
        open(os.path.join(HERE, "repro_records.manifest.tsv"), "w", encoding="utf-8") as man:
    man.write("record_001\tdescription\texpected_sunflower\texpected_trillium\tsame_shape_as_suite_record\n")
    for rid, why, fld, sun, tri, src in CASES:
        raw = bp._rec(rid, extra=[fld] if fld is not None else [])
        out.write(raw)
        man.write(f"{rid}\t{why}\t{sun}\t{tri}\t{src}\n")
print(len(CASES), "records")
