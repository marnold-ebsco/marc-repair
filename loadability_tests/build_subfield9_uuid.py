"""Bugfest probe 3 (trillium): a UUID or bare-number $9 in 246/247 and the non-linkable 6XX tags.

Question: a UUID $9 passes FOLIO's authorityId pattern but points at no authority -- what does
FOLIO do with it? And do 247 and the non-linkable 6XX reject a bare number like 246 does?
"""
import os
from pymarc import Record, Field, Subfield, Indicators

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "subfield9_uuid")
os.makedirs(OUT, exist_ok=True)
NOPE = "5f2a9c1e-3b7d-4e8a-9c41-0d6e7b2a1f33"   # a UUID that is no authority record
REAL = "429ca2c9-4d92-458a-8f8d-9442872fa8a8"   # LC "Cats" authority on bugfest trillium
NUM = "292259"


def F(tag, subs, ind=(" ", " ")):
    return Field(tag, Indicators(*ind), [Subfield(c, v) for c, v in subs])


def rec(rid, field):
    r = Record()
    r.leader = "00000nam a2200000 a 4500"
    r.add_field(Field("001", data=rid))
    r.add_field(Field("008", data="780615s1999    xxu           000 0 eng d"))
    r.add_field(F("245", [("a", f"Title {rid}")], ("0", "0")))
    r.add_field(field)
    return r


cases = [
    ("s9c-246-nope", "246 $9 UUID, no such authority", F("246", [("a", "Variant"), ("9", NOPE)], ("3", " "))),
    ("s9c-246-real", "246 $9 UUID of a real authority (Cats)", F("246", [("a", "Variant"), ("9", REAL)], ("3", " "))),
    ("s9c-247-nope", "247 $9 UUID, no such authority", F("247", [("a", "Former"), ("9", NOPE)], ("1", "0"))),
    ("s9c-247-num", "247 $9 bare number", F("247", [("a", "Former"), ("9", NUM)], ("1", "0"))),
    ("s9c-653-nope", "653 $9 UUID, no such authority", F("653", [("a", "Term"), ("9", NOPE)])),
    ("s9c-653-num", "653 $9 bare number", F("653", [("a", "Term"), ("9", NUM)])),
    ("s9c-654-num", "654 $9 bare number", F("654", [("a", "Term"), ("9", NUM)])),
    ("s9c-656-num", "656 $9 bare number", F("656", [("a", "Occupation"), ("9", NUM)], (" ", "7"))),
    ("s9c-657-num", "657 $9 bare number", F("657", [("a", "Function"), ("9", NUM)], (" ", "7"))),
    ("s9c-658-num", "658 $9 bare number", F("658", [("a", "Objective"), ("9", NUM)])),
    ("s9c-662-num", "662 $9 bare number", F("662", [("a", "Place"), ("9", NUM)])),
    ("s9c-688-nope", "688 $9 UUID, no such authority", F("688", [("a", "Term"), ("9", NOPE)])),
    ("s9c-688-num", "688 $9 bare number", F("688", [("a", "Term"), ("9", NUM)])),
]
with open(os.path.join(OUT, "subfield9_uuid_raw.mrc"), "wb") as fh:
    for rid, _t, field in cases:
        fh.write(rec(rid, field).as_marc())
with open(os.path.join(OUT, "cases.tsv"), "w") as fh:
    for rid, t, _f in cases:
        fh.write(f"{rid}\t{t}\n")
print(len(cases), "records ->", OUT)
