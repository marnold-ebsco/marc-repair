"""The run's progress line is a size bar with an ETA, not record counts."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from marc_repair_lib.common import progress_bar  # noqa: E402
from marc_repair_lib.report import ProgressReporter  # noqa: E402


def test_progress_bar_format():
    assert progress_bar(1_409_000_000, 1_409_000_000) == "[####################] 100% (1,409 of 1,409 MB)"
    assert progress_bar(0, 1_400_000_000) == "[....................]   0% (0 of 1,400 MB)"
    assert progress_bar(560_000_000, 1_400_000_000) == "[########............]  40% (560 of 1,400 MB)"


def test_progress_bar_small_file_and_overrun():
    assert progress_bar(2_500_000, 5_000_000) == "[##########..........]  50% (2.5 of 5.0 MB)"
    assert progress_bar(9_999, 1_000).startswith("[####################] 100%")  # clamped


def _line(capsys, **kw):
    r = ProgressReporter(total_bytes=1_000_000_000, min_interval=0)
    r.is_tty = False
    r.bytes_consumed = 160_000_000
    r.start_time -= 102           # 1m42s in
    r.maybe_print(176_282)
    return capsys.readouterr().err.strip()


def test_progress_line_shows_bar_eta_and_elapsed_not_record_counts(capsys):
    line = _line(capsys)
    assert line.startswith("[###.................]  16% (160 of 1,000 MB)")
    assert "| ETA " in line and "| elapsed 1m42s" in line
    assert "rec/s" not in line and "176,282" not in line


def test_no_total_falls_back_to_record_counts(capsys):
    r = ProgressReporter(total_bytes=0, min_interval=0)
    r.is_tty = False
    r.maybe_print(500)
    err = capsys.readouterr().err
    assert "500 records" in err and "rec/s" in err and "[" not in err


def test_finished_input_has_no_eta(capsys):
    r = ProgressReporter(total_bytes=1_000_000, min_interval=0)
    r.is_tty = False
    r.bytes_consumed = 1_000_000
    r.maybe_print(10)
    err = capsys.readouterr().err
    assert "100%" in err and "ETA" not in err


def test_tty_line_is_padded_to_cover_a_longer_previous_one(capsys):
    r = ProgressReporter(total_bytes=1_000_000_000, min_interval=0)
    r.is_tty = True
    r.bytes_consumed = 10_000_000
    r.start_time -= 1000
    r.maybe_print(1)
    first = capsys.readouterr().err
    r.bytes_consumed = 990_000_000      # ETA gets shorter
    r.maybe_print(2)
    second = capsys.readouterr().err
    assert len(second.rstrip("\r")) >= len(first.rstrip("\r"))
