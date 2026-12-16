"""The PDF copy of each log (marc_repair_lib/pdf_log.py), and the 856-style
log-line truncation that keeps both log formats readable."""
import glob
import os
import re

import pytest

import marc_repair as m
import marc_repair_lib.cli as cli
from marc_repair_lib import pdf_log

pytest.importorskip("reportlab")

_LEADER = "00000nam a2200000ka 4500"


def _write_mrc(path, n=3):
    """`n` records with no 008, so every run logs added_default_008."""
    data = b""
    for i in range(n):
        fields = [
            m.Field_("001", None, None, content=f"id{i}"),
            m.Field_("245", "00", [("a", f"Title {i}.")]),
        ]
        parsed = m.ParsedRecord(leader=_LEADER, entries=[], fields=fields)
        data += m.assemble_marc(parsed)
    path.write_bytes(data)


def _run(tmp_path, *extra):
    src = tmp_path / "in.mrc"
    _write_mrc(src)
    out = tmp_path / "out.mrc"
    rc = m.main([str(src), "-o", str(out), "--log", str(tmp_path / "run.log"), *extra])
    assert rc == 0
    logs = glob.glob(str(tmp_path / "run_*.log"))
    assert len(logs) == 1
    return logs[0]


def _page_count(pdf_bytes: bytes) -> int:
    return len(re.findall(rb"/Type /Page\b", pdf_bytes))


def test_pdf_is_written_by_default_with_the_log_name(tmp_path):
    log = _run(tmp_path)
    pdf = os.path.splitext(log)[0] + ".pdf"
    assert os.path.exists(pdf)
    data = open(pdf, "rb").read()
    assert data.startswith(b"%PDF")
    assert _page_count(data) >= 2          # front matter + at least one body page


def test_no_pdf_log_switch_skips_it(tmp_path):
    log = _run(tmp_path, "--no-pdf-log")
    assert os.path.exists(log)
    assert not os.path.exists(os.path.splitext(log)[0] + ".pdf")


def test_parser_sections_match_the_real_log(tmp_path):
    """The contract with report.write_log: every `=== KIND: category ===`
    header it really writes is found by the parser, with its count."""
    log = _run(tmp_path, "--no-pdf-log", "--log-zero")
    text = open(log, encoding="utf-8").read().splitlines()
    headers = [ln for ln in text if pdf_log._SECTION_RE.match(ln)
               and not ln.startswith("=== RUN:")]
    idx = pdf_log._scan(log, pdf_log._Fonts())
    named = [s for s in idx.sections if s.category is not None]
    assert [f"=== {s.kind}: {s.category} ===" for s in named] == headers
    assert all(s.count for s in named)
    assert idx.run_lines and idx.run_lines[0].startswith("Run:")
    added = next(s for s in named if s.category == "added_default_008")
    assert added.count == "3 record(s)" and added.loss == "NO DATA LOSS"
    assert added.desc


def test_toc_pages_are_ascending_and_every_section_is_linked(tmp_path):
    log = _run(tmp_path, "--no-pdf-log")
    fonts = pdf_log._Fonts()
    idx = pdf_log._scan(log, fonts)
    plan = pdf_log._render(None, fonts, idx, log, "x.pdf", 0, {})
    pages = [plan.marks[s.key] for s in idx.sections if s.category is not None]
    assert pages == sorted(pages) and pages[0] >= 2
    pdf, n = pdf_log.write_pdf_log(log)
    assert n == plan.page
    data = open(pdf, "rb").read()
    # one link per section + one per kind heading + one per page footer
    assert data.count(b"/Subtype /Link") >= len(pages) + n


def test_unknown_lines_are_kept_not_dropped(tmp_path):
    log = tmp_path / "odd.log"
    log.write_text(
        "=== RUN: started x, finished y, elapsed 1s ===\n\n"
        "=== NEEDS REVIEW: some_new_category ===\n"
        "=== A brand new check. ===\n=== POSSIBLE DATA LOSS ===\n=== 2 record(s) ===\n"
        "\trecord 1 (a)\tfirst\n\tweird line with no tab structure\n",
        encoding="utf-8",
    )
    lines = [e[1] for e in pdf_log._events(str(log)) if e[0] == "line"]
    assert lines == ["\trecord 1 (a)\tfirst", "\tweird line with no tab structure"]
    pdf, _ = pdf_log.write_pdf_log(str(log))
    assert os.path.exists(pdf)


def test_unicode_text_and_very_long_lines_do_not_break_it(tmp_path):
    log = tmp_path / "wide.log"
    log.write_text(
        "=== RUN: started x, finished y, elapsed 1s ===\n\n"
        "=== NOT FIXED: odd_text ===\n=== Text. ===\n=== NO DATA LOSS ===\n"
        "=== 1 record(s) ===\n"
        "\trecord 1 (a)\t" + "café 中文 \U0010fffd\U0010fffd " + "x" * 3000 + "\n",
        encoding="utf-8",
    )
    idx = pdf_log._scan(str(log), pdf_log._Fonts())
    assert idx.unsupported == 2            # CJK is drawn; the two U+10FFFD are not
    pdf, pages = pdf_log.write_pdf_log(str(log))
    assert pages >= 2 and os.path.exists(pdf)


def test_failure_is_a_warning_not_an_error(tmp_path, monkeypatch, capsys):
    log = tmp_path / "x.log"
    log.write_text("=== RUN: a ===\n", encoding="utf-8")

    def boom(_):
        raise ImportError("no reportlab")

    monkeypatch.setattr(pdf_log, "write_pdf_log", boom)
    assert pdf_log.write_pdf_log_safe(str(log)) is None
    assert "reportlab is not installed" in capsys.readouterr().err

    monkeypatch.setattr(pdf_log, "write_pdf_log", lambda _: 1 / 0)
    assert pdf_log.write_pdf_log_safe(str(log)) is None
    assert "PDF log skipped" in capsys.readouterr().err
    assert cli.write_pdf_log_safe is pdf_log.write_pdf_log_safe


def test_removed_invalid_subfield_log_line_is_truncated():
    """A long discarded subfield is quoted as its first characters only,
    like every other field quote in the log -- not in full."""
    huge = "x" * 3000
    parsed = m.ParsedRecord(
        leader="0" * 24, entries=[],
        fields=[m.Field_("505", "00", [("A", huge), ("a", "kept")])],
    )
    (line,) = m.strip_invalid_subfield_codes(parsed)
    assert len(line) < 200
    assert "..." in line and huge not in line
    assert parsed.fields[0].subfields == [("a", "kept")]


def test_supplement_pdf_has_contents_and_pages(tmp_path):
    txt = tmp_path / "x_non_standard_fields.txt"
    txt.write_text(
        "=== non_standard_marc_fields: all occurrences ===\n"
        "=== 3 instance(s) in 2 record(s), 2 tag(s) ===\n\n"
        "Tags found:\n\t002: 2 instance(s)\n\t004: 1 instance(s)\n\n"
        "--- 002: 2 instance(s) in 1 record(s) ---\n"
        "\trecord 1 (.b1)\t=002 a\n\trecord 1 (.b1)\t=002 b\n\n"
        "--- 004: 1 instance(s) in 1 record(s) ---\n"
        "\trecord 2 (.b2)\t=004 c\n",
        encoding="utf-8",
    )
    pdf, n = pdf_log.write_pdf_supplement(str(txt))
    assert pdf.endswith("x_non_standard_fields.pdf") and n >= 2
    assert open(pdf, "rb").read().count(b"/Subtype /Link") >= 2 + n


def test_identifier_count_line_is_a_section_count():
    """duplicate_identifier's "N identifier(s) on M record(s)" line must be read
    as the section count (so the ToC shows it), not as body text."""
    assert pdf_log._COUNT_RE.match("2 identifier(s) on 5 record(s)")


def test_bundled_dejavu_is_used_and_covers_non_latin1_text(monkeypatch):
    monkeypatch.setattr(pdf_log, "_FONT_DIRS", pdf_log._FONT_DIRS[:1])
    fonts = pdf_log._Fonts()
    assert fonts.supported is not None
    text = "Привет Ελλάδα ő ž ŝ"
    assert fonts.count_unsupported(text) == 0
    assert fonts.clean(text) == text


def test_missing_summary_names_the_unsupported_characters():
    fonts = pdf_log._Fonts()
    assert fonts.count_unsupported("a \U0010fffd b \U0010fffd") == 2
    assert "U+10FFFD" in fonts.missing_summary()


def test_cjk_falls_back_to_unifont_with_double_width_wrapping(monkeypatch):
    monkeypatch.setattr(pdf_log, "_FONT_DIRS", pdf_log._FONT_DIRS[:1])
    fonts = pdf_log._Fonts()
    text = "recovered '\uc694\ud55c\ubcf5\uc74c \u4e2d\u6587 \u3072\u3089\u304c\u306a \U00020000'"
    assert fonts.count_unsupported(text) == 0
    assert fonts.cells("\uc694") == 2 and fonts.cells("a") == 1
    long = "x " + "\ud55c" * (fonts.cols)
    parts = pdf_log._wrap_cells(long, fonts)
    assert len(parts) >= 2
    assert all(fonts.line_cells(p) <= fonts.cols for p in parts)
    assert "".join(parts).replace(" ", "").replace("x", "") == "\ud55c" * fonts.cols


def test_pdf_embeds_unifont_for_cjk_and_has_no_missing_note(tmp_path):
    log = tmp_path / "t_log_20260101T000000Z.log"
    log.write_text("Run\n\n=880 $a: recovered '\ub9c8\uac00\ubcf5\uc74c \u4e2d\u6587'\n",
                   encoding="utf-8")
    out, _ = pdf_log.write_pdf_log(str(log))
    data = open(out, "rb").read()
    assert b"Unifont" in data or b"MRPdf-fb0" in data or b"/BaseFont" in data
    assert b"not available in the PDF" not in data


def test_unloadable_line_is_written_once_and_parsed_by_the_pdf(tmp_path):
    from marc_repair_lib import report
    log = tmp_path / "u.log"
    entries = [
        report.LogEntry("added_default_245", True, "t", 0, "r1", "x"),
        report.LogEntry("added_default_245", True, "t", 1, "r2", "y"),
        report.LogEntry("doubled_proxy_url", True, "t", 2, "r3", "z"),
    ]
    report.write_log(str(log), entries, full_categories={"added_default_245"})
    text = log.read_text(encoding="utf-8")
    assert text.count("=== UNLOADABLE WITHOUT REMEDIATION ===") == 1   # not per detail line
    idx = pdf_log._scan(str(log), pdf_log._Fonts())
    flags = {s.category: s.unloadable for s in idx.sections}
    assert flags == {"added_default_245": True, "doubled_proxy_url": False}
    pdf, _ = pdf_log.write_pdf_log(str(log))
    assert os.path.exists(pdf)
