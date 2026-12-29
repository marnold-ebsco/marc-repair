"""Identical entries in a NO DATA LOSS category are written as one counted line."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from marc_repair_lib.common import LogEntry, RecordId  # noqa: E402
from marc_repair_lib.report import collapse_identical_entries, write_log  # noqa: E402

SAME = "=092    $Electronic Book -> $aElectronic Book\t(code lost; guessed $a)"
CAT = "recovered_miscoded_subfield"


def _entry(idx, detail=SAME, rid="R"):
    return LogEntry(CAT, True, "t", idx, rid, detail)


def test_identical_entries_become_one_counted_line_keeping_every_label():
    group = [_entry(i, rid=RecordId(f".b{i}")) for i in range(1, 8)]
    lines = collapse_identical_entries(group)
    assert lines[0] == f"\t×7\t{SAME}"
    labels = " ".join(lines[1:])
    for i in range(1, 8):
        assert f"#{i} (907a .b{i})" in labels      # nothing dropped
    assert all(line.startswith("\t\t") for line in lines[1:])
    assert all(len(line) < 140 for line in lines[1:])   # wrapped


def test_fewer_than_the_minimum_stay_as_normal_lines():
    group = [_entry(i) for i in range(1, 5)]
    assert collapse_identical_entries(group) == [e.render() for e in group]


def test_different_details_are_not_merged_and_keep_first_seen_order():
    group = ([_entry(1, "other one")] + [_entry(i) for i in range(2, 9)]
             + [_entry(9, "other two")])
    lines = collapse_identical_entries(group)
    assert lines[0] == _entry(1, "other one").render()
    assert lines[1].startswith("\t×7\t")
    assert lines[-1] == _entry(9, "other two").render()


def test_write_log_collapses_a_no_data_loss_category(tmp_path):
    entries = [_entry(i) for i in range(1, 30)]
    path = tmp_path / "x.log"
    write_log(str(path), entries, active_categories={CAT}, full_categories={CAT})
    text = path.read_text(encoding="utf-8")
    assert "\t×29\t" in text
    assert text.count("code lost; guessed $a") == 1


def test_data_loss_categories_are_never_collapsed(tmp_path):
    cat = "removed_invalid_subfield"           # POSSIBLE DATA LOSS
    detail = "removed invalid subfield(s) '$Sense,' from =264\t(invalid subfield code)"
    entries = [LogEntry(cat, False, "t", i, "R", detail) for i in range(1, 30)]
    path = tmp_path / "x.log"
    write_log(str(path), entries, active_categories={cat}, full_categories={cat})
    text = path.read_text(encoding="utf-8")
    assert "×" not in text and text.count("invalid subfield code") == 29
