"""Bugfest probe: how does FOLIO treat $9 / $0 on bib fields? Writes raw + repaired test files."""
import os
from pymarc import Record, Field, Subfield, Indicators

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "subfield9")
os.makedirs(OUT, exist_ok=True)
U = "5f2a9c1e-3b7d-4e8a-9c41-0d6e7b2a1f33"
URI = "http://id.loc.gov/authorities/subjects/sh85100001"


def rec(rid, title, *extra):
    r = Record()
    r.leader = "00000nam a2200000 a 4500"
    r.add_field(Field("001", data=rid))
    r.add_field(Field("008", data="780615s1999    xxu           000 0 eng d"))
    r.add_field(Field("245", Indicators("0", "0"), [Subfield("a", f"{title} {rid}")]))
    for f in extra:
        r.add_field(f)
    return r


def F(tag, subs, ind=(" ", "0")):
    return Field(tag, Indicators(*ind), [Subfield(c, v) for c, v in subs])


cases = [
    ("s9-control", "control, no $9", []),
    ("s9-650-9num", "650 $9 bare number", [F("650", [("a", "Cats"), ("9", "92629")])]),
    ("s9-650-9uuid", "650 $9 UUID", [F("650", [("a", "Dogs"), ("9", U)])]),
    ("s9-650-0num", "650 $0 bare number", [F("650", [("a", "Birds"), ("0", "92629")])]),
    ("s9-650-0uri", "650 $0 authority URI", [F("650", [("a", "Fish"), ("0", URI)])]),
    ("s9-650-9num-0uri", "650 $9 bare + $0 URI",
     [F("650", [("a", "Frogs"), ("0", URI), ("9", "92629")])]),
    ("s9-650-9uuid-0uri", "650 $9 UUID + $0 URI", [F("650", [("a", "Bats"), ("0", URI), ("9", U)])]),
    ("s9-651-9num", "651 $9 bare number", [F("651", [("a", "Ohio"), ("9", "292247")])]),
    ("s9-100-9num", "100 $9 bare number", [F("100", [("a", "Smith, John"), ("9", "292250")], ("1", " "))]),
    ("s9-700-9num", "700 $9 bare number", [F("700", [("a", "Doe, Jane"), ("9", "292250")], ("1", " "))]),
    ("s9-891-9tag", "891 $9 853/863 captions", [
        F("891", [("9", "853"), ("8", "1"), ("a", "v."), ("b", "no.")], ("3", "3")),
        F("891", [("9", "863"), ("8", "1.1"), ("a", "1"), ("b", "2")], ("4", "1"))]),
    ("s9-020-9text", "020 $9 'Active Record'",
     [F("020", [("a", "9780306406157"), ("9", "Active Record")], (" ", " "))]),
    ("s9-035-9dlc", "035 $9 (DLC) number", [F("035", [("9", "(DLC)   89026682")], (" ", " "))]),
    ("s9-650-9multi", "650 two $9", [F("650", [("a", "Owls"), ("9", "92630"), ("9", "92631")])]),
    ("s9-650-9empty", "650 empty-ish $9", [F("650", [("a", "Bees"), ("9", " ")])]),
]
with open(os.path.join(OUT, "subfield9_raw.mrc"), "wb") as fh:
    for rid, title, extra in cases:
        fh.write(rec(rid, title, *extra).as_marc())
with open(os.path.join(OUT, "cases.tsv"), "w") as fh:
    for rid, title, _ in cases:
        fh.write(f"{rid}\t{title}\n")
print(len(cases), "records ->", OUT)
