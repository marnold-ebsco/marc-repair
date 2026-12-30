"""Bugfest probe 2: $9 in the remaining 1XX and the 2XX fields. Writes raw + repaired files."""
import os
from pymarc import Record, Field, Subfield, Indicators

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "subfield9_1xx2xx")
os.makedirs(OUT, exist_ok=True)
U = "5f2a9c1e-3b7d-4e8a-9c41-0d6e7b2a1f33"


def F(tag, subs, ind=(" ", " ")):
    return Field(tag, Indicators(*ind), [Subfield(c, v) for c, v in subs])


def rec(rid, extra, t245=None):
    r = Record()
    r.leader = "00000nam a2200000 a 4500"
    r.add_field(Field("001", data=rid))
    r.add_field(Field("008", data="780615s1999    xxu           000 0 eng d"))
    r.add_field(t245 or F("245", [("a", f"Title {rid}")], ("0", "0")))
    for f in extra:
        r.add_field(f)
    return r


cases = [
    ("s9b-110", "110 $9 bare number", [F("110", [("a", "Acme Corp."), ("9", "292251")], ("2", " "))], None),
    ("s9b-111", "111 $9 bare number", [F("111", [("a", "Big Conference"), ("9", "292252")], ("2", " "))], None),
    ("s9b-130", "130 $9 bare number", [F("130", [("a", "Some uniform title"), ("9", "292253")])], None),
    ("s9b-210", "210 $9 bare number", [F("210", [("a", "Abbrev. title"), ("9", "292254")], ("0", " "))], None),
    ("s9b-222", "222 $9 bare number", [F("222", [("a", "Key title"), ("9", "292255")], (" ", "0"))], None),
    ("s9b-240", "240 $9 bare number", [F("100", [("a", "Smith, John")], ("1", " ")),
                                       F("240", [("a", "Uniform"), ("9", "292256")], ("1", "0"))], None),
    ("s9b-240u", "240 $9 UUID", [F("100", [("a", "Smith, John")], ("1", " ")),
                                 F("240", [("a", "Uniform two"), ("9", U)], ("1", "0"))], None),
    ("s9b-245", "245 $9 bare number", [], F("245", [("a", "Title with nine"), ("9", "292257")], ("0", "0"))),
    ("s9b-245b", "245 $9 first, then $a", [], F("245", [("9", "292258"), ("a", "Title nine first")], ("0", "0"))),
    ("s9b-246", "246 $9 bare number", [F("246", [("a", "Variant title"), ("9", "292259")], ("3", " "))], None),
    ("s9b-250", "250 $9 bare number", [F("250", [("a", "2nd ed."), ("9", "292260")])], None),
    ("s9b-255", "255 $9 bare number", [F("255", [("a", "Scale 1:100"), ("9", "292261")])], None),
    ("s9b-260", "260 $9 bare number",
     [F("260", [("a", "Place"), ("b", "Pub"), ("c", "1999"), ("9", "292262")])], None),
    ("s9b-264", "264 $9 bare number",
     [F("264", [("a", "Place"), ("b", "Pub"), ("c", "2000"), ("9", "292263")], (" ", "1"))], None),
    ("s9b-245text", "245 $9 text value", [],
     F("245", [("a", "Title with text nine"), ("9", "Active Record")], ("0", "0"))),
]
with open(os.path.join(OUT, "subfield9_1xx2xx_raw.mrc"), "wb") as fh:
    for rid, _t, extra, t245 in cases:
        fh.write(rec(rid, extra, t245).as_marc())
with open(os.path.join(OUT, "cases.tsv"), "w") as fh:
    for rid, t, _e, _t in cases:
        fh.write(f"{rid}\t{t}\n")
print(len(cases), "records ->", OUT)
