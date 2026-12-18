"""Build the categorised FOLIO loadability test records.

Collects every record from the five legacy parts (build_parts.py), assigns each
to a category by its 001 id, and writes records/<category>.mrc plus
records/<category>.manifest.tsv (id, defect). Deterministic: rerunning gives
byte-identical files. The oversized record and the malformed records are their own files (they can abort a batch).

Run: .venv/bin/python loadability_tests/build.py
"""

from __future__ import annotations

import os
import sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import build_parts as bp  # noqa: E402

OUT = os.path.join(HERE, "records")
IDENT = {"010", "019", "020", "022", "024", "028", "035", "074"}
CONTRIB1 = {"100", "110", "111", "130"}
CONTRIB7 = {"700", "710", "711", "720"}
TITLE = {"210", "222", "240", "242", "245", "246", "247"}
LINKED = {"880", "856"}
EDGE_WORDS = ("ws", "tab", "nbsp", "zero", "ideographic", "newline", "mixed", "vt", "ff",
              "soh", "dle", "del", "cr", "bs", "dot", "dash", "comma", "punct", "plus-sign",
              "space", "empty")


MERGE = {  # fine-grained category -> the (at most five) files actually loaded
    "required_fields": "1_core_fields_and_structure",
    "structure": "1_core_fields_and_structure",
    "identifier_fields": "1_core_fields_and_structure",
    "linked_fields": "1_core_fields_and_structure",
    "contributors_1xx": "2_contributors_1xx",
    "contributors_7xx": "3_contributors_7xx",
    "title_and_2xx": "4_titles_and_other_tags_no_a",
    "no_a_sweep_other_tags": "4_titles_and_other_tags_no_a",
    "blank_and_punctuation_edge_cases": "5_blank_and_punctuation_edge_cases",
    # only the encoding records get their own file: they can damage the importer's job log (see README)
    "edge_001_008": "1_core_fields_and_structure",
    "encoding": "6_encoding",
    "subfield_structure": "1_core_fields_and_structure",
    "identifier_content": "1_core_fields_and_structure",
}
EDGE_001_008 = {"lt-empty008", "lt-blank008", "lt-short008-39", "lt-nonascii008", "lt-empty001", "lt-blank001",
                "lt-space001", "lt-long001", "lt-dupid-a", "lt-dupid-b"}
IDENT_CONTENT = {"lt-020-invalid", "lt-020-long", "lt-020-two-a", "lt-022-invalid", "lt-035-long", "lt-010-long",
                 "lt-024-nonascii"}


def category(rid: str) -> str:
    return MERGE[_category(rid)]


def _category(rid: str) -> str:
    if rid in EDGE_001_008:
        return "edge_001_008"
    if rid in IDENT_CONTENT:
        return "identifier_content"
    if rid.startswith("lt-enc-"):
        return "encoding"
    if rid.startswith("lt-struct-"):
        return "subfield_structure"
    parts = rid.split("-")[1:]
    tok = parts[0] if parts else ""
    rest = parts[1:]
    if rid.startswith(("lt4-", "lt5-")) and any(w in rest for w in EDGE_WORDS):
        return "blank_and_punctuation_edge_cases"
    if tok in ("no245", "control") or tok == "long008" or rid.startswith("lt-245-"):
        return "required_fields"
    if tok in IDENT:
        return "identifier_fields"
    if tok in CONTRIB1:
        return "contributors_1xx"
    if tok in CONTRIB7:
        return "contributors_7xx"
    if tok in TITLE:
        return "title_and_2xx"
    if tok in LINKED:
        return "linked_fields"
    if tok.isdigit():
        return "no_a_sweep_other_tags"
    return "structure"


def main() -> None:
    cases, big = bp.build()
    cases += bp.build_extra()
    for fn in (bp.build_part2, bp.build_part3, bp.build_part4, bp.build_part5):
        cases += fn()
    malformed = bp.build_malformed()
    groups: dict[str, list] = defaultdict(list)
    for case in cases:
        groups[category(case[0])].append(case)
    os.makedirs(OUT, exist_ok=True)
    for cat, items in sorted(groups.items()):
        with open(os.path.join(OUT, cat + ".mrc"), "wb") as fh:
            for _rid, _why, raw in items:
                fh.write(raw)
        with open(os.path.join(OUT, cat + ".manifest.tsv"), "w", encoding="utf-8") as fh:
            fh.write("record_001\tdefect\n")
            for rid, why, _raw in items:
                fh.write(f"{rid}\t{why}\n")
        print(f"{cat}: {len(items)}")
    with open(os.path.join(OUT, "oversized.mrc"), "wb") as fh:
        fh.write(big)
    with open(os.path.join(OUT, "oversized.manifest.tsv"), "w") as fh:
        fh.write("record_001\tdefect\nlt-oversized\tover 99999 bytes (aborts the whole batch)\n")
    with open(os.path.join(OUT, "malformed.mrc"), "wb") as fh:
        for _rid, _why, raw in malformed:
            fh.write(raw)
    with open(os.path.join(OUT, "malformed.manifest.tsv"), "w", encoding="utf-8") as fh:
        fh.write("record_001\tdefect\n")
        for rid, why, _raw in malformed:
            fh.write(f"{rid}\t{why}\n")
    print(f"total {len(cases)} + {len(malformed)} malformed (with sentinels) + oversized")


if __name__ == "__main__":
    main()
