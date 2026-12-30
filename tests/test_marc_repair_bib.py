"""PyTest suite for marc_repair.py.

Fixtures under tests/fixtures/ are real (anonymized institutional) MARC
extracts exhibiting the three defect classes this tool targets:

  * six_records_corrupted.txt          -- Mode 2: delimiters fully stripped
    (as happens when a record is pasted through a chat box)
  * bad_length_bib_*.mrc                -- Mode 1: intact delimiters, but a
    mangled leader/directory terminator inflates the declared length
  * bad_missing245_bib_*.mrc            -- structurally sound, but some
    records have no 245 field at all
  * bad_bib_mandatoryfields*.mrc        -- structurally sound, but some
    fields in the "required $a" tag list are missing/empty $a
"""

import glob
import itertools
import json
import os
import re
import sys
from dataclasses import dataclass, field
from typing import Callable

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import marc_repair as m  # noqa: E402
import marc_repair_lib.cli as marc_repair_cli  # noqa: E402
import marc_repair_lib.core as marc_repair_core  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def _fixture(name: str) -> str:
    return os.path.join(FIXTURES, name)


def _resolve_log(log_path):
    """marc_repair.py always inserts a run timestamp before a log path's
    extension, even one given explicitly via --log, so a test can't just
    read back the literal path it passed in. Resolve it to whatever file
    actually got written (each test's tmp_path is unique, so at most one
    match exists); falls back to `log_path` itself when nothing matches,
    so `.exists()` still correctly reports False."""
    base, ext = os.path.splitext(str(log_path))
    matches = glob.glob(f"{base}_*{ext}")
    if not matches:
        return log_path
    return type(log_path)(matches[0])


def _read(name: str) -> str:
    return m._read_text(_fixture(name))


def _make_stripped_record(leader: str, fields: list) -> str:
    """Build a real delimited record from `fields` (via assemble_marc, so
    the leader/directory are guaranteed self-consistent) and then strip its
    delimiters -- exactly what Mode 2 has to reconstruct from. Used for
    small, fast, deterministic test fixtures instead of the large real-world
    records, whose free-text fields make automatic Mode 2 resolution
    genuinely underdetermined (see TestModeStrippedDelimiters docstring)."""
    parsed = m.ParsedRecord(leader=leader, entries=[], fields=fields)
    raw = m.assemble_marc(parsed).decode("utf-8")
    directory_end = raw.index(m.FIELDTERM, 24)
    directory = raw[24:directory_end]
    field_data = raw[directory_end + 1:]
    stripped_field_data = (
        field_data.replace(m.SUBFIELD, "").replace(m.FIELDTERM, "").replace(m.RECTERM, "")
    )
    return raw[:24] + directory + stripped_field_data


_SYNTHETIC_LEADER = "00000nam a2200000ka 4500"
# All leader bytes checked by find_suspicious_fields' leader-validity checks
# (05/06/08/17) are valid here, unlike _SYNTHETIC_LEADER's 'k' at byte 17 --
# for tests that assert an exact/empty find_suspicious_fields() result and
# aren't themselves testing those checks.
_VALID_LEADER = "00000cam a2200000 a 4500"


# ---------------------------------------------------------------------------
# ensure_field -- patch in a missing required field
# ---------------------------------------------------------------------------

class TestEnsureField:
    def test_adds_245_only_where_missing(self):
        text = _read("bad_missing245_bib_nashvillestate_bibs_202693_me.mrc")
        results = m.repair_text(text)
        added_count = 0
        for parsed in results:
            had_245_before = any(f.tag == "245" for f in parsed.fields)
            added = m.ensure_field(parsed, "245", "00", [("a", "No title")])
            assert added != had_245_before
            if added:
                added_count += 1
            assert any(f.tag == "245" for f in parsed.fields)
        assert added_count > 0, "fixture should have at least one record missing 245"

    def test_does_not_duplicate_existing_field(self):
        text = _read("bad_length_bib_nashvillestate_bibs_202693_me.mrc")
        parsed = m.repair_text(text)[0]
        assert any(f.tag == "245" for f in parsed.fields)
        added = m.ensure_field(parsed, "245", "00", [("a", "No title")])
        assert added is False
        assert sum(1 for f in parsed.fields if f.tag == "245") == 1

    def test_inserted_field_keeps_ascending_tag_order(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("100", "1 ", [("a", "Someone")]),
                m.Field_("260", "  ", [("a", "Place")]),
            ],
        )
        m.ensure_field(parsed, "245", "00", [("a", "No title")])
        assert [f.tag for f in parsed.fields] == ["100", "245", "260"]

    def test_parse_ensure_field_spec_multi_subfield(self):
        tag, indicators, subfields = m.parse_ensure_field_spec(
            "500:  :a=Note one|a=Note two"
        )
        assert tag == "500"
        assert indicators == "  "
        assert subfields == [("a", "Note one"), ("a", "Note two")]

    def test_parse_ensure_field_spec_rejects_bad_indicators(self):
        with pytest.raises(ValueError):
            m.parse_ensure_field_spec("245:0:a=No title")

    def test_parse_ensure_field_spec_control_field(self):
        default_008 = "780615s19uu    xx a                    d"
        tag, indicators, content = m.parse_ensure_field_spec(f"008:{default_008}")
        assert tag == "008"
        assert indicators is None
        assert content == default_008

    def test_ensure_field_adds_control_field_when_missing(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("001", None, None, content="abc123")],
        )
        default_008 = "780615s19uu    xx a                    d"
        added = m.ensure_field(parsed, "008", None, default_008)
        assert added is True
        field_008 = next(f for f in parsed.fields if f.tag == "008")
        assert field_008.is_control()
        assert field_008.content == default_008

    def test_ensure_field_control_field_not_duplicated(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("008", None, None, content="existing")],
        )
        added = m.ensure_field(parsed, "008", None, "new default")
        assert added is False
        assert sum(1 for f in parsed.fields if f.tag == "008") == 1
        assert next(f for f in parsed.fields if f.tag == "008").content == "existing"

    def test_ensure_field_control_field_keeps_ascending_tag_order(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="abc123"),
                m.Field_("100", "1 ", [("a", "Someone")]),
            ],
        )
        m.ensure_field(parsed, "008", None, "780615s19uu    xx a                    d")
        assert [f.tag for f in parsed.fields] == ["001", "008", "100"]

    def test_main_fills_missing_008_end_to_end(self, tmp_path):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="rec10"),
                m.Field_("245", "00", [("a", "A title with no 008.")]),
            ],
        )
        src = tmp_path / "no008.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        default_008 = "780615s19uu    xx a                    d"
        rc = m.main([
            str(src), "-o", str(out), "--ensure-field", f"008:{default_008}",
        ])
        assert rc == 0
        results = m.repair_text(m._read_text(str(out)))
        assert len(results) == 1
        field_008 = next(f for f in results[0].fields if f.tag == "008")
        assert field_008.content == default_008


# ---------------------------------------------------------------------------
# _pad_short_indicators / --fix-bad-indicators
# ---------------------------------------------------------------------------

def _drop_indicator_chars(raw: str, n: int) -> str:
    """Corrupt a well-formed record's 245 field by removing `n` (1 or 2)
    of its indicator characters, simulating the real-world defect where
    indicator byte(s) get dropped. Everything else in the record --
    including the directory's declared lengths, now stale -- is left
    untouched, matching how this defect looks in practice: only the field
    data shifts, nothing about the leader/directory is touched."""
    needle = "00" + m.SUBFIELD + "a"
    assert needle in raw
    return raw.replace(needle, needle[n:])


class TestFixBadIndicators:
    def test_default_off_rejects_short_indicators(self):
        fields = [
            m.Field_("001", None, None, content="abc123"),
            m.Field_("245", "00", [("a", "Title.")]),
        ]
        parsed = m.ParsedRecord(leader=_SYNTHETIC_LEADER, entries=[], fields=fields)
        raw = m.assemble_marc(parsed).decode("utf-8")
        corrupted = _drop_indicator_chars(raw, 1)
        assert m._read_intact_at(corrupted, 0) is None

    def test_pads_one_missing_indicator_and_records_fix(self):
        fields = [
            m.Field_("001", None, None, content="abc123"),
            m.Field_("245", "00", [("a", "Title.")]),
        ]
        parsed = m.ParsedRecord(leader=_SYNTHETIC_LEADER, entries=[], fields=fields)
        raw = m.assemble_marc(parsed).decode("utf-8")
        corrupted = _drop_indicator_chars(raw, 1)
        result = m._read_intact_at(corrupted, 0, fix_bad_indicators=True)
        assert result is not None
        fixed, _end = result
        title_field = next(f for f in fixed.fields if f.tag == "245")
        assert title_field.indicators == " 0"
        assert title_field.subfields == [("a", "Title.")]
        assert fixed.indicator_fixes == [("245", 1, "0", "\x1faTitle.")]

    def test_pads_two_missing_indicators_and_records_fix(self):
        fields = [
            m.Field_("001", None, None, content="abc123"),
            m.Field_("245", "00", [("a", "Title.")]),
        ]
        parsed = m.ParsedRecord(leader=_SYNTHETIC_LEADER, entries=[], fields=fields)
        raw = m.assemble_marc(parsed).decode("utf-8")
        corrupted = _drop_indicator_chars(raw, 2)
        result = m._read_intact_at(corrupted, 0, fix_bad_indicators=True)
        assert result is not None
        fixed, _end = result
        title_field = next(f for f in fixed.fields if f.tag == "245")
        assert title_field.indicators == "  "
        assert fixed.indicator_fixes == [("245", 2, "", "\x1faTitle.")]

    def test_untouched_record_has_no_fixes_recorded(self):
        fields = [m.Field_("245", "00", [("a", "Title.")])]
        parsed = m.ParsedRecord(leader=_SYNTHETIC_LEADER, entries=[], fields=fields)
        raw = m.assemble_marc(parsed).decode("utf-8")
        result = m._read_intact_at(raw, 0, fix_bad_indicators=True)
        assert result is not None
        fixed, _end = result
        assert fixed.indicator_fixes == []

    def test_main_end_to_end_logs_as_fixed_at_bottom(self, tmp_path, monkeypatch):
        # No genuinely NOT FIXED bib category is easy to trigger under
        # default flags anymore -- everything that used to land there
        # (unfixed_non_numeric_tag, incomplete_852) is now FIXED/
        # REQUIRES ATTENTION or NEEDS REVIEW (transcode_marc8_failed),
        # and missing_008/invalid_subfield_code have been retired
        # entirely (008/invalid subfield codes are now always fixed
        # unconditionally). So this instead checks FIXED/REQUIRES
        # ATTENTION sorts before NEEDS REVIEW. Forcing a real transcode
        # failure (rather than just disabling a flag) needs pymarc's
        # marc8_to_unicode to actually raise, same technique as
        # test_main_falls_back_gracefully_on_transcode_failure above.
        pytest.importorskip("pymarc")
        import pymarc.marc8

        def failing_marc8_to_unicode(data, hide_utf8_warnings=False):
            raise UnicodeDecodeError("marc8_to_unicode", data, 0, len(data), "boom")

        monkeypatch.setattr(pymarc.marc8, "marc8_to_unicode", failing_marc8_to_unicode)

        leader = list(_SYNTHETIC_LEADER)
        leader[9] = " "
        fields = [
            m.Field_("001", None, None, content="abc123"),
            m.Field_("008", None, None, content="x" * 40),
            # non-ASCII so this hits the MARC-8 transcode path, which the
            # monkeypatch above forces to fail
            m.Field_("245", "00", [("a", "Titl\xe5.")]),
        ]
        parsed = m.ParsedRecord(leader="".join(leader), entries=[], fields=fields)
        raw = m.assemble_marc(parsed).decode("utf-8", errors="surrogateescape")
        corrupted = _drop_indicator_chars(raw, 1)
        src = tmp_path / "bad_indicators.mrc"
        src.write_bytes(corrupted.encode("utf-8", errors="surrogateescape"))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([str(src), "-o", str(out), "--log", str(log), "--log-zero"])
        assert rc == 0
        lines = _resolve_log(log).read_text(encoding="utf-8").splitlines()
        flagged_idx = next(
            i for i, ln in enumerate(lines)
            if ln.startswith("=== FLAGGED, NOT CHANGED")
        )
        info_idx = next(
            i for i, ln in enumerate(lines) if ln.startswith("=== INFORMATIONAL")
        )
        assert flagged_idx < info_idx, (
            "FLAGGED, NOT CHANGED block must come before INFORMATIONAL block"
        )
        assert any(
            ln.startswith("=== FLAGGED, NOT CHANGED: transcode_marc8_failed")
            for ln in lines[flagged_idx:info_idx]
        )
        assert any(
            ln.startswith("=== INFORMATIONAL: padded_indicators")
            for ln in lines[info_idx:]
        )


# ---------------------------------------------------------------------------
# parse_directory -- coincidental false directory entries
# ---------------------------------------------------------------------------

class TestParseDirectoryTerminatorCoincidence:
    def test_control_field_digits_matching_directory_terminator_dont_desync_parse(self):
        # Real bug found in production: on a second repair pass over a
        # record this tool had itself already repaired, a control field's
        # digit content immediately after the real directory terminator
        # coincidentally formed a phantom extra directory entry whose
        # bogus `start` exactly equalled the true cumulative length of
        # the real entries (the only numeric check `parse_directory` had
        # at the time) -- accepted it, then every field boundary after
        # that was wrong, cascading into "no consistent directory found"
        # for several records in a row. Constructed here deliberately:
        # a 001 field whose content, read starting at the real
        # terminator, parses as "tag"=(terminator + 2 chars) and
        # length/start digits where start == cum.
        length_digits = "0001"
        content_245 = "00" + m.SUBFIELD + "aTitle."
        len_245 = len(content_245) + 1

        def make_content_001(start: int) -> str:
            digits = f"{length_digits}{start:05d}"
            assert len(digits) == 9
            return "on" + digits + "xx"  # 13 chars total

        # len_001 only depends on len(content_001), which is fixed at 13
        # regardless of the digit values chosen, so cum can be computed
        # up front without iterating.
        len_001 = len(make_content_001(0)) + 1
        cum = len_001 + len_245
        content_001 = make_content_001(cum)

        fields = [
            m.Field_("001", None, None, content=content_001),
            m.Field_("245", "00", [("a", "Title.")]),
        ]
        parsed = m.ParsedRecord(leader=_SYNTHETIC_LEADER, entries=[], fields=fields)
        raw = m.assemble_marc(parsed).decode("utf-8")

        # Confirm the designed coincidence actually lands where expected
        # before asserting on the fix -- a false pass here would mean
        # the test stopped testing the real scenario.
        rest = raw[24:]
        chunk = rest[24:36]
        assert chunk[0] == m.FIELDTERM
        assert chunk[3:12].isdigit()
        assert int(chunk[7:12]) == cum

        result = m._read_intact_at(raw, 0)
        assert result is not None
        fixed, _end = result
        assert [f.tag for f in fixed.fields] == ["001", "245"]
        assert fixed.fields[0].content == content_001
        title_field = fixed.fields[1]
        assert title_field.subfields == [("a", "Title.")]


# ---------------------------------------------------------------------------
# transcode_marc8_to_utf8 -- ANSEL diacritics -> Unicode
# ---------------------------------------------------------------------------

class TestFixMarc8DiacriticEscapes:
    def _record(self, raw_a, tag="880", fields=None):
        leader = list(_SYNTHETIC_LEADER)
        leader[9] = " "  # declare MARC-8
        return m.ParsedRecord(
            leader="".join(leader),
            entries=[],
            fields=fields if fields is not None else [m.Field_(tag, "10", [("a", raw_a)])],
        )

    def test_recovers_acute_accent_with_stray_junk_before_real_escape(self):
        # Real production example (working/GTU_bibs.mrc, record .b10000094,
        # tag 100): "Haure" + stray unrecognized escape bytes `\x1bp+\x1bs`
        # + the real, recognized Extended-Cyrillic escape `\x1b(QB\x1b(B`
        # + "au, B." -- the base letter "e" survives intact; only the
        # acute mark was lost. The escape is replaced with the genuine
        # ANSEL combining-acute byte (0xE2), placed *before* its base
        # letter per real MARC-8 convention, not a precomposed "é" --
        # the record is still MARC-8 at this point (leader[9] == " "),
        # left for transcode_marc8_to_utf8 to turn into real UTF-8.
        parsed = self._record("Haure\x1bp+\x1bs\x1b(QB\x1b(Bau, B.")
        details = m.fix_marc8_diacritic_escapes(parsed)
        assert len(details) == 1
        assert parsed.fields[0].subfields == [("a", "Haur\xe2eau, B.")]

    def test_recovers_grave_accent_no_stray_junk(self):
        parsed = self._record("sie\x1b(QA\x1b(Bcle")
        details = m.fix_marc8_diacritic_escapes(parsed)
        assert len(details) == 1
        assert parsed.fields[0].subfields == [("a", "si\xe1ecle")]

    def test_does_not_treat_a_close_escapes_b_as_a_real_before_letter(self):
        # Real production example (working/WTS_bibs_2026-10-01.out,
        # record .b11749192, an "Imperfect:" note listing damaged
        # signatures -- no diacritic anywhere near it): a close escape
        # (\x1b(B) immediately followed by a *different*, confirmed-
        # payload escape (\x1b(3L...\x1b(B, cedilla) with no real letter
        # in between. Before the fix, the close escape's own "B" byte
        # got mistaken for the letter that lost its mark, splicing a
        # cedilla onto the escape machinery itself ("...QRR\x1b(B" became
        # "...QR\xf0B\x1b(QRR" -- wrong on every level: cedilla doesn't
        # belong anywhere here, and "B" was never real text).
        raw = "\x1b(QS\x1b(B\x1b(3L\x1b(B\x1b(QRR. \x1b(B"
        parsed = self._record(raw)
        assert m.fix_marc8_diacritic_escapes(parsed) == []
        assert parsed.fields[0].subfields == [("a", raw)]

    def test_does_not_treat_a_close_escapes_b_as_before_letter_for_bare_byte(self):
        # Same root cause as the test above, but for the bare-byte path
        # (real production example working/WTS_bibs_2026-10-01.out,
        # record .b11162946): a close escape immediately followed by
        # stray junk and a bare combining byte, with no real letter
        # between the close escape and the junk.
        raw = "\x1b(B\x1bp+\x1bs\xa3ujjah"
        parsed = self._record(raw)
        assert m.fix_marc8_diacritic_escapes(parsed) == []
        assert parsed.fields[0].subfields == [("a", raw)]

    def test_still_fixes_real_letter_immediately_after_a_close_escape(self):
        # Confirms the close-escape-"B" exclusion only excludes the
        # designator byte itself -- a genuine letter sitting right
        # after a close escape (e.g. two adjacent escaped words, one
        # ending right where the next one's lost diacritic begins)
        # still gets fixed normally.
        parsed = self._record("mot\x1b(B Haure\x1bp+\x1bs\x1b(QB\x1b(Bau")
        details = m.fix_marc8_diacritic_escapes(parsed)
        assert len(details) == 1
        assert parsed.fields[0].subfields == [("a", "mot\x1b(B Haur\xe2eau")]

    def test_does_not_mistake_signatures_note_leaf_count_for_diacritic(self):
        # Real production example (working/WTS_bibs_2026-10-01.out): an
        # early-printed-book "Signatures:" collation note records a
        # lost superscript leaf-count digit (e.g. "D⁴") using the
        # same escape machinery as a lost ANSEL diacritic -- there is
        # no diacritic anywhere in this note. Before this guard, the
        # fixer spliced a bogus macron onto "C", producing nonsense
        # ("A-\xe5C D...") on a note about book gatherings, not accents.
        # Confirmed empirically (working/check_signature_label_fast.py)
        # this "starts with Signatures:/Signature:" check excludes all
        # 8 such false positives in that corpus and 0 genuine fixes in
        # working/GTU_bibs.mrc's 310,036 -- see
        # docs/MARC8_DIACRITIC_HANDLING.md.
        raw = "Signatures: A-C\x1b(QE \x1b(BD\x1b(QC.\x1b(B"
        parsed = self._record(raw)
        assert m.fix_marc8_diacritic_escapes(parsed) == []
        assert parsed.fields[0].subfields == [("a", raw)]

    def test_signatures_note_guard_is_case_insensitive_and_allows_leading_space(self):
        parsed = self._record("  SIGNATURE: A\x1b(QE \x1b(BB.")
        assert m.fix_marc8_diacritic_escapes(parsed) == []

    def test_recovers_cedilla_under_basic_arabic_charset(self):
        parsed = self._record("Franc\x1b(3L\x1b(Bois")
        details = m.fix_marc8_diacritic_escapes(parsed)
        assert len(details) == 1
        assert parsed.fields[0].subfields == [("a", "Fran\xf0cois")]

    def test_recovered_ansel_bytes_transcode_to_correct_utf8(self):
        # End-to-end: the ANSEL bytes this function emits are exactly
        # what transcode_marc8_to_utf8 (run right after it in the real
        # pipeline) needs to produce the actual accented letter --
        # confirming the fix isn't just escape-removal, it recovers
        # the real character once the normal transcoding step runs.
        parsed = self._record("Haure\x1bp+\x1bs\x1b(QB\x1b(Bau, B.")
        m.fix_marc8_diacritic_escapes(parsed)
        m.transcode_marc8_to_utf8(parsed)
        assert parsed.fields[0].subfields == [("a", "Hauréau, B.")]

    def test_leaves_unconfirmed_payload_untouched_for_human_review(self):
        # Charset "S" (Basic Greek) isn't in _MARC8_DIACRITIC_PAYLOADS at
        # all -- stays untouched here, still reaches
        # find_suspect_marc8_escapes for a human to review.
        raw = "Le\x1b(SA\x1b(Bonidas"
        parsed = self._record(raw)
        details = m.fix_marc8_diacritic_escapes(parsed)
        assert details == []
        assert parsed.fields[0].subfields == [("a", raw)]
        findings = m.find_suspect_marc8_escapes(parsed)
        assert len(findings) == 1

    def test_fixed_escape_no_longer_flagged_by_suspect_marc8_escape(self):
        parsed = self._record("Haure\x1bp+\x1bs\x1b(QB\x1b(Bau, B.")
        m.fix_marc8_diacritic_escapes(parsed)
        assert m.find_suspect_marc8_escapes(parsed) == []

    def test_skipped_for_record_already_declaring_utf8(self):
        leader = list(_SYNTHETIC_LEADER)
        leader[9] = "a"  # already UTF-8
        parsed = m.ParsedRecord(
            leader="".join(leader), entries=[],
            fields=[m.Field_("880", "10", [("a", "Haure\x1b(QB\x1b(Bau")])],
        )
        assert m.fix_marc8_diacritic_escapes(parsed) == []

    def test_control_field_content(self):
        parsed = self._record(
            None, tag="500",
            fields=[m.Field_("500", None, None, "note Haure\x1b(QB\x1b(Bau end")],
        )
        details = m.fix_marc8_diacritic_escapes(parsed)
        assert len(details) == 1
        assert parsed.fields[0].content == "note Haur\xe2eau end"

    def test_recovers_breve_for_q_g_payload_in_ordinary_context(self):
        # ("Q", "G") means breve -- confirmed against all 2,920
        # occurrences in the full working/GTU_bibs.mrc: the
        # overwhelming majority are Russian "-iĭ" name endings
        # (Krachkovskii, Georgii) and Korean vowels (Sŏul, Yŏn), not
        # the rare Arabic exception (see the next test).
        parsed = self._record("Krachkovskii\x1bp+\x1bs\x1b(QG, \x1b(BI. I.")
        details = m.fix_marc8_diacritic_escapes(parsed)
        assert len(details) == 1
        assert parsed.fields[0].subfields == [("a", "Krachkovski\xe6i, I. I.")]

    def test_q_g_payload_left_unfixed_near_arabic_al_article(self):
        # Checked against the full corpus: of 2,920 ("Q", "G")
        # occurrences, only 8 are genuinely Arabic (needing macron, not
        # breve) -- and every one of those 8 has the literal "al-"
        # article within a few characters, which Korean/Russian words
        # never do (real example: working/GTU_bibs.mrc, Ibn Gabirol
        # record, "Yanbu" + this escape + more stray junk + ayn + " al-
        # h..." = "Yanbū' al-Ḥayāh"). That's checked as a narrow
        # exception rather than removing the whole payload from the
        # table -- see _MARC8_AMBIGUOUS_NEAR_AL_PAYLOADS.
        raw = "Yanbu\x1bp+\x1bs\x1b(QG\x1b(B\x1bp(\x1bs\xbb al-haya"
        parsed = self._record(raw)
        details = m.fix_marc8_diacritic_escapes(parsed)
        # the ayn (standalone, unambiguous) still gets fixed; only the
        # ambiguous Q/G escape right before it is left alone
        assert len(details) == 1
        assert parsed.fields[0].subfields == [
            ("a", "Yanbu\x1bp+\x1bs\x1b(QG\x1b(B\xb0 al-haya")
        ]

    def test_recovers_bare_combining_dot_below(self):
        # Real production example (record .b10001785, tag 600 $t):
        # "al-h" + stray junk `\x1bp+\x1bs` + a bare, un-escaped byte
        # (0xA3) standing in for ANSEL combining dot-below -- no
        # recognized \\x1b(..)\\x1b(B switch at all, unlike the main
        # diacritic-escape case. "h" survives; only the dot-below mark
        # was lost.
        parsed = self._record("al-h\x1bp+\x1bs\xa3ujjah")
        details = m.fix_marc8_diacritic_escapes(parsed)
        assert len(details) == 1
        assert parsed.fields[0].subfields == [("a", "al-\xf2hujjah")]

    def test_recovers_bare_standalone_hamza_and_ayn(self):
        # Real production example (record .b10001463, tag 500): hamza
        # (hamza modifier-apostrophe) after "Ihya", ayn (modifier
        # turned-comma) before "ulum" -- both standalone letters, not
        # combining marks, so they don't move relative to their
        # neighbors the way the dot-below case does.
        parsed = self._record("Ihya\x1bp+\x1bs\xbc al-\x1bp(\x1bs\xbbulum")
        details = m.fix_marc8_diacritic_escapes(parsed)
        assert len(details) == 1
        assert parsed.fields[0].subfields == [("a", "Ihya\xae al-\xb0ulum")]

    def test_recovers_bare_combining_cedilla(self):
        # Real production example (working/GTU_bibs.mrc, 6,182
        # occurrences): "franc" + stray junk + bare byte 0xA7 + "ais"
        # -> "français". 0xA7 is itself a valid, unrelated ANSEL byte
        # (U+02B9 MODIFIER LETTER PRIME) when not preceded by the junk
        # signal -- see _MARC8_BARE_STANDALONE_BYTES's own 0xB9 entry
        # for the mark it actually represents standalone.
        parsed = self._record("franc\x1bp+\x1bs\xa7ais")
        details = m.fix_marc8_diacritic_escapes(parsed)
        assert len(details) == 1
        assert parsed.fields[0].subfields == [("a", "fran\xf0cais")]

    def test_recovers_bare_standalone_prime_soft_sign(self):
        # Real production example (working/GTU_bibs.mrc, 2,948
        # occurrences): Russian "soft sign" romanizations, e.g.
        # "Il" + stray junk + bare byte 0xB9 + "ich" -> "Il'ich".
        parsed = self._record("Il\x1bp(\x1bs\xb9ich")
        details = m.fix_marc8_diacritic_escapes(parsed)
        assert len(details) == 1
        assert parsed.fields[0].subfields == [("a", "Il\xa7ich")]

    def test_bare_combining_cedilla_transcodes_to_correct_utf8(self):
        parsed = self._record("franc\x1bp+\x1bs\xa7ais")
        m.fix_marc8_diacritic_escapes(parsed)
        m.transcode_marc8_to_utf8(parsed)
        assert parsed.fields[0].subfields == [("a", "français")]

    def test_bare_standalone_prime_transcodes_to_correct_utf8(self):
        parsed = self._record("Il\x1bp(\x1bs\xb9ich")
        m.fix_marc8_diacritic_escapes(parsed)
        m.transcode_marc8_to_utf8(parsed)
        assert parsed.fields[0].subfields == [("a", "Ilʹich")]

    def test_recovers_bare_combining_ogonek_restricted_to_a_e_u(self):
        # Real production examples (working/GTU_bibs.mrc): 0xA8 is
        # overloaded -- confirmed by volume as ogonek only after a/e
        # (Polish, 64+173 of 324 occurrences) or u (Lithuanian, 11 of
        # 324) -- see _MARC8_BARE_COMBINING_RESTRICTED_BEFORE's own
        # comment for the full breakdown and the other before-letters
        # (c/o/s/etc.) that need a *different* mark and must NOT fire.
        parsed = self._record("Ksia\x1bp+\x1bs\xa8zka")
        details = m.fix_marc8_diacritic_escapes(parsed)
        assert len(details) == 1
        assert parsed.fields[0].subfields == [("a", "Ksi\xf1azka")]

        parsed = self._record("We\x1bp+\x1bs\xa8gierski")
        details = m.fix_marc8_diacritic_escapes(parsed)
        assert len(details) == 1
        assert parsed.fields[0].subfields == [("a", "W\xf1egierski")]

        parsed = self._record("Kataliku\x1bp+\x1bs\xa8 baznyczios")
        details = m.fix_marc8_diacritic_escapes(parsed)
        assert len(details) == 1
        assert parsed.fields[0].subfields == [("a", "Katalik\xf1u baznyczios")]

    def test_bare_combining_ogonek_restriction_skips_other_before_letters(self):
        # Same byte (0xA8), but after "c" the real correction is a
        # cedilla, not ogonek (e.g. "Franc<junk>ais" -> "français",
        # already covered by 0xA7) -- must stay unfixed here rather
        # than guess wrong.
        raw = "Franc\x1bp+\x1bs\xa8ais"
        parsed = self._record(raw)
        assert m.fix_marc8_diacritic_escapes(parsed) == []
        assert parsed.fields[0].subfields == [("a", raw)]

    def test_bare_combining_ogonek_transcodes_to_correct_utf8(self):
        parsed = self._record("We\x1bp+\x1bs\xa8gierski")
        m.fix_marc8_diacritic_escapes(parsed)
        m.transcode_marc8_to_utf8(parsed)
        assert parsed.fields[0].subfields == [("a", "Węgierski")]

    def test_recovers_bare_combining_dot_below_second_byte_restricted_to_h(self):
        # Real production examples (working/GTU_bibs.mrc): 0xAE is a
        # second corrupted-byte representation of the same dot-below
        # mark 0xA3 already handles, but confirmed by volume only after
        # "h" (109 of 135 occurrences -- Near Eastern/biblical names
        # like "Hammurabi", "Yarih"); other before-letters are a
        # scatter of unconfirmed words and must not fire.
        parsed = self._record("H\x1bp+\x1bs\xaeammurabi")
        details = m.fix_marc8_diacritic_escapes(parsed)
        assert len(details) == 1
        assert parsed.fields[0].subfields == [("a", "\xf2Hammurabi")]

    def test_bare_combining_dot_below_second_byte_restriction_skips_other_before_letters(self):
        raw = "Ha\x1bp+\x1bs\xaettusa"
        parsed = self._record(raw)
        assert m.fix_marc8_diacritic_escapes(parsed) == []
        assert parsed.fields[0].subfields == [("a", raw)]

    def test_bare_combining_dot_below_second_byte_transcodes_to_correct_utf8(self):
        parsed = self._record("H\x1bp+\x1bs\xaeammurabi")
        m.fix_marc8_diacritic_escapes(parsed)
        m.transcode_marc8_to_utf8(parsed)
        assert parsed.fields[0].subfields == [("a", "Ḥammurabi")]

    def test_recovers_bare_combining_dot_below_third_byte_restricted_to_r(self):
        # Real production examples (working/GTU_bibs.mrc): 0xA5 is a
        # third corrupted-byte representation of the same dot-below
        # mark, confirmed by volume only after "r" (251 of 291
        # occurrences -- Sanskrit IAST vocalic r, e.g. "Rgveda" ->
        # "Rgveda" with dot-below r, a textbook-unambiguous word). "h"
        # looked like a second clean case in isolation but was NOT
        # added -- see `_MARC8_BARE_COMBINING_RESTRICTED_BEFORE`'s own
        # comment and the dedicated regression test below for why
        # (a real record where fixing it makes that record's output
        # *more* garbled due to an unrelated decoder bug upstream in
        # the same field).
        parsed = self._record("R\x1bp+\x1bs\xa5gveda")
        details = m.fix_marc8_diacritic_escapes(parsed)
        assert len(details) == 1
        assert parsed.fields[0].subfields == [("a", "\xf2Rgveda")]

    def test_bare_combining_dot_below_third_byte_restriction_skips_other_before_letters(self):
        raw = "veltim\x1bp+\x1bs\xa5en"
        parsed = self._record(raw)
        assert m.fix_marc8_diacritic_escapes(parsed) == []
        assert parsed.fields[0].subfields == [("a", raw)]

    def test_bare_combining_dot_below_third_byte_transcodes_to_correct_utf8(self):
        parsed = self._record("R\x1bp+\x1bs\xa5gveda")
        m.fix_marc8_diacritic_escapes(parsed)
        m.transcode_marc8_to_utf8(parsed)
        assert parsed.fields[0].subfields == [("a", "Ṛgveda")]

    def test_bare_combining_dot_below_third_byte_restriction_skips_h_too(self):
        # "h" after 0xA5 reconstructs correctly in isolation
        # ("Muh<junk>ammad" -> "Muhammad" with dot-below h, same mark
        # 0xA3/0xAE already produce) and was briefly tried as an
        # addition to the allowed-before set. Reverted: a real record
        # (working/GTU_bibs.mrc .b18157713) has an "h" occurrence
        # sharing a subfield with an unrelated, pre-existing
        # escape-designator corruption that leaves pymarc's
        # marc8_to_unicode decoder in a bad charset state for the rest
        # of the field -- leaving the bare byte alone happens to let
        # the decoder resync and recover the legible tail, while
        # fixing it correctly keeps the decoder stuck and garbles that
        # tail instead. Stays unfixed until that's resolved; see
        # HANDOFF.md.
        raw = "Muh\x1bp+\x1bs\xa5ammad"
        parsed = self._record(raw)
        assert m.fix_marc8_diacritic_escapes(parsed) == []
        assert parsed.fields[0].subfields == [("a", raw)]

    def test_recovers_bare_combining_diaeresis_restricted_to_u(self):
        # Real production examples (working/GTU_bibs.mrc): 0xA4 is
        # overloaded -- confirmed by volume as diaeresis only after
        # "u" (10 of 79 occurrences -- German u-umlaut, e.g.
        # "Ubersetzung" -> "Ubersetzung" with u-diaeresis). Most of the
        # rest of the occurrence list is a harder, different corruption
        # (an entire base vowel destroyed, not just its mark -- see
        # docs/MARC8_DIACRITIC_HANDLING.md) that this mechanism can't
        # safely handle at all; "z" is the one other before-letter with
        # its own confirmed, different mark -- see the override test
        # below.
        parsed = self._record("U\x1bp+\x1bs\xa4bersetzung")
        details = m.fix_marc8_diacritic_escapes(parsed)
        assert len(details) == 1
        assert parsed.fields[0].subfields == [("a", "\xe8Ubersetzung")]

    def test_bare_combining_diaeresis_restriction_skips_other_before_letters(self):
        raw = "Calder\x1bp+\x1bs\xa4n"
        parsed = self._record(raw)
        assert m.fix_marc8_diacritic_escapes(parsed) == []
        assert parsed.fields[0].subfields == [("a", raw)]

    def test_bare_combining_diaeresis_transcodes_to_correct_utf8(self):
        parsed = self._record("U\x1bp+\x1bs\xa4bersetzung")
        m.fix_marc8_diacritic_escapes(parsed)
        m.transcode_marc8_to_utf8(parsed)
        assert parsed.fields[0].subfields == [("a", "Übersetzung")]

    def test_recovers_bare_combining_dot_below_override_for_0xa4_after_z(self):
        # Real production example (working/GTU_bibs.mrc, record
        # .b14919874): 0xA4 after "z" is a different, confirmed mark
        # (dot below, Persian/Arabic transliteration) than its default
        # ("u" -> diaeresis) -- "Raz<junk>a" -> "Raẕa" (part of
        # "Ahmad Raza", a Persian name). Confirmed against all 21 "z"
        # occurrences in the full corpus -- see
        # _MARC8_BARE_COMBINING_BEFORE_OVERRIDES.
        parsed = self._record("Raz\x1bp+\x1bs\xa4a")
        details = m.fix_marc8_diacritic_escapes(parsed)
        assert len(details) == 1
        assert parsed.fields[0].subfields == [("a", "Ra\xf2za")]

    def test_bare_combining_dot_below_override_transcodes_to_correct_utf8(self):
        parsed = self._record("qaz\x1bp+\x1bs\xa4iyya")
        m.fix_marc8_diacritic_escapes(parsed)
        m.transcode_marc8_to_utf8(parsed)
        assert parsed.fields[0].subfields == [("a", "qaẓiyya")]

    def test_recovers_bare_combining_cedilla_restricted_to_c_for_0xa6(self):
        # Real production example (working/GTU_bibs.mrc, record
        # .b10746468): 0xA6 after "c" is the same cedilla mark 0xA7
        # already produces -- "Franc<junk>ois" -> "François". Confirmed
        # by a full-field diff (fix on vs. off) over every record in
        # working/GTU_bibs_0xA6_sample.mrc: zero regressions for "c"
        # specifically. 0xA6's dominant before-letters ("s"/"t",
        # Romanian ş/ţ) were trialed the same way and rejected instead
        # -- see the next test and HANDOFF.md.
        parsed = self._record("Franc\x1bp+\x1bs\xa6ois")
        details = m.fix_marc8_diacritic_escapes(parsed)
        assert len(details) == 1
        assert parsed.fields[0].subfields == [("a", "Fran\xf0cois")]

    def test_bare_combining_cedilla_restriction_skips_other_before_letters(self):
        # "s"/"t" (Romanian ş/ţ, the dominant before-letters for this
        # byte) were NOT added despite looking clean at a glance: the
        # same full-field diff that confirmed "c" found two different
        # real regressions for "s"/"t" -- an off-by-one mark placement
        # (record .b11564295/.b13281069, "Bucurest<junk>i" -> wrong
        # "Bucuresţi" instead of "Bucureşti", mark belongs on "s" one
        # letter earlier) and a decoder-state regression that garbles
        # an entire subfield (record .b12911008, same shape as 0xA5's
        # rejected "h" case). See HANDOFF.md for the full diff output.
        raw = "Bucures\x1bp+\x1bs\xa6ti"
        parsed = self._record(raw)
        assert m.fix_marc8_diacritic_escapes(parsed) == []
        assert parsed.fields[0].subfields == [("a", raw)]

    def test_bare_combining_cedilla_0xa6_transcodes_to_correct_utf8(self):
        parsed = self._record("Franc\x1bp+\x1bs\xa6ois")
        m.fix_marc8_diacritic_escapes(parsed)
        m.transcode_marc8_to_utf8(parsed)
        assert parsed.fields[0].subfields == [("a", "François")]

    def test_recovers_escape_diacritic_immediately_followed_by_bare_byte(self):
        # Real production example (record .b10001463, tag 500):
        # "Ihya" + macron escape + more stray junk leading straight
        # into a bare hamza byte, with no plain letter in between the
        # escape and the hamza. Regression test for a bug found while
        # building this: the escape-diacritic regex's "after" group
        # originally required a plain [A-Za-z] letter, silently
        # failing to match (and dropping the macron) whenever a second
        # corruption like this sat directly against it.
        parsed = self._record("Ih\x1bp+\x1bs\xa3ya\x1bp+\x1bs\x1b(QE\x1b(B\x1bp(\x1bs\xbc")
        details = m.fix_marc8_diacritic_escapes(parsed)
        assert len(details) == 1
        assert parsed.fields[0].subfields == [("a", "I\xf2hy\xe5a\xae")]

    def test_bare_byte_fix_does_not_touch_genuine_unescaped_ansel_byte(self):
        # 0xA3/0xBC/0xBB/0xA7/0xB9 are themselves valid (if unrelated)
        # ANSEL bytes -- must only be touched when the distinctive
        # ESC-byte junk run precedes them (the actual corruption
        # signal), never on their own, or genuine unrelated content
        # would be corrupted.
        for raw in ("plain\xa3text", "plain\xa7text", "plain\xb9text"):
            parsed = self._record(raw)
            assert m.fix_marc8_diacritic_escapes(parsed) == []
            assert parsed.fields[0].subfields == [("a", raw)]

    def test_bare_combining_recovered_bytes_transcode_to_correct_utf8(self):
        parsed = self._record("al-h\x1bp+\x1bs\xa3ujjah")
        m.fix_marc8_diacritic_escapes(parsed)
        m.transcode_marc8_to_utf8(parsed)
        assert parsed.fields[0].subfields == [("a", "al-ḥujjah")]

    def test_bare_standalone_recovered_bytes_transcode_to_correct_utf8(self):
        parsed = self._record("Ihya\x1bp+\x1bs\xbc al-\x1bp(\x1bs\xbbulum")
        m.fix_marc8_diacritic_escapes(parsed)
        m.transcode_marc8_to_utf8(parsed)
        assert parsed.fields[0].subfields == [("a", "Ihyaʼ al-ʻulum")]

    def test_recovers_punctuation_trapped_inside_escape_close(self):
        # Real production example (working/GTU_bibs.mrc): the closing
        # \x1b(B and the plain ASCII space that should follow it got
        # swapped, trapping the space *inside* the escape --
        # "Facolta" + grave + " " (trapped) + close + "di lettere"
        # should read "Facoltà di lettere" (a common Italian phrase).
        # ~81,000 occurrences of this shape exist in the full corpus.
        parsed = self._record("la Facolta\x1bp+\x1bs\x1b(QA \x1b(Bdi lettere")
        details = m.fix_marc8_diacritic_escapes(parsed)
        assert len(details) == 1
        assert parsed.fields[0].subfields == [("a", "la Facolt\xe1a di lettere")]

    def test_trapped_punctuation_case_transcodes_to_correct_utf8(self):
        parsed = self._record("la Facolta\x1bp+\x1bs\x1b(QA \x1b(Bdi lettere")
        m.fix_marc8_diacritic_escapes(parsed)
        m.transcode_marc8_to_utf8(parsed)
        assert parsed.fields[0].subfields == [("a", "la Facoltà di lettere")]

    def test_trapped_punctuation_run_can_be_several_characters(self):
        # Two escapes back to back, the second with a 2-char trapped
        # run (comma + space) instead of just one -- confirms the
        # capture isn't limited to a single trapped character.
        parsed = self._record(
            "The\x1bp+\x1bs\x1b(QB\x1b(Bre\x1bp+\x1bs\x1b(QA, \x1b(Bthe little"
        )
        details = m.fix_marc8_diacritic_escapes(parsed)
        assert len(details) == 1
        assert parsed.fields[0].subfields == [("a", "Th\xe2er\xe1e, the little")]

    def test_does_not_treat_high_bit_byte_after_payload_as_trapped_punctuation(self):
        # The trapped-punctuation capture is restricted to the plain
        # ASCII range (0x20-0x7E) specifically so it can never scoop up
        # a high-bit byte that might be genuine multi-character
        # foreign-script content under the same charset switch -- stays
        # unfixed/for human review rather than guessing.
        raw = "Haure\x1bp+\x1bs\x1b(QB\xa0\x1b(Bau"
        parsed = self._record(raw)
        assert m.fix_marc8_diacritic_escapes(parsed) == []
        assert parsed.fields[0].subfields == [("a", raw)]


class TestFindSuspectMarc8Escapes:
    def _record(self, raw_a, tag="880", fields=None):
        leader = list(_SYNTHETIC_LEADER)
        leader[9] = " "  # declare MARC-8
        return m.ParsedRecord(
            leader="".join(leader),
            entries=[],
            fields=fields if fields is not None else [m.Field_(tag, "10", [("a", raw_a)])],
        )

    def test_flags_single_cjk_char_welded_to_ascii_letters(self):
        # Real production example: "Schr" + <CJK escape, 1 char> +
        # "inger" -- a miskeyed "ö" in "Schrödinger", not real Chinese.
        parsed = self._record("Schr\x1b$1)36\x1b(Binger")
        findings = m.find_suspect_marc8_escapes(parsed)
        assert len(findings) == 1
        category, detail = findings[0]
        assert category == "suspect_marc8_escape"
        assert "the letter right after it were lost" in detail
        assert "Schr[?]inger" in detail
        assert "compare against an authoritative source (e.g. LoC)" in detail
        assert "verify against another source" not in detail
        assert detail.startswith('=880 $a: text was lost at 1 place (shown as [?])')

    def test_flags_single_greek_char_welded_to_ascii_letters_single_byte_wording(self):
        # 1-byte charset (not CJK/EACC) hitting the generic branch --
        # wording stays the original single-character framing, since
        # that case wasn't part of the validated 3-byte mechanism.
        parsed = self._record("Le\x1b(SA\x1b(Bonidas")
        findings = m.find_suspect_marc8_escapes(parsed)
        assert len(findings) == 1
        detail = findings[0][1]
        assert "an accented letter (e.g. ö, é, ñ) was lost" in detail
        assert "Le[?]onidas" in detail

    def test_flags_single_cyrillic_char_welded_to_ascii_letters(self):
        # Real production example: "who" + <Cyrillic escape, 1 char> +
        # "s ever" -- a miskeyed apostrophe in "who's".
        parsed = self._record("who\x1b(QS\x1b(Bs ever")
        findings = m.find_suspect_marc8_escapes(parsed)
        assert len(findings) == 1
        detail = findings[0][1]
        assert "a miskeyed apostrophe" in detail
        assert "who's" in detail

    def test_does_not_flag_genuine_multi_character_cjk(self):
        # Real production example: a genuine parallel Chinese title,
        # several characters long -- not a mistake.
        parsed = self._record("\x1b$1!04!7o!V1KWF\x1b(B")
        assert m.find_suspect_marc8_escapes(parsed) == []

    def test_does_not_flag_when_not_welded_to_letters(self):
        # Surrounded by spaces/punctuation, not letters -- looks like
        # deliberately embedded content, not a stray mis-keyed escape.
        parsed = self._record("see also \x1b(2k\x1b(B (in Hebrew)")
        assert m.find_suspect_marc8_escapes(parsed) == []

    def test_ignores_unrecognized_escape_noise_adjacent_to_the_real_one(self):
        # Real production example (GTU_bibs.mrc, .b10000094, tag 100):
        # the field is "Haure" + an *unrecognized* stray escape
        # ("\x1bp+\x1bs", intermediate bytes this tool doesn't parse)
        # immediately followed by the real, recognized Extended-
        # Cyrillic escape, then "au". Without absorbing that stray
        # escape into the same noise region, word_before resolves to
        # "s" (the stray escape's own trailing byte) instead of the
        # real word "Haure".
        parsed = self._record("Haure\x1bp+\x1bs\x1b(QB\x1b(Bau, B.")
        findings = m.find_suspect_marc8_escapes(parsed)
        assert len(findings) == 1
        detail = findings[0][1]
        assert "Haure[?]au, B." in detail
        assert "'s[?]au'" not in detail

    def test_corpus_match_names_specific_word_for_cjk_finding(self):
        # "T" + <CJK escape> + "ingen" is missing the swallowed "ub" --
        # if the corpus index (built elsewhere in this same file) has
        # already resolved that exact fragment to "Tübingen"
        # unambiguously, the suggestion should name it specifically
        # instead of the generic "could be ö, é, ñ, ü" hint.
        corpus_index = ({}, {("T", "ingen"): {"Tübingen"}})
        parsed = self._record("T\x1b$1abc\x1b(Bingen")
        findings = m.find_suspect_marc8_escapes(parsed, corpus_index=corpus_index)
        assert len(findings) == 1
        detail = findings[0][1]
        assert "likely 'Tübingen'" in detail
        assert "found spelled correctly elsewhere in this file" in detail

    def test_corpus_no_match_keeps_generic_hint(self):
        # The index exists but has nothing for this fragment -- falls
        # back to the unchanged generic hint, not a guess.
        corpus_index = ({}, {("T", "xyz"): {"Something"}})
        parsed = self._record("T\x1b$1abc\x1b(Bingen")
        findings = m.find_suspect_marc8_escapes(parsed, corpus_index=corpus_index)
        detail = findings[0][1]
        assert "the letter right after it were lost" in detail
        assert "found spelled correctly elsewhere" not in detail

    def test_corpus_ambiguous_match_keeps_generic_hint(self):
        # More than one distinct resolved word for the same fragment --
        # must fall back to the generic hint rather than guess which.
        corpus_index = ({}, {("T", "ingen"): {"Tübingen", "Tobingen"}})
        parsed = self._record("T\x1b$1abc\x1b(Bingen")
        findings = m.find_suspect_marc8_escapes(parsed, corpus_index=corpus_index)
        detail = findings[0][1]
        assert "the letter right after it were lost" in detail
        assert "found spelled correctly elsewhere" not in detail

    def test_no_op_when_already_unicode(self):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,  # leader[9] == "a" already
            entries=[],
            fields=[m.Field_("880", "10", [("a", "Schr\x1b$1)36\x1b(Binger")])],
        )
        assert m.find_suspect_marc8_escapes(parsed) == []

    def test_one_entry_per_damaged_subfield(self):
        # Same corruption in 245 and 830 -> one entry each, named by
        # its own field (same shape as the hex findings).
        raw = "Schr\x1b$1)36\x1b(Binger"
        parsed = self._record(
            raw,
            fields=[m.Field_("245", "10", [("a", raw)]), m.Field_("830", "0 ", [("a", raw)])],
        )
        findings = m.find_suspect_marc8_escapes(parsed)
        assert len(findings) == 2
        assert findings[0][1].startswith("=245 $a")
        assert findings[1][1].startswith("=830 $a")

    def test_several_defects_in_one_subfield_make_one_entry(self):
        parsed = self._record(
            "x",
            fields=[
                m.Field_(
                    "100", "1 ",
                    [("a", "Haure\x1b(QB\x1b(Bau, B. Barthe\x1b(QB\x1b(Blemy")],
                ),
            ],
        )
        findings = m.find_suspect_marc8_escapes(parsed)
        assert len(findings) == 1
        detail = findings[0][1]
        assert "text was lost at 2 places" in detail
        assert detail.count("an accented letter (e.g. ö, é, ñ) was lost") == 1
        assert "Haure[?]au" in detail
        assert "Barthe[?]lemy" in detail

    def test_mixed_hints_in_one_subfield_are_listed_together(self):
        parsed = self._record(
            "x",
            fields=[m.Field_(
                "100", "1 ",
                [("a", "Haure\x1b(QB\x1b(Bau, who\x1b(QS\x1b(Bs ever")],
            )],
        )
        detail = m.find_suspect_marc8_escapes(parsed)[0][1]
        assert "a miskeyed apostrophe" in detail
        assert "was lost" in detail

    def test_field_label_names_the_title(self):
        parsed = self._record(
            "x",
            fields=[
                m.Field_("245", "10", [("a", "My title /")]),
                m.Field_("500", "  ", [("a", "Haure\x1b(QB\x1b(Bau")]),
            ],
        )
        detail = m.find_suspect_marc8_escapes(parsed)[0][1]
        assert detail.startswith('=500 $a in "My title":')

    def test_appends_lccn_and_oclc_when_present(self):
        parsed = self._record(
            "x",
            fields=[
                m.Field_("010", "  ", [("a", "68121324")]),
                m.Field_("035", "  ", [("a", "(OCoLC)4359914")]),
                m.Field_("100", "1 ", [("a", "Haure\x1b(QB\x1b(Bau, B.")]),
            ],
        )
        findings = m.find_suspect_marc8_escapes(parsed)
        detail = findings[0][1]
        assert "LCCN: 68121324" in detail
        assert "OCLC: 4359914" in detail

    def test_omits_identifiers_when_absent(self):
        parsed = self._record("Haure\x1b(QB\x1b(Bau, B.", tag="100")
        detail = m.find_suspect_marc8_escapes(parsed)[0][1]
        assert "LCCN" not in detail
        assert "OCLC" not in detail


class TestMarc8CorpusIndex:
    def test_build_and_lookup_resolves_unambiguous_cjk_fragment(self, tmp_path):
        corpus_path = tmp_path / "corpus.mrc"
        corpus_path.write_bytes(
            b"various text T\xe8ubingen is a city near T\xe8ubingen university."
        )
        index = m.build_marc8_corpus_index(str(corpus_path), "latin-1")
        assert m.lookup_marc8_corpus_word(index, "CJK/EACC", "T", "ingen") == "Tübingen"

    def test_lookup_returns_none_when_no_match(self, tmp_path):
        corpus_path = tmp_path / "corpus.mrc"
        corpus_path.write_bytes(b"various text T\xe8ubingen is a city.")
        index = m.build_marc8_corpus_index(str(corpus_path), "latin-1")
        assert m.lookup_marc8_corpus_word(index, "CJK/EACC", "Munic", "pal") is None

    def test_lookup_returns_none_when_ambiguous(self, tmp_path):
        corpus_path = tmp_path / "corpus.mrc"
        # Same (before, after) fragment -- "na"/"ve" -- resolves to two
        # different words depending on which diacritic byte precedes
        # the base letter "i": not trustworthy, must not guess.
        corpus_path.write_bytes(b"na\xe1ive journal and na\xe8ive paper")
        index = m.build_marc8_corpus_index(str(corpus_path), "latin-1")
        assert m.lookup_marc8_corpus_word(index, "Basic Hebrew", "na", "ve") is None

    def test_returns_empty_index_when_file_already_utf8(self, tmp_path):
        corpus_path = tmp_path / "corpus.mrc"
        corpus_path.write_bytes(b"Tubingen with no diacritics at all")
        index_exact, index_minus_one = m.build_marc8_corpus_index(str(corpus_path), "utf-8")
        assert index_exact == {} and index_minus_one == {}


class TestMarc8CorpusLookupCli:
    def _two_record_file(self, tmp_path):
        leader = list(_SYNTHETIC_LEADER)
        leader[9] = " "  # declare MARC-8
        leader = "".join(leader)
        # Record 1: the CJK-escape finding -- "T" + <escape> + "ingen",
        # missing "ub" (per docs/MARC8_ESCAPE_ANALYSIS.md's "swallows an
        # extra letter" mechanism), intending "Tübingen".
        rec1 = m.ParsedRecord(
            leader=leader,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="rec8"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("880", "10", [("a", "T\x1b$1abc\x1b(Bingen")]),
            ],
        )
        # Record 2: "Tübingen" spelled correctly elsewhere in the same
        # file, via the plain ANSEL diaeresis byte (no escape needed) --
        # the corroborating occurrence the corpus lookup relies on.
        rec2 = m.ParsedRecord(
            leader=leader,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="rec9"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("500", "  ", [("a", "A map of T\xe8ubingen.")]),
            ],
        )
        src = tmp_path / "marc8.mrc"
        src.write_bytes(m.assemble_marc(rec1) + m.assemble_marc(rec2))
        return src

    def test_corpus_lookup_on_by_default_names_specific_word(self, tmp_path):
        pytest.importorskip("pymarc")
        src = self._two_record_file(tmp_path)
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([
            str(src), "-o", str(out), "--no-transcode-marc8",
            "--log-full", "suspect_marc8_escape", "--log", str(log),
        ])
        assert rc == 0
        content = _resolve_log(log).read_text(encoding="utf-8")
        assert "likely 'Tübingen'" in content
        assert "found spelled correctly elsewhere in this file" in content

    def test_no_marc8_corpus_lookup_flag_keeps_generic_hint(self, tmp_path):
        pytest.importorskip("pymarc")
        src = self._two_record_file(tmp_path)
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([
            str(src), "-o", str(out), "--no-transcode-marc8",
            "--no-marc8-corpus-lookup",
            "--log-full", "suspect_marc8_escape", "--log", str(log),
        ])
        assert rc == 0
        content = _resolve_log(log).read_text(encoding="utf-8")
        assert "found spelled correctly elsewhere" not in content
        assert (
            "the letter right after it were lost" in content
        )


class TestHexContextWords:
    def test_outer_edges_are_trimmed_to_whole_words(self):
        from marc_repair_lib import marc8
        text = "The name Josephine is pronounced: [XX]o.ze.fin dzh] in French."
        s = text.index("XX")
        before, after = marc8._word_bounded_context(text, s, s + 2, 20)
        assert before == "is pronounced: ["
        assert after == "]o.ze.fin dzh] in"

    def test_edge_next_to_the_damage_is_kept_and_short_text_is_whole(self):
        from marc_repair_lib import marc8
        before, after = marc8._word_bounded_context("ab[XX]cd", 3, 5, 20)
        assert (before, after) == ("ab[", "]cd")

    def test_a_side_with_no_space_keeps_its_raw_slice(self):
        from marc_repair_lib import marc8
        text = "x" * 40 + "[XX]" + "y" * 40
        before, after = marc8._word_bounded_context(text, 41, 43, 20)
        assert len(before) == 20 and len(after) == 20


class TestFindSuspectHexEncodedMarc8:
    def _record(self, raw_a, tag="880"):
        leader = list(_SYNTHETIC_LEADER)
        leader[9] = " "  # declare MARC-8
        return m.ParsedRecord(
            leader="".join(leader),
            entries=[],
            fields=[m.Field_(tag, "10", [("a", raw_a)])],
        )

    def test_flags_double_encoded_run_and_recovers_escape_sequence(self):
        # Real production example (WTS_bibs export, Sierra bib
        # .b11165406, 880 occurrence 246-02): the record's own real
        # MARC-8/EACC bytes were hex-encoded and brace-wrapped TWICE.
        # Decoding both layers recovers a well-formed MARC-8 escape
        # sequence that itself transcodes to readable Korean text
        # ("마가복음", i.e. Gospel of Mark).
        raw = (
            "\x1b$1oOfoZz"
            "{7b6138}{316232}{387d7b}{343232}{303162}{7d7b32}{343331}"
            "{36667d}{7b3466}{363636}{667d7b}{343835}{663666}{7d7b35}"
            "{313436}{36667d}{7b3536}{363631}{627d7b}{323834}{323030}"
            "{7d1b28}{420053}"
            "\x1b(B"
        )
        parsed = self._record(raw)
        findings = m.find_suspect_hex_encoded_marc8(parsed)
        assert len(findings) == 1
        category, detail = findings[0]
        assert category == "suspect_hex_encoded_marc8"
        assert "=880 $a" in detail
        assert "layer" not in detail  # developer detail, verbose only
        assert "2 layers" in m.find_suspect_hex_encoded_marc8(parsed, verbose=True)[0][1]
        assert "compare against an authoritative source (e.g. LoC)" in detail
        assert "verify against source" not in detail
        assert "마가복음" in detail
        assert "recovered" in detail
        # Recovered (not just "possible data loss") -- original context
        # isn't needed since the real text is already shown.
        assert "context:" not in detail

    def test_flags_single_encoded_run_and_recovers_readable_text(self):
        # Real production example (Sierra bib .b11227394, 880 $c):
        # decoding just ONE layer recovers literal readable English --
        # "(Ian M. Duguid)", a romanized editor's name.
        raw = (
            "\x1b$1!0}!>C"
            "{a82143}{742135}{2e213d}{751b28}{422028}{49616e}{204d2e}"
            "{204475}{677569}{642920}{1b2431}"
            "!UN\x1b(B ; \x1b$1!\\l!Iw!:g!YF\x1b(B."
        )
        parsed = self._record(raw)
        findings = m.find_suspect_hex_encoded_marc8(parsed)
        assert len(findings) == 1
        detail = findings[0][1]
        assert "1 layer]" in m.find_suspect_hex_encoded_marc8(parsed, verbose=True)[0][1]
        assert "Ian M. Duguid" in detail
        assert "recovered" in detail

    def test_boundary_shifted_decode_with_leftover_braces_is_not_recoverable(self):
        # Real production example (WTS_bibs_2026-10-01 record
        # .b11188236, 880 $b): the decode is "clean" (even hex-digit
        # count) and >=90% printable, which used to pass the
        # recoverable heuristic -- but it leaves a second,
        # differently-shaped brace run behind ("{uD574}{uC11D}{uC790}",
        # 5 characters per group, not a genuine _HEX_BRACE_GROUP_RE
        # match) mixed into the otherwise-readable preview. A literal
        # "{"/"}" surviving the decode is itself evidence of boundary
        # damage, even though the old printable-ratio/escape checks
        # alone would have called this "recoverable".
        raw = (
            "\x1b$1oU_oR_"
            "{7b6138}{366635}{317d7b}{343836}{663530}{7d7b34}{613162}"
            "{32387d}{7b3432}{323032}{387d7b}{316232}{343331}{7d6f56}"
            "{696f50}{5f1b28}{4229a8}{7b7544}{353734}{7d7b75}{433131}"
            "{447d7b}{754337}{39307d}{203d20}{496e74}{726f64}{756374}"
            "{696f6e}{20746f}{206269}{626c69}{63616c}{206865}{726d65}"
            "{6e6575}{746963}{73202f}{1f631b}{24316f}{54291b}{284220}"
            "{1b2431}"
            "oRloQ,\x1b(B \x1b$1oX)oVf\x1b(B."
        )
        parsed = self._record(raw)
        findings = m.find_suspect_hex_encoded_marc8(parsed)
        assert len(findings) == 1
        detail = findings[0][1]
        assert "could not be fully read back" in detail
        assert "POSSIBLE DATA LOSS" not in detail  # the section header already says it
        assert "recovered" not in detail

    def test_preview_has_no_stray_leading_byte_and_restores_active_cjk_escape(self):
        # Every real decoded run starts with a stray 0xA8 (shown as "·"),
        # and a run that starts inside EACC text lost its "\x1b$1" (so its
        # first characters printed as "!Ct!5.!=u"). Real .b11227394 $c.
        raw = (
            "\x1b$1!0}!>C"
            "{a82143}{742135}{2e213d}{751b28}{422028}{49616e}{204d2e}"
            "{204475}{677569}{642920}{1b2431}"
            "!UN\x1b(B ; \x1b$1!\\l!Iw!:g!YF\x1b(B."
        )
        detail = m.find_suspect_hex_encoded_marc8(self._record(raw))[0][1]
        assert "\u00b7" not in detail
        assert "!Ct" not in detail
        assert "(Ian M. Duguid)" in detail

    def test_unconvertible_decode_with_escape_is_not_recoverable(self):
        pytest.importorskip("pymarc")
        # an escape in the decoded bytes used to be enough to call it recovered
        assert m._hex_brace_decode_looks_recoverable(b"abc \x1b$1oO", True) is False
        assert m._hex_brace_decode_looks_recoverable(b"plain readable text", True) is True

    def test_does_not_flag_plain_text_without_brace_hex_pattern(self):
        parsed = self._record("\x1b$1oWIoKOoLp\x1b(B plain text, no braces")
        assert m.find_suspect_hex_encoded_marc8(parsed) == []

    def test_does_not_flag_short_isolated_brace_content(self):
        # A single non-hex-shaped brace group (not exactly 6 lowercase
        # hex digits) should never match -- this is a narrow, specific
        # pattern, not a general "any curly braces" heuristic.
        parsed = self._record("see note {ABC} for details")
        assert m.find_suspect_hex_encoded_marc8(parsed) == []

    def test_flags_control_field_content_too(self):
        leader = list(_SYNTHETIC_LEADER)
        leader[9] = " "
        parsed = m.ParsedRecord(
            leader="".join(leader),
            entries=[],
            fields=[m.Field_(
                "007", None, None,
                content="{7b6138}{316232}{387d7b}{343232}{303162}{7d}",
            )],
        )
        findings = m.find_suspect_hex_encoded_marc8(parsed)
        assert len(findings) == 1
        assert "=007" in findings[0][1]
        assert "$" not in findings[0][1].split("=007", 1)[1].split(":")[0]


class TestTranscodeMarc8:
    def test_converts_combining_diacritics_and_flips_leader_byte(self):
        pytest.importorskip("pymarc")
        leader = list(_SYNTHETIC_LEADER)
        leader[9] = " "  # declare MARC-8
        parsed = m.ParsedRecord(
            leader="".join(leader),
            entries=[],
            fields=[
                m.Field_("001", None, None, content="abc123"),
                m.Field_("100", "1 ", [("a", "Bal\xe5asim, \xf2Hasan.")]),
            ],
        )
        changed, removed = m.transcode_marc8_to_utf8(parsed)
        assert changed is True
        assert removed == []
        assert parsed.leader[9] == "a"
        name_field = next(f for f in parsed.fields if f.tag == "100")
        assert name_field.subfields == [("a", "Balāsim, Ḥasan.")]
        # control fields (plain ASCII) pass through unchanged
        control = next(f for f in parsed.fields if f.tag == "001")
        assert control.content == "abc123"

    def test_noop_when_already_unicode(self):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,  # position 9 is "a" already
            entries=[],
            fields=[m.Field_("100", "1 ", [("a", "Plain name")])],
        )
        assert _SYNTHETIC_LEADER[9] == "a"
        changed, removed = m.transcode_marc8_to_utf8(parsed)
        assert changed is False
        assert removed == []
        name_field = next(f for f in parsed.fields if f.tag == "100")
        assert name_field.subfields == [("a", "Plain name")]

    def test_real_fixture_transcodes_and_round_trips(self):
        pytest.importorskip("pymarc")
        text = _read("nscc_bad_bib_badescape.mrc")
        results = m.repair_text(text)
        assert results, "expected at least one record"
        parsed = results[0]
        assert parsed.unresolved == []
        assert parsed.leader[9] != "a"  # fixture is genuinely MARC-8
        m.transcode_marc8_to_utf8(parsed)
        assert parsed.leader[9] == "a"
        raw = m.assemble_marc(parsed)
        raw.decode("utf-8")  # must not raise -- proves it's valid UTF-8 now

    def test_charset_switching_escape_is_honored_not_passed_through(self):
        # Real bug found via a real Hebrew 880 field in production data:
        # pymarc's marc8_to_unicode detects charset-switching escapes
        # (Hebrew, Arabic, Cyrillic, Greek, CJK/EACC, super/subscripts)
        # by comparing byte slices against byte literals, which is
        # always False when given a Python str -- so passing `text`
        # directly (instead of `text.encode("latin-1")`, which recovers
        # the exact original MARC-8 bytes) silently skipped ALL escape
        # recognition. Plain ANSEL diacritics (no escape needed) still
        # worked, which is why this wasn't caught by the fixture-based
        # test above. ESC ( 2 designates Basic Hebrew.
        pytest.importorskip("pymarc")
        leader = list(_SYNTHETIC_LEADER)
        leader[9] = " "  # declare MARC-8
        hebrew_marc8 = "\x1b(2kz`a `lgbd\x1b(B"
        parsed = m.ParsedRecord(
            leader="".join(leader),
            entries=[],
            fields=[
                m.Field_("001", None, None, content="u508261"),
                m.Field_("880", "10", [("6", "240-01/(2/r"), ("a", hebrew_marc8)]),
            ],
        )
        m.transcode_marc8_to_utf8(parsed)
        field880 = next(f for f in parsed.fields if f.tag == "880")
        converted = dict(field880.subfields)["a"]
        assert converted == "כתאב אלחגה"
        assert "\x1b" not in converted  # no leftover raw escape byte

    def test_converts_surrogate_escaped_byte_from_utf8_decoded_input(self):
        # Real bug found in production: when the whole input file is
        # decoded as UTF-8 (the common case for a file that's mostly
        # already UTF-8 with a handful of leftover un-transcoded MARC-8
        # records -- see `_read_text_with_encoding`), a byte that isn't
        # valid UTF-8 on its own (e.g. a genuine ANSEL diacritic byte
        # like \xe5 in a record nobody transcoded yet) survives as a
        # surrogate-escaped character (\udce5), not a literal latin-1
        # code point (\xe5) the way it would if the whole file had been
        # decoded as latin-1 instead. `convert`'s `text.encode("latin-1")`
        # used to assume the latter unconditionally and raised
        # UnicodeEncodeError on the surrogate, killing the whole run.
        pytest.importorskip("pymarc")
        leader = list(_SYNTHETIC_LEADER)
        leader[9] = " "  # declare MARC-8
        parsed = m.ParsedRecord(
            leader="".join(leader),
            entries=[],
            fields=[
                m.Field_("001", None, None, content="abc123"),
                m.Field_("100", "1 ", [("a", "Bal\udce5asim, \udcf2Hasan.")]),
            ],
        )
        changed, removed = m.transcode_marc8_to_utf8(parsed)
        assert changed is True
        assert removed == []
        assert parsed.leader[9] == "a"
        name_field = next(f for f in parsed.fields if f.tag == "100")
        assert name_field.subfields == [("a", "Balāsim, Ḥasan.")]

    def test_transcoded_marc8_stays_summary_only_even_with_log_full(self, tmp_path):
        # transcoded_marc8 is INFORMATIONAL -- never listed in full, not
        # even via --log-full, which would work for any other category.
        pytest.importorskip("pymarc")
        leader = list(_SYNTHETIC_LEADER)
        leader[9] = " "
        parsed = m.ParsedRecord(
            leader="".join(leader),
            entries=[],
            fields=[
                m.Field_("001", None, None, content="rec7"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("100", "1 ", [("a", "Bal\xe5asim, \xf2Hasan.")]),
            ],
        )
        src = tmp_path / "marc8.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([
            str(src), "-o", str(out), "--log-full", "transcoded_marc8", "--log", str(log),
        ])
        assert rc == 0
        content = _resolve_log(log).read_text(encoding="utf-8")
        assert "=== INFORMATIONAL: transcoded_marc8 ===" in content
        assert not _detail_line_marker("transcoded_marc8").search(content)

    def test_no_transcode_marc8_flag_leaves_it_as_marc8(self, tmp_path):
        leader = list(_SYNTHETIC_LEADER)
        leader[9] = " "
        parsed = m.ParsedRecord(
            leader="".join(leader),
            entries=[],
            fields=[
                m.Field_("001", None, None, content="rec6"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("100", "1 ", [("a", "Bal\xe5asim, \xf2Hasan.")]),
            ],
        )
        src = tmp_path / "marc8.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        rc = m.main([str(src), "-o", str(out), "--no-transcode-marc8"])
        assert rc == 0
        results = m.repair_text(m._read_text(str(out)))
        assert results[0].leader[9] == " "

    def test_control_field_failure_still_aborts_whole_record(self, monkeypatch):
        # Only a *control* field's own failure still aborts everything
        # (control fields aren't given per-subfield isolation -- see the
        # function's docstring): nothing changes, not even an earlier
        # data field that would have "succeeded" if fields were
        # converted one at a time.
        pytest.importorskip("pymarc")
        import pymarc.marc8

        calls = []

        def fake_marc8_to_unicode(data, hide_utf8_warnings=False):
            calls.append(data)
            if len(calls) == 2:
                raise UnicodeDecodeError("marc8_to_unicode", data, 0, len(data), "boom")
            return "CONVERTED"

        monkeypatch.setattr(pymarc.marc8, "marc8_to_unicode", fake_marc8_to_unicode)

        leader = list(_SYNTHETIC_LEADER)
        leader[9] = " "
        parsed = m.ParsedRecord(
            leader="".join(leader),
            entries=[],
            # non-ASCII (\xe5) so these hit the slow path this test is
            # exercising, rather than the ASCII/no-escape fast path
            fields=[
                m.Field_("100", "1 ", [("a", "F\xe5rst")]),
                m.Field_("007", None, None, content="S\xe5cond"),
            ],
        )
        with pytest.raises(RuntimeError, match=r"=007"):
            m.transcode_marc8_to_utf8(parsed)
        assert parsed.fields[0].subfields == [("a", "F\xe5rst")]
        assert parsed.fields[1].content == "S\xe5cond"
        assert parsed.leader[9] == " "

    def test_untranscodable_a_subfield_drops_whole_field_not_whole_record(self):
        # Real production bytes (WTS_bibs export, Sierra bib
        # `.b11165406`, 880 occurrence 246-02 -- the same raw $a as
        # TestFindSuspectHexEncodedMarc8's double-encoded-run fixture
        # above): pymarc's marc8_to_unicode doesn't raise for this, it
        # writes "Multi-byte position ... exceeds length of marc8
        # string ..." to stderr and silently substitutes blank spaces
        # (see _MARC8_MULTIBYTE_TRUNCATED_RE) -- which `convert` turns
        # into a real failure. $a failing drops the whole 880 field
        # (nothing usable without it) but the clean 100 field still
        # converts and the leader still flips.
        pytest.importorskip("pymarc")
        raw_a = (
            "\x1b$1oOfoZz"
            "{7b6138}{316232}{387d7b}{343232}{303162}{7d7b32}{343331}"
            "{36667d}{7b3466}{363636}{667d7b}{343835}{663666}{7d7b35}"
            "{313436}{36667d}{7b3536}{363631}{627d7b}{323834}{323030}"
            "{7d1b28}{420053}"
            "\x1b(B"
        )
        leader = list(_SYNTHETIC_LEADER)
        leader[9] = " "
        parsed = m.ParsedRecord(
            leader="".join(leader),
            entries=[],
            fields=[
                m.Field_("100", "1 ", [("a", "Clean name")]),
                m.Field_("880", "00", [("6", "246-02/(S"), ("a", raw_a)]),
            ],
        )
        changed, removed = m.transcode_marc8_to_utf8(parsed)
        assert changed is True
        assert parsed.leader[9] == "a"
        # a cut-off last character in a hex-garbled field: the 880 stays and
        # keeps what converted, but gets no U+FFFD (the hex finding owns it)
        assert [f.tag for f in parsed.fields] == ["100", "880"]
        assert parsed.fields[0].subfields == [("a", "Clean name")]
        assert parsed.fields[1].subfields[0] == ("6", "246-02/(S")
        assert "�" not in parsed.fields[1].subfields[1][1]
        assert len(removed) == 1
        assert "=880 $a" in removed[0]
        assert "MARC-8 encoding expected" in removed[0]
        assert "more byte(s) than the field provided" in removed[0]
        assert "<escape>" in removed[0]
        assert "\\x1b" not in removed[0]
        assert "field ends here" in removed[0]
        assert "hex-damaged" in removed[0]
        assert "(paired with 246-02)" in removed[0]
        assert "dropped" not in removed[0]
        assert m._untranscodable_category(removed[0]) == "cut_off_in_hex_field"

    def test_cut_off_without_hex_keeps_text_and_marks_gap(self):
        pytest.importorskip("pymarc")
        leader = list(_SYNTHETIC_LEADER)
        leader[9] = " "
        parsed = m.ParsedRecord(
            leader="".join(leader),
            entries=[],
            fields=[
                m.Field_("245", "00", [("a", "Real title /")]),
                m.Field_("880", "00", [("6", "246-02/$1"), ("a", "\x1b$1!0X!1")]),
            ],
        )
        changed, removed = m.transcode_marc8_to_utf8(parsed)
        assert parsed.fields[1].subfields[1][1].endswith("�")
        assert len(removed) == 1
        assert '=880 $a (paired with 246-02) in "Real title"' in removed[0]
        assert "compare against an authoritative source (e.g. LoC)" in removed[0]
        assert "(check it)" not in removed[0]
        assert m._untranscodable_category(removed[0]) == "recovered_untranscodable_subfield"

    def test_undecodable_a_subfield_still_drops_whole_field(self, monkeypatch):
        pytest.importorskip("pymarc")
        import pymarc.marc8

        def fake(data, hide_utf8_warnings=False):
            if b"BAD" in data:
                raise UnicodeDecodeError("marc8_to_unicode", data, 0, 1, "boom")
            return data.decode("latin-1")

        monkeypatch.setattr(pymarc.marc8, "marc8_to_unicode", fake)
        leader = list(_SYNTHETIC_LEADER)
        leader[9] = " "
        parsed = m.ParsedRecord(
            leader="".join(leader),
            entries=[],
            fields=[
                m.Field_("100", "1 ", [("a", "F\xe5rst")]),
                m.Field_("880", "00", [("6", "246-02/(S"), ("a", "\xe5BAD")]),
            ],
        )
        changed, removed = m.transcode_marc8_to_utf8(parsed)
        assert [f.tag for f in parsed.fields] == ["100"]
        assert "dropped $a and the rest of =880 with it" in removed[0]
        assert m._untranscodable_category(removed[0]) == "removed_untranscodable_subfield"

    def test_untranscodable_non_a_subfield_drops_only_that_subfield(self):
        # Real production bytes (Sierra bib `.b11227394`, 880 $c -- same
        # raw value as TestFindSuspectHexEncodedMarc8's single-encoded-
        # run fixture above): hits the same truncated-multi-byte failure
        # mode, but on a non-$a subfield, so only $c is dropped -- $a/$b
        # and the rest of the field survive untouched.
        pytest.importorskip("pymarc")
        raw_c = (
            "\x1b$1!0}!>C"
            "{a82143}{742135}{2e213d}{751b28}{422028}{49616e}{204d2e}"
            "{204475}{677569}{642920}{1b2431}"
            "!UN\x1b(B ; \x1b$1!\\l!Iw!:g!YF\x1b(B."
        )
        leader = list(_SYNTHETIC_LEADER)
        leader[9] = " "
        parsed = m.ParsedRecord(
            leader="".join(leader),
            entries=[],
            fields=[
                m.Field_(
                    "880", "00",
                    [
                        ("6", "245-01/(S"), ("a", "Clean title"),
                        ("b", "Clean subtitle"), ("c", raw_c),
                    ],
                ),
            ],
        )
        changed, removed = m.transcode_marc8_to_utf8(parsed)
        assert changed is True
        field880 = parsed.fields[0]
        assert field880.subfields[:3] == [
            ("6", "245-01/(S"), ("a", "Clean title"), ("b", "Clean subtitle"),
        ]
        assert field880.subfields[3][0] == "c"
        assert "�" not in field880.subfields[3][1]  # hex-damaged: no marker added
        assert len(removed) == 1
        assert "=880 $c" in removed[0]
        assert "MARC-8 encoding expected" in removed[0]
        assert "more byte(s) than the field provided" in removed[0]
        assert "<escape>" in removed[0]
        assert "\\x1b" not in removed[0]
        assert "field ends here" in removed[0]
        assert "hex-damaged" in removed[0]

    def test_other_hex_corrupted_records_from_corpus_unaffected(self):
        # Regression guard: `hex_encoded_marc8_no_throw.mrc` holds the 3
        # real records (`.b11077347`, `.b11188236`, `.b11257982`) from
        # the same WTS_bibs_2026-10-01 corpus that `suspect_hex_encoded_
        # marc8` also flags, but that never threw/triggered
        # `transcode_marc8_failed` even before this per-subfield
        # isolation existed (their literal "{xxxxxx}" hex-brace text
        # just passes through as valid-but-garbled text, successfully
        # "transcoded" with wrong content -- a separate, pre-existing
        # gap this fix doesn't touch, see HANDOFF.md). Confirms this
        # change doesn't newly remove anything from them.
        pytest.importorskip("pymarc")
        text = _read("hex_encoded_marc8_no_throw.mrc")
        results = m.repair_text(text)
        assert len(results) == 3
        for parsed in results:
            assert parsed.unresolved == []
            findings = m.find_suspect_hex_encoded_marc8(parsed)
            assert findings  # still flagged, unrelated detect-only check
            changed, removed = m.transcode_marc8_to_utf8(parsed)
            assert changed is True
            assert removed == []

    def test_bib_pipeline_logs_removed_untranscodable_subfield(self, tmp_path):
        # Full main() pipeline, real production bytes (same `.b11165406`
        # 246-02 $a as the unit test above): the 880 gets dropped and
        # logged under the new category, the rest of the record still
        # converts to UTF-8, and the run completes successfully.
        pytest.importorskip("pymarc")
        raw_a = (
            "\x1b$1oOfoZz"
            "{7b6138}{316232}{387d7b}{343232}{303162}{7d7b32}{343331}"
            "{36667d}{7b3466}{363636}{667d7b}{343835}{663666}{7d7b35}"
            "{313436}{36667d}{7b3536}{363631}{627d7b}{323834}{323030}"
            "{7d1b28}{420053}"
            "\x1b(B"
        )
        leader = list(_SYNTHETIC_LEADER)
        leader[9] = " "
        parsed = m.ParsedRecord(
            leader="".join(leader),
            entries=[],
            fields=[
                m.Field_("001", None, None, content="b11165406"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("245", "00", [("a", "Clean title.")]),
                m.Field_("880", "00", [("6", "246-02/(S"), ("a", raw_a)]),
            ],
        )
        src = tmp_path / "marc8.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([str(src), "-o", str(out), "--log", str(log)])
        assert rc == 0
        content = _resolve_log(log).read_text(encoding="utf-8")
        # the cut-off lives inside hex-garbled text: reported once, under the
        # hex finding, with a note -- not a second entry
        assert "also ends in a cut-off character" in content
        assert "=== NEEDS REVIEW: recovered_untranscodable_subfield ===" not in content
        assert not _detail_line_marker("recovered_untranscodable_subfield").search(content)
        assert not _detail_line_marker("removed_untranscodable_subfield").search(content)
        assert not _detail_line_marker("transcode_marc8_failed").search(content)
        out_parsed = m.read_intact_record(out.read_bytes().decode("utf-8"))
        assert any(f.tag == "880" for f in out_parsed.fields)
        assert out_parsed.leader[9] == "a"  # rest of record still transcoded

    def test_main_falls_back_gracefully_on_transcode_failure(self, tmp_path, monkeypatch):
        pytest.importorskip("pymarc")
        import pymarc.marc8

        def failing_marc8_to_unicode(data, hide_utf8_warnings=False):
            raise UnicodeDecodeError("marc8_to_unicode", data, 0, len(data), "boom")

        monkeypatch.setattr(pymarc.marc8, "marc8_to_unicode", failing_marc8_to_unicode)

        leader = list(_SYNTHETIC_LEADER)
        leader[9] = " "
        parsed = m.ParsedRecord(
            leader="".join(leader),
            entries=[],
            # non-ASCII (\xe5) so this hits the slow path being tested;
            # a control field failing is the one case that still aborts
            # the whole record (see test_control_field_failure_above)
            fields=[
                m.Field_("001", None, None, content="rec5"),
                m.Field_("007", None, None, content="x\xe5" * 20),
                m.Field_("245", "00", [("a", "Titl\xe5.")]),
            ],
        )
        src = tmp_path / "bad_marc8.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([str(src), "-o", str(out), "--log", str(log)])
        assert rc == 0  # must not crash the whole run
        content = _resolve_log(log).read_text(encoding="utf-8")
        assert "=== FLAGGED, NOT CHANGED: transcode_marc8_failed ===" in content
        assert _detail_line_marker("transcode_marc8_failed").search(content)
        results = m.repair_text(m._read_text(str(out)))
        assert results[0].leader[9] == " "  # left declaring MARC-8

    def test_missing_pymarc_fails_the_run_by_default(self, tmp_path, monkeypatch):
        # UTF-8 output is a hard requirement -- silently skipping
        # transcoding because pymarc isn't installed would leave
        # non-conformant output without the user ever choosing that,
        # so this must fail loudly instead of just warning and
        # continuing.
        import builtins

        real_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name == "pymarc.marc8" or name == "pymarc":
                raise ImportError("simulated missing pymarc")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", fake_import)

        leader = list(_SYNTHETIC_LEADER)
        leader[9] = " "
        parsed = m.ParsedRecord(
            leader="".join(leader),
            entries=[],
            fields=[m.Field_("008", None, None, content="x" * 40)],
        )
        src = tmp_path / "marc8.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        rc = m.main([str(src), "-o", str(out)])
        assert rc != 0
        assert not out.exists()

    def test_missing_pymarc_is_fine_with_explicit_no_transcode(self, tmp_path, monkeypatch):
        import builtins

        real_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name == "pymarc.marc8" or name == "pymarc":
                raise ImportError("simulated missing pymarc")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", fake_import)

        leader = list(_SYNTHETIC_LEADER)
        leader[9] = " "
        parsed = m.ParsedRecord(
            leader="".join(leader),
            entries=[],
            fields=[m.Field_("001", None, None, content="rec4"), m.Field_("008", None, None, content="x" * 40)],
        )
        src = tmp_path / "marc8.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        rc = m.main([str(src), "-o", str(out), "--no-transcode-marc8"])
        assert rc == 0
        results = m.repair_text(m._read_text(str(out)))
        assert results[0].leader[9] == " "  # left as MARC-8, explicitly requested


class TestRecordIdentifier:
    def test_prefers_sierra_907a_over_001(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="u476474"),
                m.Field_("907", "  ", [("a", ".b12345678")]),
            ],
        )
        assert m.record_identifier(parsed) == ".b12345678"

    def test_recognizes_sierra_number_without_leading_period(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="u476474"),
                m.Field_("907", "  ", [("a", "b12345678")]),
            ],
        )
        assert m.record_identifier(parsed) == "b12345678"

    def test_uses_001_when_907a_is_not_a_sierra_number(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="u476474"),
                m.Field_("907", "  ", [("a", "some-other-id")]),
            ],
        )
        assert m.record_identifier(parsed) == "u476474"

    def test_uses_001_when_no_907_field(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("001", None, None, content="u476474")],
        )
        assert m.record_identifier(parsed) == "u476474"

    def test_falls_back_to_non_sierra_907a_when_no_001(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("907", "  ", [("a", "some-other-id")])],
        )
        assert m.record_identifier(parsed) == "some-other-id"

    def test_empty_string_when_neither_present(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("245", "00", [("a", "Title.")])],
        )
        assert m.record_identifier(parsed) == ""

    @staticmethod
    def _both(a907):
        return m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="ocn317711891"),
                m.Field_("907", "  ", [("a", a907)]),
            ],
        )

    def test_sierra_uses_907a_whatever_its_shape(self):
        assert m.record_identifier(self._both("1919566"), "sierra") == "1919566"

    def test_sierra_falls_back_to_001_without_907a(self):
        parsed = m.ParsedRecord(
            leader="0" * 24, entries=[],
            fields=[m.Field_("001", None, None, content="u476474")],
        )
        assert m.record_identifier(parsed, "sierra") == "u476474"

    def test_wms_and_other_use_001(self):
        for system in ("wms", "other"):
            assert m.record_identifier(self._both(".b1234567"), system) == "ocn317711891"

    def test_run_wide_source_system_is_used(self):
        m.set_source_system("sierra")
        try:
            assert m.record_identifier(self._both("1919566")) == "1919566"
        finally:
            m.set_source_system(None)
        assert m.record_identifier(self._both("1919566")) == "ocn317711891"


# ---------------------------------------------------------------------------
# strip_missing_required_a -- remove fields lacking a required $a
# ---------------------------------------------------------------------------

class TestStripMissingRequiredA:
    def test_default_tag_list_excludes_505_and_260(self):
        tags = m.load_tag_list(m.DEFAULT_REQUIRED_A_TAGS_FILE)
        assert "505" not in tags
        assert "260" not in tags
        assert "264" not in tags
        assert "650" in tags
        assert "100" in tags

    def test_field_missing_a_with_content_is_removed_and_logged(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("650", " 0", [("z", "United States.")])],
        )
        details = m.strip_missing_required_a(parsed, {"650"})
        assert parsed.fields == []
        assert len(details) == 1
        assert "650" in details[0]
        assert "United States." in details[0]

    def test_field_entirely_empty_is_removed_silently(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("650", "  ", [("a", "")])],
        )
        details = m.strip_missing_required_a(parsed, {"650"})
        assert parsed.fields == []
        assert details == []

    def test_field_with_nonempty_a_is_kept(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("650", " 0", [("a", "Suicide")])],
        )
        details = m.strip_missing_required_a(parsed, {"650"})
        assert len(parsed.fields) == 1
        assert details == []

    def test_tag_not_in_list_is_left_alone_even_without_a(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("505", "0 ", [("t", "Some title --")])],
        )
        details = m.strip_missing_required_a(parsed, {"650"})
        assert len(parsed.fields) == 1
        assert details == []

    def test_field_with_punctuation_only_a_is_removed_and_logged(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("650", " 0", [("a", "--"), ("z", "United States.")])],
        )
        details = m.strip_missing_required_a(parsed, {"650"})
        assert parsed.fields == []
        assert len(details) == 1
        assert "650" in details[0]
        assert "punctuation only" in details[0]

    def test_field_with_only_punctuation_a_and_nothing_else_is_removed_and_logged(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("650", " 0", [("a", ".")])],
        )
        details = m.strip_missing_required_a(parsed, {"650"})
        assert parsed.fields == []
        assert len(details) == 1
        assert "punctuation only" in details[0]

    def test_real_fixture_505_and_260_survive(self):
        text = _read("bad_bib_mandatoryfieldsnashvillestate_bibs_202693_me.mrc")
        results = m.repair_text(text)
        required_a_tags = m.load_tag_list(m.DEFAULT_REQUIRED_A_TAGS_FILE)
        for parsed in results:
            m.strip_missing_required_a(parsed, required_a_tags)
        all_tags = {f.tag for parsed in results for f in parsed.fields}
        # at least one 505/260 existed in the raw fixture and neither tag
        # should have been wiped out entirely by the required-$a pass
        assert "505" in all_tags or "260" in all_tags


# ---------------------------------------------------------------------------
# 010 (LCCN) whitespace-only $a -- strip_whitespace_only_010_a, category
# removed_010_whitespace_a. Narrowed (2026-10-16) after testing all the
# 010 $a/$z combinations against a live FOLIO Data Import run: a
# whitespace-only $a is the only one that actually breaks import, so
# that's the only case this function touches, and it removes just the
# $a subfield -- never the whole field, since a $z (Canceled/Invalid
# LCCN) commonly rides along and still imports fine on its own (real
# shape seen in WTS_source_FOLIO_full.mrc: $a all spaces, $z holding
# the real number).
# ---------------------------------------------------------------------------

class TestStripWhitespaceOnlyIdentifierA:
    """Same trim-then-null failure as 010, on the other identifier tags
    (the real shape: HACC 020 `$a $z9781442424104 $q(eBook)`)."""

    @staticmethod
    def _rec(*fields):
        return m.ParsedRecord(leader="0" * 24, entries=[], fields=list(fields))

    def test_020_blank_a_removed_keeps_z_and_q(self):
        parsed = self._rec(
            m.Field_("020", "  ", [("a", " "), ("z", "9781442424104"), ("q", "(eBook)")]))
        details = m.strip_whitespace_only_identifier_a(parsed)
        assert parsed.fields[0].subfields == [("z", "9781442424104"), ("q", "(eBook)")]
        assert len(details) == 1 and "=020" in details[0]

    def test_only_a_left_drops_the_field(self):
        parsed = self._rec(m.Field_("022", "  ", [("a", "   ")]))
        details = m.strip_whitespace_only_identifier_a(parsed)
        assert parsed.fields == []
        assert "field itself was dropped" in details[0]

    def test_every_identifier_tag_covered(self):
        for tag in ("019", "020", "022", "024", "028", "035", "074"):
            parsed = self._rec(m.Field_(tag, "  ", [("a", " "), ("z", "x")]))
            assert len(m.strip_whitespace_only_identifier_a(parsed)) == 1, tag

    def test_leaves_real_empty_punct_and_other_tags_alone(self):
        parsed = self._rec(
            m.Field_("020", "  ", [("a", "9781481446952")]),
            m.Field_("020", "  ", [("a", ".")]),
            m.Field_("020", "  ", [("a", ""), ("z", "1")]),
            m.Field_("020", "  ", [("z", " ")]),
            m.Field_("245", "10", [("a", " ")]),
        )
        assert m.strip_whitespace_only_identifier_a(parsed) == []
        assert len(parsed.fields) == 5

    def test_switch_off_leaves_field_and_on_removes_it(self, tmp_path):
        parsed = self._rec(
            m.Field_("001", None, None, content="997"),
            m.Field_("008", None, None, content="x" * 40),
            m.Field_("020", "  ", [("a", " "), ("z", "9781442424104")]),
            m.Field_("245", "10", [("a", "T")]),
        )
        parsed.leader = _VALID_LEADER
        src = tmp_path / "bib.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        off = ["--no-remove-identifier-whitespace-a", "--no-remove-whitespace-only-subfields"]
        for flag, expect_a in (([], False), (off, True)):
            out = tmp_path / "out.mrc"
            log = tmp_path / "run.log"
            assert m.main([str(src), "-o", str(out), "--log", str(log), *flag]) == 0
            f020 = next(f for f in m.read_intact_record(
                out.read_bytes().decode("utf-8")).fields if f.tag == "020")
            assert (("a", " ") in f020.subfields) is expect_a
            assert ("z", "9781442424104") in f020.subfields


class TestStrip010WhitespaceOnlyA:
    """Confirmed against a live FOLIO Data Import run (default "Create
    instance and SRS MARC Bib" job profile, FOLIO Sunflower/Trillium
    bugfest): a whitespace-only 010 $a is the ONE 010 $a condition that
    actually breaks import (FOLIO's mapper trims $a before setting
    identifiers.value, so whitespace-only collapses to "" and the
    instance schema rejects the record on "identifiers[0].value must
    not be null"). No $a at all, an empty $a, and a punctuation-only
    (but not whitespace-only) $a were each confirmed to import fine
    as-is, so `strip_whitespace_only_010_a` leaves all three alone."""

    def test_space_only_a_with_z_removes_only_the_a_and_keeps_the_z(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("010", "  ", [("a", "            "), ("z", "   70185211")])],
        )
        details = m.strip_whitespace_only_010_a(parsed)
        assert len(parsed.fields) == 1
        assert parsed.fields[0].subfields == [("z", "   70185211")]
        assert len(details) == 1
        assert "010" in details[0]
        assert "70185211" in details[0]

    def test_space_only_a_alone_drops_the_whole_field(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("010", "  ", [("a", "   ")])],
        )
        details = m.strip_whitespace_only_010_a(parsed)
        assert parsed.fields == []
        assert len(details) == 1

    def test_valid_a_is_kept(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("010", "  ", [("a", "  2007043817")])],
        )
        details = m.strip_whitespace_only_010_a(parsed)
        assert len(parsed.fields) == 1
        assert details == []

    def test_missing_a_with_z_only_is_untouched(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("010", "  ", [("z", "   70185211")])],
        )
        details = m.strip_whitespace_only_010_a(parsed)
        assert parsed.fields[0].subfields == [("z", "   70185211")]
        assert details == []

    def test_empty_a_with_z_is_untouched(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("010", "  ", [("a", ""), ("z", "   70185211")])],
        )
        details = m.strip_whitespace_only_010_a(parsed)
        assert parsed.fields[0].subfields == [("a", ""), ("z", "   70185211")]
        assert details == []

    def test_punctuation_only_a_is_untouched(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("010", "  ", [("a", "."), ("z", "   70185211")])],
        )
        details = m.strip_whitespace_only_010_a(parsed)
        assert parsed.fields[0].subfields == [("a", "."), ("z", "   70185211")]
        assert details == []

    def test_bib_pipeline_logs_under_own_category_unconditionally(self, tmp_path):
        parsed = m.ParsedRecord(
            leader=_VALID_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="997"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("010", "  ", [("a", "            "), ("z", "   70185211")]),
                m.Field_("245", "00", [("a", "Some title.")]),
            ],
        )
        src = tmp_path / "bib.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([str(src), "-o", str(out), "--log", str(log)])
        assert rc == 0
        content = _resolve_log(log).read_text(encoding="utf-8")
        assert "=== INFORMATIONAL: removed_010_whitespace_a ===" in content
        assert "NO DATA LOSS" in content
        assert not _detail_line_marker("removed_010_whitespace_a").search(content)
        out_parsed = m.read_intact_record(out.read_bytes().decode("utf-8"))
        out_010 = next(f for f in out_parsed.fields if f.tag == "010")
        assert out_010.subfields == [("z", "   70185211")]


# ---------------------------------------------------------------------------
# dedupe_010_fields -- collapses a record's multiple 010 (LCCN) fields (or
# a single 010 with more than one $a) down to exactly one. Must run after
# strip_whitespace_only_010_a above and before
# strip_duplicate_non_repeatable_fields (010 is deliberately excluded from
# non_repeatable_tags.txt for exactly this reason -- that generic pass
# would otherwise just keep the first 010 and silently drop every $z/$b on
# the rest).
# ---------------------------------------------------------------------------

class Test010ASortKey:
    """Which of several different values `dedupe_010_fields` keeps as $a:
    a valid LCCN (per https://www.loc.gov/marc/lccn_structure.html) always
    beats anything else; among valid ones, newest year then serial."""

    def _best(self, *values):
        return max(values, key=m._010_a_sort_key)

    def test_valid_lccn_beats_invalid_even_if_invalid_looks_bigger(self):
        assert self._best("AFX34000080", "27021481") == "27021481"
        assert self._best("c2002905579", "27021481") == "27021481"
        assert self._best("5029559rev", "2013008343") == "2013008343"
        assert self._best("w231", "sn85006973") == "sn85006973"

    def test_older_valid_lccn_beats_newer_looking_invalid(self):
        assert self._best("02002135", "2099999999x") == "02002135"

    def test_newer_year_wins_across_structures(self):
        assert self._best("31022135", "02002135") == "31022135"
        assert self._best("99012345", "2013008343") == "2013008343"

    def test_century_rule_for_two_digit_years(self):
        assert m._lccn_year_serial("98002000") == (1898, 2000)
        assert m._lccn_year_serial("98003000") == (1998, 3000)
        assert m._lccn_year_serial("99005999") == (1899, 5999)
        assert m._lccn_year_serial("99006000") == (1999, 6000)
        assert m._lccn_year_serial("00007999") == (1900, 7999)
        assert m._lccn_year_serial("00008000") == (2000, 8000)

    def test_same_year_higher_serial_wins(self):
        assert self._best("2018028463", "2018031265") == "2018031265"

    def test_valid_forms(self):
        for v in (
            "2013008343", "68004897", "n79051955", "sh85035539", "cf2001050268",
            "a55005242", "map56000004", "74025987//r96", "83019980/AC/r932",
            "49034952/L",
        ):
            assert m.is_valid_lccn(v), v
        assert m.is_valid_lccn("  2013008343")

    def test_invalid_forms(self):
        for v in (
            "ic", "w231", "5029559rev", "525159", "AFX34000080",  # not LCCNs
            "A54009040", "85-12345",           # uppercase prefix / hyphen
            "c2002905579", "bl2004118368",     # bib prefix on a 2001+ number
            "1999012345",                      # 4-digit year before 2001
            "zz55005242",                      # prefix not on the LC list
            "13020456//r",                     # revision date with no year
        ):
            assert not m.is_valid_lccn(v), v

    def test_stored_value_keeps_its_suffix(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("010", "  ", [("a", "74025987//r96")]),
                m.Field_("010", "  ", [("a", "ic")]),
            ],
        )
        m.dedupe_010_fields(parsed)
        assert parsed.fields[0].subfields == [("a", "74025987//r96"), ("z", "ic")]


class TestDedupe010Fields:
    def test_single_010_one_a_is_untouched(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("010", "  ", [("a", "2013008343")])],
        )
        assert m.dedupe_010_fields(parsed) == []
        assert len(parsed.fields) == 1

    def test_two_010s_identical_a_merge_no_data_loss(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("010", "  ", [("a", "2013008343")]),
                m.Field_("010", "  ", [("a", "2013008343")]),
            ],
        )
        details = m.dedupe_010_fields(parsed)
        assert len(details) == 1
        assert "NO DATA LOSS" in details[0]
        assert "DROPPED" not in details[0]
        remaining = [f for f in parsed.fields if f.tag == "010"]
        assert len(remaining) == 1
        assert remaining[0].subfields == [("a", "2013008343")]

    def test_two_010s_a_differs_only_by_whitespace_merges_to_stripped_value(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("010", "  ", [("a", "  2013008343")]),
                m.Field_("010", "  ", [("a", "2013008343")]),
            ],
        )
        details = m.dedupe_010_fields(parsed)
        assert len(details) == 1
        assert "NO DATA LOSS" in details[0]
        remaining = [f for f in parsed.fields if f.tag == "010"]
        assert len(remaining) == 1
        assert remaining[0].subfields == [("a", "2013008343")]

    def test_two_a_in_one_field_first_kept_second_dropped(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("010", "  ", [("a", "2018031265"), ("a", "2018031265")]),
            ],
        )
        details = m.dedupe_010_fields(parsed)
        assert len(details) == 1
        assert "NO DATA LOSS" in details[0]
        assert parsed.fields[0].subfields == [("a", "2018031265")]

    def test_same_a_different_z_keeps_a_and_both_z(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("010", "  ", [("a", "2013008343"), ("z", "11111111")]),
                m.Field_("010", "  ", [("a", "2013008343"), ("z", "22222222")]),
            ],
        )
        details = m.dedupe_010_fields(parsed)
        assert len(details) == 1
        assert "NO DATA LOSS" in details[0]
        remaining = [f for f in parsed.fields if f.tag == "010"]
        assert len(remaining) == 1
        assert remaining[0].subfields == [
            ("a", "2013008343"), ("z", "11111111"), ("z", "22222222"),
        ]

    def test_different_a_different_z_second_a_moved_to_z(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("010", "  ", [("a", "2018031265"), ("z", "11111111")]),
                m.Field_("010", "  ", [("a", "2018028463"), ("z", "22222222")]),
            ],
        )
        details = m.dedupe_010_fields(parsed)
        assert len(details) == 1
        assert "DATA LOSS" not in details[0]
        assert "moved $a2018028463 to $z" in details[0]
        remaining = [f for f in parsed.fields if f.tag == "010"]
        assert len(remaining) == 1
        assert remaining[0].subfields == [
            ("a", "2018031265"), ("z", "11111111"), ("z", "22222222"),
            ("z", "2018028463"),
        ]

    def test_different_a_identical_z_second_a_moved_z_deduped(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("010", "  ", [("a", "2018031265"), ("z", "99999999")]),
                m.Field_("010", "  ", [("a", "2018028463"), ("z", "99999999")]),
            ],
        )
        details = m.dedupe_010_fields(parsed)
        assert len(details) == 1
        assert "DATA LOSS" not in details[0]
        remaining = [f for f in parsed.fields if f.tag == "010"]
        assert len(remaining) == 1
        assert remaining[0].subfields == [
            ("a", "2018031265"), ("z", "99999999"), ("z", "2018028463"),
        ]

    def test_a_in_one_z_only_in_other_combines_no_data_loss(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("010", "  ", [("a", "2018031265")]),
                m.Field_("010", "  ", [("z", "99999999")]),
            ],
        )
        details = m.dedupe_010_fields(parsed)
        assert len(details) == 1
        assert "NO DATA LOSS" in details[0]
        remaining = [f for f in parsed.fields if f.tag == "010"]
        assert len(remaining) == 1
        assert remaining[0].subfields == [("a", "2018031265"), ("z", "99999999")]

    def test_b_treated_exactly_like_z(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("010", "  ", [("a", "2018031265"), ("z", "11111111")]),
                m.Field_("010", "  ", [("a", "2018031265"), ("b", "  22222222")]),
            ],
        )
        details = m.dedupe_010_fields(parsed)
        assert len(details) == 1
        assert "NO DATA LOSS" in details[0]
        remaining = [f for f in parsed.fields if f.tag == "010"]
        assert len(remaining) == 1
        assert remaining[0].subfields == [
            ("a", "2018031265"), ("z", "11111111"), ("b", "22222222"),
        ]

    def test_duplicate_z_removed(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("010", "  ", [("a", "2018031265"), ("z", "99999999")]),
                m.Field_("010", "  ", [("a", "2018031265"), ("z", "  99999999")]),
            ],
        )
        details = m.dedupe_010_fields(parsed)
        assert len(details) == 1
        assert "NO DATA LOSS" in details[0]
        remaining = [f for f in parsed.fields if f.tag == "010"]
        assert remaining[0].subfields == [("a", "2018031265"), ("z", "99999999")]

    def test_no_a_anywhere_merges_z_only(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("010", "  ", [("z", "11111111")]),
                m.Field_("010", "  ", [("z", "22222222")]),
            ],
        )
        details = m.dedupe_010_fields(parsed)
        assert len(details) == 1
        assert "NO DATA LOSS" in details[0]
        remaining = [f for f in parsed.fields if f.tag == "010"]
        assert len(remaining) == 1
        assert remaining[0].subfields == [("z", "11111111"), ("z", "22222222")]

    def test_three_way_merge(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("010", "  ", [("a", "2018031265")]),
                m.Field_("010", "  ", [("a", "2018028463"), ("z", "11111111")]),
                m.Field_("010", "  ", [("z", "22222222")]),
            ],
        )
        details = m.dedupe_010_fields(parsed)
        assert len(details) == 1
        assert "DATA LOSS" not in details[0]
        assert "2018028463" in details[0]
        remaining = [f for f in parsed.fields if f.tag == "010"]
        assert len(remaining) == 1
        assert remaining[0].subfields == [
            ("a", "2018031265"), ("z", "11111111"), ("z", "22222222"),
            ("z", "2018028463"),
        ]

    def test_different_a_numerically_larger_second_one_kept(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("010", "  ", [("a", "2013008343")]),
                m.Field_("010", "  ", [("a", "2018031265")]),
            ],
        )
        details = m.dedupe_010_fields(parsed)
        assert len(details) == 1
        assert "DATA LOSS" not in details[0]
        assert "2013008343" in details[0]
        remaining = [f for f in parsed.fields if f.tag == "010"]
        assert remaining[0].subfields == [("a", "2018031265"), ("z", "2013008343")]

    def test_z_matching_surviving_a_is_dropped(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("010", "  ", [("a", "2013008343"), ("z", "2013008343")]),
            ],
        )
        details = m.dedupe_010_fields(parsed)
        assert len(details) == 1
        remaining = [f for f in parsed.fields if f.tag == "010"]
        assert remaining[0].subfields == [("a", "2013008343")]

    def test_z_matching_surviving_a_dropped_across_merged_fields(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("010", "  ", [("a", "2018031265"), ("z", "11111111")]),
                m.Field_("010", "  ", [("a", "2018028463"), ("z", "2018031265")]),
            ],
        )
        details = m.dedupe_010_fields(parsed)
        assert len(details) == 1
        remaining = [f for f in parsed.fields if f.tag == "010"]
        assert remaining[0].subfields == [
            ("a", "2018031265"), ("z", "11111111"), ("z", "2018028463"),
        ]

    def test_b_matching_surviving_a_is_kept(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("010", "  ", [("a", "2013008343"), ("b", "2013008343")]),
            ],
        )
        details = m.dedupe_010_fields(parsed)
        assert details == []
        remaining = [f for f in parsed.fields if f.tag == "010"]
        assert remaining[0].subfields == [("a", "2013008343"), ("b", "2013008343")]

    def test_merged_field_takes_place_of_first_010(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("245", "00", [("a", "Title.")]),
                m.Field_("010", "  ", [("a", "2013008343")]),
                m.Field_("040", "  ", [("a", "DLC")]),
                m.Field_("010", "  ", [("a", "2013008343")]),
            ],
        )
        m.dedupe_010_fields(parsed)
        tags = [f.tag for f in parsed.fields]
        assert tags == ["245", "010", "040"]

    def test_bib_pipeline_logs_under_own_category_and_runs_before_generic_dedup(
        self, tmp_path,
    ):
        parsed = m.ParsedRecord(
            leader=_VALID_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="997"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("010", "  ", [("a", "2018031265"), ("z", "11111111")]),
                m.Field_("010", "  ", [("a", "2018028463"), ("z", "22222222")]),
                m.Field_("245", "00", [("a", "Some title.")]),
            ],
        )
        src = tmp_path / "bib.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([str(src), "-o", str(out), "--log", str(log)])
        assert rc == 0
        content = _resolve_log(log).read_text(encoding="utf-8")
        assert "=== INFORMATIONAL: deduped_010_lccn ===" in content
        out_parsed = m.read_intact_record(out.read_bytes().decode("utf-8"))
        out_010s = [f for f in out_parsed.fields if f.tag == "010"]
        assert len(out_010s) == 1
        assert out_010s[0].subfields == [
            ("a", "2018031265"), ("z", "11111111"), ("z", "22222222"),
            ("z", "2018028463"),
        ]


# ---------------------------------------------------------------------------
# 880 (Alternate Graphic Representation) with no $6 -- flag_880_missing_6,
# category flagged_880_missing_6. $6 is the only required subfield; $a is not.
# ---------------------------------------------------------------------------

def _rec880(*fields):
    return m.ParsedRecord(leader="0" * 24, entries=[], fields=list(fields))


class TestStrip880Missing6:
    def test_no_6_is_flagged_and_kept(self):
        parsed = _rec880(m.Field_("880", "0 ", [("a", "Αἰσχύλος.")]))
        details = m.flag_880_missing_6(parsed)
        assert len(parsed.fields) == 1
        assert len(details) == 1
        assert "880" in details[0]
        assert "missing required $6" in details[0]

    def test_empty_or_whitespace_6_counts_as_missing(self):
        parsed = _rec880(
            m.Field_("880", "0 ", [("6", "  "), ("a", "x")]),
            m.Field_("880", "0 ", [("6", ""), ("a", "y")]),
        )
        assert len(m.flag_880_missing_6(parsed)) == 2
        assert len(parsed.fields) == 2

    def test_6_without_a_is_kept(self):
        parsed = _rec880(m.Field_("880", "0 ", [("6", "100-01/(S")]))
        assert m.flag_880_missing_6(parsed) == []
        assert len(parsed.fields) == 1

    def test_6_with_blank_a_is_kept(self):
        parsed = _rec880(m.Field_("880", "0 ", [("6", "100-01/(S"), ("a", "      ")]))
        assert m.flag_880_missing_6(parsed) == []
        assert len(parsed.fields) == 1

    def test_entirely_empty_880_not_reported(self):
        parsed = _rec880(m.Field_("880", "  ", [("a", "")]))
        assert m.flag_880_missing_6(parsed) == []

    def test_other_tags_untouched(self):
        parsed = _rec880(m.Field_("245", "00", [("b", "no a, no 6")]))
        assert m.flag_880_missing_6(parsed) == []
        assert len(parsed.fields) == 1

    def _run(self, tmp_path, extra_args=()):
        parsed = m.ParsedRecord(
            leader=_VALID_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="997"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("880", "0 ", [("a", "orphan vernacular")]),
                m.Field_("880", "0 ", [("6", "245-00/(S")]),
                m.Field_("245", "00", [("a", "Some title.")]),
            ],
        )
        src = tmp_path / "bib.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([str(src), "-o", str(out), "--log", str(log), *extra_args])
        assert rc == 0
        content = _resolve_log(log).read_text(encoding="utf-8")
        return content, m.read_intact_record(out.read_bytes().decode("utf-8"))

    def test_bib_pipeline_logs_under_own_category(self, tmp_path):
        content, out_parsed = self._run(tmp_path)
        assert "=== FLAGGED, NOT CHANGED: flagged_880_missing_6 ===" in content
        assert _detail_line_marker("flagged_880_missing_6").search(content)
        assert "orphan vernacular" in content
        assert len([f for f in out_parsed.fields if f.tag == "880"]) == 2

    def test_switch_off_does_not_flag(self, tmp_path):
        content, out_parsed = self._run(tmp_path, ["--no-check-880-missing-6"])
        assert "=== FLAGGED, NOT CHANGED: flagged_880_missing_6 ===" not in content
        assert not _detail_line_marker("flagged_880_missing_6").search(content)
        assert len([f for f in out_parsed.fields if f.tag == "880"]) == 2


# ---------------------------------------------------------------------------
# strip_null_identifiers -- empty subfield removal, main()'s bib pipeline
# ---------------------------------------------------------------------------

class TestStripNullIdentifiersBibPipeline:
    def _record_with_empty_035_a(self):
        return m.ParsedRecord(
            leader=_VALID_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="997"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("035", "  ", [("a", ""), ("0", "COLOFB  1492")]),
                m.Field_("245", "00", [("a", "Some title.")]),
            ],
        )

    def test_removed_but_not_logged_by_default(self, tmp_path):
        src = tmp_path / "bib.mrc"
        src.write_bytes(m.assemble_marc(self._record_with_empty_035_a()))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([str(src), "-o", str(out), "--log", str(log)])
        assert rc == 0
        content = _resolve_log(log).read_text(encoding="utf-8")
        assert "=== INFORMATIONAL: removed_null_identifier ===" in content
        assert not _detail_line_marker("removed_null_identifier").search(content)
        parsed = m.read_intact_record(out.read_bytes().decode("utf-8"))
        f035 = next(f for f in parsed.fields if f.tag == "035")
        assert not any(code == "a" for code, _ in f035.subfields)
        assert ("0", "COLOFB  1492") in f035.subfields

    def test_stays_summary_only_even_with_log_full(self, tmp_path):
        # removed_null_identifier is INFORMATIONAL -- never listed in
        # full, not even via --log-full.
        src = tmp_path / "bib.mrc"
        src.write_bytes(m.assemble_marc(self._record_with_empty_035_a()))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([
            str(src), "-o", str(out), "--log", str(log),
            "--log-full", "removed_null_identifier",
        ])
        assert rc == 0
        content = _resolve_log(log).read_text(encoding="utf-8")
        assert not _detail_line_marker("removed_null_identifier").search(content)
        assert "=== INFORMATIONAL: removed_null_identifier ===" in content


# ---------------------------------------------------------------------------
# find_suspicious_fields -- doubled-URL heuristic
# ---------------------------------------------------------------------------

class TestFindSuspiciousFields:
    def test_flags_literally_doubled_proxy_prefix(self):
        parsed = m.ParsedRecord(
            leader=_VALID_LEADER,
            entries=[],
            fields=[
                m.Field_("008", None, None, content="x" * 40),
                m.Field_(
                    "856",
                    "4 ",
                    [(
                        "u",
                        "https://ezproxy.example.edu/login?url="
                        "https://ezproxy.example.edu/login?url="
                        "http://vendor.example.com/book/123",
                    )],
                ),
            ],
        )
        warnings = m.find_suspicious_fields(parsed)
        assert len(warnings) == 1

    def test_does_not_flag_normal_single_hop_proxy_url(self):
        parsed = m.ParsedRecord(
            leader=_VALID_LEADER,
            entries=[],
            fields=[
                m.Field_("008", None, None, content="x" * 40),
                m.Field_(
                    "856",
                    "4 ",
                    [(
                        "u",
                        "https://ezproxy.example.edu/login?url="
                        "http://vendor.example.com/book/123",
                    )],
                ),
            ],
        )
        assert m.find_suspicious_fields(parsed) == []

    def test_flags_unfixed_non_numeric_tag(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("24A", "00", [("a", "Odd tag")]),
            ],
        )
        warnings = m.find_suspicious_fields(parsed)
        assert any(
            cat == "unfixed_non_numeric_tag" and "24A" in detail for cat, detail in warnings
        )


class TestFixInvalidLeaderBytes:
    def _record(self, leader):
        return m.ParsedRecord(
            leader=leader,
            entries=[],
            fields=[m.Field_("008", None, None, content="x" * 40)],
        )

    def test_valid_leader_is_untouched(self):
        parsed = self._record(_VALID_LEADER)
        details = m.fix_invalid_leader_bytes(parsed)
        assert details == []
        assert parsed.leader == _VALID_LEADER

    def test_defaults_invalid_record_status_to_c(self):
        leader = _VALID_LEADER[:5] + "0" + _VALID_LEADER[6:]
        parsed = self._record(leader)
        details = m.fix_invalid_leader_bytes(parsed)
        assert len(details) == 1
        assert parsed.leader[5] == "c"

    def test_defaults_invalid_type_of_record_to_a(self):
        leader = _VALID_LEADER[:6] + "9" + _VALID_LEADER[7:]
        parsed = self._record(leader)
        details = m.fix_invalid_leader_bytes(parsed)
        assert len(details) == 1
        assert parsed.leader[6] == "a"

    def test_defaults_invalid_type_of_control_to_blank(self):
        leader = _VALID_LEADER[:8] + "9" + _VALID_LEADER[9:]
        parsed = self._record(leader)
        details = m.fix_invalid_leader_bytes(parsed)
        assert len(details) == 1
        assert parsed.leader[8] == " "

    def test_defaults_invalid_encoding_level_to_blank(self):
        leader = _VALID_LEADER[:17] + "6" + _VALID_LEADER[18:]
        parsed = self._record(leader)
        details = m.fix_invalid_leader_bytes(parsed)
        assert len(details) == 1
        assert parsed.leader[17] == " "

    def test_multiple_invalid_bytes_all_fixed_and_logged(self):
        leader = (
            _VALID_LEADER[:5] + "0" + _VALID_LEADER[6:8] + "9" + _VALID_LEADER[9:17]
            + "6" + _VALID_LEADER[18:]
        )
        parsed = self._record(leader)
        details = m.fix_invalid_leader_bytes(parsed)
        assert len(details) == 3
        assert parsed.leader[5] == "c"
        assert parsed.leader[8] == " "
        assert parsed.leader[17] == " "

    def test_no_fix_invalid_leader_bytes_flag_skips_it(self, tmp_path):
        leader = _VALID_LEADER[:5] + "0" + _VALID_LEADER[6:]
        parsed = m.ParsedRecord(
            leader=leader,
            entries=[],
            fields=[m.Field_("001", None, None, content="rec3"), m.Field_("008", None, None, content="x" * 40)],
        )
        src = tmp_path / "badleader.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([
            str(src), "-o", str(out), "--no-fix-invalid-leader-bytes", "--log", str(log),
        ])
        assert rc == 0
        results = m.repair_text(m._read_text(str(out)))
        assert results[0].leader[5] == "0"


class TestCheckDeletedRecords:
    """LDR/05 = 'd': counted and reported (INFORMATIONAL), never changed."""

    @staticmethod
    def _rec(rec_id, status):
        leader = _VALID_LEADER[:5] + status + _VALID_LEADER[6:]
        return m.assemble_marc(m.ParsedRecord(
            leader=leader, entries=[],
            fields=[m.Field_("001", None, None, content=rec_id),
                    m.Field_("008", None, None, content="x" * 40)],
        ))

    def test_detects_only_status_d(self):
        for status, expected in (("d", 1), ("c", 0), ("n", 0), ("p", 0), ("a", 0)):
            parsed = m.ParsedRecord(
                leader=_VALID_LEADER[:5] + status + _VALID_LEADER[6:], entries=[], fields=[])
            assert len(m.find_deleted_record(parsed)) == expected, status

    def test_logged_as_informational_count_and_record_unchanged(self, tmp_path):
        src = tmp_path / "in.mrc"
        src.write_bytes(self._rec("r1", "d") + self._rec("r2", "c") + self._rec("r3", "d"))
        out, log = tmp_path / "out.mrc", tmp_path / "run.log"
        assert m.main([str(src), "-o", str(out), "--no-profile", "--log", str(log)]) == 0
        content = _resolve_log(log).read_text(encoding="utf-8")
        assert "=== INFORMATIONAL: deleted_record" in content
        assert "=== 2 record(s) ===" in content
        assert "Should they be removed before processing?" in content
        results = m.repair_text(m._read_text(str(out)))
        assert [r.leader[5] for r in results] == ["d", "c", "d"]

    def test_remove_deleted_records_copies_then_removes(self, tmp_path):
        src = tmp_path / "in.mrc"
        src.write_bytes(self._rec("r1", "d") + self._rec("r2", "c") + self._rec("r3", "d"))
        out, log = tmp_path / "out.mrc", tmp_path / "run.log"
        assert m.main([str(src), "-o", str(out), "--no-profile", "--source-system", "other",
                       "--remove-deleted-records", "--log", str(log)]) == 0
        kept = m.repair_text(m._read_text(str(out)))
        assert [r.leader[5] for r in kept] == ["c"]
        deleted = m.repair_text(m._read_text(str(tmp_path / "out_deleted.mrc")))
        assert [r.leader[5] for r in deleted] == ["d", "d"]
        content = _resolve_log(log).read_text(encoding="utf-8")
        assert "=== INFORMATIONAL: deleted_record" in content
        assert "=== 2 record(s) - all REMOVED from the repaired file" in content
        assert "Repaired filename: out.mrc (1 record)" in content
        assert "Deleted-records filename: out_deleted.mrc (2 records)" in content
        rows = next(tmp_path.glob("in_2*Z")).joinpath("out_deleted_list.txt").read_text(encoding="utf-8").splitlines()
        assert rows[0] == "record\t001\t245"
        assert [r.split("\t")[1] for r in rows[1:]] == ["r1", "r3"]

    def test_deleted_records_kept_without_switch(self, tmp_path):
        src = tmp_path / "in.mrc"
        src.write_bytes(self._rec("r1", "d"))
        out, log = tmp_path / "out.mrc", tmp_path / "run.log"
        assert m.main([str(src), "-o", str(out), "--no-profile", "--log", str(log)]) == 0
        assert not (tmp_path / "out_deleted.mrc").exists()

    def test_prompt_answer_yes_turns_removal_on(self, monkeypatch):
        import argparse
        monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
        monkeypatch.setattr("builtins.input", lambda _prompt="": "y")
        args = argparse.Namespace(remove_deleted_records=None)
        m.resolve_remove_deleted_records(args)
        assert args.remove_deleted_records is True

    def test_no_prompt_when_given_on_command_line(self, monkeypatch):
        import argparse

        def boom(_prompt=""):
            raise AssertionError("should not ask")
        monkeypatch.setattr("builtins.input", boom)
        args = argparse.Namespace(remove_deleted_records=False)
        m.resolve_remove_deleted_records(args)
        assert args.remove_deleted_records is False

    def test_no_check_deleted_records_switch(self, tmp_path):
        src = tmp_path / "in.mrc"
        src.write_bytes(self._rec("r1", "d"))
        out, log = tmp_path / "out.mrc", tmp_path / "run.log"
        assert m.main([str(src), "-o", str(out), "--no-profile",
                       "--no-check-deleted-records", "--log", str(log)]) == 0
        content = _resolve_log(log).read_text(encoding="utf-8")
        # a switched-off check gets no section, only a mention in the "switched off" list
        assert "=== INFORMATIONAL: deleted_record" not in content
        assert "switched off" in content


# ---------------------------------------------------------------------------
# strip_invalid_subfield_codes -- remove unusable subfield codes
# ---------------------------------------------------------------------------

class TestFixMisplacedSubfieldCodes:
    def test_recovers_letter_code_with_stray_space(self):
        # Raw bytes "\x1f c2000." parse as code=" ", data="c2000." --
        # real production defect: the actual intended subfield is $c
        # "c2000." (a common AACR2-era copyright-date convention) with
        # one extra space accidentally inserted before its code.
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("260", "  ", [("a", "New York :"), (" ", "c2000.")])],
        )
        details = m.fix_misplaced_subfield_codes(parsed)
        assert len(details) == 1
        assert parsed.fields[0].subfields == [("a", "New York :"), ("c", "2000.")]

    def test_recovers_digit_code_with_stray_space(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("035", "  ", [(" ", "2 21")])],
        )
        details = m.fix_misplaced_subfield_codes(parsed)
        assert len(details) == 1
        assert parsed.fields[0].subfields == [("2", " 21")]

    def test_leaves_valid_codes_untouched(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("650", " 0", [("a", "Subject"), ("2", "local")])],
        )
        details = m.fix_misplaced_subfield_codes(parsed)
        assert details == []
        assert parsed.fields[0].subfields == [("a", "Subject"), ("2", "local")]

    def test_leaves_unrecoverable_space_code_alone(self):
        # Code is a space, but the very next character isn't a valid
        # code either -- nothing safe to recover here, so this is left
        # for strip_invalid_subfield_codes to remove instead.
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("500", "  ", [(" ", " still no valid code")])],
        )
        details = m.fix_misplaced_subfield_codes(parsed)
        assert details == []
        assert parsed.fields[0].subfields == [(" ", " still no valid code")]

    def test_leaves_empty_data_after_space_alone(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("500", "  ", [(" ", "")])],
        )
        details = m.fix_misplaced_subfield_codes(parsed)
        assert details == []
        assert parsed.fields[0].subfields == [(" ", "")]

    def test_control_fields_are_left_alone(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("001", None, None, content="abc123")],
        )
        details = m.fix_misplaced_subfield_codes(parsed)
        assert details == []
        assert parsed.fields[0].content == "abc123"

    def test_runs_before_strip_invalid_subfield_codes_in_the_cli(self, tmp_path):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER, entries=[],
            fields=[
                m.Field_("001", None, None, content="misplacedtest"),
                m.Field_("245", "00", [("a", "Title.")]),
                m.Field_("260", "  ", [
                    ("a", "New York :"), ("b", "Wiley,"), (" ", "c2000."),
                ]),
            ],
        )
        src = tmp_path / "in.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([
            str(src), "-o", str(out), "--log", str(log),
            "--log-full", "fixed_misplaced_subfield_code",
        ])
        assert rc == 0
        content = _resolve_log(log).read_text(encoding="utf-8")
        # fixed_misplaced_subfield_code is INFORMATIONAL -- never listed
        # in full, not even via --log-full.
        assert not _detail_line_marker("fixed_misplaced_subfield_code").search(content)
        assert "=== INFORMATIONAL: fixed_misplaced_subfield_code ===" in content
        assert not _detail_line_marker("removed_invalid_subfield").search(content)
        parsed_out = m.read_intact_record(m._read_text(str(out)))
        f260 = next(f for f in parsed_out.fields if f.tag == "260")
        assert ("c", "2000.") in f260.subfields

    def test_fix_still_applies_but_not_logged_by_default(self, tmp_path):
        # Not FIXED/REQUIRES ATTENTION anymore -- this doesn't need a
        # human's attention (nothing is discarded or guessed), so by
        # default it's not even in the log, even though the fix itself
        # always runs.
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER, entries=[],
            fields=[
                m.Field_("001", None, None, content="misplacedtest"),
                m.Field_("245", "00", [("a", "Title.")]),
                m.Field_("260", "  ", [
                    ("a", "New York :"), ("b", "Wiley,"), (" ", "c2000."),
                ]),
            ],
        )
        src = tmp_path / "in.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([str(src), "-o", str(out), "--log", str(log)])
        assert rc == 0
        content = _resolve_log(log).read_text(encoding="utf-8")
        assert not _detail_line_marker("fixed_misplaced_subfield_code").search(content)
        parsed_out = m.read_intact_record(m._read_text(str(out)))
        f260 = next(f for f in parsed_out.fields if f.tag == "260")
        assert ("c", "2000.") in f260.subfields

    def test_disabled_via_flag_falls_back_to_removal(self, tmp_path):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER, entries=[],
            fields=[
                m.Field_("001", None, None, content="misplacedtest"),
                m.Field_("245", "00", [("a", "Title.")]),
                m.Field_("260", "  ", [
                    ("a", "New York :"), ("b", "Wiley,"), (" ", "c2000."),
                ]),
            ],
        )
        src = tmp_path / "in.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([
            str(src), "-o", str(out), "--log", str(log),
            "--no-fix-misplaced-subfield-codes",
        ])
        assert rc == 0
        content = _resolve_log(log).read_text(encoding="utf-8")
        assert "fixed_misplaced_subfield_code" not in content.split("\n\n", 1)[1]
        assert "removed_invalid_subfield" in content
        parsed_out = m.read_intact_record(m._read_text(str(out)))
        f260 = next(f for f in parsed_out.fields if f.tag == "260")
        assert all(code != "c" for code, _ in f260.subfields)


# ---------------------------------------------------------------------------
# strip_invalid_subfield_codes -- remove subfields with genuinely
# unrecoverable codes (see fix_misplaced_subfield_codes above for the one
# recoverable shape)
# ---------------------------------------------------------------------------

class TestStripInvalidSubfieldCodes:
    def test_removes_bad_subfield_keeps_good_ones(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("245", "00", [("A", "Bad"), ("a", "Good title.")])],
        )
        log_lines = m.strip_invalid_subfield_codes(parsed)
        assert len(log_lines) == 1
        assert len(parsed.fields) == 1
        assert parsed.fields[0].subfields == [("a", "Good title.")]

    def test_drops_field_with_no_valid_subfields_left(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("650", " 0", [("Z", "All invalid")])],
        )
        log_lines = m.strip_invalid_subfield_codes(parsed)
        assert len(log_lines) == 1
        assert parsed.fields == []

    def test_control_fields_are_left_alone(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("001", None, None, content="abc123")],
        )
        log_lines = m.strip_invalid_subfield_codes(parsed)
        assert log_lines == []
        assert parsed.fields[0].content == "abc123"

    def test_valid_codes_are_untouched(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("650", " 0", [("a", "Subject"), ("2", "local")])],
        )
        log_lines = m.strip_invalid_subfield_codes(parsed)
        assert log_lines == []
        assert parsed.fields[0].subfields == [("a", "Subject"), ("2", "local")]


# ---------------------------------------------------------------------------
# strip_empty_fields -- remove fields with no non-empty subfields, any tag
# ---------------------------------------------------------------------------

class TestStripEmptyFields:
    def test_removes_field_with_only_empty_subfield(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("020", "  ", [("a", "")]),
                m.Field_("245", "00", [("a", "Title.")]),
            ],
        )
        m.strip_empty_fields(parsed)
        assert [f.tag for f in parsed.fields] == ["245"]

    def test_keeps_field_with_any_non_empty_subfield(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("020", "  ", [("a", ""), ("z", "cancelled")])],
        )
        m.strip_empty_fields(parsed)
        assert len(parsed.fields) == 1

    def test_control_fields_are_left_alone(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("008", None, None, content="")],
        )
        m.strip_empty_fields(parsed)
        assert len(parsed.fields) == 1

    def test_not_scoped_to_required_a_tags(self):
        # 020 isn't in required_a_tags.txt, so strip_missing_required_a
        # would leave this alone -- strip_empty_fields still removes it
        # since it holds no data under any tag.
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("020", "  ", [("a", "")])],
        )
        m.strip_empty_fields(parsed)
        assert parsed.fields == []


# ---------------------------------------------------------------------------
# assemble_marc -- oversized-record guard
# ---------------------------------------------------------------------------

class TestLeaderEntryMapCorrection:
    def test_corrupted_entry_map_is_forced_back_to_4500(self):
        # Real defect seen in production data: leader bytes 20-23 (always
        # the fixed constant "4500" in MARC21) get corrupted to something
        # like "45x0". Parsing doesn't depend on it (Mode 1 uses real
        # delimiters, not this byte), but writing must not copy the
        # corruption through uncorrected.
        leader = list(_SYNTHETIC_LEADER)
        leader[20:24] = list("45x0")
        parsed = m.ParsedRecord(
            leader="".join(leader),
            entries=[],
            fields=[m.Field_("001", None, None, content="abc123")],
        )
        raw = m.assemble_marc(parsed)
        assert raw[20:24] == b"4500"

    def test_correct_entry_map_is_left_alone(self):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[m.Field_("001", None, None, content="abc123")],
        )
        raw = m.assemble_marc(parsed)
        assert raw[20:24] == b"4500"

    def test_real_fixture_entry_map_is_corrected_in_output(self):
        text = _read("bad_length_bib_nashvillestate_bibs_202693_me.mrc")
        parsed = m.repair_text(text)[0]
        raw = m.assemble_marc(parsed)
        assert raw[20:24] == b"4500"

    def _corrupted_entry_map_bytes(self):
        # assemble_marc always force-corrects bytes 20-23 itself, so
        # building the test's *input* file with it would immediately
        # "fix" the very corruption being injected -- splice it into
        # the raw bytes afterward instead, bypassing that correction.
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[m.Field_("001", None, None, content="rec2"), m.Field_("008", None, None, content="x" * 40)],
        )
        raw = bytearray(m.assemble_marc(parsed))
        raw[20:24] = b"45x0"
        return bytes(raw)

    def test_stays_summary_only_even_with_log_full(self, tmp_path):
        # leader_entry_map_fixed is INFORMATIONAL -- never listed in
        # full, not even via --log-full.
        src = tmp_path / "badmap.mrc"
        src.write_bytes(self._corrupted_entry_map_bytes())
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([
            str(src), "-o", str(out), "--log-full", "leader_entry_map_fixed",
            "--log", str(log),
        ])
        assert rc == 0
        content = _resolve_log(log).read_text(encoding="utf-8")
        assert not _detail_line_marker("leader_entry_map_fixed").search(content)
        assert "=== INFORMATIONAL: leader_entry_map_fixed ===" in content

    def _corrupted_entry_map_bytes_invalid_utf8(self):
        # Same idea as `_corrupted_entry_map_bytes`, but the corrupted byte
        # (0x92) isn't valid UTF-8 anywhere in the sequence -- unlike "45x0",
        # which is still plain ASCII. Real production data has been seen
        # with exactly this: the file as a whole is genuine UTF-8, but one
        # byte inside the leader's fixed "4500" constant is corrupted.
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[m.Field_("001", None, None, content="rec1"), m.Field_("008", None, None, content="x" * 40)],
        )
        raw = bytearray(m.assemble_marc(parsed))
        raw[20:24] = b"45\x920"
        return bytes(raw)

    def test_invalid_utf8_byte_in_entry_map_does_not_crash_the_stream(self, tmp_path, monkeypatch):
        # Regression test: `iter_repair_stream`'s UTF-8 decoder used to be
        # strict, so this byte raised UnicodeDecodeError and killed the
        # whole run before the leader-repair logic above ever got a chance
        # to run -- even though the file as a whole is meant to be read as
        # UTF-8. `detect_encoding` only probes the first 4MB, so in the real
        # production file this crash came from, the file-wide guess came
        # back "utf-8" despite one bad byte tens of MB in; a tiny test file
        # would instead get correctly probed in full and fall back to
        # latin-1 on its own, sidestepping the bug entirely -- so
        # `detect_encoding` is forced to "utf-8" here to isolate exactly
        # what's actually being regression-tested: the streaming decoder
        # itself, not the probe heuristic. A tiny chunk_size forces the bad
        # byte into a chunk of its own, exercising the decoder the same way
        # a real 32MB chunk boundary did in production.
        monkeypatch.setattr(marc_repair_core, "detect_encoding", lambda path: "utf-8")
        monkeypatch.setattr(marc_repair_cli, "detect_encoding", lambda path: "utf-8")
        src = tmp_path / "badmap_invalid_utf8.mrc"
        src.write_bytes(self._corrupted_entry_map_bytes_invalid_utf8())
        records = list(m.iter_repair_stream(str(src), chunk_size=5))
        assert len(records) == 1
        parsed, _ = records[0]
        assert m.assemble_marc(parsed)[20:24] == b"4500"

    def test_invalid_utf8_byte_in_entry_map_fixed_via_cli(self, tmp_path, monkeypatch):
        monkeypatch.setattr(marc_repair_core, "detect_encoding", lambda path: "utf-8")
        monkeypatch.setattr(marc_repair_cli, "detect_encoding", lambda path: "utf-8")
        src = tmp_path / "badmap_invalid_utf8.mrc"
        src.write_bytes(self._corrupted_entry_map_bytes_invalid_utf8())
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([str(src), "-o", str(out), "--log", str(log)])
        assert rc == 0
        assert out.read_bytes()[20:24] == b"4500"


# ---------------------------------------------------------------------------
# reattach_orphaned_trailing_fields -- a trailing field physically present
# in the file but missing its own directory entry (so excluded from its
# record's own declared length), always shaped like a personal name
# heading -- a real defect found in a University of Bahamas bib export.
# ---------------------------------------------------------------------------

class TestTryParseOrphanedField:
    def test_valid_single_field_parses(self):
        result = m._try_parse_orphaned_field("1 \x1faQuinn, Frances,\x1fd1963-\x1e")
        assert result == ("1 ", [("a", "Quinn, Frances,"), ("d", "1963-")])

    def test_valid_single_field_with_trailing_recterm(self):
        result = m._try_parse_orphaned_field("1 \x1faQuinn, Frances,\x1fd1963-\x1e\x1d")
        assert result == ("1 ", [("a", "Quinn, Frances,"), ("d", "1963-")])

    def test_multi_field_chunk_rejected(self):
        chunk = "1 \x1faOne\x1e1 \x1faTwo\x1e"
        assert m._try_parse_orphaned_field(chunk) is None

    def test_no_field_terminator_rejected(self):
        assert m._try_parse_orphaned_field("1 \x1faNo terminator") is None

    def test_data_before_first_subfield_rejected(self):
        assert m._try_parse_orphaned_field("1 garbage\x1faReal\x1e") is None

    def test_no_subfields_rejected(self):
        assert m._try_parse_orphaned_field("1 \x1e") is None

    def test_too_short_rejected(self):
        assert m._try_parse_orphaned_field("1\x1e") is None


class TestReattachOrphanedTrailingFields:
    def _resolved(self):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER, entries=[],
            fields=[m.Field_("245", "00", [("a", "Title.")])],
        )
        return parsed, m.assemble_marc(parsed).decode("utf-8")

    def _orphan_chunk(self, indicators, subfields):
        text = indicators + "".join(f"\x1f{c}{d}" for c, d in subfields) + m.FIELDTERM
        placeholder = m.ParsedRecord(leader="?" * 24, entries=[])
        placeholder.unresolved.append((
            0, m.DirEntry("???", len(text), 0), text[:200],
            m.RepairError("no consistent directory found for this record at all"),
        ))
        return placeholder, text + m.RECTERM

    def test_merges_personal_name_shaped_orphan_into_preceding_record(self):
        prev = self._resolved()
        orphan = self._orphan_chunk("1 ", [("a", "Quinn, Frances,"), ("d", "1963-")])
        results = list(m.reattach_orphaned_trailing_fields(iter([prev, orphan])))
        assert len(results) == 1
        parsed, text = results[0]
        assert not parsed.unresolved
        assert parsed.fields[-1].tag == "700"
        assert parsed.fields[-1].subfields == [("a", "Quinn, Frances,"), ("d", "1963-")]
        assert parsed.reattached_orphaned_fields
        assert text == prev[1] + orphan[1]

    def test_does_not_merge_when_preceding_record_is_itself_unresolved(self):
        orphan1 = self._orphan_chunk("1 ", [("a", "no home record")])
        orphan2 = self._orphan_chunk("1 ", [("a", "Quinn, Frances,"), ("d", "1963-")])
        results = list(m.reattach_orphaned_trailing_fields(iter([orphan1, orphan2])))
        assert len(results) == 2
        assert results[0][0].unresolved
        assert results[1][0].unresolved

    def test_does_not_merge_subfield_codes_outside_personal_name_whitelist(self):
        prev = self._resolved()
        # $u (URL) isn't a personal-name-heading code -- too ambiguous to
        # safely guess tag 700 for.
        orphan = self._orphan_chunk("4 ", [("u", "http://example.com/resource")])
        results = list(m.reattach_orphaned_trailing_fields(iter([prev, orphan])))
        assert len(results) == 2
        assert results[1][0].unresolved

    def test_does_not_merge_without_dollar_a(self):
        prev = self._resolved()
        orphan = self._orphan_chunk("1 ", [("d", "1963-")])  # no $a at all
        results = list(m.reattach_orphaned_trailing_fields(iter([prev, orphan])))
        assert len(results) == 2
        assert results[1][0].unresolved

    def test_does_not_merge_multi_field_chunks(self):
        prev = self._resolved()
        text = "1 \x1faOne\x1e1 \x1faTwo\x1e"
        placeholder = m.ParsedRecord(leader="?" * 24, entries=[])
        placeholder.unresolved.append((
            0, m.DirEntry("???", len(text), 0), text[:200],
            m.RepairError("no consistent directory found for this record at all"),
        ))
        results = list(
            m.reattach_orphaned_trailing_fields(iter([prev, (placeholder, text + m.RECTERM)]))
        )
        assert len(results) == 2

    def test_unresolved_chunk_at_start_of_stream_passes_through(self):
        orphan = self._orphan_chunk("1 ", [("a", "Quinn, Frances,"), ("d", "1963-")])
        results = list(m.reattach_orphaned_trailing_fields(iter([orphan])))
        assert len(results) == 1
        assert results[0][0].unresolved

    def test_passthrough_when_wrapping_empty_stream(self):
        assert list(m.reattach_orphaned_trailing_fields(iter([]))) == []


class TestReattachOrphanedFieldsCLI:
    def _record_with_orphaned_trailing_field(self) -> bytes:
        """Build a record via assemble_marc (self-consistent leader,
        directory, and declared length), then splice one extra field's
        real bytes in directly before the trailing record terminator --
        bypassing assemble_marc so the directory/length never account
        for it. This is exactly the real-world shape found in
        production: internally self-consistent leader/directory, but a
        genuine trailing field's bytes still physically in the file,
        unaccounted for by either."""
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER, entries=[],
            fields=[
                m.Field_("001", None, None, content="orphantest"),
                m.Field_("245", "00", [("a", "Title.")]),
            ],
        )
        raw = bytearray(m.assemble_marc(parsed))
        assert raw[-1:] == b"\x1d"
        orphan = m.Field_(
            "700", "1 ", [("a", "Quinn, Frances,"), ("d", "1963-")]
        ).delimited().encode("utf-8")
        return bytes(raw[:-1]) + orphan + b"\x1d"

    def test_reattached_by_default_and_logged(self, tmp_path):
        src = tmp_path / "orphan.mrc"
        src.write_bytes(self._record_with_orphaned_trailing_field())
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([str(src), "-o", str(out), "--log", str(log)])
        assert rc == 0
        assert m.count_records(str(out)) == 1
        content = _resolve_log(log).read_text(encoding="utf-8")
        assert _detail_line_marker("reattached_orphaned_field").search(content)
        assert "=== NEEDS REVIEW: reattached_orphaned_field ===" in content
        parsed = m.read_intact_record(m._read_text(str(out)))
        assert parsed.fields[-1].tag == "700"
        assert parsed.fields[-1].subfields == [("a", "Quinn, Frances,"), ("d", "1963-")]

    def test_disabled_via_flag_diverts_to_error_file(self, tmp_path):
        src = tmp_path / "orphan.mrc"
        src.write_bytes(self._record_with_orphaned_trailing_field())
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([
            str(src), "-o", str(out), "--log", str(log),
            "--no-reattach-orphaned-fields",
        ])
        assert rc == 1  # an UNFIXABLE record makes the CLI exit non-zero
        assert m.count_records(str(out)) == 1
        assert m.count_records(str(tmp_path / "out_error.mrc")) == 1
        content = _resolve_log(log).read_text(encoding="utf-8")
        assert "unfixable" in content
        assert "=== UNFIXABLE: unfixable ===" in content
        assert "reattached_orphaned_field" not in content.split("\n\n", 1)[1]


# ---------------------------------------------------------------------------
# UNFIXABLE -- a record neither mode can repair at all (no consistent
# directory found, or a field/base address too large for ISO 2709) is
# diverted to a separate "_error" file instead of the main output, and
# logged at the very top of the log.
# ---------------------------------------------------------------------------

class TestUnfixableErrorFile:
    def _clean_record(self, id_="clean") -> bytes:
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER, entries=[],
            fields=[
                m.Field_("001", None, None, content=id_),
                m.Field_("245", "00", [("a", "Title.")]),
            ],
        )
        return m.assemble_marc(parsed)

    def _unresolvable_garbage(self) -> bytes:
        return b"not a marc record at all, no leader here whatsoever\x1d"

    def _oversized_field_record(self) -> bytes:
        placeholder = "P" * 50
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER, entries=[],
            fields=[
                m.Field_("001", None, None, content="oversized"),
                m.Field_("500", "  ", [("a", placeholder)]),
            ],
        )
        raw = m.assemble_marc(parsed)
        needle = placeholder.encode()
        assert raw.count(needle) == 1
        return raw.replace(needle, b"x" * 10000)

    def test_unresolvable_record_diverted_to_error_file(self, tmp_path):
        src = tmp_path / "in.mrc"
        src.write_bytes(self._clean_record() + self._unresolvable_garbage())
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([str(src), "-o", str(out), "--log", str(log)])
        assert rc == 1
        assert m.count_records(str(out)) == 1
        error_path = tmp_path / "out_error.mrc"
        assert error_path.exists()
        assert m.count_records(str(error_path)) == 1
        assert error_path.read_bytes() == self._unresolvable_garbage()
        content = _resolve_log(log).read_text(encoding="utf-8")
        assert "=== UNFIXABLE: unfixable" in content
        assert "no consistent directory found for this record at all" in content
        assert "Problem filename: out_error.mrc (1 record)" in content

    def test_oversized_field_diverted_to_error_file(self, tmp_path):
        raw = self._oversized_field_record()
        src = tmp_path / "in.mrc"
        src.write_bytes(raw)
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([str(src), "-o", str(out), "--log", str(log)])
        assert rc == 1
        assert m.count_records(str(out)) == 0
        error_path = tmp_path / "out_error.mrc"
        assert error_path.read_bytes() == raw
        content = _resolve_log(log).read_text(encoding="utf-8")
        assert "=== UNFIXABLE: unfixable" in content
        # the log explains *why* -- the same reason assemble_marc itself raises
        assert "directory's length field is only 4 digits" in content

    def test_error_file_not_created_when_nothing_unfixable(self, tmp_path):
        src = tmp_path / "in.mrc"
        src.write_bytes(self._clean_record())
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([str(src), "-o", str(out), "--log", str(log)])
        assert rc == 0
        assert not (tmp_path / "out_error.mrc").exists()
        content = _resolve_log(log).read_text(encoding="utf-8")
        assert "Problem filename" not in content

    def test_unfixable_section_appears_before_every_other_section(self, tmp_path):
        # A file with one of everything: unresolvable garbage (UNFIXABLE),
        # a record missing both 008 and 245 -- both land in FIXED/
        # REQUIRES ATTENTION -- and a clean record. UNFIXABLE must render
        # first regardless of write_log's usual NOT FIXED-first ordering.
        missing_245 = m.assemble_marc(m.ParsedRecord(
            leader=_SYNTHETIC_LEADER, entries=[],
            fields=[m.Field_("001", None, None, content="no245")],
        ))
        src = tmp_path / "in.mrc"
        # Leading garbage before any real leader is silently skipped by
        # iter_repair_stream (nothing to resync *from* yet), so the
        # unresolvable chunk needs a real record ahead of it to exercise
        # the UNFIXABLE path at all -- same as
        # test_unresolvable_record_diverted_to_error_file above.
        src.write_bytes(
            self._clean_record() + self._unresolvable_garbage() + missing_245
        )
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([str(src), "-o", str(out), "--log", str(log)])
        assert rc == 1
        content = _resolve_log(log).read_text(encoding="utf-8")
        assert content.index("=== UNFIXABLE") < content.index("=== INFORMATIONAL")

    def test_clean_records_unaffected_by_a_later_unfixable_one(self, tmp_path):
        src = tmp_path / "in.mrc"
        src.write_bytes(
            self._clean_record("first") + self._unresolvable_garbage()
            + self._clean_record("second")
        )
        out = tmp_path / "out.mrc"
        rc = m.main([str(src), "-o", str(out)])
        assert rc == 1
        assert m.count_records(str(out)) == 2
        text = m._read_text(str(out))
        assert "first" in text and "second" in text


# ---------------------------------------------------------------------------
# add_default_245 -- placeholder 245 for records missing one entirely
# ---------------------------------------------------------------------------

class TestRecordMissing245:
    def test_true_when_no_245_field(self):
        parsed = m.ParsedRecord(
            leader="0" * 24, entries=[],
            fields=[m.Field_("008", None, None, content="x" * 40)],
        )
        assert m.record_missing_245(parsed) is True

    def test_true_when_245_has_no_a(self):
        parsed = m.ParsedRecord(
            leader="0" * 24, entries=[],
            fields=[m.Field_("245", "00", [("h", "[electronic resource]")])],
        )
        assert m.record_missing_245(parsed) is True

    def test_false_when_245_has_a(self):
        parsed = m.ParsedRecord(
            leader="0" * 24, entries=[],
            fields=[m.Field_("245", "00", [("a", "Real title.")])],
        )
        assert m.record_missing_245(parsed) is False

    def test_true_when_245_a_is_whitespace_only(self):
        # FOLIO loads this as is; it is fixed as a quality control only
        parsed = m.ParsedRecord(
            leader="0" * 24, entries=[],
            fields=[m.Field_("245", "00", [("a", "  "), ("c", "by X")])],
        )
        assert m.record_missing_245(parsed) is True

    def test_blank_246_skipped_for_a_later_good_one(self):
        parsed = m.ParsedRecord(
            leader="0" * 24, entries=[],
            fields=[m.Field_("245", "00", [("a", " "), ("c", "by X")]),
                    m.Field_("246", "3 ", [("a", " ")]),
                    m.Field_("246", "3 ", [("a", "Varying title")])],
        )
        details = m.add_default_245(parsed)
        assert details == ["populated missing 245 from 246: $a'Varying title'"]
        f245 = next(f for f in parsed.fields if f.tag == "245")
        assert f245.subfields == [("a", "Varying title"), ("c", "by X")]


class TestAddDefault245:
    def test_inserts_placeholder_when_missing(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("008", None, None, content="x" * 40)],
        )
        details = m.add_default_245(parsed)
        assert len(details) == 1
        field245 = next(f for f in parsed.fields if f.tag == "245")
        assert field245.indicators == "00"
        assert field245.subfields == [("a", "No title")]

    def test_patches_existing_245_missing_a_keeping_other_subfields(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("245", "00", [("h", "[electronic resource]")])],
        )
        details = m.add_default_245(parsed)
        assert len(details) == 1
        assert len([f for f in parsed.fields if f.tag == "245"]) == 1
        field245 = next(f for f in parsed.fields if f.tag == "245")
        assert field245.subfields == [("a", "No title"), ("h", "[electronic resource]")]

    def test_patches_existing_245_with_empty_a(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("245", "00", [("a", ""), ("h", "[electronic resource]")])],
        )
        details = m.add_default_245(parsed)
        assert len(details) == 1
        field245 = next(f for f in parsed.fields if f.tag == "245")
        assert field245.subfields == [("a", "No title"), ("h", "[electronic resource]")]

    def test_no_op_when_245_already_present(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("245", "00", [("a", "Real title.")])],
        )
        details = m.add_default_245(parsed)
        assert details == []
        assert parsed.fields[0].subfields == [("a", "Real title.")]

    def test_no_add_default_245_flag_diverts_to_review_file(self, tmp_path):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="no245"),
                m.Field_("008", None, None, content="x" * 40),
            ],
        )
        src = tmp_path / "no245.mrc"
        raw = m.assemble_marc(parsed)
        src.write_bytes(raw)
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([str(src), "-o", str(out), "--no-add-default-245", "--log", str(log)])
        assert rc == 1  # a diverted record makes the CLI exit non-zero, same as unfixable
        assert m.count_records(str(out)) == 0
        review_path = tmp_path / "out_needs_review.mrc"
        assert review_path.exists()
        assert m.count_records(str(review_path)) == 1
        assert review_path.read_bytes() == raw
        content = _resolve_log(log).read_text(encoding="utf-8")
        assert "=== NOT FIXED: diverted_for_review ===" in content
        assert _detail_line_marker("diverted_for_review").search(content)
        assert "--no-add-default-245" in content
        assert str(review_path) in content or review_path.name in content
        assert "Needs-review filename: out_needs_review.mrc (1 record)" in content

    def test_review_file_not_created_when_nothing_diverted(self, tmp_path):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="has245"),
                m.Field_("245", "00", [("a", "Real title.")]),
            ],
        )
        src = tmp_path / "has245.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([str(src), "-o", str(out), "--no-add-default-245", "--log", str(log)])
        assert rc == 0
        assert not (tmp_path / "out_needs_review.mrc").exists()
        content = _resolve_log(log).read_text(encoding="utf-8")
        assert "Needs-review filename" not in content

    def test_clean_records_unaffected_by_a_later_diverted_one(self, tmp_path):
        def _record(id_: str, with_245: bool) -> bytes:
            fields = [m.Field_("001", None, None, content=id_)]
            if with_245:
                fields.append(m.Field_("245", "00", [("a", "Title.")]))
            return m.assemble_marc(
                m.ParsedRecord(leader=_SYNTHETIC_LEADER, entries=[], fields=fields)
            )

        src = tmp_path / "in.mrc"
        src.write_bytes(
            _record("first", True) + _record("missing245", False) + _record("second", True)
        )
        out = tmp_path / "out.mrc"
        rc = m.main([str(src), "-o", str(out), "--no-add-default-245"])
        assert rc == 1
        assert m.count_records(str(out)) == 2
        text = m._read_text(str(out))
        assert "first" in text and "second" in text and "missing245" not in text
        assert m.count_records(str(tmp_path / "out_needs_review.mrc")) == 1

    def test_ensure_field_245_takes_priority_over_diversion(self, tmp_path):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[m.Field_("001", None, None, content="rec18"), m.Field_("008", None, None, content="x" * 40)],
        )
        src = tmp_path / "no245.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        rc = m.main([
            str(src), "-o", str(out), "--no-add-default-245",
            "--ensure-field", "245:00:a=Real supplied title.",
        ])
        assert rc == 0
        assert not (tmp_path / "out_needs_review.mrc").exists()
        results = m.repair_text(m._read_text(str(out)))
        field245 = next(f for f in results[0].fields if f.tag == "245")
        assert field245.subfields == [("a", "Real supplied title.")]

    def test_explicit_ensure_field_245_takes_priority(self, tmp_path):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[m.Field_("001", None, None, content="rec17"), m.Field_("008", None, None, content="x" * 40)],
        )
        src = tmp_path / "no245.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([
            str(src), "-o", str(out), "--ensure-field", "245:00:a=Real supplied title.",
            "--log", str(log),
        ])
        assert rc == 0
        results = m.repair_text(m._read_text(str(out)))
        field245 = next(f for f in results[0].fields if f.tag == "245")
        assert field245.subfields == [("a", "Real supplied title.")]

    def test_uses_240_fallback_instead_of_placeholder(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("100", "1 ", [("a", "Author, Some.")]),
                m.Field_("240", "10", [("a", "Uniform title from 240.")]),
            ],
        )
        details = m.add_default_245(parsed)
        assert len(details) == 1
        assert "240" in details[0]
        field245 = next(f for f in parsed.fields if f.tag == "245")
        assert field245.subfields == [("a", "Uniform title from 240.")]

    def test_uses_880_linked_to_245_fallback(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("880", "00", [("6", "245-00"), ("a", "Title in original script.")]),
            ],
        )
        details = m.add_default_245(parsed)
        assert len(details) == 1
        assert "880" in details[0]
        field245 = next(f for f in parsed.fields if f.tag == "245")
        assert field245.subfields == [("a", "Title in original script.")]

    def test_abandoned_heuristic_note_on_minimal_record(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("907", "  ", [("a", ".b00000000")]),
            ],
        )
        details = m.add_default_245(parsed)
        assert len(details) == 1
        assert "abandoned/test record" in details[0]
        field245 = next(f for f in parsed.fields if f.tag == "245")
        assert field245.subfields == [("a", "No title")]

    def test_abandoned_heuristic_matches_real_blank_008_record(self):
        # Real production record (WTS_bibs_2026-10-01.out, record index
        # 261564, id ".b1279417x" from 907 $a -- no 001 field at all):
        # only a blank (all-spaces, not all-x/all-pipe) 008 plus two
        # local 9xx fields. Confirms the heuristic doesn't require any
        # specific 008 fill character -- an uninformative-but-not-x/|
        # 008 should still count toward "no real cataloging happened".
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("008", None, None, content=" " * 40),
                m.Field_(
                    "907", "  ",
                    [("a", ".b1279417x"), ("b", "06-10-25"), ("c", "06-10-25")],
                ),
                m.Field_("998", "  ", [
                    ("a", "zzzzz"), ("b", "06-10-25"), ("c", "-"), ("d", "-  "),
                    ("e", "-"), ("f", "   "), ("g", "   "), ("h", "0"), ("i", "0"),
                ]),
            ],
        )
        details = m.add_default_245(parsed)
        assert len(details) == 1
        assert "abandoned/test record" in details[0]
        field245 = next(f for f in parsed.fields if f.tag == "245")
        assert field245.subfields == [("a", "No title")]

    def test_no_abandoned_heuristic_note_with_real_content(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("300", "  ", [("a", "1 online resource.")]),
                m.Field_("500", "  ", [("a", "General note.")]),
                m.Field_("650", " 0", [("a", "Some subject.")]),
            ],
        )
        details = m.add_default_245(parsed)
        assert len(details) == 1
        assert "abandoned/test record" not in details[0]


# ---------------------------------------------------------------------------
# resolve_245_fallback -- find a stand-in title elsewhere in the record
# ---------------------------------------------------------------------------

class TestResolve245Fallback:
    def test_prefers_130_over_later_tags(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("130", "0 ", [("a", "Uniform title from 130.")]),
                m.Field_("246", "1 ", [("a", "Varying title.")]),
            ],
        )
        result = m.resolve_245_fallback(parsed)
        assert result == ("130", [("a", "Uniform title from 130.")])

    def test_skips_tag_with_empty_a_falls_through(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("240", "10", [("a", "")]),
                m.Field_("246", "1 ", [("a", "Varying title.")]),
            ],
        )
        result = m.resolve_245_fallback(parsed)
        assert result == ("246", [("a", "Varying title.")])

    def test_880_linked_to_fallback_tag_not_just_245(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("880", "1 ", [("6", "246-01"), ("a", "Varying title script.")]),
            ],
        )
        result = m.resolve_245_fallback(parsed)
        assert result == ("880 linked to 246", [("a", "Varying title script.")])

    def test_returns_none_when_nothing_usable(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("500", "  ", [("a", "General note.")])],
        )
        assert m.resolve_245_fallback(parsed) is None


# ---------------------------------------------------------------------------
# looks_like_abandoned_record -- heuristic guess for the log note
# ---------------------------------------------------------------------------

class TestLooksLikeAbandonedRecord:
    def test_true_for_minimal_record(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("907", "  ", [("a", ".b00000000")]),
            ],
        )
        assert m.looks_like_abandoned_record(parsed) is True

    def test_false_with_author_access_point(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("100", "1 ", [("a", "Author, Some.")])],
        )
        assert m.looks_like_abandoned_record(parsed) is False

    def test_false_with_subject_access_point(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("650", " 0", [("a", "Some subject.")])],
        )
        assert m.looks_like_abandoned_record(parsed) is False

    def test_false_with_too_many_substantive_fields(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("040", "  ", [("a", "XYZ")]),
                m.Field_("020", "  ", [("a", "1234567890")]),
                m.Field_("035", "  ", [("a", "(OCoLC)1")]),
                m.Field_("090", "  ", [("a", "Z1")]),
            ],
        )
        assert m.looks_like_abandoned_record(parsed) is False

    def test_control_fields_dont_count_toward_the_limit(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="x1"),
                m.Field_("003", None, None, content="x2"),
                m.Field_("005", None, None, content="x3"),
                m.Field_("006", None, None, content="x4"),
                m.Field_("007", None, None, content="x5"),
                m.Field_("008", None, None, content=" " * 40),
            ],
        )
        assert m.looks_like_abandoned_record(parsed) is True


# ---------------------------------------------------------------------------
# add_default_008 -- placeholder 008 for records missing one entirely
# ---------------------------------------------------------------------------

def _rec_773(*d_values, **kw):
    fields = [m.Field_("001", None, None, content="rec773"), m.Field_("245", "00", [("a", "T.")])]
    for d in d_values:
        fields.append(m.Field_("773", "0 ", [("t", "Paper"), ("d", d)]))
    if kw.get("f008"):
        fields.append(m.Field_("008", None, None, content=kw["f008"]))
    return m.ParsedRecord(leader=_SYNTHETIC_LEADER, entries=[], fields=fields)


class TestDerive008DateFrom773:
    def test_single_year_fills_date1_and_keeps_placeholder_elsewhere(self):
        parsed = _rec_773("May 01, 1987")
        details = m.derive_008_date_from_773(parsed)
        assert len(details) == 1
        c = next(f for f in parsed.fields if f.tag == "008").content
        assert len(c) == 40
        assert c[6:15] == "s1987    "
        assert c[:6] == m.DEFAULT_008_CONTENT[:6]
        assert c[15:] == m.DEFAULT_008_CONTENT[15:]

    def test_same_year_in_two_773s_is_fine(self):
        parsed = _rec_773("May 1, 1987", "June 2, 1987")
        assert len(m.derive_008_date_from_773(parsed)) == 1

    def test_range_or_conflicting_years_left_alone(self):
        for ds in (("1987-1990",), ("1987", "1988")):
            parsed = _rec_773(*ds)
            assert m.derive_008_date_from_773(parsed) == []
            assert not any(f.tag == "008" for f in parsed.fields)

    def test_no_year_or_no_773_left_alone(self):
        for parsed in (_rec_773("undated"), _rec_773()):
            assert m.derive_008_date_from_773(parsed) == []

    def test_existing_008_untouched(self):
        parsed = _rec_773("1987", f008="x" * 40)
        assert m.derive_008_date_from_773(parsed) == []
        assert next(f for f in parsed.fields if f.tag == "008").content == "x" * 40

    def test_cli_off_by_default_on_with_switch(self, tmp_path):
        src = tmp_path / "s773.mrc"
        src.write_bytes(m.assemble_marc(_rec_773("May 01, 1987")))
        for flag, expect in (([], m.DEFAULT_008_CONTENT),
                             (["--add-008-date-from-773"], None)):
            out = tmp_path / f"o{bool(flag)}.mrc"
            log = tmp_path / f"l{bool(flag)}.log"
            assert m.main([str(src), "-o", str(out), "--log", str(log), *flag]) == 0
            f008 = next(f for f in m.repair_text(m._read_text(str(out)))[0].fields
                        if f.tag == "008")
            text = _resolve_log(log).read_text(encoding="utf-8")
            if expect:
                assert f008.content == expect
            else:
                assert f008.content[6:15] == "s1987    "
                assert "derived_008_date_from_773" not in text


class TestAddDefault008:
    def test_inserts_default_when_missing(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("245", "00", [("a", "Title.")])],
        )
        details = m.add_default_008(parsed)
        assert len(details) == 1
        field008 = next(f for f in parsed.fields if f.tag == "008")
        assert field008.content == m.DEFAULT_008_CONTENT

    def test_no_op_when_008_already_present(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("008", None, None, content="x" * 40)],
        )
        details = m.add_default_008(parsed)
        assert details == []
        assert parsed.fields[0].content == "x" * 40

    def test_explicit_ensure_field_008_takes_priority(self, tmp_path):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[m.Field_("001", None, None, content="rec16"), m.Field_("245", "00", [("a", "Title.")])],
        )
        src = tmp_path / "no008.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([
            str(src), "-o", str(out), "--ensure-field", "008:realcontent" + "x" * 29,
            "--log", str(log),
        ])
        assert rc == 0
        results = m.repair_text(m._read_text(str(out)))
        field008 = next(f for f in results[0].fields if f.tag == "008")
        assert field008.content == "realcontent" + "x" * 29


# ---------------------------------------------------------------------------
# fix_invalid_tags -- non-numeric tags -> an unused 9XX slot
# ---------------------------------------------------------------------------

class TestFixInvalidTags:
    def test_renames_non_numeric_tag(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("24A", "00", [("a", "Odd tag")])],
        )
        details = m.fix_invalid_tags(parsed, "900")
        assert len(details) == 1
        assert parsed.fields[0].tag == "900"
        assert parsed.fields[0].subfields == [("a", "Odd tag")]

    def test_leaves_numeric_tags_alone(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("650", " 0", [("a", "Subject")])],
        )
        details = m.fix_invalid_tags(parsed, "900")
        assert details == []
        assert parsed.fields[0].tag == "650"

    def test_pick_unused_9xx_tag_skips_used_ones(self):
        used = {str(n) for n in range(900, 999)}  # 900-998 used, 999 free
        assert m.pick_unused_9xx_tag(used) == "999"

    def test_pick_unused_9xx_tag_returns_none_when_all_used(self):
        used = {str(n) for n in range(900, 1000)}
        assert m.pick_unused_9xx_tag(used) is None

    def test_runs_by_default_via_cli_picking_an_unused_9xx(self, tmp_path):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="rec15"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("24A", "00", [("a", "Odd tag")]),
            ],
        )
        src = tmp_path / "badtag.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([
            str(src), "-o", str(out), "--log-full", "invalid_tag", "--log", str(log),
        ])
        assert rc == 0
        content = _resolve_log(log).read_text(encoding="utf-8")
        # invalid_tag is INFORMATIONAL -- never listed in full, not
        # even via --log-full.
        assert "=== INFORMATIONAL: invalid_tag ===" in content
        assert not _detail_line_marker("invalid_tag").search(content)
        assert not _detail_line_marker("unfixed_non_numeric_tag").search(content)
        results = m.repair_text(m._read_text(str(out)))
        tags = [f.tag for f in results[0].fields]
        assert "24A" not in tags
        assert any(900 <= int(t) <= 999 for t in tags if t.isdigit() and t != "008")

    def test_no_fix_invalid_tags_flag_leaves_it_and_flags_it(self, tmp_path):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="rec14"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("24A", "00", [("a", "Odd tag")]),
            ],
        )
        src = tmp_path / "badtag.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([
            str(src), "-o", str(out), "--no-fix-invalid-tags",
            "--log-full", "unfixed_non_numeric_tag", "--log", str(log),
        ])
        assert rc == 0
        content = _resolve_log(log).read_text(encoding="utf-8")
        assert "=== FIXED/REQUIRES ATTENTION: unfixed_non_numeric_tag ===" in content
        assert _detail_line_marker("unfixed_non_numeric_tag").search(content)
        results = m.repair_text(m._read_text(str(out)))
        tags = [f.tag for f in results[0].fields]
        assert "24A" in tags

    def test_replacement_tag_avoids_9xx_used_by_a_later_record(self, tmp_path):
        # The invalid-tag fix is deferred to a second, targeted pass so
        # a single streaming pass suffices -- this confirms the chosen
        # replacement still avoids a 9XX tag used by a record that comes
        # AFTER the invalid-tag record in the file, not just ones before it.
        rec1 = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="rec12"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("245", "00", [("a", "Title.")]),
                m.Field_("24A", "00", [("a", "Odd tag")]),
            ],
        )
        rec2 = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="rec13"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("245", "00", [("a", "Title.")]),
                m.Field_("900", "  ", [("a", "Local data")]),
            ],
        )
        src = tmp_path / "two.mrc"
        src.write_bytes(m.assemble_marc(rec1) + m.assemble_marc(rec2))
        out = tmp_path / "out.mrc"
        rc = m.main([str(src), "-o", str(out)])
        assert rc == 0
        results = m.repair_text(m._read_text(str(out)))
        fixed_tag = next(f.tag for f in results[0].fields if f.tag not in ("008", "245"))
        assert fixed_tag != "900"
        # the second record's real 900 field must survive untouched
        field900 = next(f for f in results[1].fields if f.tag == "900")
        assert field900.subfields == [("a", "Local data")]

    def test_falls_back_to_stripping_when_every_9xx_slot_is_taken(self, tmp_path):
        fields = [m.Field_("008", None, None, content="x" * 40),
                  m.Field_("245", "00", [("a", "Title.")])]
        for n in range(900, 1000):
            fields.append(m.Field_(str(n), "  ", [("a", "filler")]))
        rec1 = m.ParsedRecord(leader=_SYNTHETIC_LEADER, entries=[], fields=fields)
        rec2 = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="abc123"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("245", "00", [("a", "Title.")]),
                m.Field_("24A", "00", [("a", "Odd tag")]),
            ],
        )
        src = tmp_path / "full9xx.mrc"
        src.write_bytes(m.assemble_marc(rec1) + m.assemble_marc(rec2))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        # 999 moves are switched off so the filler "999" field keeps its
        # slot taken, satisfying this test's "every 9XX slot taken" setup.
        rc = m.main([
            str(src), "-o", str(out), "--log-full", "unfixed_non_numeric_tag", "--log", str(log),
            "--no-move-999-to-949",
        ])
        assert rc == 0
        content = _resolve_log(log).read_text(encoding="utf-8")
        assert "=== FIXED/REQUIRES ATTENTION: unfixed_non_numeric_tag ===" in content
        assert "content discarded" in content
        results = m.repair_text(m._read_text(str(out)))
        assert not any(f.tag == "24A" for f in results[1].fields)
        # rec1's own 100 filler 9XX fields are untouched -- only the
        # genuinely invalid tag on rec2 gets stripped
        assert sum(1 for f in results[0].fields if f.tag.isdigit() and f.tag[0] == "9") == 100


# ---------------------------------------------------------------------------
# remap_999_to_945 -- Sierra's internal 999 -> locally-defined 945
# ---------------------------------------------------------------------------

class TestFixMisaligned008:
    # real examples from CUMARCExport110226.mrc
    CASES = [
        ("151210s1988                 bi   1 0 eng",
         "151210s1988               bi   1 0 eng  "),
        ("000000s1901           o         0 0 eng ",
         "000000s1901          o         0 0 eng  "),
        ("000000s1906                 eo   0 0 eng",
         "000000s1906               eo   0 0 eng  "),
        # 41 bytes: must be realigned before the length fix truncates it
        ("000000s1977           g      bk   0 0 eng",
         "000000s1977" + " " * 8 + "g" + " " * 6 + "bk   0 0 eng  "),
    ]

    @pytest.mark.parametrize("old,new", CASES)
    def test_realigns(self, old, new):
        got, _ = m.realign_008(old)
        assert got is not None and len(got) == 40
        assert got[35:38] == "eng"
        assert got == new

    def test_nd_date(self):
        got, note = m.realign_008("000000sn.d.                 b   1 0 eng ")
        assert got is not None and got[6:15] == "nuuuuuuuu" and got[35:38] == "eng"

    def test_leaves_good_and_unsafe_alone(self):
        good = "780615s1999" + " " * 20 + "0 0 eng" + "  "
        assert len(good) == 40 and m.realign_008(good)[0] is None
        # non-blank data in the run that would have to be removed
        bad = "000000s1901" + "X" + " " * 20 + "0 0 eng" + " "
        assert m.realign_008(bad)[0] is None

    def test_cli_default_and_switch(self, tmp_path):
        bad = "000000s1906                 eo   0 0 eng"
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="rec1"),
                m.Field_("008", None, None, content=bad),
            ],
        )
        src = tmp_path / "s008.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        for flag, aligned in (([], True), (["--no-fix-misaligned-008"], False)):
            out = tmp_path / f"o{aligned}.mrc"
            log = tmp_path / f"l{aligned}.log"
            assert m.main([str(src), "-o", str(out), "--log", str(log), *flag]) == 0
            f008 = [f for f in m.repair_text(m._read_text(str(out)))[0].fields
                    if f.tag == "008"][0]
            assert (f008.content[35:38] == "eng") == aligned


class TestTrailingShift008:
    BAD = "111110t20132013    nyua     b    001 0 e"
    GOOD = "111110t20132013nyua     b    001 0 eng |"

    def _rec(self, f040_b="eng", f008=None):
        fields = [m.Field_("001", None, None, content="r1"),
                  m.Field_("008", None, None, content=f008 or self.BAD)]
        if f040_b:
            fields.append(m.Field_("040", "  ", [("a", "DLC"), ("b", f040_b)]))
        return m.ParsedRecord(leader=_SYNTHETIC_LEADER, entries=[], fields=fields)

    def test_realigns_and_takes_language_from_040b(self):
        rec = self._rec()
        details = m.fix_008_trailing_shift(rec)
        assert len(details) == 1 and "'eng' (040 $b)" in details[0]
        assert next(f for f in rec.fields if f.tag == "008").content == self.GOOD

    def test_language_not_matching_surviving_letter_becomes_fill(self):
        rec = self._rec(f040_b="fre")
        m.fix_008_trailing_shift(rec)
        f008 = next(f for f in rec.fields if f.tag == "008").content
        assert f008[35:38] == "|||" and len(f008) == 40 and f008[15:19] == "nyua"

    def test_041_a_wins_over_040_b(self):
        rec = self._rec()
        rec.fields.append(m.Field_("041", "1 ", [("a", "eng"), ("h", "fre")]))
        assert "(041 $a)" in m.fix_008_trailing_shift(rec)[0]

    def test_good_and_other_008s_untouched(self):
        for value in (self.GOOD, "140210t20142014nyua     6b   001 0 ent  "):
            rec = self._rec(f008=value)
            assert m.fix_008_trailing_shift(rec) == []

    def test_cli_default_and_switch(self, tmp_path):
        src = tmp_path / "s.mrc"
        src.write_bytes(m.assemble_marc(self._rec()))
        for flag, fixed in (([], True), (["--no-fix-misaligned-008"], False)):
            out = tmp_path / f"o{fixed}.mrc"
            log = tmp_path / f"l{fixed}.log"
            assert m.main([str(src), "-o", str(out), "--log", str(log), *flag]) == 0
            f008 = [f for f in m.repair_text(m._read_text(str(out)))[0].fields
                    if f.tag == "008"][0]
            assert (f008.content[35:38] == "eng") == fixed
            if fixed:
                text = next(tmp_path.glob("l*True*.log")).read_text()
                assert "NEEDS REVIEW: fixed_misaligned_008" in text
                assert "008 had 4 extra blanks at 15-18" in text
                assert "fixed_008_trailing_shift" not in text

    def test_log_counts_misaligned_but_lists_trailing_shift(self, tmp_path):
        old = "000000s1906                 eo   0 0 eng"      # blanks at 008/11
        recs = [self._rec(), self._rec(f008=old, f040_b=None)]
        recs[1].fields[0] = m.Field_("001", None, None, content="r2")
        src = tmp_path / "s.mrc"
        src.write_bytes(m.assemble_marc(recs[0]) + m.assemble_marc(recs[1]))
        log = tmp_path / "l.log"
        assert m.main([str(src), "-o", str(tmp_path / "o.mrc"), "--log", str(log)]) == 0
        text = next(tmp_path.glob("l_*.log")).read_text()
        assert "1 record(s) realigned at 008/11 -- NO DATA LOSS (not listed)" in text
        assert text.count("008 had 4 extra blanks at 15-18") == 1
        assert "=== 2 record(s) ===" in text


class TestInvalid008Language:
    def _rec(self, content):
        return m.ParsedRecord(
            leader=_SYNTHETIC_LEADER, entries=[],
            fields=[m.Field_("008", None, None, content=content)],
        )

    def test_flags_only_unapproved(self):
        ok = "780615s1999" + " " * 20 + "0 0 ger" + "  "
        blank = "780615s1999" + " " * 29
        fill = "780615s1999" + " " * 20 + "0 0 |||" + "  "
        bad = "780615s1999" + " " * 20 + "0 0 xqz" + "  "
        for good in (ok, blank, fill):
            assert m.find_invalid_008_language(self._rec(good)) == []
        found = m.find_invalid_008_language(self._rec(bad))
        assert [c for c, _ in found] == ["invalid_008_language_code"]
        assert "'xqz'" in found[0][1]
        assert "780615" not in found[0][1]  # never the whole 008
        assert len(m.suggest_language_codes("pog")) <= 3
        # the file's own most-used language wins a tie
        assert m.suggest_language_codes("pog", {"pon": 50})[0] == "pon"
        assert m.suggest_language_codes("pog", {"por": 1, "pon": 50})[0] == "pon"
        assert m.suggest_language_codes("%%%") == []
        assert m.suggest_language_codes("n/a") == ["zxx", "und"]
        freq = {"eng": 900, "ger": 40}
        assert m.suggest_language_codes("ng ", freq)[0] == "eng"
        assert m.suggest_language_codes("|en", freq)[0] == "eng"
        assert m.suggest_language_codes("er ", freq)[0] == "ger"

    def test_realigns_non_english(self):
        got, _ = m.realign_008("000000s1906" + " " * 17 + "eo   0 0 ger")
        assert got is not None and got[35:38] == "ger" and len(got) == 40

    def test_ambiguous_left_alone(self):
        assert m.realign_008("000000s1906" + " " * 17 + "0 0 ger0 0 eng")[0] is None


class TestInvalid041Language:
    def _rec(self, *fields):
        return m.ParsedRecord(leader=_SYNTHETIC_LEADER, entries=[], fields=list(fields))

    def test_flags_bad_chunks_and_lengths(self):
        rec = self._rec(
            m.Field_("041", "0 ", [("a", "engfre"), ("h", "xqz")]),
            m.Field_("041", "1 ", [("a", "en"), ("b", "ger"), ("d", "fre!")]),
        )
        found = [d for _, d in m.find_invalid_041_language(rec)]
        assert found == [
            "041 $h: 'xqz' is not an approved MARC language code",
            "041 $a: 'en' is not a whole number of 3-letter codes",
            "041 $d: 'fre!' is not a whole number of 3-letter codes",
        ]

    def test_skips_other_schemes_and_non_language_subfields(self):
        rec = self._rec(
            m.Field_("041", "07", [("a", "xx"), ("2", "iso639-1")]),
            m.Field_("041", "0 ", [("a", "en"), ("2", "iso639-1")]),
            m.Field_("041", "0 ", [("a", "eng"), ("x", "zz")]),
        )
        assert m.find_invalid_041_language(rec) == []

    def test_two_letter_suggestion_and_counts(self):
        assert m.suggest_language_codes("en") == ["eng"]
        counts = {}
        m.count_041_languages(
            self._rec(m.Field_("041", "0 ", [("a", "engfre"), ("b", "xxx")])), counts)
        assert counts == {"eng": 1, "fre": 1}


class TestLanguageCaseAndAreaCode:
    def _rec(self, *fields):
        return m.ParsedRecord(leader=_SYNTHETIC_LEADER, entries=[], fields=list(fields))

    def test_lowercases_case_only_mismatches(self):
        rec = self._rec(
            m.Field_("008", None, None, content="780615s1999" + " " * 20 + "0 0 ENG" + "  "),
            m.Field_("041", "0 ", [("a", "Heb"), ("b", "ENGFRE"), ("d", "xqz"), ("h", "GER")]),
            m.Field_("041", "07", [("a", "GER"), ("2", "x")]),
        )
        details = m.fix_language_code_case(rec)
        assert len(details) == 4
        assert rec.fields[0].content[35:38] == "eng"
        assert rec.fields[1].subfields == [
            ("a", "heb"), ("b", "engfre"), ("d", "xqz"), ("h", "ger")]
        assert rec.fields[2].subfields[0] == ("a", "GER")  # other scheme, untouched

    def test_n_a_becomes_und(self):
        rec = self._rec(
            m.Field_("008", None, None, content="780615s1999" + " " * 20 + "0 0 N/A" + "  "),
            m.Field_("041", "0 ", [("a", "n/a"), ("b", "pog")]),
            m.Field_("041", "07", [("a", "N/A"), ("2", "x")]),
        )
        details = m.fix_language_code_case(rec)
        assert len(details) == 2
        assert rec.fields[0].content[35:38] == "und"
        assert rec.fields[1].subfields == [("a", "und"), ("b", "pog")]  # pog not guessed
        assert rec.fields[2].subfields[0] == ("a", "N/A")  # other scheme, untouched

    def test_jap_alias(self):
        assert m.suggest_language_codes("jap") == ["jpn"]

    def test_area_code_flagged_separately(self):
        rec = self._rec(m.Field_("041", "0 ", [("a", "n-us-il"), ("a", "s-cl---"), ("a", "xx1")]))
        assert [c for c, _ in m.find_area_code_in_041(rec)] == ["area_code_in_041"] * 2
        assert [d for _, d in m.find_invalid_041_language(rec)] == [
            "041 $a: 'xx1' is not an approved MARC language code"]


class TestSplit041LanguageCodes:
    def test_splits_only_when_every_piece_is_valid(self):
        rec = m.ParsedRecord(leader=_SYNTHETIC_LEADER, entries=[], fields=[
            m.Field_("041", "0 ", [("a", "fre ENG"), ("b", "ger"), ("a", "engfre lat"),
                                   ("h", "eng xqz")]),
            m.Field_("041", "07", [("a", "fre eng"), ("2", "x")]),
        ])
        details = m.split_041_language_codes(rec)
        assert len(details) == 2
        assert rec.fields[0].subfields == [
            ("a", "fre"), ("a", "eng"), ("b", "ger"),
            ("a", "eng"), ("a", "fre"), ("a", "lat"), ("h", "eng xqz")]
        assert rec.fields[1].subfields[0] == ("a", "fre eng")  # other scheme


class TestSplit041TypedDelimiters:
    def test_typed_delimiters_become_subfields(self):
        rec = m.ParsedRecord(leader=_SYNTHETIC_LEADER, entries=[], fields=[
            m.Field_("041", "1 ", [("a", "eng $a chi $a fin $h eng")]),
            m.Field_("041", "1 ", [("a", "eng $a xqz $h eng")]),
            m.Field_("041", "1 ", [("a", "eng $2 chi")]),
        ])
        details = m.split_041_language_codes(rec)
        assert len(details) == 1
        assert rec.fields[0].subfields == [
            ("a", "eng"), ("a", "chi"), ("a", "fin"), ("h", "eng")]
        assert rec.fields[1].subfields == [("a", "eng $a xqz $h eng")]  # bad code: left alone
        assert rec.fields[2].subfields == [("a", "eng $2 chi")]  # $2 not a language subfield


class TestMove999To949:
    def test_moves_non_ff_999_keeping_indicators_and_subfields(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("999", "  ", [("w", "LC"), ("i", "92648")]),
                m.Field_("999", "ff", [("i", "uuid"), ("s", "uuid2")]),
            ],
        )
        details = m.move_999_to_949(parsed)
        assert len(details) == 1
        assert parsed.fields[0].tag == "949"
        assert parsed.fields[0].indicators == "  "
        assert parsed.fields[0].subfields == [("w", "LC"), ("i", "92648")]
        assert parsed.fields[1].tag == "999"

    def test_via_cli_flag_only(self, tmp_path):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="rec12"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("999", "  ", [("i", "12345")]),
            ],
        )
        src = tmp_path / "s999.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        for flag, want in (([], "949"), (["--no-move-999-to-949"], "999")):
            out = tmp_path / f"out{want}.mrc"
            log = tmp_path / f"run{want}.log"
            assert m.main([str(src), "-o", str(out), "--log", str(log), *flag]) == 0
            tags = [f.tag for f in m.repair_text(m._read_text(str(out)))[0].fields]
            assert want in tags
            assert ("999" in tags) == (want == "999")

    def test_sirsi_source_system_leaves_999_alone(self, tmp_path):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="rec13"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("999", "  ", [("i", "12345")]),
            ],
        )
        src = tmp_path / "s999.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        assert m.main([str(src), "-o", str(out), "--log", str(log),
                       "--source-system", "sirsi"]) == 0
        tags = [f.tag for f in m.repair_text(m._read_text(str(out)))[0].fields]
        assert "999" in tags and "949" not in tags
        assert "moved_999_to_949" not in _resolve_log(log).read_text(encoding="utf-8")


class TestRemap999To945:
    def test_retags_999_to_945_with_ff_indicators(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("999", "  ", [("i", "12345"), ("l", "MAIN")])],
        )
        details = m.remap_999_to_945(parsed)
        assert len(details) == 1
        assert parsed.fields[0].tag == "945"
        assert parsed.fields[0].indicators == "ff"
        assert parsed.fields[0].subfields == [("i", "12345"), ("l", "MAIN")]

    def test_control_fields_are_left_alone(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("008", None, None, content="x" * 40)],
        )
        details = m.remap_999_to_945(parsed)
        assert details == []
        assert parsed.fields[0].tag == "008"

    def test_no_op_when_no_999_present(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("650", " 0", [("a", "Subject")])],
        )
        details = m.remap_999_to_945(parsed)
        assert details == []
        assert parsed.fields[0].tag == "650"

    def test_off_by_default_via_cli(self, tmp_path):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="rec11"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("999", "  ", [("i", "12345")]),
            ],
        )
        src = tmp_path / "s999.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([str(src), "-o", str(out), "--log", str(log), "--no-move-999-to-949"])
        assert rc == 0
        results = m.repair_text(m._read_text(str(out)))
        tags = [f.tag for f in results[0].fields]
        assert "999" in tags
        assert "945" not in tags

    def test_remap_999_to_945_flag_enables_it(self, tmp_path):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="rec10"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("999", "  ", [("i", "12345"), ("l", "MAIN")]),
            ],
        )
        src = tmp_path / "s999.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([str(src), "-o", str(out), "--remap-999-to-945", "--log", str(log)])
        assert rc == 0
        # runs, header + count always shown, but never listed in full
        # (INFORMATIONAL) -- not even via --log-full
        content = _resolve_log(log).read_text(encoding="utf-8")
        assert not _detail_line_marker("remapped_999_to_945").search(content)
        results = m.repair_text(m._read_text(str(out)))
        tags = [f.tag for f in results[0].fields]
        assert "999" not in tags
        field = next(f for f in results[0].fields if f.tag == "945")
        assert field.indicators == "ff"
        assert field.subfields == [("i", "12345"), ("l", "MAIN")]

    def test_stays_summary_only_even_with_log_full(self, tmp_path):
        # remapped_999_to_945 is INFORMATIONAL -- never listed in full,
        # not even via --log-full.
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="rec9"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("999", "  ", [("i", "12345"), ("l", "MAIN")]),
            ],
        )
        src = tmp_path / "s999.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([
            str(src), "-o", str(out), "--remap-999-to-945",
            "--log-full", "remapped_999_to_945", "--log", str(log),
        ])
        assert rc == 0
        content = _resolve_log(log).read_text(encoding="utf-8")
        assert not _detail_line_marker("remapped_999_to_945").search(content)
        assert "=== INFORMATIONAL: remapped_999_to_945 ===" in content


# ---------------------------------------------------------------------------
# normalize_subfield_9_to_0 -- $9 -> $0
# ---------------------------------------------------------------------------

class TestNormalizeSubfield9To0:
    def test_rewrites_9_to_0(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("650", " 0", [("a", "Subject"), ("9", "123456")])],
        )
        details = m.normalize_subfield_9_to_0(parsed)
        assert len(details) == 1
        assert parsed.fields[0].subfields == [("a", "Subject"), ("0", "123456")]

    def test_control_fields_are_left_alone(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("008", None, None, content="x" * 40)],
        )
        details = m.normalize_subfield_9_to_0(parsed)
        assert details == []

    def test_no_op_when_no_9_present(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("650", " 0", [("a", "Subject")])],
        )
        details = m.normalize_subfield_9_to_0(parsed)
        assert details == []
        assert parsed.fields[0].subfields == [("a", "Subject")]

    def test_stays_summary_only_even_with_log_full(self, tmp_path):
        # normalized_subfield_9_to_0 is INFORMATIONAL -- never listed
        # in full, not even via --log-full.
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="rec8"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("500", "  ", [("a", "Note"), ("9", "123456")]),
            ],
        )
        src = tmp_path / "sub9.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([
            str(src), "-o", str(out), "--normalize-subfield-9",
            "--log-full", "normalized_subfield_9_to_0", "--log", str(log),
        ])
        assert rc == 0
        content = _resolve_log(log).read_text(encoding="utf-8")
        assert not _detail_line_marker("normalized_subfield_9_to_0").search(content)
        assert "=== INFORMATIONAL: normalized_subfield_9_to_0 ===" in content
        results = m.repair_text(m._read_text(str(out)))
        field = next(f for f in results[0].fields if f.tag == "500")
        assert field.subfields == [("a", "Note"), ("0", "123456")]

    def test_deprecated_rewrite_is_off_by_default(self, tmp_path):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="rec6"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("500", "  ", [("a", "Note"), ("9", "123456")]),
            ],
        )
        src = tmp_path / "sub9.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        assert m.main([str(src), "-o", str(out), "--log", str(log)]) == 0
        results = m.repair_text(m._read_text(str(out)))
        field = next(f for f in results[0].fields if f.tag == "500")
        assert field.subfields == [("a", "Note"), ("9", "123456")]
        content = _resolve_log(log).read_text(encoding="utf-8")
        assert "=== INFORMATIONAL: normalized_subfield_9_to_0 ===" not in content

    def test_no_normalize_subfield_9_flag_skips_it(self, tmp_path):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="rec7"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("500", "  ", [("a", "Note"), ("9", "123456")]),
            ],
        )
        src = tmp_path / "sub9.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([
            str(src), "-o", str(out), "--no-normalize-subfield-9", "--log", str(log),
        ])
        assert rc == 0
        results = m.repair_text(m._read_text(str(out)))
        field = next(f for f in results[0].fields if f.tag == "500")
        assert field.subfields == [("a", "Note"), ("9", "123456")]


# ---------------------------------------------------------------------------
# remove_subfield_9_authority_id -- every $9 in a field FOLIO maps to authorityId
# ---------------------------------------------------------------------------

_UUID_9 = "5f2a9c1e-3b7d-4e8a-9c41-0d6e7b2a1f33"


def _rec_with(*fields):
    return m.ParsedRecord(
        leader="0" * 24, entries=[],
        fields=[m.Field_("245", "00", [("a", "T")]), *fields],
    )


class TestRemoveSubfield9AuthorityId:
    def test_removes_bare_number_from_mapped_tag(self):
        parsed = _rec_with(m.Field_("246", "3 ", [("a", "Variant"), ("9", "292259")]))
        details = m.remove_subfield_9_authority_id(parsed)
        assert details == ["=246 $9 '292259' removed"]
        assert parsed.fields[1].subfields == [("a", "Variant")]

    def test_removes_a_uuid_too(self):
        # a UUID from another system can only be stale (FOLIO writes its own at link time)
        for tag in ("650", "246"):
            parsed = _rec_with(m.Field_(tag, " 0", [("a", "Cats"), ("9", _UUID_9)]))
            assert m.remove_subfield_9_authority_id(parsed) == [f"={tag} $9 {_UUID_9!r} removed"]
            assert parsed.fields[1].subfields == [("a", "Cats")]

    def test_removes_each_when_repeated(self):
        parsed = _rec_with(m.Field_("650", " 0", [("a", "Owls"), ("9", "92630"), ("9", "92631")]))
        assert len(m.remove_subfield_9_authority_id(parsed)) == 2
        assert parsed.fields[1].subfields == [("a", "Owls")]

    def test_leaves_unmapped_tags_alone(self):
        for tag, subs in (("245", [("a", "T"), ("9", "1")]), ("260", [("a", "P"), ("9", "1")]),
                          ("500", [("a", "N"), ("9", "1")]), ("891", [("9", "853"), ("a", "v.")]),
                          ("020", [("a", "1"), ("9", "Active Record")])):
            parsed = m.ParsedRecord(leader="0" * 24, entries=[], fields=[m.Field_(tag, "  ", subs)])
            assert m.remove_subfield_9_authority_id(parsed) == []
            assert parsed.fields[0].subfields == subs

    def test_control_fields_are_left_alone(self):
        parsed = m.ParsedRecord(
            leader="0" * 24, entries=[], fields=[m.Field_("008", None, None, content="x" * 40)])
        assert m.remove_subfield_9_authority_id(parsed) == []

    def test_summary_counts_per_tag(self):
        details = ["=246 $9 'a' removed", "=650 $9 'b' removed", "=650 $9 'c' removed"]
        assert m.summarize_removed_subfield_9(details) == "246 \u00d71, 650 \u00d72"

    def test_log_is_one_count_plus_a_side_file_not_a_per_record_list(self, tmp_path):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER, entries=[],
            fields=[
                m.Field_("001", None, None, content="rec9"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("245", "00", [("a", "Title")]),
                m.Field_("246", "3 ", [("a", "Variant"), ("9", "292259")]),
                m.Field_("650", " 0", [("a", "Cats"), ("9", "92629")]),
                m.Field_("650", " 0", [("a", "Dogs"), ("9", _UUID_9)]),
            ],
        )
        src = tmp_path / "sub9.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([str(src), "-o", str(out), "--log", str(log)])
        assert rc == 0
        content = _resolve_log(log).read_text(encoding="utf-8")
        assert "=== FIXED/REQUIRES ATTENTION: removed_subfield_9_authority_id ===" in content
        assert "=== DATA LOSS ===" in content
        assert "3 $9 subfield(s) removed: 246 \u00d71, 650 \u00d72. " \
            "A complete list is available upon request." in content
        assert "must be a UUID" not in content.split("removed_subfield_9_authority_id ===", 1)[1].split(
            "=== DATA LOSS ===", 1)[1]
        assert not _detail_line_marker("removed_subfield_9_authority_id").search(content)
        side = list(tmp_path.rglob("*_removed_subfield_9_authority_id.txt"))
        assert len(side) == 1
        text = side[0].read_text(encoding="utf-8")
        assert "'292259'" in text and "'92629'" in text and _UUID_9 in text
        results = m.repair_text(m._read_text(str(out)))
        assert not any(c == "9" for f in results[0].fields if not f.is_control()
                       for c, _ in f.subfields)

    def test_switch_off_leaves_them_for_the_next_check(self, tmp_path):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER, entries=[],
            fields=[
                m.Field_("001", None, None, content="rec10"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("245", "00", [("a", "Title")]),
                m.Field_("246", "3 ", [("a", "Variant"), ("9", "292259")]),
            ],
        )
        src = tmp_path / "sub9.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([str(src), "-o", str(out), "--no-remove-subfield-9-authority-id", "--log", str(log)])
        assert rc == 0
        results = m.repair_text(m._read_text(str(out)))
        field = next(f for f in results[0].fields if f.tag == "246")
        assert field.subfields == [("a", "Variant"), ("9", "292259")]  # left exactly as read


# ---------------------------------------------------------------------------
# normalize_smart_characters -- typographic Unicode -> plain ASCII
# ---------------------------------------------------------------------------

class TestAuthorityGuard:
    def _file(self, tmp_path):
        def rec(rid, rtype, title):
            leader = _SYNTHETIC_LEADER[:6] + rtype + _SYNTHETIC_LEADER[7:]
            return m.assemble_marc(m.ParsedRecord(
                leader=leader, entries=[],
                fields=[
                    m.Field_("001", None, None, content=rid),
                    m.Field_("008", None, None, content="x" * 40),
                    m.Field_("245", "10", [("a", title)]),
                ],
            ))
        src = tmp_path / "mixed.mrc"
        auth = rec("auth1", "z", "Authority heading")
        src.write_bytes(rec("bib1", "a", "A bib title") + auth)
        return src, auth

    def test_authority_record_set_aside_unchanged(self, tmp_path):
        src, auth = self._file(tmp_path)
        out = tmp_path / "out.mrc"
        log = tmp_path / "r.log"
        assert m.main([str(src), "-o", str(out), "--log", str(log)]) == 0
        assert b"auth1" not in out.read_bytes()
        assert open(m._authority_output_path(str(out)), "rb").read() == auth
        assert not os.path.exists(m._error_output_path(str(out)))
        assert "authority_record_not_repaired" in _resolve_log(log).read_text(encoding="utf-8")

    def test_split_bib_holdings_writes_authority_file(self, tmp_path):
        src, auth = self._file(tmp_path)
        counts = m.split_bib_holdings(
            str(src), str(tmp_path / "b.mrc"), str(tmp_path / "h.mrc"), str(tmp_path / "u.mrc"),
            authority_path=str(tmp_path / "a.mrc"),
        )
        assert counts == {"bib": 1, "holdings": 0, "unclassified": 0, "authority": 1}
        assert (tmp_path / "a.mrc").read_bytes() == auth
        assert not (tmp_path / "u.mrc").exists()

    def test_switch_off_restores_old_behaviour(self, tmp_path):
        src, auth = self._file(tmp_path)
        out = tmp_path / "out.mrc"
        assert m.main([str(src), "-o", str(out), "--no-check-authority-records",
                       "--log", str(tmp_path / "r.log")]) == 0
        assert b"auth1" in out.read_bytes()


class TestStripControlChars:
    def _parsed(self, text):
        return m.ParsedRecord(
            leader="000000000a" + "0" * 14, entries=[],
            fields=[m.Field_("245", "10", [("a", text)])],
        )

    def test_strips_nul(self):
        parsed = self._parsed("A\x00B")
        details = m.strip_control_chars(parsed)
        assert parsed.fields[0].subfields == [("a", "AB")]
        assert details == ["removed 1 NUL character(s) from =245 $a"]

    def test_strips_whole_esc_designation(self):
        parsed = self._parsed("A\x1b(BB\x1b$1C")
        details = m.strip_control_chars(parsed)
        assert parsed.fields[0].subfields == [("a", "ABC")]
        assert details == ["removed 2 ESC character(s) from =245 $a"]

    def test_lone_esc_and_clean_text(self):
        parsed = self._parsed("A\x1bB")
        m.strip_control_chars(parsed)
        assert parsed.fields[0].subfields == [("a", "AB")]
        clean = self._parsed("plain")
        assert m.strip_control_chars(clean) == []

    def test_control_fields_untouched(self):
        parsed = m.ParsedRecord(
            leader="0" * 24, entries=[],
            fields=[m.Field_("008", None, None, content="a\x00b")],
        )
        assert m.strip_control_chars(parsed) == []

    def test_switch_off_leaves_text(self, tmp_path):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER, entries=[],
            fields=[
                m.Field_("001", None, None, content="rec9"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("245", "10", [("a", "A\x00B")]),
            ],
        )
        src = tmp_path / "c.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        assert m.main([str(src), "-o", str(out), "--no-strip-control-chars",
                       "--log", str(tmp_path / "r.log")]) == 0
        assert b"\x00" in out.read_bytes().split(b"\x1e", 1)[1]

    def test_default_run_strips_and_logs(self, tmp_path):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER, entries=[],
            fields=[
                m.Field_("001", None, None, content="rec8"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("245", "10", [("a", "A\x00B\x1b(B")]),
            ],
        )
        src = tmp_path / "c.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        log = tmp_path / "r.log"
        assert m.main([str(src), "-o", str(out), "--log", str(log)]) == 0
        results = m.repair_text(m._read_text(str(out)))
        f245 = next(f for f in results[0].fields if f.tag == "245")
        assert f245.subfields == [("a", "AB")]
        assert "stripped_control_chars" in _resolve_log(log).read_text(encoding="utf-8")


class TestNormalizeSmartCharacters:
    def test_replaces_curly_quotes_and_em_dash(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("520", "  ", [("a", "It’s “great”—really.")])],
        )
        details = m.normalize_smart_characters(parsed)
        assert len(details) == 1
        assert parsed.fields[0].subfields == [("a", "It's \"great\"--really.")]

    def test_leaves_plain_ascii_untouched(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("520", "  ", [("a", "Nothing fancy here.")])],
        )
        details = m.normalize_smart_characters(parsed)
        assert details == []
        assert parsed.fields[0].subfields == [("a", "Nothing fancy here.")]

    def test_control_fields_are_normalized_too(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("500", None, None, content="odd’ content")],
        )
        details = m.normalize_smart_characters(parsed)
        assert len(details) == 1
        assert parsed.fields[0].content == "odd' content"

    def test_nonbreaking_space_and_soft_hyphen(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("520", "  ", [("a", "a b­c")])],
        )
        m.normalize_smart_characters(parsed)
        assert parsed.fields[0].subfields == [("a", "a bc")]

    def test_stays_summary_only_even_with_log_full(self, tmp_path):
        # normalized_smart_characters is INFORMATIONAL -- never listed
        # in full, not even via --log-full.
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="rec6"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("520", "  ", [("a", "It’s great.")]),
            ],
        )
        src = tmp_path / "smart.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([
            str(src), "-o", str(out), "--log-full", "normalized_smart_characters",
            "--log", str(log),
        ])
        assert rc == 0
        content = _resolve_log(log).read_text(encoding="utf-8")
        assert not _detail_line_marker("normalized_smart_characters").search(content)
        assert "=== INFORMATIONAL: normalized_smart_characters ===" in content
        results = m.repair_text(m._read_text(str(out)))
        title_field = next(f for f in results[0].fields if f.tag == "520")
        assert title_field.subfields == [("a", "It's great.")]

    def test_no_normalize_smart_characters_flag_skips_it(self, tmp_path):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="rec5"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("520", "  ", [("a", "It’s great.")]),
            ],
        )
        src = tmp_path / "smart.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([
            str(src), "-o", str(out), "--no-normalize-smart-characters", "--log", str(log),
        ])
        assert rc == 0
        results = m.repair_text(m._read_text(str(out)))
        title_field = next(f for f in results[0].fields if f.tag == "520")
        assert title_field.subfields == [("a", "It’s great.")]


# ---------------------------------------------------------------------------
# find_and_fix_mojibake -- double-encoded UTF-8
# ---------------------------------------------------------------------------

class TestRecordEncoding:
    def _parsed(self, leader9, data):
        return m.ParsedRecord(
            leader="000000000" + leader9 + "0" * 14, entries=[],
            fields=[m.Field_("245", "10", [("a", data)])],
        )

    def test_blank_leader_valid_utf8_is_relabelled(self):
        p = self._parsed(" ", "Caf\u00c3\u00a9")  # bytes C3 A9 widened to Latin-1
        assert m.reinterpret_utf8_record(p, "latin-1") == "relabelled"
        assert p.fields[0].subfields == [("a", "Caf\u00e9")]
        assert p.leader[9] == "a"

    def test_utf8_leader_widened_is_fixed_silently(self):
        p = self._parsed("a", "\u00f0\u009f\u0098\u0080")
        assert m.reinterpret_utf8_record(p, "latin-1") == "widened"
        assert p.fields[0].subfields == [("a", "\U0001F600")]

    def test_real_marc8_and_latin1_left_alone(self):
        for data in ("Caf\u00e9", "A\u00e2e", "x\u00c3\u00a9\x1b(B"):
            p = self._parsed(" ", data)
            assert m.reinterpret_utf8_record(p, "latin-1") is None
            assert p.leader[9] == " "

    def test_esc_in_another_subfield_blocks_relabelling(self):
        # GTU: a title with a MARC-8 escape plus a UTF-8-looking 300 subfield.
        p = m.ParsedRecord(
            leader="000000000 0" + "0" * 13, entries=[],
            fields=[
                m.Field_("245", "10", [("a", "Abendlap\x1bp+\x1bsndische")]),
                m.Field_("300", "  ", [("a", "xii, 866 p., [1] \u00c2\u00a1. of plates")]),
            ],
        )
        assert m.reinterpret_utf8_record(p, "latin-1") is None
        assert p.leader[9] == " "
        assert p.fields[1].subfields == [("a", "xii, 866 p., [1] \u00c2\u00a1. of plates")]

    def _mixed(self):
        return m.ParsedRecord(
            leader="000000000 0" + "0" * 13, entries=[],
            fields=[
                m.Field_("245", "10", [("a", "Abendlap\x1bp+\x1bsndische")]),
                m.Field_("260", "  ", [("a", "K\u00c3\u00b6ln"), ("b", "x\u00e8ay")]),
                m.Field_("300", "  ", [("a", "xii p.")]),
            ],
        )

    def test_mixed_record_utf8_subfield_decoded_per_field(self):
        p = self._mixed()
        found = []
        changed, _ = m.transcode_marc8_to_utf8(p, utf8_per_field=True, utf8_fields=found)
        assert changed and p.leader[9] == "a"
        assert p.fields[1].subfields[0] == ("a", "K\u00f6ln")        # UTF-8 field kept
        assert p.fields[1].subfields[1] == ("b", "x\u00e4y")         # MARC-8 umlaut + a
        assert p.fields[0].subfields[0][1].startswith("Abendlap")    # ESC field transcoded
        assert "\x1b" not in p.fields[0].subfields[0][1]
        assert found == ["=260 $a"]

    def test_per_field_off_keeps_old_behaviour(self):
        p = self._mixed()
        m.transcode_marc8_to_utf8(p)
        assert p.fields[1].subfields[0][1] != "K\u00f6ln"

    def test_per_field_needs_esc_somewhere(self):
        p = m.ParsedRecord(
            leader="000000000 0" + "0" * 13, entries=[],
            fields=[m.Field_("260", "  ", [("a", "K\u00c3\u00b6ln")])],
        )
        m.transcode_marc8_to_utf8(p, utf8_per_field=True)
        assert p.fields[0].subfields[0][1] != "K\u00f6ln"

    def test_utf8_file_is_not_touched(self):
        p = self._parsed(" ", "Caf\u00c3\u00a9")
        assert m.reinterpret_utf8_record(p, "utf-8") is None

    def test_dangling_accent_is_reported(self):
        p = self._parsed(" ", "Caf\u00e9")
        details = m.find_dangling_marc8_accents(p)
        assert len(details) == 1 and "E9" in details[0]

    def test_accent_before_letter_or_utf8_record_not_reported(self):
        assert m.find_dangling_marc8_accents(self._parsed(" ", "Caf\u00e2e")) == []
        assert m.find_dangling_marc8_accents(self._parsed("a", "Caf\u00e9")) == []

    def test_end_to_end_mixed_file(self, tmp_path):
        def rec(rid, leader9, raw_title):
            parsed = m.ParsedRecord(
                leader=_SYNTHETIC_LEADER[:9] + leader9 + _SYNTHETIC_LEADER[10:], entries=[],
                fields=[
                    m.Field_("001", None, None, content=rid),
                    m.Field_("008", None, None, content="x" * 40),
                    m.Field_("245", "10", [("a", raw_title)]),
                ],
            )
            return m.assemble_marc(parsed)
        src = tmp_path / "mixed.mrc"
        # record 1: blank leader, real UTF-8 bytes; record 2: blank leader, Latin-1 e-acute
        # at the end (invalid UTF-8, forces the whole file to be read as Latin-1)
        data = rec("r1", " ", "Caf\u00c3\u00a9 x") + rec("r2", " ", "Caf\u00e9")
        src.write_bytes(data)
        out = tmp_path / "out.mrc"
        log = tmp_path / "r.log"
        assert m.main([str(src), "-o", str(out), "--log", str(log)]) == 0
        results = m.repair_text(m._read_text(str(out)))
        titles = [next(f for f in r.fields if f.tag == "245").subfields[0][1] for r in results]
        assert titles[0] == "Caf\u00e9 x"
        text = _resolve_log(log).read_text(encoding="utf-8")
        assert "relabelled_utf8_record" in text
        assert "dropped_dangling_marc8_accent" in text


class TestMarkerAccents:
    """Lost accent behind the superscript-plus marker, restored from the same file."""

    @staticmethod
    def _index(tmp_path, body: bytes):
        from marc_repair_lib.marc8 import build_marker_accent_index
        p = tmp_path / "x.mrc"
        p.write_bytes(body)
        return build_marker_accent_index(str(p), "latin-1")

    @staticmethod
    def _fix(index, text, leader9="a"):
        from marc_repair_lib.marc8 import fix_marc8_marker_accents
        p = m.ParsedRecord(
            leader="000000000" + leader9 + "0" * 14, entries=[],
            fields=[m.Field_("245", "10", [("a", text)])],
        )
        details = fix_marc8_marker_accents(p, index)
        return p.fields[0].subfields[0][1], details

    def test_restored_when_file_spells_word_correctly_twice(self, tmp_path):
        body = b"Abendl\xe8andische x Abendl\xe8andische y Abendla\x1bp+\x1bsndische"
        index = self._index(tmp_path, body)
        text, details = self._fix(index, "Abendla\u207andische")
        assert text == "Abendl\u00e4ndische"
        assert len(details) == 1 and "Abendla+ndische -> Abendl\u00e4ndische" in details[0]

    def test_capital_letter_keeps_case(self, tmp_path):
        index = self._index(tmp_path, b"\xe8Uber \xe8Uberblick \xe8Uberblick \xe8Uberblick")
        text, _ = self._fix(index, "U\u207aberblick")
        assert text == "\u00dcberblick"

    def test_single_spelling_is_not_enough(self, tmp_path):
        index = self._index(tmp_path, b"Abendl\xe8andische")
        assert self._fix(index, "Abendla\u207andische")[0] == "Abendla\u207andische"

    def test_conflicting_accents_are_left_alone(self, tmp_path):
        body = b"Abendl\xe8andische Abendl\xe8andische Abendl\xe2andische Abendl\xe2andische"
        index = self._index(tmp_path, body)
        assert self._fix(index, "Abendla\u207andische")[0] == "Abendla\u207andische"

    def test_short_words_need_more_spellings(self, tmp_path):
        few = self._index(tmp_path, b"f\xe8ur " * 9)
        assert self._fix(few, "fu\u207ar")[0] == "fu\u207ar"
        enough = self._index(tmp_path, b"f\xe8ur " * 10)
        assert self._fix(enough, "fu\u207ar")[0] == "f\u00fcr"
        four = self._index(tmp_path, b"Tr\xe8aume " * 2 + b"w\xe8ahr " * 3)
        assert self._fix(four, "wa\u207ahr")[0] == "w\u00e4hr"
        assert self._fix(four, "Tra\u207aume")[0] == "Tr\u00e4ume"

    def test_unknown_word_and_non_utf8_record_untouched(self, tmp_path):
        index = self._index(tmp_path, b"Abendl\xe8andische Abendl\xe8andische")
        assert self._fix(index, "Zeitschrifte\u207an")[0] == "Zeitschrifte\u207an"
        assert self._fix(index, "Abendla\u207andische", leader9=" ")[0] == "Abendla\u207andische"

    def test_index_is_empty_for_a_utf8_file(self, tmp_path):
        from marc_repair_lib.marc8 import build_marker_accent_index
        p = tmp_path / "x.mrc"
        p.write_bytes(b"Abendl\xe8andische")
        assert build_marker_accent_index(str(p), "utf-8") == {}

    def test_end_to_end_log_and_switch(self, tmp_path):
        def rec(rid, title):
            parsed = m.ParsedRecord(
                leader=_SYNTHETIC_LEADER[:9] + " " + _SYNTHETIC_LEADER[10:], entries=[],
                fields=[
                    m.Field_("001", None, None, content=rid),
                    m.Field_("008", None, None, content="x" * 40),
                    m.Field_("245", "10", [("a", title)]),
                ],
            )
            return m.assemble_marc(parsed)
        src = tmp_path / "marker.mrc"
        src.write_bytes(
            rec("r1", "Abendl\xe8andische x") + rec("r2", "Abendl\xe8andische y")
            + rec("r3", "Abendla\x1bp+\x1bsndische z") + rec("r4", "Caf\xe9")
        )
        out = tmp_path / "out.mrc"
        log = tmp_path / "r.log"
        assert m.main([str(src), "-o", str(out), "--log", str(log)]) == 0
        results = m.repair_text(m._read_text(str(out)))
        titles = [next(f for f in r.fields if f.tag == "245").subfields[0][1] for r in results]
        assert titles[2] == "Abendl\u00e4ndische z"
        assert "restored_marc8_marker_accent" in _resolve_log(log).read_text(encoding="utf-8")
        out2 = tmp_path / "out2.mrc"
        assert m.main([str(src), "-o", str(out2), "--log", str(tmp_path / "r2.log"),
                       "--no-fix-marc8-marker-accents"]) == 0
        titles2 = [next(f for f in r.fields if f.tag == "245").subfields[0][1]
                   for r in m.repair_text(m._read_text(str(out2)))]
        assert "\u207a" in titles2[2]


class TestChunkedWholeFileScans:
    """The whole-file evidence scans stream the file in record-aligned chunks,
    so a tiny chunk size must give exactly the same index as one big read."""

    @staticmethod
    def _file(tmp_path, encoding):
        recs = []
        for i in range(40):
            body = ("T\xe8ubingen Jos\u00e9 Abendla\x1bp+\x1bsndische %d" % i)
            if encoding == "utf-8":
                body = "Jos\u00e9 Jos\u00e2e M\u00fcnchen %d" % i
            recs.append(("\x1f" + "a" + body + "\x1e").encode(encoding, "replace") + b"\x1d")
        p = tmp_path / "x.mrc"
        p.write_bytes(b"".join(recs))
        return str(p)

    @pytest.mark.parametrize("chunk", [7, 50, 1000])
    def test_all_three_indexes_match_unchunked(self, tmp_path, monkeypatch, chunk):
        from marc_repair_lib import marc8
        latin = self._file(tmp_path, "latin-1")
        utf = tmp_path / "u.mrc"
        utf.write_bytes(open(self._file(tmp_path, "utf-8"), "rb").read())
        full = (marc8.build_marc8_corpus_index(latin, "latin-1"),
                marc8.build_marker_accent_index(latin, "latin-1"),
                marc8.build_misread_accent_index(str(utf), "utf-8"))
        monkeypatch.setattr(marc8, "_SCAN_CHUNK_BYTES", chunk)
        small = (marc8.build_marc8_corpus_index(latin, "latin-1"),
                 marc8.build_marker_accent_index(latin, "latin-1"),
                 marc8.build_misread_accent_index(str(utf), "utf-8"))
        assert small == full
        assert full[2]  # the UTF-8 scan found words, so the comparison means something

    def test_progress_shown_only_for_slow_scans(self, tmp_path, monkeypatch, capsys):
        from marc_repair_lib import marc8
        p = self._file(tmp_path, "utf-8")
        monkeypatch.setattr(marc8, "_SCAN_CHUNK_BYTES", 200)
        marc8.build_misread_accent_index(p, "utf-8")
        assert "%" not in capsys.readouterr().err  # fast scan: silent
        clock = iter(x * 20.0 for x in range(10_000))
        monkeypatch.setattr(marc8.time, "perf_counter", lambda: next(clock))
        marc8.build_misread_accent_index(p, "utf-8")
        err = capsys.readouterr().err
        assert "100%" in err and "MB)" in err

    def test_missing_final_terminator_still_scanned(self, tmp_path, monkeypatch):
        from marc_repair_lib import marc8
        monkeypatch.setattr(marc8, "_SCAN_CHUNK_BYTES", 5)
        p = tmp_path / "t.mrc"
        p.write_bytes("\x1faM\u00fcnchen\x1e".encode("utf-8"))
        assert marc8.build_misread_accent_index(str(p), "utf-8") == {"m\u00fcnchen": 1}


class TestMisreadMarc8Accents:
    """A MARC-8 accent byte read as a Latin-1 letter, fixed only with same-file evidence."""

    @staticmethod
    def _counts(tmp_path, text: str):
        from marc_repair_lib.marc8 import build_misread_accent_index
        p = tmp_path / "x.mrc"
        p.write_bytes(text.encode("utf-8"))
        return build_misread_accent_index(str(p), "utf-8")

    @staticmethod
    def _fix(counts, text, leader9="a"):
        from marc_repair_lib.marc8 import fix_misread_marc8_accents
        p = m.ParsedRecord(
            leader="000000000" + leader9 + "0" * 14, entries=[],
            fields=[m.Field_("245", "10", [("a", text)])],
        )
        details = fix_misread_marc8_accents(p, counts)
        return p.fields[0].subfields[0][1], details

    def test_rewritten_even_when_damaged_form_is_commoner(self, tmp_path):
        counts = self._counts(tmp_path, "Jos\u00e9 Jos\u00e9 " + "Jos\u00e2e " * 9)
        text, details = self._fix(counts, "San Jos\u00e2e, Costa")
        assert text == "San Jos\u00e9, Costa"
        assert details and "Jos\u00e2e -> Jos\u00e9" in details[0]

    def test_decomposed_input_is_handled(self, tmp_path):
        counts = self._counts(tmp_path, "Jos\u00e9 Jos\u00e9 Jos\u00e9")
        assert self._fix(counts, "Josa\u0302e")[0] == "Jos\u00e9"

    def test_natural_accents_are_not_touched(self, tmp_path):
        counts = self._counts(tmp_path, "Montr\u00e9al Montr\u00e9al Montr\u00e9al Am\u00e9rica")
        assert self._fix(counts, "Montr\u00e9al")[0] == "Montr\u00e9al"
        assert self._fix(counts, "Am\u00e9rica")[0] == "Am\u00e9rica"

    def test_one_correct_spelling_is_enough(self, tmp_path):
        counts = self._counts(tmp_path, "Jos\u00e9 Jos\u00e2e")
        assert self._fix(counts, "Jos\u00e2e")[0] == "Jos\u00e9"

    def test_no_evidence_no_change(self, tmp_path):
        counts = self._counts(tmp_path, "Jos\u00e2e Jos\u00e2e")
        assert self._fix(counts, "Jos\u00e2e")[0] == "Jos\u00e2e"

    def test_marc8_leader_untouched_and_empty_index_for_latin1(self, tmp_path):
        from marc_repair_lib.marc8 import build_misread_accent_index
        counts = self._counts(tmp_path, "Jos\u00e9 " * 3)
        assert self._fix(counts, "Jos\u00e2e", leader9=" ")[0] == "Jos\u00e2e"
        p = tmp_path / "y.mrc"
        p.write_bytes(b"x")
        assert build_misread_accent_index(str(p), "latin-1") == {}

    def test_end_to_end_log_and_switch(self, tmp_path):
        def rec(rid, title):
            parsed = m.ParsedRecord(
                leader=_SYNTHETIC_LEADER[:9] + "a" + _SYNTHETIC_LEADER[10:], entries=[],
                fields=[
                    m.Field_("001", None, None, content=rid),
                    m.Field_("008", None, None, content="x" * 40),
                    m.Field_("245", "10", [("a", title)]),
                ],
            )
            return m.assemble_marc(parsed)
        src = tmp_path / "misread.mrc"
        src.write_bytes(b"".join(
            rec(f"r{i}", "Jos\u00e9 x") for i in range(3)) + rec("r9", "Jos\u00e2e y"))
        out = tmp_path / "out.mrc"
        log = tmp_path / "r.log"
        assert m.main([str(src), "-o", str(out), "--log", str(log)]) == 0
        results = m.repair_text(m._read_text(str(out)))
        titles = [next(f for f in r.fields if f.tag == "245").subfields[0][1] for r in results]
        assert titles[3] == "Jos\u00e9 y"
        assert "fixed_misread_marc8_accent" in _resolve_log(log).read_text(encoding="utf-8")
        out2 = tmp_path / "out2.mrc"
        assert m.main([str(src), "-o", str(out2), "--log", str(tmp_path / "r2.log"),
                       "--no-fix-misread-marc8-accents"]) == 0
        titles2 = [next(f for f in r.fields if f.tag == "245").subfields[0][1]
                   for r in m.repair_text(m._read_text(str(out2)))]
        assert titles2[3] == "Jos\u00e2e y"


class TestMojibakeLatin1ControlChars:
    def test_four_byte_emoji_read_as_latin1_is_repaired(self):
        latin1_form = "\u00f0\u009f\u0098\u0080"  # F0 9F 98 80 as Latin-1
        assert m._fix_mojibake("Title " + latin1_form) == "Title \U0001F600"

    def test_cp1252_form_still_repaired(self):
        assert m._fix_mojibake("\u00f0\u0178\u02dc\u20ac") == "\U0001F600"

    def test_valid_emoji_untouched(self):
        assert m._fix_mojibake("Title \U0001F600") is None

    def test_file_with_invalid_utf8_record_keeps_emoji(self, tmp_path):
        def rec(rid, title):
            return m.ParsedRecord(
                leader=_SYNTHETIC_LEADER, entries=[],
                fields=[
                    m.Field_("001", None, None, content=rid),
                    m.Field_("008", None, None, content="x" * 40),
                    m.Field_("245", "10", [("a", title)]),
                ],
            )
        src = tmp_path / "mixed.mrc"
        src.write_bytes(
            m.assemble_marc(rec("bad1", "Bad \udcffbyte"))
            + m.assemble_marc(rec("emo1", "Emoji \U0001F600"))
        )
        out = tmp_path / "out.mrc"
        assert m.main([str(src), "-o", str(out), "--log", str(tmp_path / "r.log")]) == 0
        assert "Emoji \U0001F600".encode("utf-8") in out.read_bytes()


class TestFindAndFixMojibake:
    def _record(self, data, leader9="a"):
        leader = list(_SYNTHETIC_LEADER)
        leader[9] = leader9
        return m.ParsedRecord(
            leader="".join(leader),
            entries=[],
            fields=[m.Field_("500", "  ", [("a", data)])],
        )

    def test_fixes_double_encoded_copyright_symbol(self):
        # "©2024" (U+00A9, U+00E9 doesn't apply here) double-encoded:
        # © is UTF-8 bytes 0xC2 0xA9, mis-read as cp1252 gives "Â©"
        parsed = self._record("Â©2024")
        details = m.find_and_fix_mojibake(parsed)
        assert len(details) == 1
        assert parsed.fields[0].subfields == [("a", "©2024")]

    def test_fixes_double_encoded_eszett(self):
        # "Großbritannien" -- ß is UTF-8 bytes 0xC3 0x9F; mis-read as
        # cp1252 (not strict latin-1, where 0x9F is an unprintable
        # control code) gives "GroÃŸbritannien" with a capital Y-with-
        # diaeresis standing in for ß. This is why cp1252, not latin-1,
        # is used for the reverse re-encode in _fix_mojibake.
        parsed = self._record("GroÃŸbritannien")
        details = m.find_and_fix_mojibake(parsed)
        assert len(details) == 1
        assert parsed.fields[0].subfields == [("a", "Großbritannien")]

    def test_leaves_normal_text_untouched(self):
        parsed = self._record("Ordinary title with no issues.")
        assert m.find_and_fix_mojibake(parsed) == []

    def test_skips_records_still_declaring_marc8(self):
        # the marker characters can legitimately appear as raw ANSEL
        # byte values in real MARC-8 -- must not be "fixed" there
        parsed = self._record("GroÃŸbritannien", leader9=" ")
        assert m.find_and_fix_mojibake(parsed) == []
        assert parsed.fields[0].subfields == [("a", "GroÃŸbritannien")]

    def test_control_field_mojibake(self):
        leader = list(_SYNTHETIC_LEADER)
        parsed = m.ParsedRecord(
            leader="".join(leader),
            entries=[],
            fields=[m.Field_("500", None, None, content="GroÃŸbritannien")],
        )
        details = m.find_and_fix_mojibake(parsed)
        assert len(details) == 1
        assert parsed.fields[0].content == "Großbritannien"

    def test_fixes_undefined_cp1252_byte(self):
        # "A with acute" is UTF-8 C3 81; cp1252 leaves 0x81 undefined, so
        # the double-encoded form is "Ã" + U+0081 and Python's cp1252
        # codec can't re-encode it -- the "sloppy" fallback must.
        parsed = self._record("Ãrpád")
        assert len(m.find_and_fix_mojibake(parsed)) == 1
        assert parsed.fields[0].subfields == [("a", "Árpád")]

    def test_fixes_other_lead_bytes(self):
        # Polish l-stroke (C5 82), Cyrillic (D0 9C D0 BE), CJK (E6 97 A5)
        cases = {
            "Å‚ódÅº": "łódź",
            "ÐœÐ¾Ñ": "Мос",
            "æ—¥æœ¬": "日本",
        }
        for bad, good in cases.items():
            parsed = self._record(bad)
            assert len(m.find_and_fix_mojibake(parsed)) == 1, bad
            assert parsed.fields[0].subfields == [("a", good)], bad

    def test_fixes_mojibake_next_to_correct_non_cp1252_text(self):
        # the genuine "l-stroke" can't be encoded as cp1252, which used
        # to block the whole subfield; only the damaged run is touched
        parsed = self._record("Łódź and GroÃŸbritannien")
        assert len(m.find_and_fix_mojibake(parsed)) == 1
        assert parsed.fields[0].subfields == [("a", "Łódź and Großbritannien")]

    def test_guard_skips_non_latin_run_inside_correct_non_latin_text(self):
        # real GTU case: garbled-but-Arabic field where "Þ·" happens to be
        # valid UTF-8 for a Thaana letter -- leave the whole field alone
        text = "إجخح ♭ج ائ؟ج إŁÞ·إ® ة♭· ج Ø· ةح"
        parsed = self._record(text)
        assert m.find_and_fix_mojibake(parsed) == []
        assert parsed.fields[0].subfields == [("a", text)]

    def test_guard_still_fixes_punctuation_next_to_real_hebrew(self):
        # smart-quote mojibake decodes to punctuation, not a non-Latin
        # letter, so real Hebrew in the same subfield doesn't block it
        parsed = self._record("שלום â€œNationsâ€")
        assert len(m.find_and_fix_mojibake(parsed)) == 1
        assert parsed.fields[0].subfields == [("a", "שלום “Nations”")]

    def test_guard_allows_non_latin_mojibake_in_latin_text(self):
        parsed = self._record("Title: ÐœÐ¾Ñ (Moscow)")
        assert len(m.find_and_fix_mojibake(parsed)) == 1
        assert parsed.fields[0].subfields == [("a", "Title: Мос (Moscow)")]

    def test_fixes_double_double_encoding(self):
        once = "café".encode("utf-8").decode("cp1252")
        twice = once.encode("utf-8").decode("cp1252")
        assert twice != once
        parsed = self._record(twice)
        assert len(m.find_and_fix_mojibake(parsed)) == 1
        assert parsed.fields[0].subfields == [("a", "café")]

    def test_leaves_legitimate_accents_and_symbols_untouched(self):
        for text in ("Ñandú", "Ångström ©", "Çà et là", "Þórr ß", "naïve — café"):
            parsed = self._record(text)
            assert m.find_and_fix_mojibake(parsed) == [], text
            assert parsed.fields[0].subfields == [("a", text)], text

    def test_no_fix_mojibake_flag_skips_it(self, tmp_path):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="rec4"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("500", "  ", [("a", "GroÃŸbritannien")]),
            ],
        )
        src = tmp_path / "moji.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        rc = m.main([str(src), "-o", str(out), "--no-fix-mojibake"])
        assert rc == 0
        results = m.repair_text(m._read_text(str(out)))
        field = next(f for f in results[0].fields if f.tag == "500")
        assert field.subfields == [("a", "GroÃŸbritannien")]


# ---------------------------------------------------------------------------
# strip_duplicate_non_repeatable_fields
# ---------------------------------------------------------------------------

class TestStripDuplicateNonRepeatableFields:
    def test_removes_second_245_keeps_first(self):
        # real production example: record u52599, a second "245"
        # containing only an edition statement (should have been 250)
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("245", "14", [("a", "The geology of Nashville /")]),
                m.Field_("245", "  ", [("a", "2nd ed.")]),
            ],
        )
        details = m.strip_duplicate_non_repeatable_fields(parsed, {"245"})
        assert len(details) == 1
        assert "2nd ed." in details[0]
        assert "POSSIBLE DATA LOSS" in details[0]
        assert "NO DATA LOSS" not in details[0]
        remaining = [f for f in parsed.fields if f.tag == "245"]
        assert len(remaining) == 1
        assert remaining[0].subfields == [("a", "The geology of Nashville /")]

    def test_exact_duplicate_field_flagged_no_data_loss(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("245", "14", [("a", "The geology of Nashville /")]),
                m.Field_("245", "14", [("a", "The geology of Nashville /")]),
            ],
        )
        details = m.strip_duplicate_non_repeatable_fields(parsed, {"245"})
        assert len(details) == 1
        assert "NO DATA LOSS - fields are exact duplicates" in details[0]

    def test_long_title_body_truncated_in_detail(self):
        long_title = (
            "The geology of Nashville and surrounding Davidson "
            "County, a very long subtitle that goes on and on /"
        )
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("245", "14", [("a", long_title)]),
                m.Field_("245", "14", [("a", long_title)]),
            ],
        )
        details = m.strip_duplicate_non_repeatable_fields(parsed, {"245"})
        assert len(details) == 1
        assert long_title not in details[0]
        assert "The geology of Nashvi..." in details[0]

    def test_short_body_not_truncated(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("245", "14", [("a", "The geology of Nashville /")]),
                m.Field_("245", "  ", [("a", "2nd ed.")]),
            ],
        )
        details = m.strip_duplicate_non_repeatable_fields(parsed, {"245"})
        assert "2nd ed." in details[0]
        removed_part = details[0].split("\tkept ")[0]
        assert "..." not in removed_part

    def test_other_duplicates_follow_the_winning_005(self):
        # newest 005 is the 2nd one, so the 2nd 008 and 245 are kept too
        # even though the 1st 008 has the later date-entered
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("005", None, None, content="20100101000000.0"),
                m.Field_("005", None, None, content="20200101000000.0"),
                m.Field_("008", None, None, content="990101" + "a" * 34),
                m.Field_("008", None, None, content="800101" + "b" * 34),
                m.Field_("245", "10", [("a", "Old")]),
                m.Field_("245", "10", [("a", "New")]),
            ],
        )
        m.strip_duplicate_non_repeatable_fields(
            parsed, {"005", "008", "245"})
        by_tag = {f.tag: f for f in parsed.fields}
        assert by_tag["005"].content == "20200101000000.0"
        assert by_tag["008"].content.startswith("800101")
        assert by_tag["245"].subfields == [("a", "New")]

    def test_001_and_003_keep_own_rules_despite_005(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="u12345"),
                m.Field_("001", None, None, content="ocn999"),
                m.Field_("003", None, None, content="OCoLC"),
                m.Field_("003", None, None, content="301198"),
                m.Field_("005", None, None, content="20100101000000.0"),
                m.Field_("005", None, None, content="20200101000000.0"),
            ],
        )
        m.strip_duplicate_non_repeatable_fields(
            parsed, {"001", "003", "005"})
        by_tag = {f.tag: f for f in parsed.fields}
        assert by_tag["001"].content == "u12345"
        assert by_tag["003"].content == "OCoLC"
        assert by_tag["005"].content == "20200101000000.0"

    def test_detail_names_kept_and_removed_field(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("005", None, None, content="20160727050707.0"),
                m.Field_("005", None, None, content="20131014022724.0"),
            ],
        )
        details = m.strip_duplicate_non_repeatable_fields(parsed, {"005"})
        assert details[0].startswith(
            "removed duplicate =005  20131014022724.0"
            "\tkept =005  20160727050707.0")
        assert "(non-repeatable field)" not in details[0]

    def test_exact_duplicate_control_field_flagged_no_data_loss(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("005", None, None, content="20200101120000.0"),
                m.Field_("005", None, None, content="20200101120000.0"),
            ],
        )
        details = m.strip_duplicate_non_repeatable_fields(parsed, {"005"})
        assert len(details) == 1
        assert "NO DATA LOSS - fields are exact duplicates" in details[0]

    def test_leaves_single_occurrence_alone(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("245", "00", [("a", "Title.")])],
        )
        assert m.strip_duplicate_non_repeatable_fields(parsed, {"245"}) == []
        assert len(parsed.fields) == 1

    def test_leaves_tags_not_in_the_list_alone(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("650", " 0", [("a", "Subject one")]),
                m.Field_("650", " 0", [("a", "Subject two")]),
            ],
        )
        assert m.strip_duplicate_non_repeatable_fields(parsed, {"245"}) == []
        assert len(parsed.fields) == 2

    def test_sirsi_duplicate_001_keeps_the_one_starting_with_u(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="ocm12345678"),
                m.Field_("003", None, None, content="SIRSI"),
                m.Field_("001", None, None, content="u508261"),
            ],
        )
        details = m.strip_duplicate_non_repeatable_fields(parsed, {"001"})
        assert len(details) == 1
        assert "ocm12345678" in details[0]
        remaining = [f for f in parsed.fields if f.tag == "001"]
        assert len(remaining) == 1
        assert remaining[0].content == "u508261"

    def test_sirsi_check_is_case_insensitive(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="ocm12345678"),
                m.Field_("003", None, None, content="sirsi"),
                m.Field_("001", None, None, content="U508261"),
            ],
        )
        m.strip_duplicate_non_repeatable_fields(parsed, {"001"})
        remaining = [f for f in parsed.fields if f.tag == "001"]
        assert remaining[0].content == "U508261"

    def test_non_sirsi_duplicate_001_keeps_first_as_usual(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="ocm12345678"),
                m.Field_("003", None, None, content="OCoLC"),
                m.Field_("001", None, None, content="u508261"),
            ],
        )
        m.strip_duplicate_non_repeatable_fields(parsed, {"001"})
        remaining = [f for f in parsed.fields if f.tag == "001"]
        assert remaining[0].content == "ocm12345678"

    def test_duplicate_005_keeps_most_recent(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("005", None, None, content="20200101120000.0"),
                m.Field_("005", None, None, content="20240615093000.0"),
            ],
        )
        details = m.strip_duplicate_non_repeatable_fields(parsed, {"005"})
        assert len(details) == 1
        assert "20200101120000.0" in details[0]
        remaining = [f for f in parsed.fields if f.tag == "005"]
        assert remaining[0].content == "20240615093000.0"

    def test_duplicate_005_tie_keeps_first(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("005", None, None, content="20240615093000.0"),
                m.Field_("005", None, None, content="20240615093000.0"),
            ],
        )
        m.strip_duplicate_non_repeatable_fields(parsed, {"005"})
        remaining = [f for f in parsed.fields if f.tag == "005"]
        assert len(remaining) == 1

    def test_duplicate_008_keeps_most_recent_by_date_entered(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("008", None, None, content="000101s2000    xxu           000 0 eng d"),
                m.Field_("008", None, None, content="240615s2024    xxu           000 0 eng d"),
            ],
        )
        details = m.strip_duplicate_non_repeatable_fields(parsed, {"008"})
        assert len(details) == 1
        remaining = [f for f in parsed.fields if f.tag == "008"]
        assert remaining[0].content.startswith("240615")

    def test_duplicate_008_tie_keeps_first(self):
        content = "240615s2024    xxu           000 0 eng d"
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("008", None, None, content=content),
                m.Field_("008", None, None, content=content),
            ],
        )
        m.strip_duplicate_non_repeatable_fields(parsed, {"008"})
        remaining = [f for f in parsed.fields if f.tag == "008"]
        assert len(remaining) == 1

    def test_sirsi_but_none_start_with_u_falls_back_to_first(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="ocm12345678"),
                m.Field_("003", None, None, content="SIRSI"),
                m.Field_("001", None, None, content="ocm99999999"),
            ],
        )
        m.strip_duplicate_non_repeatable_fields(parsed, {"001"})
        remaining = [f for f in parsed.fields if f.tag == "001"]
        assert remaining[0].content == "ocm12345678"

    def test_no_strip_flag_leaves_duplicates(self, tmp_path):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="rec3"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("245", "14", [("a", "Real title /")]),
                m.Field_("245", "  ", [("6", "880-01"), ("a", "2nd title")]),
            ],
        )
        src = tmp_path / "dup245.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        rc = m.main([
            str(src), "-o", str(out), "--no-strip-duplicate-non-repeatable-fields",
        ])
        assert rc == 0
        results = m.repair_text(m._read_text(str(out)))
        remaining = [f for f in results[0].fields if f.tag == "245"]
        assert len(remaining) == 2


# ---------------------------------------------------------------------------
# fix_008_length
# ---------------------------------------------------------------------------

class TestFix008Length:
    def test_pads_short_008(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("008", None, None, content="x" * 30)],
        )
        details = m.fix_008_length(parsed)
        assert len(details) == 1
        assert "padded" in details[0]
        field008 = parsed.fields[0]
        assert len(field008.content) == 40
        assert field008.content == "x" * 30 + " " * 10

    def test_truncates_long_008(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("008", None, None, content="x" * 45)],
        )
        details = m.fix_008_length(parsed)
        assert len(details) == 1
        assert "truncated" in details[0]
        assert parsed.fields[0].content == "x" * 40

    def test_leaves_correct_length_alone(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("008", None, None, content="x" * 40)],
        )
        assert m.fix_008_length(parsed) == []


# ---------------------------------------------------------------------------
# Detect-only checks: find_invalid_indicator_values,
# find_invalid_bibliographic_level, find_dangling_880_links,
# find_invalid_isbn_issn_checksums -- no fix, no CLI wiring of their own
# to speak of (see TestLogInformational and each function's own
# --check-*/--log-* flag tests elsewhere for that), so grouped here as
# one class of small, purely-detection unit tests.
# ---------------------------------------------------------------------------

class TestDetectOnlyChecks:
    # -- find_invalid_indicator_values --

    def test_flags_non_digit_non_blank_indicator(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("245", "X0", [("a", "Title.")])],
        )
        findings = m.find_invalid_indicator_values(parsed)
        assert len(findings) == 1
        assert findings[0][0] == "invalid_indicator_value"
        # detail includes both indicators together, not just the bad one,
        # so a reader has the full context without going back to the record
        assert "'X0'" in findings[0][1]

    def test_does_not_flag_digits_or_blanks(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("650", " 0", [("a", "Subject")])],
        )
        assert m.find_invalid_indicator_values(parsed) == []

    def test_does_not_flag_locally_defined_9xx_fields(self):
        # real false-positive found: this tool's own remap_999_to_945
        # sets indicators "ff" on 945, which isn't a digit/blank but
        # also isn't wrong -- MARC21 doesn't define indicator meanings
        # for the 900-999 locally-defined range at all.
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("945", "ff", [("i", "12345")])],
        )
        assert m.find_invalid_indicator_values(parsed) == []

    def test_indicator_values_control_fields_are_skipped(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("008", None, None, content="x" * 40)],
        )
        assert m.find_invalid_indicator_values(parsed) == []

    # -- find_dangling_880_links --

    def test_flags_reference_to_missing_field(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("880", "1 ", [("6", "245-01"), ("a", "Some title")])],
        )
        findings = m.find_dangling_880_links(parsed)
        assert len(findings) == 1
        assert findings[0][0] == "dangling_880_link"

    def test_does_not_flag_valid_880_reference(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[
                m.Field_("245", "00", [("a", "Title.")]),
                m.Field_("880", "1 ", [("6", "245-01"), ("a", "Some title")]),
            ],
        )
        assert m.find_dangling_880_links(parsed) == []

    # -- find_invalid_isbn_issn_checksums --

    def test_flags_bad_isbn10_checksum(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("020", "  ", [("a", "0596000271")])],  # wrong check digit
        )
        findings = m.find_invalid_isbn_issn_checksums(parsed)
        assert len(findings) == 1

    def test_valid_isbn10_not_flagged(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("020", "  ", [("a", "0596000278")])],
        )
        assert m.find_invalid_isbn_issn_checksums(parsed) == []

    def test_valid_isbn13_not_flagged(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("020", "  ", [("a", "9780596000271")])],
        )
        assert m.find_invalid_isbn_issn_checksums(parsed) == []

    def test_flags_bad_issn_checksum(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("022", "  ", [("a", "03785956")])],  # wrong check digit
        )
        findings = m.find_invalid_isbn_issn_checksums(parsed)
        assert len(findings) == 1

    def test_valid_issn_not_flagged(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("022", "  ", [("a", "0378-5955")])],  # real ISSN
        )
        assert m.find_invalid_isbn_issn_checksums(parsed) == []

    def test_ignores_non_isbn_length_values(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("020", "  ", [("z", "cancelled, no valid form")])],
        )
        assert m.find_invalid_isbn_issn_checksums(parsed) == []

    # -- find_856_missing_u (applies to both bib and holdings records) --

    def test_flags_856_with_no_u(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("856", "40", [("z", "Available online")])],
        )
        findings = m.find_856_missing_u(parsed)
        assert len(findings) == 1
        assert "(has no $u subfield)" in findings[0]

    def test_does_not_flag_856_with_u(self):
        parsed = m.ParsedRecord(
            leader="0" * 24,
            entries=[],
            fields=[m.Field_("856", "40", [("u", "https://example.org/resource")])],
        )
        assert m.find_856_missing_u(parsed) == []

    # -- recode_856_missing_u --

    @staticmethod
    def _recode(subfields):
        f = m.Field_("856", "41", subfields)
        parsed = m.ParsedRecord(leader="0" * 24, entries=[], fields=[f])
        return m.recode_856_missing_u(parsed), f.subfields

    def test_recodes_stray_u_prefix(self):
        for code, data in [("a", "u http://x.org/a"), ("a", "$u http://x.org/a"),
                           ("i", "u http://x.org/a")]:
            details, subs = self._recode([(code, data), ("3", "TOC")])
            assert subs == [("u", "http://x.org/a"), ("3", "TOC")]
            assert len(details) == 1

    def test_recombines_a_u_and_h(self):
        _, subs = self._recode([("a", "u"), ("h", "ttps://x.org/a"), ("z", "n")])
        assert subs == [("u", "https://x.org/a"), ("z", "n")]

    def test_recodes_url_whose_first_letter_became_the_subfield_code(self):
        details, subs = self._recode([("h", "ttps://quod.lib.umich.edu/u/x"), ("3", "Online")])
        assert subs == [("u", "https://quod.lib.umich.edu/u/x"), ("3", "Online")]
        assert "lost first letter restored" in details[0]
        assert self._recode([("w", "ww.x.org/a")])[1] == [("u", "https://www.x.org/a")]

    def test_fixed_856_entries_are_counted_not_listed(self, tmp_path):
        path = str(tmp_path / "log.log")
        entries = [
            m.LogEntry("bib_856_missing_u", True, "t", 1, "b1", "=856 fixed -- NO DATA LOSS"),
            m.LogEntry("bib_856_missing_u", True, "t", 2, "b2", "=856 fixed -- NO DATA LOSS"),
            m.LogEntry("bib_856_missing_u", False, "t", 3, "b3", "=856 stuck -- DATA LOSS"),
        ]
        m.write_log(path, entries, active_categories={"bib_856_missing_u"})
        content = open(path, encoding="utf-8").read()
        assert "2 record(s) recoded to $u -- NO DATA LOSS (not listed)" in content
        assert "b3" in content and "b1" not in content and "b2" not in content

    def test_recodes_bare_url_in_a_or_z(self):
        assert self._recode([("a", "http://x.org/a"), ("z", "note")])[1][0] == (
            "u", "http://x.org/a")
        assert self._recode([("z", "http://x.org/a")])[1] == [("u", "http://x.org/a")]

    def test_recodes_bare_url_in_h(self):
        assert self._recode([("h", "http://x.org/a")])[1] == [("u", "http://x.org/a")]

    def test_recodes_bare_url_in_any_subfield(self):
        for code in ("y", "3", "x", "q", "2"):
            assert self._recode([(code, "http://x.org/a")])[1] == [
                ("u", "http://x.org/a")]

    def test_adds_https_to_www(self):
        details, subs = self._recode([("a", "www.x.org")])
        assert subs == [("u", "https://www.x.org")]
        assert "https:// scheme added" in details[0]

    def test_leaves_ambiguous_alone(self):
        for subs in ([("a", "see http://x.org/a")], [("a", "see www.x.org")],
                     [("a", "http://x.org/a"), ("z", "http://x.org/b")],
                     [("z", "Available online")]):
            details, after = self._recode(list(subs))
            assert details == [] and after == subs


class TestBib856MissingUCli:
    """bib_856_missing_u runs unconditionally (no flag to disable it,
    same as holdings' own holdings_856_missing_u -- see
    test_marc_repair_holdings.py's test_856_missing_u_flagged_needs_review)
    and is never auto-fixed: this tool has no way to invent a real URL."""

    def test_runs_by_default_and_is_not_fixed(self, tmp_path):
        src = tmp_path / "in.mrc"
        src.write_bytes(m.assemble_marc(m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="rec2"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("245", "00", [("a", "Title.")]),
                m.Field_("856", "40", [
                    ("z", "Available online"),
                    ("a", "Fulltext EBSCOhost database"),
                ]),
            ],
        )))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([str(src), "-o", str(out), "--log", str(log)])
        assert rc == 0
        content = _resolve_log(log).read_text(encoding="utf-8")
        assert "=== NEEDS REVIEW: bib_856_missing_u ===" in content
        assert "has no $u subfield" in content
        parsed = m.read_intact_record(out.read_bytes().decode("utf-8"))
        f856 = next(f for f in parsed.fields if f.tag == "856")
        # flagged only, never fixed -- field left exactly as-is
        assert ("a", "Fulltext EBSCOhost database") in f856.subfields
        assert not any(code == "u" for code, _ in f856.subfields)

    def test_does_not_flag_856_with_u(self, tmp_path):
        src = tmp_path / "in.mrc"
        src.write_bytes(m.assemble_marc(m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="rec1"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("245", "00", [("a", "Title.")]),
                m.Field_("856", "40", [("u", "https://example.org/resource")]),
            ],
        )))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([str(src), "-o", str(out), "--log", str(log), "--log-zero"])
        assert rc == 0
        content = _resolve_log(log).read_text(encoding="utf-8")
        # with --log-zero the category gets a header+count (it's always active --
        # see active_categories in main()), but with zero matches here
        assert "=== NEEDS REVIEW: bib_856_missing_u ===" in content
        assert "=== 0 record(s) ===" in content.split("bib_856_missing_u")[1]


class TestSourceSystemIdentifierCheck:
    """--source-system: Sierra records need a 907 $a (no fallback to 001),
    any other system needs a 001; a record without one is UNFIXABLE."""

    @staticmethod
    def _rec(*ids):
        fields = [m.Field_(t, "  ", [("a", v)]) if t == "907" else m.Field_(t, None, None, content=v)
                  for t, v in ids]
        fields += [m.Field_("008", None, None, content="x" * 40),
                   m.Field_("245", "00", [("a", "Title.")])]
        return m.ParsedRecord(leader=_SYNTHETIC_LEADER, entries=[], fields=fields)

    def test_reason_sierra_requires_907a_no_001_fallback(self):
        assert m.missing_identifier_reason(self._rec(("001", "123")), "sierra")
        assert m.missing_identifier_reason(self._rec(("907", ".b1")), "sierra") is None

    def test_reason_other_requires_001(self):
        assert m.missing_identifier_reason(self._rec(("907", ".b1")), "other")
        assert m.missing_identifier_reason(self._rec(("001", "123")), "other") is None

    def test_reason_skipped_without_source_system(self):
        assert m.missing_identifier_reason(self._rec(), None) is None

    @pytest.mark.parametrize("system, good, bad", [
        ("sierra", ("907", ".b1"), ("001", "oclc1")),
        ("other", ("001", "id1"), ("907", ".b2")),
    ])
    def test_cli_diverts_record_missing_identifier(self, tmp_path, system, good, bad):
        src = tmp_path / "in.mrc"
        src.write_bytes(m.assemble_marc(self._rec(good)) + m.assemble_marc(self._rec(bad)))
        out = tmp_path / "out.mrc"
        rc = m.main([str(src), "-o", str(out), "--source-system", system,
                     "--log", str(tmp_path / "run.log"), "--log-zero"])
        assert rc == 1
        assert m.count_records(str(out)) == 1
        assert m.count_records(str(tmp_path / "out_error.mrc")) == 1
        log_text = next(tmp_path.glob("run_*.log")).read_text()
        assert "=== UNFIXABLE: record_identifier_required ===" in log_text
        assert "=== UNFIXABLE: unfixable ===\n" in log_text
        assert "record has no identifier" in log_text


class TestNonStandardMarcFields:
    """non_standard_marc_fields: report-only, on by default, bib records
    only. Lists the first 5 occurrences of each non-standard tag (tag by
    tag, in order), then "and N more <tag>"."""

    _ids = itertools.count(1)

    @staticmethod
    def _rec(extra):
        return m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                # unique 001 per record: an identifier-less bib is diverted
                # as UNFIXABLE, and a repeated one logs duplicate_identifier
                m.Field_("001", None, None, content=f"nsf{next(TestNonStandardMarcFields._ids)}"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("245", "00", [("a", "Title.")]),
                *extra,
            ],
        )

    def _run(self, tmp_path, records, *extra_args):
        src = tmp_path / "in.mrc"
        src.write_bytes(b"".join(m.assemble_marc(r) for r in records))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        assert m.main([str(src), "-o", str(out), "--log", str(log), *extra_args]) == 0
        return _resolve_log(log).read_text(encoding="utf-8"), out

    def test_load_standard_marc_fields(self, tmp_path):
        p = tmp_path / "f.txt"
        p.write_text("# c\n[standard]\n245 | TITLE\n590 | LOCAL\n\n[obsolete]\n009 | OLD\n")
        assert m.load_standard_marc_fields(str(p)) == ({"245", "590"}, {"009"})

    def test_field_preview_format(self):
        f = m.Field_("605", " 0", [("a", "Underground Railroad"), ("x", "History")])
        assert m.field_preview(f) == "$a Underground Railr..."
        short = m.Field_("620", "10", [("a", "Friends")])
        assert m.field_preview(short) == "$a Friends"
        ctl = m.Field_("004", None, None, content="y" * 30)
        assert m.field_preview(ctl) == "y" * 20 + "..."

    def test_tally_skips_standard_9xx_and_nonnumeric(self):
        t = m.NonStandardFieldTally({"001", "245", "008"}, {"009"})
        rec = self._rec([
            m.Field_("999", "  ", [("a", "x")]),
            m.Field_("AB1", "  ", [("a", "x")]),
            m.Field_("605", " 0", [("a", "Methodism")]),
            m.Field_("009", None, None, content="old"),
        ])
        assert t.check(rec) == ["=605 $a Methodism", "=009 old"]
        assert t.records_with_any == 1 and t.obsolete == {"009"}

    def test_cli_per_tag_blocks_cap_and_obsolete(self, tmp_path):
        recs = [
            self._rec([m.Field_("241", " 0", [("a", f"Series {n}")])] +
                      ([m.Field_("605", " 0", [("a", "Methodism")])] if n == 0 else []))
            for n in range(8)
        ]
        content, out = self._run(tmp_path, recs)
        # the main log no longer carries this block; it has its own report
        assert "non_standard_marc_fields" not in content
        sup = open(glob.glob(str(tmp_path / "run_*_non_standard_fields.txt"))[0],
                   encoding="utf-8").read()
        assert sup.index("--- 241 [OBSOLETE]: 8 instance(s) in 8 record(s) ---") < \
            sup.index("--- 605: 1 instance(s) in 1 record(s) ---")
        # report only: output still has the fields
        data = out.read_bytes()
        assert data.count(b"Series ") == 8 and b"Methodism" in data

    def test_cli_supplemental_file_lists_every_occurrence(self, tmp_path):
        recs = [
            self._rec([m.Field_("241", " 0", [("a", f"Series {n}")])])
            for n in range(8)
        ]
        content, _ = self._run(tmp_path, recs)
        assert "non_standard_marc_fields" not in content  # kept out of the log
        files = glob.glob(str(tmp_path / "run_*_non_standard_fields.txt"))
        assert len(files) == 1
        sup = open(files[0], encoding="utf-8").read()
        assert "--- 241 [OBSOLETE]: 8 instance(s) in 8 record(s) ---" in sup
        assert sup.count("\t#") == 8
        assert "more 241" not in sup

    def test_content_hint_and_tag_hint_labels(self):
        lang = m.Field_("014", "  ", [("a", "ger"), ("h", "fre")])
        assert "041" in m.content_hint(lang)
        assert m.content_hint(m.Field_("014", "  ", [("a", "12345")])) == ""
        assert "092" in m.content_hint(m.Field_("592", "  ", [("a", "813.6")]))
        hints = {"350": "020 $c", "691": "Local subject."}
        assert m.tag_hint("350", True, hints) == "Obsolete tag, consider moving to 020 $c."
        assert m.tag_hint("691", False, hints) == "Local subject."
        assert m.tag_hint("305", True, hints) == ""

    def test_378_is_standard(self):
        std, _ = m.load_standard_marc_fields(m.DEFAULT_STANDARD_MARC_FIELDS_FILE)
        assert {"371", "378"} <= std

    def test_cli_supplement_has_labels(self, tmp_path):
        recs = [self._rec([m.Field_("350", "  ", [("a", "14.00")]),
                           m.Field_("014", "  ", [("a", "ger"), ("h", "fre")])])]
        self._run(tmp_path, recs)
        sup = open(glob.glob(str(tmp_path / "run_*_non_standard_fields.txt"))[0],
                   encoding="utf-8").read()
        assert "	>> Obsolete tag, consider moving to 020 $c." in sup
        assert "=014 $a ger $h fre  <== Should this be 041" in sup

    def test_cli_no_supplemental_file_when_nothing_non_standard(self, tmp_path):
        self._run(tmp_path, [self._rec([])])
        assert not glob.glob(str(tmp_path / "*_non_standard_fields.txt"))

    def test_cli_nothing_non_standard_gets_zero_header(self, tmp_path):
        content, _ = self._run(tmp_path, [self._rec([])], "--log-zero")
        assert "non_standard_marc_fields" not in content

    def test_cli_opt_out_flag(self, tmp_path):
        content, _ = self._run(
            tmp_path, [self._rec([m.Field_("605", " 0", [("a", "x")])])],
            "--no-check-non-standard-fields",
        )
        assert "non_standard_marc_fields" not in content.split("\n\n", 1)[1]


# ---------------------------------------------------------------------------
# CLI-default-behavior wiring, parametrized across categories that share
# the same shape of test: build one triggering record, run `main` with a
# given set of extra flags, check the log for required/forbidden
# substrings, then check one thing about the repaired output. Categories
# whose verification needs more than that (branching logic, multiple
# records, etc.) keep their own dedicated test instead -- see e.g.
# TestFixInvalidTags.test_runs_by_default_via_cli_picking_an_unused_9xx.
# ---------------------------------------------------------------------------

@dataclass
class _CliDefaultCase:
    id: str
    build: Callable[[], bytes]
    verify: Callable[[list], bool]
    extra_cli_args: list = field(default_factory=list)
    required_log_substrings: list = field(default_factory=list)
    forbidden_log_substrings: list = field(default_factory=list)
    requires_pymarc: bool = False


def _detail_line_marker(category: str) -> re.Pattern:
    """Pattern that only matches when `category` has an actual
    per-record detail line logged in full -- not just its header+count
    (LogEntry.render() no longer repeats the category name on every
    row, since it's already stated once in the category's own header
    right above; see LogEntry.render's own comment). Matches the
    category's header (section line, description -- possibly wrapped
    across several "=== ..." lines, see `_write_description_header`
    -- then count line) followed immediately by a row starting with a
    tab -- the only thing that can immediately follow the count line
    when at least one record was actually listed."""
    return re.compile(
        rf"=== [^\n]*: {re.escape(category)}(?: \([^)\n]*\))? ===\n"
        rf"(?:=== [^\n]*\n)+?"
        rf"=== \d+ record\(s\)(?: - [^\n]*)? ===\n"
        rf"\t"
    )


def _run_cli_default_case(case: "_CliDefaultCase", tmp_path):
    if case.requires_pymarc:
        pytest.importorskip("pymarc")
    src = tmp_path / "in.mrc"
    src.write_bytes(case.build())
    out = tmp_path / "out.mrc"
    log = tmp_path / "run.log"
    rc = m.main([str(src), "-o", str(out), *case.extra_cli_args, "--log", str(log)])
    assert rc == 0
    resolved_log = _resolve_log(log)
    content = resolved_log.read_text(encoding="utf-8") if resolved_log.exists() else ""
    for substring in case.required_log_substrings:
        if isinstance(substring, re.Pattern):
            assert substring.search(content)
        else:
            assert substring in content
    for substring in case.forbidden_log_substrings:
        if isinstance(substring, re.Pattern):
            assert not substring.search(content)
        else:
            assert substring not in content
    results = m.repair_text(m._read_text(str(out)))
    assert case.verify(results)


def _build_corrupted_entry_map_record() -> bytes:
    parsed = m.ParsedRecord(
        leader=_SYNTHETIC_LEADER,
        entries=[],
        fields=[m.Field_("001", None, None, content="case1"), m.Field_("008", None, None, content="x" * 40)],
    )
    raw = bytearray(m.assemble_marc(parsed))
    raw[20:24] = b"45x0"
    return bytes(raw)


_NOT_LOGGED_UNLESS_FLAGGED_CASES = [
    _CliDefaultCase(
        id="leader_byte_defaulted",
        build=lambda: m.assemble_marc(m.ParsedRecord(
            leader=_VALID_LEADER[:5] + "0" + _VALID_LEADER[6:],
            entries=[],
            fields=[m.Field_("001", None, None, content="case2"), m.Field_("008", None, None, content="x" * 40)],
        )),
        required_log_substrings=["=== INFORMATIONAL: leader_byte_defaulted ==="],
        forbidden_log_substrings=[_detail_line_marker("leader_byte_defaulted")],
        verify=lambda results: results[0].leader[5] == "c",
    ),
    _CliDefaultCase(
        id="fixed_mojibake",
        build=lambda: m.assemble_marc(m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="case11"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("500", "  ", [("a", "GroÃŸbritannien")]),
            ],
        )),
        required_log_substrings=[
            "=== INFORMATIONAL: fixed_mojibake (character encoding issue) ===",
        ],
        forbidden_log_substrings=[_detail_line_marker("fixed_mojibake")],
        verify=lambda results: (
            next(f for f in results[0].fields if f.tag == "500").subfields
            == [("a", "Großbritannien")]
        ),
    ),
    _CliDefaultCase(
        id="leader_entry_map_fixed",
        build=_build_corrupted_entry_map_record,
        required_log_substrings=["=== INFORMATIONAL: leader_entry_map_fixed ==="],
        forbidden_log_substrings=[_detail_line_marker("leader_entry_map_fixed")],
        verify=lambda results: m.assemble_marc(results[0])[20:24] == b"4500",
    ),
    _CliDefaultCase(
        id="transcoded_marc8",
        build=lambda: m.assemble_marc(m.ParsedRecord(
            leader=_SYNTHETIC_LEADER[:9] + " " + _SYNTHETIC_LEADER[10:],
            entries=[],
            fields=[
                m.Field_("001", None, None, content="case12"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("100", "1 ", [("a", "Bal\xe5asim, \xf2Hasan.")]),
            ],
        )),
        forbidden_log_substrings=[_detail_line_marker("transcoded_marc8")],
        verify=lambda results: results[0].leader[9] == "a",
        requires_pymarc=True,
    ),
    _CliDefaultCase(
        id="normalized_subfield_9_to_0",
        build=lambda: m.assemble_marc(m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="case13"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("500", "  ", [("a", "Note"), ("9", "123456")]),
            ],
        )),
        forbidden_log_substrings=[_detail_line_marker("normalized_subfield_9_to_0")],
        verify=lambda results: (
            next(f for f in results[0].fields if f.tag == "500").subfields
            == [("a", "Note"), ("9", "123456")]  # deprecated rewrite is off by default
        ),
    ),
    _CliDefaultCase(
        id="normalized_smart_characters",
        build=lambda: m.assemble_marc(m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="case14"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("520", "  ", [("a", "It’s great.")]),
            ],
        )),
        forbidden_log_substrings=[_detail_line_marker("normalized_smart_characters")],
        verify=lambda results: (
            next(f for f in results[0].fields if f.tag == "520").subfields
            == [("a", "It's great.")]
        ),
    ),
]

_FIXED_REQUIRES_ATTENTION_CASES = [
    _CliDefaultCase(
        id="removed_non_repeatable_duplicate",
        build=lambda: m.assemble_marc(m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="case15"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("245", "14", [("a", "Real title /")]),
                m.Field_("245", "  ", [("6", "880-01"), ("a", "2nd title")]),
            ],
        )),
        required_log_substrings=[
            "=== FIXED/REQUIRES ATTENTION: removed_non_repeatable_duplicate ===",
            "2nd title",
        ],
        verify=lambda results: len([f for f in results[0].fields if f.tag == "245"]) == 1,
    ),
    _CliDefaultCase(
        id="removed_non_repeatable_duplicate_exact_duplicate_summarized",
        build=lambda: m.assemble_marc(m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="case16"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("245", "14", [("a", "Real title /")]),
                m.Field_("245", "14", [("a", "Real title /")]),
            ],
        )),
        required_log_substrings=[
            "=== FIXED/REQUIRES ATTENTION: removed_non_repeatable_duplicate ===",
            "1 record(s) where the fields are exact duplicates -- NO DATA LOSS",
        ],
        forbidden_log_substrings=["removed duplicate =245"],
        verify=lambda results: len([f for f in results[0].fields if f.tag == "245"]) == 1,
    ),
    _CliDefaultCase(
        id="invalid_bibliographic_level",
        build=lambda: m.assemble_marc(m.ParsedRecord(
            leader=_SYNTHETIC_LEADER[:7] + "9" + _SYNTHETIC_LEADER[8:],
            entries=[],
            fields=[
                m.Field_("001", None, None, content="case17"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("245", "00", [("a", "Title.")]),
            ],
        )),
        required_log_substrings=[
            "=== NEEDS REVIEW: invalid_bibliographic_level ===",
            _detail_line_marker("invalid_bibliographic_level"),
        ],
        verify=lambda results: results[0].leader[7] == "m",
    ),
    _CliDefaultCase(
        id="fixed_008_length",
        build=lambda: m.assemble_marc(m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="case18"),
                m.Field_("008", None, None, content="x" * 35),
                m.Field_("245", "00", [("a", "Title.")]),
            ],
        )),
        required_log_substrings=["=== INFORMATIONAL: fixed_008_length ==="],
        verify=lambda results: (
            len(next(f for f in results[0].fields if f.tag == "008").content) == 40
        ),
    ),
    _CliDefaultCase(
        id="added_default_245",
        build=lambda: m.assemble_marc(m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[m.Field_("001", None, None, content="case3"), m.Field_("008", None, None, content="x" * 40)],
        )),
        required_log_substrings=[
            "=== NEEDS REVIEW: added_default_245 ===",
            _detail_line_marker("added_default_245"),
        ],
        verify=lambda results: (
            next(f for f in results[0].fields if f.tag == "245").subfields
            == [("a", "No title")]
        ),
    ),
    _CliDefaultCase(
        id="added_default_008",
        build=lambda: m.assemble_marc(m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[m.Field_("001", None, None, content="case4"), m.Field_("245", "00", [("a", "Title.")])],
        )),
        required_log_substrings=[
            "=== INFORMATIONAL: added_default_008 ===",
            "records were missing the required 008. This was added:",
            "available upon request",
        ],
        verify=lambda results: (
            next(f for f in results[0].fields if f.tag == "008").content
            == m.DEFAULT_008_CONTENT
        ),
    ),
]


class TestFixInvalidBibliographicLevel:
    def test_defaults_invalid_byte_07(self):
        leader = _VALID_LEADER[:7] + "9" + _VALID_LEADER[8:]
        parsed = m.ParsedRecord(leader=leader, entries=[], fields=[])
        details = m.fix_invalid_bibliographic_level(parsed)
        assert len(details) == 1
        assert parsed.leader[7] == "m"

    def test_valid_byte_07_left_alone(self):
        parsed = m.ParsedRecord(leader=_VALID_LEADER, entries=[], fields=[])
        assert m.fix_invalid_bibliographic_level(parsed) == []
        assert parsed.leader == _VALID_LEADER

    def test_custom_default(self):
        leader = _VALID_LEADER[:7] + "9" + _VALID_LEADER[8:]
        parsed = m.ParsedRecord(leader=leader, entries=[], fields=[])
        m.fix_invalid_bibliographic_level(parsed, default="s")
        assert parsed.leader[7] == "s"


class TestCliDefaultBehaviors:
    """Each fix/detect category runs by default (or not) and gets logged
    by default (or not) in one of two shapes -- see the case tables
    above. This exercises that CLI wiring once per category without
    repeating the same four-step test body for each one."""

    @pytest.mark.parametrize("case", _NOT_LOGGED_UNLESS_FLAGGED_CASES, ids=lambda c: c.id)
    def test_runs_by_default_but_not_logged_unless_flagged(self, case, tmp_path):
        _run_cli_default_case(case, tmp_path)

    @pytest.mark.parametrize("case", _FIXED_REQUIRES_ATTENTION_CASES, ids=lambda c: c.id)
    def test_runs_by_default_logged_as_fixed_requires_attention(self, case, tmp_path):
        _run_cli_default_case(case, tmp_path)


_B2_LEXICON = {
    "gocke": {"göcke": 3},
    "konig": {"könig": 4},
    "offentliche": {"öffentliche": 5},
}


class TestFixMarc8B2Umlaut:
    """0xB2 = a whole destroyed umlaut vowel; only filled when a word list
    backs it, the record shows German evidence, and nothing else in the
    subfield is still corrupted. See `fix_marc8_b2_umlaut`."""

    JUNK = "\x1bp+\x1bs\xb2"

    def _record(self, raw_a, lang="ger", tag="500"):
        leader = list(_SYNTHETIC_LEADER)
        leader[9] = " "  # declare MARC-8
        f008 = "0" * 35 + lang + "d"
        return m.ParsedRecord(
            leader="".join(leader),
            entries=[],
            fields=[m.Field_("008", None, None, content=f008),
                    m.Field_(tag, "  ", [("a", raw_a)])],
        )

    def test_fills_confirmed_word_and_transcodes_to_umlaut(self):
        parsed = self._record(f"Von G{self.JUNK}cke")
        details = m.fix_marc8_b2_umlaut(parsed, _B2_LEXICON)
        assert len(details) == 1
        m.transcode_marc8_to_utf8(parsed)
        assert parsed.fields[1].subfields == [("a", "Von Göcke")]

    def test_word_start_after_space_is_capitalized_when_sentence_start(self):
        parsed = self._record(f"{self.JUNK}ffentliche Hand")
        m.fix_marc8_b2_umlaut(parsed, _B2_LEXICON)
        m.transcode_marc8_to_utf8(parsed)
        assert parsed.fields[1].subfields == [("a", "Öffentliche Hand")]

    def test_lowercase_after_lowercase_word_and_after_hyphen(self):
        parsed = self._record(f"die {self.JUNK}ffentliche")
        m.fix_marc8_b2_umlaut(parsed, _B2_LEXICON)
        m.transcode_marc8_to_utf8(parsed)
        assert parsed.fields[1].subfields == [("a", "die öffentliche")]
        parsed = self._record(f"staatlich-{self.JUNK}ffentliche")
        m.fix_marc8_b2_umlaut(parsed, _B2_LEXICON)
        m.transcode_marc8_to_utf8(parsed)
        assert parsed.fields[1].subfields == [("a", "staatlich-öffentliche")]

    def test_needs_german_evidence(self):
        raw = f"Von G{self.JUNK}cke"
        parsed = self._record(raw, lang="eng")
        assert m.fix_marc8_b2_umlaut(parsed, _B2_LEXICON) == []
        assert parsed.fields[1].subfields == [("a", raw)]

    def test_041_german_counts_as_evidence(self):
        parsed = self._record(f"Von G{self.JUNK}cke", lang="eng")
        parsed.fields.append(m.Field_("041", "  ", [("a", "eng"), ("a", "ger")]))
        assert len(m.fix_marc8_b2_umlaut(parsed, _B2_LEXICON)) == 1

    def test_leaves_short_fragment_alone(self):
        raw = f"g{self.JUNK}"  # "g_" -- too short to trust
        parsed = self._record(raw)
        assert m.fix_marc8_b2_umlaut(parsed, {"ga": {"gä": 9}}) == []

    def test_leaves_word_with_too_little_support_alone(self):
        raw = f"G{self.JUNK}cke"
        parsed = self._record(raw)
        assert m.fix_marc8_b2_umlaut(parsed, {"gocke": {"göcke": 1}}) == []
        assert parsed.fields[1].subfields == [("a", raw)]

    def test_leaves_ambiguous_word_alone(self):
        raw = f"G{self.JUNK}cke"
        parsed = self._record(raw)
        lexicon = {"gocke": {"göcke": 3}, "gucke": {"gücke": 3}}
        assert m.fix_marc8_b2_umlaut(parsed, lexicon) == []

    def test_fills_gaps_even_when_other_escape_junk_remains(self):
        # The "skip the whole subfield if other escape junk remains" rule
        # was dropped (2026-10-08, HANDOFF.md) -- known regression risk
        # accepted by the user; see .b18157713 in HANDOFF.md's history.
        raw = f"G{self.JUNK}cke und K{self.JUNK}nig und G\x1bp+\x1bsxyz"
        parsed = self._record(raw)
        details = m.fix_marc8_b2_umlaut(parsed, _B2_LEXICON)
        assert len(details) == 1
        assert parsed.fields[1].subfields[0][1].endswith("G\x1bp+\x1bsxyz")

    def test_skipped_for_utf8_declared_record(self):
        parsed = self._record(f"Von G{self.JUNK}cke")
        parsed.leader = parsed.leader[:9] + "a" + parsed.leader[10:]
        assert m.fix_marc8_b2_umlaut(parsed, _B2_LEXICON) == []

    def test_load_lexicon_roundtrip(self, tmp_path):
        path = tmp_path / "lex.json"
        path.write_text(json.dumps(_B2_LEXICON), encoding="utf-8")
        assert m.load_b2_lexicon(str(path)) == _B2_LEXICON


# ---------------------------------------------------------------------------
# log previews (40 characters) and the 7xx/6xx recodes that run before
# missing-required-$a removal
# ---------------------------------------------------------------------------

def _rec(*fields):
    return m.ParsedRecord(leader=_VALID_LEADER, entries=[], fields=list(fields))


class TestLogPreviewLength:
    def test_removed_field_log_quotes_only_first_40_characters(self):
        long_text = "x" * 100
        parsed = _rec(m.Field_("650", " 0", [("z", long_text)]))
        details = m.strip_missing_required_a(parsed, {"650"})
        assert len(details) == 1
        assert "$z" + "x" * 38 + "..." in details[0]
        assert "x" * 39 not in details[0]

    def test_short_field_is_quoted_whole(self):
        parsed = _rec(m.Field_("650", " 0", [("z", "United States.")]))
        details = m.strip_missing_required_a(parsed, {"650"})
        assert "$zUnited States.\t" in details[0]
        assert "..." not in details[0]


class TestRecodeTitleOnly7xxTo730:
    def test_700_t_and_f_becomes_730_a_and_f(self):
        parsed = _rec(
            m.Field_("245", "00", [("a", "Misc")]),
            m.Field_("700", "1 ", [("t", "Sermon on cholera."), ("f", "1832")]),
            m.Field_("856", "40", [("u", "http://x")]),
        )
        details = m.recode_title_only_7xx_to_730(parsed)
        assert [f.tag for f in parsed.fields] == ["245", "730", "856"]
        new = parsed.fields[1]
        assert new.indicators == "02"
        assert new.subfields == [("a", "Sermon on cholera."), ("f", "1832")]
        assert len(details) == 1
        assert "=700" in details[0] and "=730" in details[0]

    def test_english_article_sets_nonfiling_count(self):
        parsed = _rec(
            m.Field_("008", None, None, content=" " * 35 + "eng" + " " * 2),
            m.Field_("700", "1 ", [("t", "The voice of truth")]),
            m.Field_("700", "1 ", [("t", "An address")]),
            m.Field_("700", "1 ", [("t", "Annual report")]),
        )
        m.recode_title_only_7xx_to_730(parsed)
        assert [f.indicators for f in parsed.fields[1:]] == ["42", "32", "02"]

    def test_no_nonfiling_count_for_non_english_record(self):
        parsed = _rec(
            m.Field_("008", None, None, content=" " * 35 + "por" + " " * 2),
            m.Field_("700", "1 ", [("t", "A voz")]),
        )
        m.recode_title_only_7xx_to_730(parsed)
        assert parsed.fields[1].indicators == "02"

    def test_punctuation_only_a_is_dropped_in_conversion(self):
        parsed = _rec(m.Field_("700", "0 ", [("a", "."), ("t", "Prerreforma")]))
        m.recode_title_only_7xx_to_730(parsed)
        assert parsed.fields[0].tag == "730"
        assert parsed.fields[0].subfields == [("a", "Prerreforma")]

    def test_710_and_711_are_converted_too(self):
        parsed = _rec(
            m.Field_("710", "2 ", [("t", "Some title")]),
            m.Field_("711", "2 ", [("t", "Other title")]),
        )
        m.recode_title_only_7xx_to_730(parsed)
        assert [f.tag for f in parsed.fields] == ["730", "730"]

    def test_placed_after_existing_730_before_higher_tags(self):
        parsed = _rec(
            m.Field_("700", "1 ", [("a", "Smith, J.")]),
            m.Field_("700", "1 ", [("t", "First")]),
            m.Field_("730", "02", [("a", "Existing")]),
            m.Field_("700", "1 ", [("t", "Second")]),
            m.Field_("830", " 0", [("a", "Series")]),
        )
        m.recode_title_only_7xx_to_730(parsed)
        assert [f.tag for f in parsed.fields] == ["700", "730", "730", "730", "830"]
        assert [f.subfields[0][1] for f in parsed.fields[1:4]] == [
            "Existing", "First", "Second",
        ]

    def test_field_with_real_a_is_untouched(self):
        parsed = _rec(m.Field_("700", "1 ", [("a", "Smith, J."), ("t", "Title")]))
        assert m.recode_title_only_7xx_to_730(parsed) == []
        assert parsed.fields[0].tag == "700"

    def test_name_subfields_without_a_are_not_converted(self):
        parsed = _rec(m.Field_("710", "2 ", [("b", "Th. M."), ("k", "Thesis.")]))
        assert m.recode_title_only_7xx_to_730(parsed) == []
        assert parsed.fields[0].tag == "710"

    def test_t_with_disallowed_subfield_is_not_converted(self):
        parsed = _rec(m.Field_("700", "1 ", [("t", "Title"), ("e", "author")]))
        assert m.recode_title_only_7xx_to_730(parsed) == []
        assert parsed.fields[0].tag == "700"

    def test_linked_880_field_is_not_converted(self):
        parsed = _rec(m.Field_("700", "1 ", [("6", "880-01"), ("t", "Title")]))
        assert m.recode_title_only_7xx_to_730(parsed) == []

    def test_log_quotes_only_first_40_characters(self):
        parsed = _rec(m.Field_("700", "1 ", [("t", "y" * 200)]))
        details = m.recode_title_only_7xx_to_730(parsed)
        assert "y" * 41 not in details[0]
        assert details[0].count("...") == 2


class TestRecode6xxBToA:
    def test_650_leading_b_becomes_a(self):
        parsed = _rec(
            m.Field_("650", " 0", [("b", "Philosophy"), ("v", "Early works to 1800")])
        )
        details = m.recode_6xx_b_to_a(parsed)
        assert parsed.fields[0].subfields == [
            ("a", "Philosophy"), ("v", "Early works to 1800"),
        ]
        assert len(details) == 1
        assert "650" in details[0]

    def test_650_with_real_a_is_untouched(self):
        parsed = _rec(m.Field_("650", " 0", [("a", "Ethics"), ("b", "Other")]))
        assert m.recode_6xx_b_to_a(parsed) == []
        assert parsed.fields[0].subfields == [("a", "Ethics"), ("b", "Other")]

    def test_600_b_is_not_recoded(self):
        parsed = _rec(m.Field_("600", "10", [("b", "II")]))
        assert m.recode_6xx_b_to_a(parsed) == []

    def test_b_not_first_is_not_recoded(self):
        parsed = _rec(m.Field_("650", " 0", [("x", "History"), ("b", "Philosophy")]))
        assert m.recode_6xx_b_to_a(parsed) == []

    def test_unrecoverable_f_only_650_is_left_for_removal(self):
        parsed = _rec(m.Field_("650", " 0", [("f", "MDP")]))
        assert m.recode_6xx_b_to_a(parsed) == []


class TestRecodePipeline:
    def _run(self, tmp_path, fields, *extra):
        parsed = _rec(
            m.Field_("001", None, None, content="997"),
            m.Field_("008", None, None, content="x" * 40),
            m.Field_("245", "00", [("a", "Some title.")]),
            *fields,
        )
        src = tmp_path / "bib.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        assert m.main([str(src), "-o", str(out), "--log", str(log), "--log-zero", *extra]) == 0
        content = _resolve_log(log).read_text(encoding="utf-8")
        out_parsed = m.read_intact_record(out.read_bytes().decode("utf-8"))
        return content, out_parsed

    @staticmethod
    def _count(content, category):
        """The N in `category`'s "=== N record(s) ===" (or "N instance(s)
        in M record(s)") header line."""
        hit = re.search(
            rf"=== [^\n]*: {category} ===\n(?:=== [^\n]*\n)+?"
            r"=== (\d+) (?:instance\(s\) in \d+ )?record\(s\)",
            content,
        )
        return int(hit.group(1))

    def _fields(self):
        return [
            m.Field_("650", " 0", [("b", "Philosophy"), ("v", "Early works")]),
            m.Field_("700", "1 ", [("t", "A pamphlet"), ("f", "1857")]),
        ]

    def test_recodes_run_by_default_instead_of_removal(self, tmp_path):
        content, out = self._run(tmp_path, self._fields())
        assert "recoded_title_only_7xx_to_730" in content
        assert "recoded_6xx_b_to_a" in content
        assert self._count(content, "recoded_title_only_7xx_to_730") == 1
        assert self._count(content, "recoded_6xx_b_to_a") == 1
        assert self._count(content, "field_removed_because_missing_a") == 0
        tags = [f.tag for f in out.fields]
        assert "730" in tags and "700" not in tags
        assert [f for f in out.fields if f.tag == "650"][0].subfields[0] == (
            "a", "Philosophy",
        )

    def test_flags_turn_recodes_off_and_fall_back_to_removal(self, tmp_path):
        content, out = self._run(
            tmp_path, self._fields(),
            "--no-recode-title-only-7xx", "--no-recode-6xx-b-to-a",
        )
        assert "=== FIXED/REQUIRES ATTENTION: recoded_" not in content
        # nothing is removed any more: the 650 loads, and the 700 still has name
        # subfields ($t, $f) so it loads too -- both are only flagged
        assert self._count(content, "missing_required_a_flagged") == 2
        tags = [f.tag for f in out.fields]
        assert "730" not in tags and "700" in tags and "650" in tags


class TestMoveDuplicate100To700:
    def test_extra_100_becomes_700_after_existing_700s(self):
        parsed = _rec(
            m.Field_("100", "1 ", [("a", "Wolfe, Tom")]),
            m.Field_("100", "1 ", [("a", "Kesey, Ken")]),
            m.Field_("700", "1 ", [("a", "Other, A.")]),
            m.Field_("856", "40", [("u", "http://x")]),
        )
        details = m.move_duplicate_100_to_700(parsed)
        assert [f.tag for f in parsed.fields] == ["100", "700", "700", "856"]
        assert parsed.fields[2].indicators == "1 "
        assert parsed.fields[2].subfields == [("a", "Kesey, Ken")]
        assert len(details) == 1 and "=100" in details[0] and "=700" in details[0]
        assert details[0].endswith("NO DATA LOSS")

    def test_blank_indicator_guessed_from_comma(self):
        parsed = _rec(
            m.Field_("100", "  ", [("a", "Hammer, Barry J")]),
            m.Field_("100", "  ", [("a", "Hammer, Max")]),
            m.Field_("100", "  ", [("a", "Shree Maa")]),
        )
        m.move_duplicate_100_to_700(parsed)
        assert [f.indicators for f in parsed.fields[1:]] == ["1 ", "0 "]

    def test_role_in_a_moves_to_e(self):
        parsed = _rec(
            m.Field_("100", "  ", [("a", "Daly, Pat (editor)")]),
            m.Field_("100", "  ", [("a", "Hendren, Trista (editor)")]),
        )
        m.move_duplicate_100_to_700(parsed)
        assert parsed.fields[1].subfields == [("a", "Hendren, Trista,"), ("e", "editor.")]

    def test_link_subfield_dropped_and_flagged(self):
        parsed = _rec(
            m.Field_("100", "1 ", [("a", "Wang, C. H.")]),
            m.Field_("100", "1 ", [("6", "880-01"), ("a", "Ye, Shan")]),
        )
        details = m.move_duplicate_100_to_700(parsed)
        assert parsed.fields[1].subfields == [("a", "Ye, Shan")]
        assert "dropped $6" in details[0] and details[0].endswith(" -- DATA LOSS")

    def test_exact_copy_and_no_a_are_left_for_removal(self):
        parsed = _rec(
            m.Field_("100", "1 ", [("a", "Wolfe, Tom")]),
            m.Field_("100", "1 ", [("a", "Wolfe, Tom")]),
            m.Field_("100", "1 ", [("e", "author")]),
        )
        assert m.move_duplicate_100_to_700(parsed) == []
        assert [f.tag for f in parsed.fields] == ["100", "100", "100"]

    def test_already_present_as_700_is_just_dropped(self):
        parsed = _rec(
            m.Field_("100", "1 ", [("a", "Wolfe, Tom")]),
            m.Field_("100", "1 ", [("a", "Kesey, Ken")]),
            m.Field_("700", "1 ", [("a", "Kesey, Ken")]),
        )
        details = m.move_duplicate_100_to_700(parsed)
        assert [f.tag for f in parsed.fields] == ["100", "700"]
        assert "already present" in details[0]

    def test_single_100_untouched(self):
        parsed = _rec(m.Field_("100", "1 ", [("a", "Wolfe, Tom")]))
        assert m.move_duplicate_100_to_700(parsed) == []


class TestMoveDuplicate245To246:
    @staticmethod
    def _two(second, first=None):
        return _rec(
            m.Field_("245", "10", first or [("a", "A dictionary of church music /"),
                                            ("c", "by J. R. Davidson")]),
            m.Field_("245", "10", second),
            m.Field_("250", "  ", [("a", "2nd ed.")]),
        )

    def test_variant_title_becomes_246(self):
        parsed = self._two([("a", "Protestant church music")])
        details = m.move_duplicate_245_to_246(parsed)
        assert [f.tag for f in parsed.fields] == ["245", "246", "250"]
        assert parsed.fields[1].indicators == "3 "
        assert parsed.fields[1].subfields == [("a", "Protestant church music")]
        assert len(details) == 1 and details[0].endswith("NO DATA LOSS")

    def test_ab_and_n_p_kept_other_subfields_dropped(self):
        parsed = self._two([("a", "Foundations :"), ("b", "newsmagazine"), ("k", "x")])
        details = m.move_duplicate_245_to_246(parsed)
        assert parsed.fields[1].subfields == [("a", "Foundations :"), ("b", "newsmagazine")]
        assert "dropped $k" in details[0] and details[0].endswith(" -- DATA LOSS")

    def test_lands_after_existing_246(self):
        parsed = self._two([("a", "Alt title")])
        parsed.fields.insert(2, m.Field_("246", "3 ", [("a", "Earlier")]))
        m.move_duplicate_245_to_246(parsed)
        assert [f.tag for f in parsed.fields] == ["245", "246", "246", "250"]
        assert parsed.fields[2].subfields == [("a", "Alt title")]

    @pytest.mark.parametrize("second", [
        [("a", "New York :"), ("b", "Harcourt"), ("c", "c1962")],  # has $c
        [("a", "Q in context II"), ("c", "Tiwald (ed.)")],  # separate title
        [("a", "Abridged ed")],  # edition statement -> 250
        [("a", "0 Choice & coercion :"), ("b", "birth control")],  # leaked indicator
        [("6", "880-01"), ("a", "Title")],  # 880 link
        [("n", "Volume 1,"), ("p", "The Royal Necropolis")],  # no $a
    ])
    def test_unsafe_second_245_is_left_for_removal(self, second):
        parsed = self._two(second)
        assert m.move_duplicate_245_to_246(parsed) == []
        assert [f.tag for f in parsed.fields] == ["245", "245", "250"]

    @pytest.mark.parametrize("first", [
        [("a", "Offenbarungen."), ("l", "German")],  # first is a uniform title
        [("a", "Studien ;"), ("v", "3.")],  # first is a series
        [("6", "880-01"), ("a", "Title")],  # first is 880-linked
    ])
    def test_suspect_first_245_leaves_both_alone(self, first):
        parsed = self._two([("a", "Real title")], first=first)
        assert m.move_duplicate_245_to_246(parsed) == []

    def test_already_present_as_246_is_just_dropped(self):
        parsed = self._two([("a", "Protestant church music")])
        parsed.fields.insert(2, m.Field_("246", "3 ", [("a", "Protestant Church Music")]))
        details = m.move_duplicate_245_to_246(parsed)
        assert [f.tag for f in parsed.fields] == ["245", "246", "250"]
        assert "already present" in details[0]


class TestMoveDuplicatePipeline:
    def _run(self, tmp_path, *extra):
        parsed = _rec(
            m.Field_("001", None, None, content="997"),
            m.Field_("008", None, None, content="x" * 40),
            m.Field_("100", "1 ", [("a", "Wolfe, Tom")]),
            m.Field_("100", "1 ", [("a", "Kesey, Ken")]),
            m.Field_("245", "10", [("a", "Some title /"), ("c", "Tom Wolfe")]),
            m.Field_("245", "10", [("a", "Alternate title")]),
        )
        src = tmp_path / "bib.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        assert m.main([str(src), "-o", str(out), "--log", str(log), *extra]) == 0
        content = _resolve_log(log).read_text(encoding="utf-8")
        return content, m.read_intact_record(out.read_bytes().decode("utf-8"))

    def test_on_by_default_and_logged_in_full(self, tmp_path):
        content, out = self._run(tmp_path)
        assert [f.tag for f in out.fields].count("245") == 1
        assert [f.tag for f in out.fields].count("100") == 1
        assert [f.tag for f in out.fields if f.tag in ("246", "700")] == ["246", "700"]
        assert "NEEDS REVIEW: moved_duplicate_to_added_entry" in content
        assert "removed_non_repeatable_duplicate" not in content.split(
            "CHECKS PERFORMED WITH NO FINDINGS")[0]
        assert "to =700" in content and "to =246" in content

    def test_flags_turn_moves_off_and_fall_back_to_removal(self, tmp_path):
        content, out = self._run(
            tmp_path, "--no-move-duplicate-100-to-700", "--no-move-duplicate-245-to-246"
        )
        assert [f.tag for f in out.fields if f.tag in ("246", "700")] == []
        assert "moved_duplicate_to_added_entry" not in content.split(
            "CHECKS PERFORMED WITH NO FINDINGS")[0]
        assert "removed duplicate =245" in content and "removed duplicate =100" in content


class TestMergeDuplicate040:
    def test_later_c_and_d_merge_into_first_in_standard_order(self):
        parsed = _rec(
            m.Field_("040", "  ", [("a", "DLC"), ("c", "DLC")]),
            m.Field_("040", "  ", [("d", "OCoLC"), ("d", "NYP")]),
            m.Field_("245", "00", [("a", "T")]),
        )
        details = m.merge_duplicate_040(parsed)
        assert [f.tag for f in parsed.fields] == ["040", "245"]
        assert parsed.fields[0].subfields == [
            ("a", "DLC"), ("c", "DLC"), ("d", "OCoLC"), ("d", "NYP")]
        assert len(details) == 1 and details[0].endswith("NO DATA LOSS")

    def test_missing_c_is_added_and_redundant_d_skipped(self):
        parsed = _rec(
            m.Field_("040", "  ", [("a", "CBGTU"), ("d", "UtOrBLW")]),
            m.Field_("040", "  ", [("c", "CBGTU"), ("d", "CBGTU"), ("d", "UtOrBLW")]),
        )
        m.merge_duplicate_040(parsed)
        assert parsed.fields[0].subfields == [("a", "CBGTU"), ("c", "CBGTU"), ("d", "UtOrBLW")]

    def test_conflicting_a_is_demoted_to_d_and_flagged(self):
        parsed = _rec(
            m.Field_("040", "  ", [("a", "KBC"), ("c", "KBC")]),
            m.Field_("040", "  ", [("a", "GTXA")]),
        )
        details = m.merge_duplicate_040(parsed)
        assert parsed.fields[0].subfields == [("a", "KBC"), ("c", "KBC"), ("d", "GTXA")]
        assert "demoted $aGTXA" in details[0] and details[0].endswith(" -- NO DATA LOSS")

    def test_mistagged_041_is_recoded_and_its_agency_merged(self):
        parsed = _rec(
            m.Field_("040", "1 ", [("a", "eng"), ("h", "grc"), ("d", "UtOrBLW")]),
            m.Field_("040", "  ", [("c", "CBGTU")]),
            m.Field_("245", "00", [("a", "T")]),
        )
        details = m.merge_duplicate_040(parsed)
        assert [f.tag for f in parsed.fields] == ["040", "041", "245"]
        assert parsed.fields[0].subfields == [("c", "CBGTU"), ("d", "UtOrBLW")]
        assert parsed.fields[1].indicators == "1 "
        assert parsed.fields[1].subfields == [("a", "eng"), ("h", "grc")]
        assert "041 recoded" in details[0]

    def test_run_together_language_codes_split_into_041_a_subfields(self):
        parsed = _rec(
            m.Field_("040", "  ", [("a", "OHX"), ("c", "OHX")]),
            m.Field_("040", "0 ", [("a", "gereng")]),
        )
        m.merge_duplicate_040(parsed)
        assert parsed.fields[1].tag == "041"
        assert parsed.fields[1].subfields == [("a", "ger"), ("a", "eng")]

    def test_existing_041_leaves_the_lookalike_alone(self):
        parsed = _rec(
            m.Field_("040", "  ", [("a", "OHX")]),
            m.Field_("040", "1 ", [("a", "eng"), ("h", "grc")]),
            m.Field_("041", "1 ", [("a", "eng"), ("h", "grc")]),
        )
        assert m.merge_duplicate_040(parsed) == []
        assert [f.tag for f in parsed.fields].count("040") == 2

    def test_call_number_in_040_is_dropped_and_real_040_kept(self):
        parsed = _rec(
            m.Field_("040", "00", [("a", "BS1430.52"), ("b", ".H66 2002")]),
            m.Field_("040", "  ", [("a", "DLC"), ("c", "DLC")]),
        )
        details = m.merge_duplicate_040(parsed)
        assert [f.tag for f in parsed.fields] == ["040"]
        assert parsed.fields[0].subfields == [("a", "DLC"), ("c", "DLC")]
        assert "non-agency" in details[0] and details[0].endswith(" -- DATA LOSS")

    def test_exact_copies_are_left_for_the_generic_removal(self):
        parsed = _rec(
            m.Field_("040", "  ", [("a", "DLC")]),
            m.Field_("040", "  ", [("a", "DLC")]),
        )
        assert m.merge_duplicate_040(parsed) == []
        assert len(parsed.fields) == 2


class TestMoveDuplicate240To730:
    @staticmethod
    def _rec240(second, first=None, title="Some other title"):
        return _rec(
            m.Field_("240", "10", first or [("a", "First uniform title."), ("l", "English")]),
            m.Field_("240", "10", second),
            m.Field_("245", "10", [("a", title)]),
            m.Field_("250", "  ", [("a", "1st ed.")]),
        )

    def test_extra_240_becomes_730(self):
        parsed = self._rec240([("a", "Dialogue with Heraclides."), ("l", "French")])
        details = m.move_duplicate_240_to_730(parsed)
        assert [f.tag for f in parsed.fields] == ["240", "245", "250", "730"]
        new = [f for f in parsed.fields if f.tag == "730"][0]
        assert new.indicators == "0 "
        assert new.subfields == [("a", "Dialogue with Heraclides."), ("l", "French")]
        assert details[0].endswith("NO DATA LOSS")

    def test_part_of_245_title_becomes_246(self):
        parsed = self._rec240([("a", "Mystery of the revealed form")],
                              title="Rembrandt : the mystery of the revealed form /")
        m.move_duplicate_240_to_730(parsed)
        new = [f for f in parsed.fields if f.tag == "246"][0]
        assert new.indicators == "30"
        assert not [f for f in parsed.fields if f.tag == "730"]

    def test_bad_nonfiling_count_is_not_copied(self):
        parsed = _rec(
            m.Field_("240", "10", [("a", "First")]),
            m.Field_("240", "12", [("a", "Commentary on the Canticles")]),
        )
        m.move_duplicate_240_to_730(parsed)
        assert parsed.fields[-1].tag == "730" and parsed.fields[-1].indicators == "0 "

    def test_good_nonfiling_count_is_copied(self):
        parsed = _rec(
            m.Field_("240", "10", [("a", "First")]),
            m.Field_("240", "14", [("a", "The second work")]),
        )
        m.move_duplicate_240_to_730(parsed)
        assert [f for f in parsed.fields if f.tag == "730"][0].indicators == "4 "

    @pytest.mark.parametrize("second", [
        [("a", "two no. a year from 1998")],  # frequency -> 310
        [("l", "French")],  # no $a
    ])
    def test_frequency_and_no_a_are_left_for_removal(self, second):
        parsed = self._rec240(second)
        assert m.move_duplicate_240_to_730(parsed) == []
        assert [f.tag for f in parsed.fields].count("240") == 2


class TestRecodeMisfiledDuplicate245:
    def test_uniform_title_first_245_is_swapped_into_a_240(self):
        parsed = _rec(
            m.Field_("100", "1 ", [("a", "Ebner, Margaret")]),
            m.Field_("245", "10", [("a", "Offenbarungen."), ("l", "German")]),
            m.Field_("245", "14", [("a", "Die Offenbarungen /"), ("c", "Josef Prestel")]),
            m.Field_("260", "  ", [("a", "Weimar")]),
        )
        details = m.recode_misfiled_duplicate_245(parsed)
        assert [f.tag for f in parsed.fields] == ["100", "240", "245", "260"]
        assert parsed.fields[2].subfields[0] == ("a", "Die Offenbarungen /")
        assert parsed.fields[1].indicators == "10"
        assert parsed.fields[1].subfields == [("a", "Offenbarungen."), ("l", "German")]
        assert details[0].endswith("NO DATA LOSS")

    def test_bare_first_245_yields_to_the_full_second_245(self):
        # HACC u358254: English title first, the real (Spanish) 245 second
        c = "Telecinco presenta ; una pelicula de Guillermo del Toro."
        parsed = _rec(
            m.Field_("008", None, None, content="070220s2007    sp 119 e          vlspa d"),
            m.Field_("130", "0 ", [("a", "Laberinto del fauno (Motion picture)")]),
            m.Field_("245", "  ", [("a", "Pan's Labyrinth")]),
            m.Field_("245", "13", [("a", "El laberinto del fauno"),
                                   ("h", "[videorecording] /"), ("c", c)]),
        )
        details = m.recode_misfiled_duplicate_245(parsed)
        f245 = [f for f in parsed.fields if f.tag == "245"]
        assert len(f245) == 1
        assert ("c", c) in f245[0].subfields and ("h", "[videorecording] /") in f245[0].subfields
        assert [f.subfields for f in parsed.fields if f.tag == "246"] == [[("a", "Pan's Labyrinth")]]
        assert not [f for f in parsed.fields if f.tag == "740"]
        assert len(details) == 1
        assert details[0].endswith("NO DATA LOSS")
        # the log says which title was preferred and why
        assert "kept as the real title instead of the first" in details[0]
        assert "$c statement of responsibility, $h medium" in details[0]
        assert "record's language is 'spa', not 'eng'" in details[0]

    def test_bare_first_245_already_a_246_is_just_dropped(self):
        parsed = _rec(
            m.Field_("245", "  ", [("a", "Pan's Labyrinth")]),
            m.Field_("245", "13", [("a", "El laberinto del fauno"), ("c", "Del Toro.")]),
            m.Field_("246", "  ", [("a", "Pan's Labyrinth")]),
        )
        details = m.recode_misfiled_duplicate_245(parsed)
        assert [f.tag for f in parsed.fields] == ["245", "246"]
        assert parsed.fields[0].subfields[0] == ("a", "El laberinto del fauno")
        assert "already on the record as a 246" in details[0]
        assert details[0].endswith("NO DATA LOSS")

    def test_740_keeps_h_and_lists_every_dropped_subfield(self):
        parsed = _rec(
            m.Field_("245", "10", [("a", "Series title /"), ("c", "Some Author"), ("b", "sub")]),
            m.Field_("245", "10", [("a", "Part two"), ("h", "[sound recording] /"),
                                   ("c", "Another Author"), ("k", "excerpts")]),
        )
        details = m.recode_misfiled_duplicate_245(parsed)
        f740 = [f for f in parsed.fields if f.tag == "740"][0]
        assert ("h", "[sound recording]") in f740.subfields
        assert "(dropped $c, $k)" in details[0]
        assert details[0].endswith(" -- DATA LOSS")

    def test_uniform_title_becomes_730_when_record_has_a_240(self):
        parsed = _rec(
            m.Field_("240", "10", [("a", "Existing.")]),
            m.Field_("245", "14", [("a", "The holy rule."), ("l", "German")]),
            m.Field_("245", "10", [("a", "Das Leben /"), ("c", "T.F. Lindsay")]),
        )
        m.recode_misfiled_duplicate_245(parsed)
        assert [f.tag for f in parsed.fields if f.tag in ("240", "730")] == ["240", "730"]
        assert [f for f in parsed.fields if f.tag == "730"][0].indicators == "4 "

    def test_series_first_245_becomes_490_or_is_dropped_when_present(self):
        base = [
            m.Field_("245", "04", [("a", "Studien zur Geschichte ;"), ("v", "3.")]),
            m.Field_("245", "04", [("a", "Die Jesuiten :"), ("b", "Ausbreitung /"),
                                   ("c", "Meier")]),
        ]
        parsed = _rec(*base)
        m.recode_misfiled_duplicate_245(parsed)
        new = [f for f in parsed.fields if f.tag == "490"][0]
        assert new.indicators == "0 "
        assert new.subfields == [("a", "Studien zur Geschichte ;"), ("v", "3.")]
        again = _rec(*base, m.Field_("490", "1 ", [("a", "Studien zur Geschichte ;")]))
        details = m.recode_misfiled_duplicate_245(again)
        assert [f.tag for f in again.fields].count("490") == 1
        assert "already on the record" in details[0]

    def test_publication_statement_becomes_260(self):
        parsed = _rec(
            m.Field_("245", "10", [("a", "Symbols & civilization :"), ("b", "science /"),
                                   ("c", "by Ralph Ross")]),
            m.Field_("245", "10", [("a", "New York :"), ("b", "Harcourt, Brace & World /"),
                                   ("c", "c1962")]),
            m.Field_("490", "0 ", [("a", "Harbinger book")]),
        )
        m.recode_misfiled_duplicate_245(parsed)
        new = [f for f in parsed.fields if f.tag == "260"][0]
        assert new.subfields == [("a", "New York :"), ("b", "Harcourt, Brace & World,"),
                                 ("c", "c1962.")]
        assert [f.tag for f in parsed.fields] == ["245", "260", "490"]

    def test_edition_statement_becomes_250_only_if_none(self):
        base = [
            m.Field_("245", "14", [("a", "The life of John Eliot /"), ("c", "John Wilson")]),
            m.Field_("245", "10", [("a", "Abridged ed")]),
        ]
        parsed = _rec(*base)
        m.recode_misfiled_duplicate_245(parsed)
        assert [f for f in parsed.fields if f.tag == "250"][0].subfields == [("a", "Abridged ed.")]
        other = _rec(*base, m.Field_("250", "  ", [("a", "2nd ed.")]))
        assert m.recode_misfiled_duplicate_245(other) == []
        assert [f.tag for f in other.fields].count("245") == 2

    def test_volume_titles_become_740_analytical(self):
        parsed = _rec(
            m.Field_("245", "10", [("a", "Excavations at Mendes /"), ("c", "Redford")]),
            m.Field_("245", "1 ", [("n", "Volume 1,"), ("p", "The Royal Necropolis /"),
                                   ("c", "Redford")]),
            m.Field_("245", "00", [("a", "Q in context II :"), ("b", "Social setting /"),
                                   ("c", "Tiwald")]),
        )
        details = m.recode_misfiled_duplicate_245(parsed)
        new = [f for f in parsed.fields if f.tag == "740"]
        assert [f.indicators for f in new] == ["02", "02"]
        assert new[0].subfields == [("a", "Excavations at Mendes."), ("n", "Volume 1,"),
                                    ("p", "The Royal Necropolis")]
        assert new[1].subfields == [("a", "Q in context II : Social setting")]
        assert "dropped $c" in details[1] and details[0].endswith("NO DATA LOSS")

    def test_near_duplicate_is_dropped_without_loss(self):
        parsed = _rec(
            m.Field_("245", "10", [("6", "880-01"), ("a", "Telo\x1bnai im Neuen Testament :"),
                                   ("b", "zwischen sozialer Realitaet /"), ("c", "El Mansy")]),
            m.Field_("245", "10", [("a", "Telonai im Neuen Testament :"),
                                   ("b", "zwischen sozialer Realitaet /"), ("c", "El Mansy")]),
        )
        details = m.recode_misfiled_duplicate_245(parsed)
        assert [f.tag for f in parsed.fields] == ["245"]
        assert "near-duplicate" in details[0] and details[0].endswith("NO DATA LOSS")

    def test_unrecognised_extra_is_left_for_removal(self):
        parsed = _rec(
            m.Field_("245", "10", [("a", "Real title /"), ("c", "Author")]),
            m.Field_("245", "10", [("6", "880-01"), ("a", "Something unrelated entirely")]),
        )
        assert m.recode_misfiled_duplicate_245(parsed) == []
        assert [f.tag for f in parsed.fields] == ["245", "245"]


class TestMisfiledDuplicatePipeline:
    def _run(self, tmp_path, fields, *extra):
        parsed = _rec(
            m.Field_("001", None, None, content="997"),
            m.Field_("008", None, None, content="x" * 40),
            *fields,
        )
        src = tmp_path / "bib.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        assert m.main([str(src), "-o", str(out), "--log", str(log), *extra]) == 0
        content = _resolve_log(log).read_text(encoding="utf-8")
        return content, m.read_intact_record(out.read_bytes().decode("utf-8"))

    def _fields(self):
        return [
            m.Field_("040", "  ", [("a", "DLC"), ("c", "DLC")]),
            m.Field_("040", "  ", [("d", "OCoLC")]),
            m.Field_("240", "10", [("a", "First work.")]),
            m.Field_("240", "10", [("a", "Second work.")]),
            m.Field_("245", "10", [("a", "Real title /"), ("c", "Author")]),
            m.Field_("245", "10", [("a", "Abridged ed")]),
        ]

    def test_all_three_run_by_default(self, tmp_path):
        content, out = self._run(tmp_path, self._fields())
        tags = [f.tag for f in out.fields]
        assert tags.count("040") == 1 and tags.count("240") == 1 and tags.count("245") == 1
        assert "730" in tags and "250" in tags
        assert [f for f in out.fields if f.tag == "040"][0].subfields[-1] == ("d", "OCoLC")
        assert "NEEDS REVIEW: merged_duplicate_040" in content
        assert "removed duplicate" not in content

    def test_flags_turn_each_off(self, tmp_path):
        content, out = self._run(
            tmp_path, self._fields(), "--no-merge-duplicate-040",
            "--no-move-duplicate-240-to-730", "--no-recode-misfiled-duplicate-245",
        )
        tags = [f.tag for f in out.fields]
        assert tags.count("040") == 1 and tags.count("240") == 1 and tags.count("245") == 1
        assert "730" not in tags and "250" not in tags
        assert "merged_duplicate_040" not in content.split("\n\n", 1)[1].split("CHECKS PERFORMED")[0]
        assert "removed duplicate =040" in content and "removed duplicate =245" in content


class TestChooseKept003:
    @staticmethod
    def _strip(*values):
        parsed = _rec(*[m.Field_("003", None, None, content=v) for v in values])
        details = m.strip_duplicate_non_repeatable_fields(parsed, {"003"})
        return [f.content for f in parsed.fields], details

    @pytest.mark.parametrize("values", [
        ("301198", "OCoLC"),
        ("gsto", "OCoLC"),
        ("WITDRAWN AS PER C.E.D. 11-04", "OCoLC"),
        ("|a3", "OCoLC"),
        ("OCoLC", "301198"),
    ])
    def test_org_code_wins_over_junk(self, values):
        kept, details = self._strip(*values)
        assert kept == ["OCoLC"]
        assert len(details) == 1

    def test_lowercase_code_kept_when_it_is_the_only_code(self):
        assert self._strip("301198", "gsto")[0] == ["gsto"]

    def test_no_code_among_them_keeps_the_first(self):
        assert self._strip("301198", "9881801")[0] == ["301198"]

    def test_two_real_codes_keep_the_first(self):
        assert self._strip("DLC", "OCoLC")[0] == ["DLC"]


def test_pdf_supplement_parses_thousands_separator_counts(tmp_path):
    from marc_repair_lib.pdf_log import _parse_supplement
    p = tmp_path / "x_non_standard_fields.txt"
    p.write_text(
        "=== x ===\n\nTags found:\n\t039: 4,337 instance(s)\n\n"
        "--- 039: 4,337 instance(s) in 4,337 record(s) ---\n\trecord 1\t=039 $a 2\n"
        "\n--- 059: 2 instance(s) in 2 record(s) ---\n\trecord 2\t=059 $a x\n",
        encoding="utf-8",
    )
    _, secs = _parse_supplement(str(p))
    assert [s["tag"] for s in secs] == ["039", "059"]


class TestSirsiSourceSystem:
    """--source-system sirsi: a record with no (or a blank) 001 gets one built
    from the first 035 $a containing 'Sirsi' in any casing, label and spaces
    removed; with no such 035 it is UNFIXABLE like any other source system."""

    @staticmethod
    def _rec(*extra):
        fields = [m.Field_("008", None, None, content="x" * 40),
                  m.Field_("245", "00", [("a", "Title.")])]
        fields += [m.Field_("035", "  ", [("a", v)]) if t == "035"
                   else m.Field_(t, None, None, content=v) for t, v in extra]
        fields.sort(key=lambda f: f.tag)
        return m.ParsedRecord(leader=_SYNTHETIC_LEADER, entries=[], fields=fields)

    @staticmethod
    def _id(parsed):
        return next(f.content for f in parsed.fields if f.tag == "001")

    @pytest.mark.parametrize("raw, expected", [
        ("(Sirsi) a445304", "a445304"),
        ("(sirsi)i9780801479823", "i9780801479823"),
        ("(SIRSI)   a 44 5304 ", "a445304"),
        ("Sirsi a1", "a1"),
    ])
    def test_id_extraction(self, raw, expected):
        found = m.sirsi_id_from_035(self._rec(("035", raw)))
        assert found == (expected, raw, 0)

    def test_label_only_035_has_no_data(self):
        assert m.sirsi_id_from_035(self._rec(("035", "(Sirsi)"), ("035", "(OCoLC)1"))) is None

    def test_adds_001_in_tag_order_and_keeps_035(self):
        parsed = self._rec(("035", "(Sirsi) a445304"))
        details = m.add_001_from_sirsi_035(parsed)
        assert len(details) == 1 and "'a445304'" in details[0]
        assert parsed.fields[0].tag == "001" and self._id(parsed) == "a445304"
        assert any(f.tag == "035" for f in parsed.fields)

    def test_blank_001_is_replaced(self):
        parsed = self._rec(("001", "  "), ("035", "(Sirsi) a7"))
        assert m.add_001_from_sirsi_035(parsed)
        assert self._id(parsed) == "a7"

    def test_existing_001_untouched(self):
        parsed = self._rec(("001", "keep"), ("035", "(Sirsi) a7"))
        assert m.add_001_from_sirsi_035(parsed) == []
        assert self._id(parsed) == "keep"

    def test_first_of_several_wins_and_others_noted(self):
        parsed = self._rec(("035", "(OCoLC)1"), ("035", "(Sirsi) a1"), ("035", "(SIRSI) a2"))
        (detail,) = m.add_001_from_sirsi_035(parsed)
        assert self._id(parsed) == "a1" and "first of 2" in detail

    @staticmethod
    def _rec2(subs=(), title="Title.", extra=()):
        """Record with 914/035 $a values given as (tag, value) plus optional extra fields."""
        fields = [m.Field_("008", None, None, content="x" * 40),
                  m.Field_("245", "00", [("a", title)])]
        fields += [m.Field_(t, "  ", [("a", v)]) for t, v in subs]
        fields += list(extra)
        fields.sort(key=lambda f: f.tag)
        return m.ParsedRecord(leader=_SYNTHETIC_LEADER, entries=[], fields=fields)

    def test_reason_sirsi_is_never_missing(self):
        # every Sirsi record can get a 001 (last resort: a hash), so none is UNFIXABLE for it
        assert m.missing_identifier_reason(self._rec(("035", "(OCoLC)1")), "sirsi") is None
        assert m.missing_identifier_reason(self._rec(), "sirsi") is None

    def test_fallback_1_uses_914_a_with_sirsi_label_stripped(self):
        parsed = self._rec2([("035", "(OCoLC)ocm99"), ("914", "(Sirsi) a 12 34")])
        (detail,) = m.add_001_from_sirsi_035(parsed)
        assert self._id(parsed) == "a1234"
        assert "fallback 1" in detail and "914 $a" in detail

    def test_sirsi_035_beats_914(self):
        parsed = self._rec2([("914", "z9"), ("035", "(Sirsi) a1")])
        m.add_001_from_sirsi_035(parsed)
        assert self._id(parsed) == "a1"

    def test_blank_914_is_skipped(self):
        parsed = self._rec2([("914", "  "), ("914", "(Sirsi)"), ("914", "b2")])
        m.add_001_from_sirsi_035(parsed)
        assert self._id(parsed) == "b2"

    @pytest.mark.parametrize("raw, expected", [
        ("(OCoLC)ocm12345", "ocm12345"),
        ("(OCoLC)ocn 678", "ocn678"),
        ("(OCoLC) on1234", "on1234"),
        ("(OCoLC)555", "555"),
    ])
    def test_fallback_2_prefers_oclc_number(self, raw, expected):
        parsed = self._rec2([("035", "(DLC)2001012345"), ("035", raw)])
        (detail,) = m.add_001_from_sirsi_035(parsed)
        assert self._id(parsed) == expected
        assert "fallback 2" in detail and "OCLC number" in detail

    def test_fallback_2_other_035_keeps_source_name(self):
        parsed = self._rec2([("035", "(DLC) 2001012345")])
        (detail,) = m.add_001_from_sirsi_035(parsed)
        assert self._id(parsed) == "DLC2001012345"
        assert "other 035 $a" in detail

    def test_fallback_3_synthesized_hash_is_deterministic(self):
        def build(title):
            fields = [m.Field_("100", "1 ", [("a", "Smith, Jo.")]),
                      m.Field_("260", "  ", [("b", "Pub,"), ("c", "1999.")]),
                      m.Field_("300", "  ", [("a", "200 p.")])]
            return self._rec2(title=title, extra=fields)
        a, b, c = build("A Title"), build("A Title"), build("Another Title")
        (detail,) = m.add_001_from_sirsi_035(a)
        m.add_001_from_sirsi_035(b)
        m.add_001_from_sirsi_035(c)
        assert self._id(a) == self._id(b) != self._id(c)
        assert self._id(a).startswith("sirsi-") and len(self._id(a)) == len("sirsi-") + 12
        assert "fallback 3" in detail

    def test_fallback_3_ignores_case_and_punctuation(self):
        a = self._rec2(title="A  Title / by Smith.")
        b = self._rec2(title="a title by smith")
        m.add_001_from_sirsi_035(a)
        m.add_001_from_sirsi_035(b)
        assert self._id(a) == self._id(b)

    def test_fallback_3_record_with_no_descriptive_data_hashes_the_rest(self):
        a = self._rec2(extra=[m.Field_("500", "  ", [("a", "Note one")])])
        a.fields = [f for f in a.fields if f.tag != "245"]
        b = self._rec2(extra=[m.Field_("500", "  ", [("a", "Note two")])])
        b.fields = [f for f in b.fields if f.tag != "245"]
        m.add_001_from_sirsi_035(a)
        m.add_001_from_sirsi_035(b)
        assert self._id(a).startswith("sirsi-") and self._id(a) != self._id(b)

    def test_cli_repairs_every_record_and_logs_the_fallback(self, tmp_path):
        src = tmp_path / "in.mrc"
        src.write_bytes(
            m.assemble_marc(self._rec(("035", "(Sirsi) a445304")))
            + m.assemble_marc(self._rec(("001", "has-001")))
            + m.assemble_marc(self._rec(("035", "(OCoLC)ocm1")))
            + m.assemble_marc(self._rec2(title="Nothing to go on"))
        )
        out = tmp_path / "out.mrc"
        rc = m.main([str(src), "-o", str(out), "--source-system", "sirsi",
                     "--log", str(tmp_path / "run.log"), "--log-zero"])
        assert rc == 0
        assert m.count_records(str(out)) == 4
        assert not (tmp_path / "out_error.mrc").exists()
        data = out.read_bytes()
        assert b"a445304" in data and b"ocm1" in data and b"sirsi-" in data
        log_text = next(tmp_path.glob("run_*.log")).read_text()
        assert "=== NEEDS REVIEW: added_001_from_sirsi_035 ===" in log_text
        assert "001 set to 'a445304' from 035 $a" in log_text
        assert "fallback 2" in log_text and "fallback 3" in log_text

    def test_kitchen_sink_with_sirsi(self, tmp_path):
        src = tmp_path / "kitchen_sink_bib.mrc"
        src.write_bytes(_read("kitchen_sink_bib.mrc").encode("utf-8"))
        out = tmp_path / "out.mrc"
        m.main([str(src), "-o", str(out), "--source-system", "sirsi",
                "--log", str(tmp_path / "run.log")])
        data = out.read_bytes()
        assert b"a445304" in data and b"i9780801479823" in data
        # no Sirsi 035, but it is repaired through a fallback, not diverted
        assert b"Title with no Sirsi 035." in data


class TestSirsiDuplicateIdentifiers:
    """--source-system sirsi: a repeated 001 is an item carrier when every field below 900
    matches the first record's, otherwise a true duplicate whose 001 gets -a, -b, ... (-aa after
    -z) so it can be loaded."""

    @staticmethod
    def _rec(title, item, ident="dup1"):
        return m.ParsedRecord(leader=_SYNTHETIC_LEADER, entries=[], fields=[
            m.Field_("001", None, None, content=ident),
            m.Field_("008", None, None, content="x" * 40),
            m.Field_("245", "00", [("a", title)]),
            m.Field_("999", "ff", [("a", item)]),
        ])

    @pytest.mark.parametrize("n, expected", [
        (1, "a"), (2, "b"), (26, "z"), (27, "aa"), (28, "ab"), (52, "az"), (53, "ba"),
    ])
    def test_suffix_sequence(self, n, expected):
        assert m.sirsi_dup_suffix(n) == expected

    def test_fingerprint_ignores_001_and_999_and_order(self):
        a = m.record_fingerprint_below_900(self._rec("T", "i1", "x"))
        b = self._rec("T", "i2", "y")
        b.fields[1], b.fields[2] = b.fields[2], b.fields[1]
        assert a == m.record_fingerprint_below_900(b)
        assert a != m.record_fingerprint_below_900(self._rec("Other", "i1"))

    def test_tracker_classifies_and_logs(self):
        t = m.SirsiDuplicateTracker()
        fp_a = m.record_fingerprint_below_900(self._rec("A", "1"))
        fp_b = m.record_fingerprint_below_900(self._rec("B", "1"))
        assert t.track(0, "dup1", "00100", fp_a) is None          # first keeps its 001
        assert t.track(1, "dup1", "00200", fp_a) is None          # identical below 900: carrier
        assert t.track(2, "dup1", "00300", fp_b) == "dup1-a"      # differs: true duplicate
        assert t.track(3, "dup1", "00400", fp_b) == "dup1-b"
        assert t.track(4, "unique", "00500", fp_a) is None
        entries = t.entries("t")
        assert [e.record_idx for e in entries] == [0]             # one entry for the group
        e = entries[0]
        assert e.category == "duplicate_identifier" and e.fixed
        assert e.record_id == "dup1"
        assert e.detail.splitlines()[0] == (
            "identifier used on 4 records; 2 true duplicate(s) renamed -- review, may "
            "need merging; 1 item carrier(s) (not true duplicates)")
        assert "position 0 (length 00100): first occurrence; 001 unchanged" in e.detail
        assert "position 1 (length 00200): item carrier (fields below 900 identical to " \
            "position 0" in e.detail
        assert "position 2 (length 00300): true duplicate (fields below 900 differ from " \
            "position 0); 001 changed to 'dup1-a'" in e.detail
        assert "001 changed to 'dup1-b'" in e.detail

    def test_cli_output_and_log(self, tmp_path):
        src = tmp_path / "in.mrc"
        src.write_bytes(
            m.assemble_marc(self._rec("A", "1"))
            + m.assemble_marc(self._rec("A", "2"))
            + m.assemble_marc(self._rec("B", "3"))
        )
        out = tmp_path / "out.mrc"
        rc = m.main([str(src), "-o", str(out), "--source-system", "sirsi",
                     "--log", str(tmp_path / "run.log"), "--log-zero"])
        assert rc == 0
        data = out.read_bytes()
        assert data.count(b"dup1-a") == 2 and data.count(b"dup1-b") == 0
        log_text = next(tmp_path.glob("run_*.log")).read_text()
        assert "=== DUPLICATE RECORDS: duplicate_identifier ===" in log_text
        assert "=== 1 identifier(s) on 3 record(s) ===" in log_text
        assert "001 changed to 'dup1-a'" in log_text
        assert "duplicate_identifier_suffixed" not in log_text

    def test_other_source_systems_do_not_rename(self, tmp_path):
        src = tmp_path / "in.mrc"
        src.write_bytes(m.assemble_marc(self._rec("A", "1")) + m.assemble_marc(self._rec("B", "2")))
        out = tmp_path / "out.mrc"
        m.main([str(src), "-o", str(out), "--source-system", "other",
                "--log", str(tmp_path / "run.log")])
        assert b"dup1-a" not in out.read_bytes()

    def test_kitchen_sink_sirsi_duplicates(self, tmp_path):
        src = tmp_path / "kitchen_sink_bib.mrc"
        src.write_bytes(_read("kitchen_sink_bib.mrc").encode("utf-8"))
        out = tmp_path / "out.mrc"
        m.main([str(src), "-o", str(out), "--source-system", "sirsi",
                "--log", str(tmp_path / "run.log")])
        data = out.read_bytes()
        assert data.count(b"ks-dupe-id-a") == 2           # renamed: in the 001 and its 002 copy
        assert data.count(b"ks-sirsi-carrier") == 4       # carriers keep their 001 (and 002 copy)
        assert b"ks-sirsi-carrier-a" not in data
        log_text = next(tmp_path.glob("run_*.log")).read_text()
        # a carrier-only identifier is counted under item_carrier_records, not listed as a duplicate
        assert "=== INFORMATIONAL: item_carrier_records ===" in log_text
        assert "ks-sirsi-carrier" in log_text.split("item_carrier_records ===", 1)[1]
        assert "item carrier (fields below 900 identical to position" not in log_text

    def test_carrier_only_groups_are_summarized_not_listed(self):
        t = m.SirsiDuplicateTracker()
        fp_a = m.record_fingerprint_below_900(self._rec("A", "1"))
        fp_b = m.record_fingerprint_below_900(self._rec("B", "1"))
        t.track(0, "c1", "00100", fp_a)
        t.track(1, "c1", "00200", fp_a)
        t.track(2, "c1", "00300", fp_a)
        t.track(3, "d1", "00400", fp_b)
        t.track(4, "d1", "00500", fp_a)           # true duplicate: renamed, stays a duplicate entry
        t.track(5, "d1", "00600", fp_b)           # a carrier in a group that also has a rename
        assert t.carrier_summary() == (1, 3, ["c1"])
        entries = t.entries("t")
        assert [e.record_id for e in entries] == ["d1"]
        assert "item carrier" in entries[0].detail

    def test_suffixed_id_collisions_are_avoided_and_cascade(self):
        fp = {k: m.record_fingerprint_below_900(self._rec(k, "1")) for k in "ABCD"}
        # a real "dup1-a" seen BEFORE the rename: the renamed record skips to -b
        t = m.SirsiDuplicateTracker()
        t.track(0, "dup1", "00100", fp["A"])
        t.track(1, "dup1-a", "00150", fp["C"])
        assert t.track(2, "dup1", "00200", fp["B"]) == "dup1-b"
        # a real "dup1-a" arriving AFTER the rename: compared with the renamed record and,
        # since it differs, renamed in turn
        t = m.SirsiDuplicateTracker()
        t.track(0, "dup1", "00100", fp["A"])
        assert t.track(1, "dup1", "00200", fp["B"]) == "dup1-a"
        assert t.track(2, "dup1-a", "00300", fp["C"]) == "dup1-a-a"
        # and a later "dup1-a" identical to the renamed record is just a carrier
        assert t.track(3, "dup1-a", "00400", fp["B"]) is None
        entries = t.entries("t")
        by_ident = {e.record_id: e for e in entries}
        # the renamed record is listed once in each group it belongs to, never as its own entry
        assert sorted(by_ident) == ["dup1", "dup1-a"]
        assert "position 1 (length 00200): true duplicate" in by_ident["dup1"].detail
        assert "position 1 (length 00200): renamed from 'dup1'" in by_ident["dup1-a"].detail
        assert "position 2 (length 00300): true duplicate" in by_ident["dup1-a"].detail
        assert "position 3 (length 00400): item carrier" in by_ident["dup1-a"].detail


class TestUnmappedMarcFields:
    """unmapped_marc_fields: information only, on by default, bib records
    only. One section listing each tag FOLIO's default MARC-to-instance
    mapping doesn't map, with its counts; 9XX never listed."""

    _ids = itertools.count(1)

    @staticmethod
    def _rec(extra):
        return m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content=f"unm{next(TestUnmappedMarcFields._ids)}"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("245", "00", [("a", "Title.")]),
                *extra,
            ],
        )

    def _run(self, tmp_path, records, *extra_args):
        src = tmp_path / "in.mrc"
        src.write_bytes(b"".join(m.assemble_marc(r) for r in records))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        assert m.main([str(src), "-o", str(out), "--log", str(log), *extra_args]) == 0
        return _resolve_log(log).read_text(encoding="utf-8"), out, src

    def test_shipped_snapshot_loads(self):
        mapped, ignored = m.load_instance_mapped_fields(m.DEFAULT_INSTANCE_MAPPED_FIELDS_FILE)
        assert {"001", "245", "856", "880"} <= mapped
        assert {"010", "040", "099", "337", "399", "729", "731", "789", "800", "889"} <= ignored
        assert not {"210", "400", "440", "490", "730", "740", "790", "890"} & ignored
        # the local ranges that get a star are not mapped
        assert not any(t.startswith(("59", "69", "79")) for t in mapped if t != "590")

    def test_loader_ranges_and_single_tags(self, tmp_path):
        p = tmp_path / "f.txt"
        p.write_text("# c\n[mapped]\n245 | title\n\n[ignored]\n010-012 | x\n337\n")
        assert m.load_instance_mapped_fields(str(p)) == (
            {"245"}, {"010", "011", "012", "337"})

    def test_tally_skips_ignored_tags(self):
        t = m.UnmappedFieldTally({"245"}, {"040"})
        t.check(self._rec([m.Field_("040", "  ", [("a", "x")]), m.Field_("490", "0 ", [("a", "S")])]))
        assert t.instances == {"490": 1}

    def test_summary_stars_local_ranges_with_footnote(self):
        t = m.UnmappedFieldTally({"245"})
        t.check(self._rec([m.Field_("596", "  ", [("a", "x")]), m.Field_("490", "0 ", [("a", "S")])]))
        count, body = t.summary()
        assert "\t596*: 1 instance(s) in 1 record(s)" in body
        assert "\t490: 1 instance(s) in 1 record(s)" in body
        assert body.endswith("\t* Local-use field range (59x, 69x, 79x).")
        t2 = m.UnmappedFieldTally({"245"})
        t2.check(self._rec([m.Field_("490", "0 ", [("a", "S")])]))
        assert "*" not in t2.summary()[1]

    def test_tally_counts_and_skips_mapped_9xx_nonnumeric(self):
        t = m.UnmappedFieldTally({"001", "008", "245"})
        t.check(self._rec([
            m.Field_("999", "  ", [("a", "x")]),
            m.Field_("AB1", "  ", [("a", "x")]),
            m.Field_("003", None, None, content="OCoLC"),
            m.Field_("790", "1 ", [("a", "x")]),
            m.Field_("790", "1 ", [("a", "y")]),
            m.Field_("490", "0 ", [("a", "z")]),
        ]))
        t.check(self._rec([m.Field_("790", "1 ", [("a", "x")])]))
        assert t.instances == {"790": 3, "490": 1}
        assert t.records == {"790": 2, "490": 1}
        assert t.records_with_any == 2

    def test_cli_section_lists_tags_and_message(self, tmp_path):
        recs = [
            self._rec([m.Field_("790", "1 ", [("a", "x")]), m.Field_("999", "  ", [("a", "x")])]),
            self._rec([m.Field_("790", "1 ", [("a", "x")]), m.Field_("490", "0 ", [("a", "S")])]),
        ]
        content, out, src = self._run(tmp_path, recs)
        assert "=== INFORMATIONAL: unmapped_marc_fields ===" in content
        assert "will still be on the MARC records" in content
        assert "\t790*: 2 instance(s) in 2 record(s)\n" in content
        assert "\t* Local-use field range (59x, 69x, 79x)." in content
        assert "\t490: 1 instance(s) in 1 record(s)\n" in content
        section = content.split("INFORMATIONAL: unmapped_marc_fields", 1)[1]
        section = section.split("\n=== ", 3)[3].split("\n\n", 1)[0]
        assert "999" not in section and "245" not in section and "003" not in section
        # report only: the unmapped fields are still in the output
        assert out.read_bytes().count(b"790") >= 2

    def test_cli_nothing_unmapped_gets_no_findings_line(self, tmp_path):
        content, _, _ = self._run(tmp_path, [self._rec([])], "--log-clean-checks")
        assert "=== INFORMATIONAL: unmapped_marc_fields" not in content
        assert "unmapped_marc_fields --" in content

    def test_cli_switch_off(self, tmp_path):
        content, _, _ = self._run(
            tmp_path, [self._rec([m.Field_("790", "1 ", [("a", "x")])])],
            "--no-check-unmapped-fields",
        )
        assert "unmapped_marc_fields" not in content.split("\n\n", 1)[1]


class TestWhitespaceOnlySubfieldSweep:
    """General bare-subfield sweep: whitespace-only removed, punctuation-only
    reported, zero-length left to strip_null_identifiers."""

    @staticmethod
    def _rec(*fields):
        return m.ParsedRecord(leader="0" * 24, entries=[], fields=list(fields))

    def test_classifier(self):
        k = m.subfield_content_kind
        assert [k(""), k("  "), k("\u00a0"), k("."), k(" / "), k("--"), k("a"),
                k("1"), k("\u4e2d")] == [
            "empty", "whitespace", "whitespace", "punctuation", "punctuation",
            "punctuation", "content", "content", "content"]

    def test_removes_whitespace_subfield_on_any_tag_keeps_rest(self):
        parsed = self._rec(m.Field_("245", "10", [("a", "Title"), ("b", "  "), ("c", "me")]))
        details = m.strip_whitespace_only_subfields(parsed)
        assert parsed.fields[0].subfields == [("a", "Title"), ("c", "me")]
        assert len(details) == 1 and "=245" in details[0] and "$b" in details[0]

    def test_blank_6_and_8_are_removed_too(self):
        parsed = self._rec(m.Field_("245", "10", [("6", " "), ("8", " "), ("a", "T")]))
        m.strip_whitespace_only_subfields(parsed)
        assert parsed.fields[0].subfields == [("a", "T")]

    def test_only_blank_left_drops_the_field(self):
        parsed = self._rec(m.Field_("500", "  ", [("a", "  ")]))
        details = m.strip_whitespace_only_subfields(parsed)
        assert parsed.fields == []
        assert "field itself was dropped" in details[0]

    def test_leaves_empty_punctuation_and_content_alone(self):
        parsed = self._rec(
            m.Field_("500", "  ", [("a", "")]),
            m.Field_("500", "  ", [("a", ".")]),
            m.Field_("500", "  ", [("a", "note")]),
        )
        assert m.strip_whitespace_only_subfields(parsed) == []
        assert len(parsed.fields) == 3

    def test_punctuation_is_reported_not_changed(self):
        parsed = self._rec(m.Field_("245", "10", [("a", "T"), ("c", "/")]),
                           m.Field_("500", "  ", [("a", "note")]))
        findings = m.find_punctuation_only_subfields(parsed)
        assert [c for c, _ in findings] == ["punctuation_only_subfield"]
        assert "=245" in findings[0][1] and "$c" in findings[0][1]
        assert parsed.fields[0].subfields == [("a", "T"), ("c", "/")]

    def test_pipeline_blank_6_on_880_drops_blank_6_and_keeps_the_880(self, tmp_path):
        parsed = self._rec(
            m.Field_("001", None, None, content="997"),
            m.Field_("008", None, None, content="x" * 40),
            m.Field_("245", "10", [("a", "T"), ("b", " "), ("c", "/")]),
            m.Field_("880", "10", [("6", " "), ("a", "vernacular")]),
        )
        parsed.leader = _VALID_LEADER
        src = tmp_path / "bib.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        assert m.main([str(src), "-o", str(out), "--log", str(log)]) == 0
        rec = m.read_intact_record(out.read_bytes().decode("utf-8"))
        f880 = [f for f in rec.fields if f.tag == "880"]
        assert [f.subfields for f in f880] == [[("a", "vernacular")]]
        f245 = next(f for f in rec.fields if f.tag == "245")
        assert f245.subfields == [("a", "T"), ("c", "/")]
        content = _resolve_log(log).read_text(encoding="utf-8")
        assert "removed_whitespace_only_subfield" in content
        assert "=== INFORMATIONAL: punctuation_only_subfield ===" in content

    def test_switch_off_leaves_blank_subfield(self, tmp_path):
        parsed = self._rec(
            m.Field_("001", None, None, content="997"),
            m.Field_("008", None, None, content="x" * 40),
            m.Field_("245", "10", [("a", "T"), ("b", " ")]),
        )
        parsed.leader = _VALID_LEADER
        src = tmp_path / "bib.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        assert m.main([str(src), "-o", str(out), "--log", str(log),
                       "--no-remove-whitespace-only-subfields"]) == 0
        f245 = next(f for f in m.read_intact_record(
            out.read_bytes().decode("utf-8")).fields if f.tag == "245")
        assert ("b", " ") in f245.subfields


class TestStripNullIdentifiersPosition:
    """A zero-length subfield is removed wherever it sits in the field."""

    @staticmethod
    def _rec(*fields):
        return m.ParsedRecord(leader="0" * 24, entries=[], fields=list(fields))

    def test_first_middle_and_last_position(self):
        cases = [
            ([("a", ""), ("0", "y")], [("0", "y")]),
            ([("a", "x"), ("8", ""), ("c", "z")], [("a", "x"), ("c", "z")]),
            ([("a", "x"), ("8", "")], [("a", "x")]),
            ([("a", "x"), ("b", "z"), ("c", "")], [("a", "x"), ("b", "z")]),
        ]
        for subs, expected in cases:
            parsed = self._rec(m.Field_("500", "  ", list(subs)))
            assert len(m.strip_null_identifiers(parsed)) == 1, subs
            assert parsed.fields[0].subfields == expected

    def test_trailing_bare_subfield_survives_the_file_round_trip(self, tmp_path):
        parsed = self._rec(
            m.Field_("001", None, None, content="997"),
            m.Field_("008", None, None, content="x" * 40),
            m.Field_("245", "10", [("a", "T")]),
            m.Field_("500", "  ", [("a", "x"), ("8", "")]),
        )
        parsed.leader = _VALID_LEADER
        src = tmp_path / "bib.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        assert m.main([str(src), "-o", str(out), "--log", str(tmp_path / "run.log"),
                       "--no-remove-whitespace-only-subfields"]) == 0
        f500 = next(f for f in m.read_intact_record(
            out.read_bytes().decode("utf-8")).fields if f.tag == "500")
        assert f500.subfields == [("a", "x")]


class TestEntryCallMatchesSectionHeader:
    """Each duplicate-recode entry ends with the same data-loss call its
    section header prints (the header is `_CHECK_DATA_LOSS[category]`)."""

    @staticmethod
    def _check(detail, categorize):
        from marc_repair_lib.report import _CHECK_DATA_LOSS
        assert detail.rsplit(" -- ", 1)[1] == _CHECK_DATA_LOSS[categorize(detail)]

    def test_100_to_700_with_and_without_a_dropped_link(self):
        from marc_repair_lib import cli
        for extra in ([], [("6", "880-01")]):
            parsed = _rec(
                m.Field_("100", "1 ", [("a", "Wang, C. H.")]),
                m.Field_("100", "1 ", extra + [("a", "Ye, Shan")]),
            )
            self._check(m.move_duplicate_100_to_700(parsed)[0], cli._moved_category)

    def test_040_merge_demoted_and_dropped(self):
        from marc_repair_lib import cli
        pairs = (
            ([("a", "KBC"), ("c", "KBC")], [("a", "GTXA")]),  # demoted only
            ([("a", "DLC"), ("c", "DLC")], [("a", "BS1430.52"), ("b", ".H66 2002")]),  # dropped
        )
        for first, second in pairs:
            parsed = _rec(m.Field_("040", "  ", first), m.Field_("040", "  ", second))
            self._check(m.merge_duplicate_040(parsed)[0], cli._merged_040_category)
