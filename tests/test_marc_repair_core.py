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
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import marc_repair as m  # noqa: E402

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
# Mode 2 -- fully stripped delimiters (chat-paste scenario)
#
# NOTE on scope: reconstructing a field's subfields from a fixed known
# length works cleanly when the field's valid subfield codes are a small,
# specific set (most control-ish and short fields). It is genuinely
# underdetermined -- not a bug, a property of the missing information --
# for long free-text fields whose valid codes include common English
# letters (245's $a/$b/$c over a title, for instance): many different
# split points are *structurally* valid, and only human judgment about
# what looks like a real word/name/date can tell the intended one from an
# accidental one. The real six-record fixture exercises exactly this: it
# reliably resolves the easy fields and correctly reports the hard ones as
# needing an override rather than silently guessing -- it should never
# hang and never return a wrong-but-claimed-unique answer.
# ---------------------------------------------------------------------------

class TestModeStrippedDelimiters:
    def test_search_runs_fast_and_never_hangs_on_any_record(self):
        import time

        text = _read("six_records_corrupted.txt")
        starts = m.find_record_starts(text)
        starts.append(len(text))
        for i in range(len(starts) - 1):
            rec_text = text[starts[i]:starts[i + 1]]
            t0 = time.time()
            m.repair_record_stripped(rec_text)
            assert time.time() - t0 < 5, f"record {i} took too long"

    def test_never_returns_a_false_unique_answer(self):
        # The one property that actually matters: whenever the solver
        # claims a record is resolved, the result must be internally
        # consistent (round-trips through the same declared field lengths)
        # -- it must never just be *a* self-consistent guess passed off as
        # certain when other equally-valid splits exist but weren't found.
        # We can't inspect "the one true answer" for real free-text data,
        # but we can and do assert the round-trip property below for every
        # record that claims success.
        text = _read("six_records_corrupted.txt")
        for parsed in m.repair_text(text):
            if parsed.unresolved:
                continue
            raw = m.assemble_marc(parsed)
            reparsed = m.read_intact_record(raw.decode("utf-8"))
            assert reparsed is not None
            assert [f.tag for f in reparsed.fields] == [f.tag for f in parsed.fields]

    def test_simple_fields_with_a_tight_code_set_resolve_with_no_override(self):
        fields = [
            m.Field_("001", None, None, content="abc123"),
            m.Field_("040", "  ", [("a", "N$T"), ("c", "N$T"), ("d", "OCL")]),
        ]
        text = _make_stripped_record(_SYNTHETIC_LEADER, fields)
        starts = m.find_record_starts(text)
        assert len(starts) == 1
        parsed = m.repair_record_stripped(text)
        assert parsed.unresolved == []
        assert [(f.tag, f.subfields) for f in parsed.fields if not f.is_control()] == [
            ("040", [("a", "N$T"), ("c", "N$T"), ("d", "OCL")])
        ]

    def test_ambiguous_field_reported_unresolved_not_guessed(self):
        # 245's code set includes common letters ("abcfghknps"), so a title
        # containing several of them has more than one structurally-valid
        # split -- this must come back UNRESOLVED, never a guess.
        fields = [
            m.Field_("001", None, None, content="abc123"),
            m.Field_("245", "00", [("a", "Cats and dogs"), ("c", "by Pat.")]),
        ]
        text = _make_stripped_record(_SYNTHETIC_LEADER, fields)
        parsed = m.repair_record_stripped(text)
        assert parsed.unresolved != []

    def test_override_resolves_an_otherwise_ambiguous_field(self):
        fields = [
            m.Field_("001", None, None, content="abc123"),
            m.Field_("245", "00", [("a", "Cats and dogs"), ("c", "by Pat.")]),
        ]
        text = _make_stripped_record(_SYNTHETIC_LEADER, fields)
        override_245 = ("00", [("a", "Cats and dogs"), ("c", "by Pat.")])
        parsed = m.repair_record_stripped(text, overrides={1: override_245})
        assert parsed.unresolved == []
        title_field = next(f for f in parsed.fields if f.tag == "245")
        assert title_field.subfields == [("a", "Cats and dogs"), ("c", "by Pat.")]
        raw = m.assemble_marc(parsed)
        reparsed = m.read_intact_record(raw.decode("utf-8"))
        assert reparsed is not None
        assert [f.tag for f in reparsed.fields] == [f.tag for f in parsed.fields]

    def test_unsatisfiable_record_is_unresolved_not_hung(self):
        # Truncating the record makes it impossible for any field split to
        # land exactly on the end of the blob. A small node budget keeps
        # this fast (and deterministic) even though the search would
        # otherwise have to exhaust a large space of technically-valid
        # per-field splits before concluding there's no whole-record fit.
        text = _read("six_records_corrupted.txt")
        starts = m.find_record_starts(text)
        rec_text = text[starts[0]:starts[1]]
        truncated = rec_text[:-1]
        parsed = m.repair_record_stripped(truncated, node_budget=5000)
        assert parsed.unresolved != []


# ---------------------------------------------------------------------------
# Mode 1 -- intact delimiters, corrupted leader/directory ("bad length")
# ---------------------------------------------------------------------------

class TestModeIntactDelimiters:
    @pytest.mark.parametrize(
        "fixture",
        [
            "bad_length_bib_nashvillestate_bibs_202693_me.mrc",
            "bad_missing245_bib_nashvillestate_bibs_202693_me.mrc",
            "bad_bib_mandatoryfieldsnashvillestate_bibs_202693_me.mrc",
        ],
    )
    def test_real_world_fixtures_parse_via_mode1(self, fixture):
        text = _read(fixture)
        results = m.repair_text(text)
        assert results, "expected at least one record"
        for parsed in results:
            assert parsed.unresolved == [], f"{fixture} should parse via Mode 1"

    def test_bad_length_repair_fixes_leader_and_round_trips(self):
        text = _read("bad_length_bib_nashvillestate_bibs_202693_me.mrc")
        results = m.repair_text(text)
        for parsed in results:
            raw = m.assemble_marc(parsed)
            declared_len = int(raw.decode("utf-8")[:5])
            assert declared_len == len(raw.decode("utf-8"))
            reparsed = m.read_intact_record(raw.decode("utf-8"))
            assert reparsed is not None

    def test_bad_length_first_record_title_intact(self):
        text = _read("bad_length_bib_nashvillestate_bibs_202693_me.mrc")
        parsed = m.repair_text(text)[0]
        title_field = next(f for f in parsed.fields if f.tag == "245")
        assert dict(title_field.subfields)["a"] == "Same sex :"

    def test_corrupted_next_leader_does_not_swallow_the_next_record(self):
        # Regression test: a real 91MB export had records whose leader's
        # entry-map field ("4500") was itself corrupted (e.g. "45x0"), which
        # made pattern-matching unable to find that leader at all. The old
        # slice-everything-up-front approach then merged that record's
        # bytes into the *previous* record's slice; Mode 1 would happily
        # stop at its own correct end and never notice -- or return -- the
        # extra ~20KB appended after it, silently dropping an entire record.
        # `iter_repair` must instead determine each record's own end from
        # its own real delimiters and keep going from there, so a mangled
        # *next* leader can't affect the current record's boundary at all.
        good = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[m.Field_("001", None, None, content="rec1")],
        )
        second = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[m.Field_("001", None, None, content="rec2")],
        )
        good_bytes = m.assemble_marc(good).decode("utf-8")
        second_bytes = m.assemble_marc(second).decode("utf-8")
        # corrupt the second record's entry-map field ("4500" -> "45x0"),
        # exactly like the real-world defect, so find_record_starts can't
        # find it via its normal "4500" pattern match.
        corrupted_second = second_bytes[:22] + "x0" + second_bytes[24:]
        text = good_bytes + corrupted_second

        results = m.repair_text(text)

        assert len(results) == 2
        assert results[0].unresolved == []
        assert results[0].fields[0].content == "rec1"
        assert results[1].unresolved == []
        assert results[1].fields[0].content == "rec2"

    def test_numeric_001_right_after_directory_does_not_break_parsing(self):
        # Regression test: a real 2.6GB/706K-record export hit this on a
        # record whose 001 content was "on1000049630" (an OCLC number).
        # The real directory terminator (0x1E) immediately followed by
        # that numeric-looking field data forms one more 12-char chunk
        # that also happens to look like a valid directory entry by
        # coincidence ("\x1eon100004963" -- tag "\x1eon", length/start
        # portion all digits). parse_directory used to greedily grab that
        # bogus extra entry, fail its whole-list cumulative-length check,
        # and discard the (perfectly valid) real entries along with it --
        # bailing this genuinely intact record all the way to
        # UNRESOLVED. It must parse cleanly via Mode 1 instead.
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="on1000049630"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("245", "00", [("a", "Title.")]),
            ],
        )
        text = m.assemble_marc(parsed).decode("utf-8")
        results = m.repair_text(text)
        assert len(results) == 1
        assert results[0].unresolved == []
        field001 = next(f for f in results[0].fields if f.tag == "001")
        assert field001.content == "on1000049630"


# ---------------------------------------------------------------------------
# ensure_field -- patch in a missing required field
# ---------------------------------------------------------------------------


class TestNonNumericTagRoundTrip:
    # Real bug found while adding fix_invalid_tags: parse_directory used
    # to require the WHOLE 12-char directory entry (tag+length+start) to
    # be digits, so a non-numeric tag (exactly the case being fixed) made
    # the parser think the directory ended right before that field,
    # corrupting the rest of the record. A non-numeric tag can also never
    # legitimately be a control tag (those are always 001-009), so
    # _read_intact_at/field_candidates crashed on int(entry.tag) instead
    # of just treating it as a data field.
    def test_record_with_non_numeric_tag_round_trips_intact(self):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("24A", "00", [("a", "Odd tag")]),
            ],
        )
        raw = m.assemble_marc(parsed)
        results = m.repair_text(raw.decode("utf-8"))
        assert len(results) == 1
        assert results[0].unresolved == []
        tags = [f.tag for f in results[0].fields]
        assert tags == ["008", "24A"]
        field24a = next(f for f in results[0].fields if f.tag == "24A")
        assert field24a.subfields == [("a", "Odd tag")]


class TestAssembleMarcByteLengths:
    # Real bug found via MarcEdit's MarcBreaker reporting "Record length
    # doesn't match reported record length" on records with non-ASCII
    # content: ISO 2709 lengths are byte counts, but assemble_marc used
    # to compute them with Python's len() on the decoded string, which
    # counts *characters* -- undercounting by one byte per multi-byte
    # UTF-8 character (accented letters, "$c©2024", etc.).
    def test_field_length_counts_utf8_bytes_not_characters(self):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("008", None, None, content="x" * 40),
                # "é" (e-acute) is 1 character but 2 bytes in UTF-8
                m.Field_("100", "1 ", [("a", "Renée, author.")]),
            ],
        )
        raw = m.assemble_marc(parsed)
        result = m.read_intact_record(raw.decode("utf-8"))
        assert result is not None
        field = next(f for f in result.fields if f.tag == "100")
        assert field.subfields == [("a", "Renée, author.")]

    def test_record_length_matches_actual_byte_length(self):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("520", "  ", [("a", "Résumé with café and naïve.")]),
            ],
        )
        raw = m.assemble_marc(parsed)
        declared_length = int(raw[:5])
        assert declared_length == len(raw)


class TestOversizedRecordGuard:
    def test_field_over_9999_bytes_raises(self):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[m.Field_("500", "  ", [("a", "x" * 10000)])],
        )
        with pytest.raises(m.RepairError, match="9999"):
            m.assemble_marc(parsed)

    def test_base_address_over_99999_raises(self):
        # An enormous number of tiny fields pushes the directory itself
        # (and so the base address) past the 5-digit cap -- unlike total
        # record length, there's no documented sentinel for this, since a
        # reader needs the real base address to find field data at all.
        fields = [m.Field_(f"5{i % 100:02d}", "  ", [("a", "x")]) for i in range(9000)]
        parsed = m.ParsedRecord(leader=_SYNTHETIC_LEADER, entries=[], fields=fields)
        with pytest.raises(m.RepairError, match="base address"):
            m.assemble_marc(parsed)

    def test_total_record_over_99999_bytes_uses_marc21_sentinel(self):
        # Many small fields adding up past the leader's 5-digit length cap,
        # rather than one field past its own 4-digit cap. MARC21's leader
        # spec documents 99999 as a sentinel for "actual length exceeds
        # this field" -- the record is still written out correctly (its
        # real end is always found from the terminator, never trusted from
        # the declared length -- see Mode 1), just with that declared
        # value capped.
        fields = [m.Field_(f"5{i:02d}", "  ", [("a", "x" * 9000)]) for i in range(12)]
        parsed = m.ParsedRecord(leader=_SYNTHETIC_LEADER, entries=[], fields=fields)
        raw = m.assemble_marc(parsed)
        real_length = len(raw.decode("utf-8"))
        assert real_length > 99999
        assert raw[:5] == b"99999"
        # still round-trips correctly despite the leader lying about length
        reparsed = m.read_intact_record(raw.decode("utf-8"))
        assert reparsed is not None
        assert [f.tag for f in reparsed.fields] == [f.tag for f in parsed.fields]

    def test_normal_sized_record_is_unaffected(self):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[m.Field_("245", "00", [("a", "A perfectly normal title.")])],
        )
        raw = m.assemble_marc(parsed)
        assert isinstance(raw, bytes)
        assert raw[:5] != b"99999"


# ---------------------------------------------------------------------------
# write_log -- grouped, labeled log output
# ---------------------------------------------------------------------------

class TestFindDuplicateIdentifiers:
    def test_no_entries_when_all_ids_unique(self):
        id_records = [(0, "u1", "00100"), (1, "u2", "00200"), (2, "u3", "00300")]
        assert m.find_duplicate_identifiers(id_records, "t1") == []

    def test_one_entry_per_duplicated_id_listing_every_record(self):
        id_records = [
            (0, "u1", "00100"),
            (5, "u2", "00200"),
            (12, "u1", "00150"),
        ]
        entries = m.find_duplicate_identifiers(id_records, "t1")
        assert len(entries) == 1
        e = entries[0]
        assert e.category == "duplicate_identifier"
        assert e.fixed is False
        assert e.record_id == "u1" and e.record_idx == 0
        assert e.detail == (
            "identifier used on 2 records\n"
            "\t\tposition 0 (length 00100)\n"
            "\t\tposition 12 (length 00150)")

    def test_ids_with_three_or_more_occurrences_in_one_entry(self):
        id_records = [(0, "u1", "00100"), (1, "u1", "00100"), (2, "u1", "00100")]
        entries = m.find_duplicate_identifiers(id_records, "t1")
        assert len(entries) == 1
        assert entries[0].detail.startswith("identifier used on 3 records\n")
        assert entries[0].detail.count("position ") == 3

    def test_extra_text_added_to_each_records_line(self):
        id_records = [(0, "u1", "00100"), (1, "u1", "00100")]
        entries = m.find_duplicate_identifiers(id_records, "t1", {0: "a", 1: "b"})
        assert "position 0 (length 00100, 004 a)" in entries[0].detail
        assert "position 1 (length 00100, 004 b)" in entries[0].detail

    def test_empty_identifiers_ignored(self):
        id_records = [(0, "", "00100"), (1, "", "00200")]
        assert m.find_duplicate_identifiers(id_records, "t1") == []

    def test_main_end_to_end_logs_duplicate_ids(self, tmp_path):
        rec_a = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="dup1"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("245", "00", [("a", "First.")]),
            ],
        )
        rec_b = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="dup1"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("245", "00", [("a", "Second, a longer title.")]),
            ],
        )
        raw = m.assemble_marc(rec_a) + m.assemble_marc(rec_b)
        src = tmp_path / "dupes.mrc"
        src.write_bytes(raw)
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([str(src), "-o", str(out), "--log", str(log)])
        assert rc == 0
        content = _resolve_log(log).read_text(encoding="utf-8")
        assert "duplicate_identifier" in content
        assert content.count("dup1") >= 2


def _category_header_line(lines: list[str], category: str) -> int:
    """Index of the first ("=== SECTION: category ===") line of the
    header `write_log` now always writes for `category` -- distinct
    from the description/count lines that follow it (one or more,
    depending on description wrapping -- see
    `_write_description_header`), which also start with "===" but
    don't have this "SECTION: category" shape."""
    return next(
        i for i, ln in enumerate(lines)
        if ln.startswith("===") and f": {category} ===" in ln
    )


class TestWriteRunTimingHeader:
    def test_basenames_source_and_repaired_paths(self, tmp_path):
        log_path = tmp_path / "run.log"
        now = m.datetime.now(m.timezone.utc)
        m._write_run_timing_header(
            str(log_path), now, now,
            "/some/dir/source.mrc", "/other/dir/repaired.mrc", None,
        )
        content = log_path.read_text(encoding="utf-8")
        assert "Source filename: source.mrc\n" in content
        assert "Repaired filename: repaired.mrc\n" in content

    def test_omits_problem_line_when_none(self, tmp_path):
        log_path = tmp_path / "run.log"
        now = m.datetime.now(m.timezone.utc)
        m._write_run_timing_header(
            str(log_path), now, now, "source.mrc", "repaired.mrc", None,
        )
        content = log_path.read_text(encoding="utf-8")
        assert "Problem filename" not in content

    def test_basenames_problem_path_when_given(self, tmp_path):
        log_path = tmp_path / "run.log"
        now = m.datetime.now(m.timezone.utc)
        m._write_run_timing_header(
            str(log_path), now, now,
            "source.mrc", "repaired.mrc", "/some/dir/problem.mrc",
        )
        content = log_path.read_text(encoding="utf-8")
        assert "Problem filename: problem.mrc\n" in content


class TestScriptVersion:
    def test_header_has_a_script_version_line_after_the_filenames(self, tmp_path):
        log_path = tmp_path / "run.log"
        now = m.datetime.now(m.timezone.utc)
        m._write_run_timing_header(
            str(log_path), now, now, "source.mrc", "repaired.mrc", "problem.mrc",
        )
        lines = log_path.read_text(encoding="utf-8").splitlines()
        assert lines[1].startswith("Source filename:")
        assert lines[2].startswith("Repaired filename:")
        assert lines[3].startswith("Problem filename:")
        assert lines[4].startswith("Script version: ")

    def test_install_info_file_gives_sha_date_and_ref(self, tmp_path):
        (tmp_path / ".marc_repair_install_info").write_text(
            "sha=0123456789abcdef0123\ndate=2026-10-30T12:34:56Z\nref=main\n", encoding="utf-8"
        )
        assert m.script_version(str(tmp_path)) == (
            "0123456789ab (committed 2026-10-30T12:34:56Z, ref main)"
        )

    def test_old_sha_only_marker_has_no_date(self, tmp_path):
        (tmp_path / ".marc_repair_install_version").write_text("fedcba9876543210\n", encoding="utf-8")
        out = m.script_version(str(tmp_path))
        assert out.startswith("fedcba987654 (commit date unknown")

    def test_nothing_to_go_on_says_unknown(self, tmp_path):
        assert m.script_version(str(tmp_path)).startswith("unknown")

    def test_git_checkout_reports_commit_date_in_utc_and_flags_edits(self, tmp_path):
        import subprocess

        def git(*args):
            subprocess.run(
                ["git", "-C", str(tmp_path), *args], check=True, capture_output=True,
                env={**os.environ, "GIT_COMMITTER_DATE": "2026-10-30T08:00:00-04:00",
                     "GIT_AUTHOR_DATE": "2026-10-30T08:00:00-04:00"},
            )

        git("init", "-q", "-b", "work")
        git("config", "user.email", "t@example.com")
        git("config", "user.name", "t")
        (tmp_path / "f.txt").write_text("one\n", encoding="utf-8")
        git("add", "f.txt")
        git("commit", "-q", "-m", "first")
        clean = m.script_version(str(tmp_path))
        assert "(committed 2026-10-30T12:00:00Z, ref work)" in clean
        assert "uncommitted" not in clean
        (tmp_path / "f.txt").write_text("two\n", encoding="utf-8")
        assert m.script_version(str(tmp_path)).endswith(" + uncommitted changes")


class TestWriteLog:
    def test_groups_by_fixed_then_category_with_headers(self, tmp_path):
        entries = [
            m.LogEntry("some_not_fixed_thing", False, "t1", 0, "u1", "no 008"),
            # synthetic, never-specially-categorized names -- generic
            # so this test doesn't break if some real category later
            # moves into a dedicated section like FIXED/REQUIRES
            # ATTENTION or INFORMATIONAL (both currently fall back to
            # NOT FIXED/INFORMATIONAL respectively -- see `_section_for`)
            m.LogEntry("some_fixed_thing", True, "t2", 0, "u1", "added 245"),
            m.LogEntry("some_not_fixed_thing", False, "t3", 1, "u2", "no 008 either"),
            m.LogEntry("some_other_fixed_thing", True, "t4", 1, "u2", "removed 650"),
        ]
        log_path = tmp_path / "run.log"
        m.write_log(str(log_path), entries, full_categories={"some_not_fixed_thing"})
        lines = log_path.read_text(encoding="utf-8").splitlines()

        not_fixed_header = _category_header_line(lines, "some_not_fixed_thing")
        fixed_added_header = _category_header_line(lines, "some_fixed_thing")
        fixed_removed_header = _category_header_line(lines, "some_other_fixed_thing")
        assert lines[not_fixed_header].startswith("=== NOT FIXED")
        assert "2 record(s)" in lines[not_fixed_header + 2]
        assert not_fixed_header < fixed_added_header
        assert not_fixed_header < fixed_removed_header
        # the two entries are adjacent, not interleaved with the
        # unrelated fixed entries
        not_fixed_lines = [ln for ln in lines if ln.startswith("\t") and "no 008" in ln]
        assert len(not_fixed_lines) == 2

    def test_count_line_splits_instances_from_records_when_they_differ(self, tmp_path):
        # Two findings land on the same record (0) -- e.g.
        # suspect_marc8_escape can fire more than once per record --
        # so "instances" (log entries) and "records" (distinct
        # record_idx values) diverge and the count line must say so.
        entries = [
            m.LogEntry("some_not_fixed_thing", False, "t1", 0, "u1", "first escape"),
            m.LogEntry("some_not_fixed_thing", False, "t2", 0, "u1", "second escape"),
            m.LogEntry("some_not_fixed_thing", False, "t3", 1, "u2", "third escape"),
        ]
        log_path = tmp_path / "run.log"
        m.write_log(str(log_path), entries, full_categories={"some_not_fixed_thing"})
        lines = log_path.read_text(encoding="utf-8").splitlines()
        not_fixed_header = _category_header_line(lines, "some_not_fixed_thing")
        count_line = next(
            ln for ln in lines[not_fixed_header:] if ln.startswith("=== ") and "record(s)" in ln
        )
        assert count_line == "=== 3 instance(s) in 2 record(s) ==="

    def test_count_line_stays_plain_when_one_instance_per_record(self, tmp_path):
        entries = [
            m.LogEntry("some_not_fixed_thing", False, "t1", 0, "u1", "no 008"),
            m.LogEntry("some_not_fixed_thing", False, "t2", 1, "u2", "no 008 either"),
        ]
        log_path = tmp_path / "run.log"
        m.write_log(str(log_path), entries, full_categories={"some_not_fixed_thing"})
        lines = log_path.read_text(encoding="utf-8").splitlines()
        not_fixed_header = _category_header_line(lines, "some_not_fixed_thing")
        count_line = next(
            ln for ln in lines[not_fixed_header:] if ln.startswith("=== ") and "record(s)" in ln
        )
        assert count_line == "=== 2 record(s) ==="

    def test_appends_rather_than_overwrites(self, tmp_path):
        # fixed=False (rather than True) so these synthetic, unrecognized
        # categories fall back to NOT FIXED rather than INFORMATIONAL --
        # INFORMATIONAL categories are never listed in full (see
        # `write_log`), which would defeat the point of this test.
        log_path = tmp_path / "run.log"
        full = {"cat_a", "cat_b"}
        m.write_log(
            str(log_path), [m.LogEntry("cat_a", False, "t1", 0, "", "first")],
            full_categories=full,
        )
        m.write_log(
            str(log_path), [m.LogEntry("cat_b", False, "t2", 0, "", "second")],
            full_categories=full,
        )
        content = log_path.read_text(encoding="utf-8")
        assert "first" in content
        assert "second" in content

    def test_duplicate_records_section_sits_after_fixed(self, tmp_path):
        entries = [
            m.LogEntry("removed_invalid_subfield", True, "t1", 0, "u1", "added 245"),
            m.LogEntry("some_not_fixed_thing", False, "t2", 1, "u2", "no 008"),
            m.LogEntry("duplicate_identifier", False, "t3", 2, "u3", "dup"),
        ]
        log_path = tmp_path / "run.log"
        m.write_log(str(log_path), entries)
        lines = log_path.read_text(encoding="utf-8").splitlines()

        not_fixed_header = next(i for i, ln in enumerate(lines) if ln.startswith("=== NOT FIXED"))
        fixed_header = next(i for i, ln in enumerate(lines) if ln.startswith("=== FIXED"))
        dup_header = next(i for i, ln in enumerate(lines) if ln.startswith("=== DUPLICATE"))
        assert not_fixed_header < fixed_header < dup_header
        # the duplicate entry's own detail line lands under the
        # DUPLICATE RECORDS header, not generically under NOT FIXED,
        # even though .fixed is False
        dup_line_idx = next(i for i, ln in enumerate(lines) if "dup" in ln and "\t" in ln)
        assert dup_line_idx > dup_header

    def test_needs_review_sits_above_flagged_not_changed(self, tmp_path):
        entries = [
            m.LogEntry("padded_indicators", True, "t1", 0, "u1", "padded"),
            m.LogEntry("added_default_245", True, "t2", 1, "u2", "placeholder 245"),
            m.LogEntry("doubled_proxy_url", False, "t3", 2, "u3", "doubled proxy"),
            m.LogEntry("duplicate_identifier", False, "t4", 3, "u4", "dup"),
            m.LogEntry("removed_invalid_subfield", True, "t5", 4, "u5", "removed $!"),
        ]
        log_path = tmp_path / "run.log"
        m.write_log(str(log_path), entries)
        lines = log_path.read_text(encoding="utf-8").splitlines()

        def header(prefix):
            return next(i for i, ln in enumerate(lines) if ln.startswith(prefix))

        order = [
            header("=== FIXED/REQUIRES ATTENTION"),
            header("=== DUPLICATE RECORDS"),
            header("=== NEEDS REVIEW: added_default_245"),
            header("=== FLAGGED, NOT CHANGED: doubled_proxy_url"),
            header("=== INFORMATIONAL: padded_indicators"),
        ]
        assert order == sorted(order)
        # flag-only findings are always listed in full
        assert any("doubled proxy" in ln for ln in lines[order[3]:order[4]])

    def test_informational_section_sits_after_fixed(self, tmp_path):
        entries = [
            m.LogEntry("some_not_fixed_thing", False, "t1", 0, "u1", "no 008"),
            m.LogEntry("removed_invalid_subfield", True, "t2", 0, "u1", "added 245"),
            m.LogEntry("duplicate_identifier", False, "t3", 1, "u2", "dup"),
            m.LogEntry(
                "added_default_008", True, "t4", 2, "u3", "added placeholder 008",
            ),
            m.LogEntry("leader_byte_defaulted", True, "t5", 2, "u3", "byte 05 defaulted"),
            m.LogEntry("leader_entry_map_fixed", True, "t6", 2, "u3", "entry map fixed"),
            m.LogEntry("normalized_subfield_9_to_0", True, "t7", 2, "u3", "9 -> 0"),
        ]
        log_path = tmp_path / "run.log"
        informational_categories = {
            "added_default_008", "leader_byte_defaulted", "leader_entry_map_fixed",
            "normalized_subfield_9_to_0",
        }
        m.write_log(str(log_path), entries, full_categories=informational_categories)
        lines = log_path.read_text(encoding="utf-8").splitlines()

        not_fixed_header = next(i for i, ln in enumerate(lines) if ln.startswith("=== NOT FIXED"))
        fixed_header = next(i for i, ln in enumerate(lines) if ln.startswith("=== FIXED"))
        dup_header = next(i for i, ln in enumerate(lines) if ln.startswith("=== DUPLICATE"))
        informational_headers = [
            _category_header_line(lines, c) for c in informational_categories
        ]
        assert not_fixed_header < fixed_header < dup_header < min(informational_headers)
        # naming these categories in full_categories has no effect --
        # INFORMATIONAL categories are never listed in full (see
        # `write_log`)
        info_lines = [ln for ln in lines[min(informational_headers):] if ln.startswith("\t")]
        assert info_lines == []

    def test_blank_line_before_each_header_except_the_first(self, tmp_path):
        entries = [
            m.LogEntry("some_not_fixed_thing", False, "t1", 0, "u1", "no 008"),
            m.LogEntry("added_field", True, "t2", 0, "u1", "added 245"),
        ]
        log_path = tmp_path / "run.log"
        m.write_log(str(log_path), entries)
        lines = log_path.read_text(encoding="utf-8").splitlines()
        # 2 categories * 3 header lines each (SECTION: category /
        # description / count)
        header_block_starts = [
            _category_header_line(lines, "some_not_fixed_thing"),
            _category_header_line(lines, "added_field"),
        ]
        assert header_block_starts[0] == 0
        # second category's header block is preceded by a blank line
        assert lines[header_block_starts[1] - 1] == ""


# ---------------------------------------------------------------------------
# ProgressReporter percent follows records processed, not read-ahead
# ---------------------------------------------------------------------------

def test_progress_percent_uses_bytes_consumed_not_read_ahead(capsys):
    reporter = m.ProgressReporter(total_bytes=1000, min_interval=0)
    reporter.on_progress(1000)  # reader already buffered the whole file
    reporter.bytes_consumed = 250
    reporter.maybe_print(10)
    assert " 25.0% of input" in capsys.readouterr().err


def test_progress_percent_falls_back_to_bytes_read(capsys):
    reporter = m.ProgressReporter(total_bytes=1000, min_interval=0)
    reporter.on_progress(400)
    reporter.maybe_print(10)
    assert " 40.0% of input" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# ProgressReporter.maybe_print_estimate -- early one-time runtime estimate
# ---------------------------------------------------------------------------

class TestProgressEstimate:
    def test_does_not_fire_before_warmup_floor(self, capsys):
        reporter = m.ProgressReporter(total_bytes=1_000_000)
        reporter.maybe_print_estimate(10, 1000)  # below the 20-record warm-up floor
        assert reporter.estimate_shown is False
        assert reporter._estimate_warmup_time is None
        assert capsys.readouterr().err == ""

    def test_first_call_past_warmup_only_anchors_the_sample(self, capsys):
        # the first call to reach the warm-up floor doesn't fire the
        # estimate even though it clears the old 200-record/1s
        # thresholds by itself -- it only anchors where the real sample
        # window starts (see test_fires_once_past_thresholds)
        reporter = m.ProgressReporter(total_bytes=1_000_000)
        reporter.start_time -= 5.0
        reporter.maybe_print_estimate(300, 150_000)
        assert reporter.estimate_shown is False
        assert reporter._estimate_warmup_n == 300
        assert capsys.readouterr().err == ""

    def test_fires_once_past_thresholds(self, capsys):
        reporter = m.ProgressReporter(total_bytes=1_000_000)
        # anchor the warm-up point first, simulating a slow first read
        # that burned 10s before only 20 records got through -- none of
        # that should count toward the rate below
        reporter.start_time -= 10.0
        reporter.maybe_print_estimate(20, 1_000)
        assert reporter.estimate_shown is False
        reporter._estimate_warmup_time -= 1.0  # simulate 1s elapsed since warm-up
        reporter.maybe_print_estimate(220, 101_000)
        assert reporter.estimate_shown is True
        err = capsys.readouterr().err
        assert "Estimated total runtime" in err
        assert "1.0 MB" in err

        # a second call is a no-op -- already shown once
        err_before = err
        reporter.maybe_print_estimate(400, 200_000)
        assert capsys.readouterr().err == ""
        assert err_before  # sanity: the first call did print something

    def test_no_op_without_total_bytes(self, capsys):
        reporter = m.ProgressReporter(total_bytes=0)
        reporter.maybe_print_estimate(20, 10_000)
        assert reporter._estimate_warmup_time is None  # never even anchored
        reporter.maybe_print_estimate(220, 100_000)
        assert reporter.estimate_shown is False
        assert capsys.readouterr().err == ""

    def test_ignores_bytes_read_from_buffered_lookahead(self, capsys):
        # Regression test for a real bug: using self.bytes_read (which
        # reflects the streaming reader's buffered-ahead chunk, already
        # much larger than what's actually been processed) instead of
        # the caller-tracked bytes_consumed produced a wildly wrong
        # ("~0s" on a run that actually took 12s) early estimate.
        reporter = m.ProgressReporter(total_bytes=1_000_000)
        reporter.on_progress(32_000_000)  # a whole read-ahead chunk
        reporter.maybe_print_estimate(20, 1_000)
        reporter._estimate_warmup_time -= 1.0
        reporter.maybe_print_estimate(220, 10_000)  # but only 10KB actually consumed
        err = capsys.readouterr().err
        assert "Estimated total runtime: ~0s" not in err

    def test_warmup_sample_discards_slow_startup(self, capsys):
        # Regression test for the real overestimate this fix targets: a
        # slow first chunk read burns several seconds before only a
        # couple hundred records get through, then throughput is fast
        # and steady for the rest of the sample window. The old
        # single-clock-from-construction approach would have folded
        # that slow start into the rate and wildly overestimated the
        # total runtime; anchoring the sample at the warm-up point
        # should ignore it and produce an estimate close to the true
        # steady-state rate.
        reporter = m.ProgressReporter(total_bytes=1_000_000)
        reporter.start_time -= 20.0  # the "slow first read" burned 20s
        reporter.maybe_print_estimate(20, 10_000)
        assert reporter.estimate_shown is False
        # post-warm-up: 200 records / 100KB in a fast, steady 1s
        reporter._estimate_warmup_time -= 1.0
        reporter.maybe_print_estimate(220, 110_000)
        assert reporter.estimate_shown is True
        err = capsys.readouterr().err
        # steady rate: 100KB/s -> 1,000,000 bytes / 100,000 B/s = 10s
        assert "Estimated total runtime: ~10s" in err


class TestPromptsForMissingInput:
    def test_prompts_and_uses_typed_path(self, tmp_path, monkeypatch):
        src = tmp_path / "in.mrc"
        src.write_bytes(
            m.assemble_marc(m.ParsedRecord(
                leader=_SYNTHETIC_LEADER, entries=[],
                fields=[m.Field_("001", None, None, content="rec6"), m.Field_("245", "00", [("a", "Title.")])],
            ))
        )
        out = tmp_path / "out.mrc"
        monkeypatch.setattr("builtins.input", lambda prompt="": str(src))
        rc = m.main(["-o", str(out)])
        assert rc == 0
        assert out.exists()

    def test_reprompts_on_nonexistent_path_then_accepts_a_real_one(self, tmp_path, monkeypatch):
        src = tmp_path / "in.mrc"
        src.write_bytes(
            m.assemble_marc(m.ParsedRecord(
                leader=_SYNTHETIC_LEADER, entries=[],
                fields=[m.Field_("001", None, None, content="rec5"), m.Field_("245", "00", [("a", "Title.")])],
            ))
        )
        out = tmp_path / "out.mrc"
        answers = iter([str(tmp_path / "does_not_exist.mrc"), str(src)])
        monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
        rc = m.main(["-o", str(out)])
        assert rc == 0
        assert out.exists()

    def test_eof_on_prompt_exits_with_error(self, monkeypatch):
        def raise_eof(prompt=""):
            raise EOFError

        monkeypatch.setattr("builtins.input", raise_eof)
        with pytest.raises(SystemExit) as exc_info:
            m.main([])
        assert exc_info.value.code == 2


class TestCLIHelpers:
    def test_default_output_path_appends_repaired_before_extension(self):
        assert m._default_output_path("/tmp/foo.mrc") == "/tmp/foo_repaired.mrc"

    def test_default_output_path_always_uses_mrc_extension(self):
        # Repaired output is always valid binary MARC, regardless of the
        # input's own extension (or lack of one) -- e.g. .marc, .dat, or
        # a pasted-text .txt file should still get a .mrc sibling.
        assert m._default_output_path("/tmp/foo") == "/tmp/foo_repaired.mrc"
        assert m._default_output_path("/tmp/foo.marc") == "/tmp/foo_repaired.mrc"
        assert m._default_output_path("/tmp/foo.txt") == "/tmp/foo_repaired.mrc"

    def test_main_writes_repaired_file_next_to_input(self, tmp_path):
        src = tmp_path / "bad_length.mrc"
        src.write_bytes(
            _read("bad_length_bib_nashvillestate_bibs_202693_me.mrc").encode("utf-8")
        )
        rc = m.main([str(src)])
        assert rc == 0
        expected_out = tmp_path / "bad_length_repaired.mrc"
        assert expected_out.exists()

    def test_main_sample_problems_bare_flag_defaults_path_next_to_output(self, tmp_path):
        # kitchen_sink_bib.mrc deliberately contains a couple of
        # genuinely unfixable records, so main() here returns 1 -- not
        # what this test is checking; it's only verifying where the
        # sample file lands when --sample-problems is given bare.
        src = tmp_path / "kitchen_sink_bib.mrc"
        src.write_bytes(_read("kitchen_sink_bib.mrc").encode("utf-8"))
        m.main([str(src), "--sample-problems"])
        expected_sample = tmp_path / "sampled_problems.mrc"
        assert expected_sample.exists()
        assert expected_sample.stat().st_size > 0

    def test_main_sample_problems_explicit_path_still_honored(self, tmp_path):
        src = tmp_path / "kitchen_sink_bib.mrc"
        src.write_bytes(_read("kitchen_sink_bib.mrc").encode("utf-8"))
        sample_path = tmp_path / "my_sample.mrc"
        m.main([str(src), "--sample-problems", str(sample_path)])
        assert sample_path.exists()
        assert not (tmp_path / "sampled_problems.mrc").exists()

    def test_main_ensure_field_end_to_end(self, tmp_path):
        src = tmp_path / "missing245.mrc"
        src.write_bytes(
            _read("bad_missing245_bib_nashvillestate_bibs_202693_me.mrc").encode("utf-8")
        )
        out = tmp_path / "out.mrc"
        rc = m.main([str(src), "-o", str(out), "--ensure-field", "245:00:a=No title"])
        assert rc == 0
        results = m.repair_text(m._read_text(str(out)))
        assert all(any(f.tag == "245" for f in r.fields) for r in results)


class TestGuaranteeImportable:
    """A record over 99999 bytes is diverted to the _error file by
    default (same destination as a genuinely UNFIXABLE record), not
    something you opt into -- confirmed empirically that it makes FOLIO
    Data Import abort its entire batch with no job log at all, rather
    than rejecting just that one record. --allow-oversized-sentinel
    opts back into the old behavior (kept in the main output, logged as
    oversized_sentinel_fixed) for an import target confirmed to handle
    the sentinel correctly.

    --guarantee-importable additionally splits the output three ways:
    records that wouldn't break the whole import but need a human
    decision first go to _needs_review (this flag implies --no-add-
    default-245, for the same "don't leave a guess in the main output"
    reasoning the oversized case already uses by default); everything
    else stays in the main output, guaranteed importable.

    Run against the real, checked-in kitchen_sink_bib.mrc (not an
    isolated single-record fixture) so these assertions exercise the
    same file-wide conditions (shared `used_tags`, whole-file encoding
    detection, etc.) a real run would hit.

    To add a regression test for a newly-confirmed finding: add one
    line to _GUARANTEE_IMPORTABLE_CASES below, naming the kitchen-sink
    record's own identifier (its 001/004, e.g. "ks-oversized-ok") and
    which of the three output files it should end up in ("repaired",
    "error", or "needs_review") -- no other code changes needed.
    """

    #: (record identifier in kitchen_sink_bib.mrc, expected output file)
    _GUARANTEE_IMPORTABLE_CASES = [
        ("ks-toobig-trim", "repaired"),  # >99999 bytes, trimmed to fit
        ("ks-toobig-notrimmable", "error"),  # >99999 bytes, nothing removable
        ("ks-oversized-ok", "repaired"),  # >99999 bytes, 5xx trimmed to fit
        ("ks-oversized-bad", "error"),  # genuinely unfixable (field >9999) -- also has no
        # 245, so this doubles as a regression test that UNFIXABLE takes priority over
        # missing-245 diversion when a record hits both
        ("ks-no245", "needs_review"),  # missing 245 -- guarantee-importable implies
        # --no-add-default-245, so this is diverted rather than getting a placeholder
        ("ks-smartchar", "repaired"),  # ordinary repaired record -- unaffected by this flag
        ("ks-dupe-id", "repaired"),  # flagged (duplicate_identifier) but still importable
    ]

    @pytest.fixture(scope="class")
    @classmethod
    def run_with_flag(cls, tmp_path_factory):
        tmp_path = tmp_path_factory.mktemp("guarantee_importable")
        src = tmp_path / "kitchen_sink_bib.mrc"
        src.write_bytes(_read("kitchen_sink_bib.mrc").encode("utf-8"))
        out = tmp_path / "out.mrc"
        m.main([str(src), "-o", str(out), "--guarantee-importable"])
        return {
            "repaired": out.read_bytes() if out.exists() else b"",
            "error": (
                (tmp_path / "out_error.mrc").read_bytes()
                if (tmp_path / "out_error.mrc").exists() else b""
            ),
            "needs_review": (
                (tmp_path / "out_needs_review.mrc").read_bytes()
                if (tmp_path / "out_needs_review.mrc").exists() else b""
            ),
        }

    @pytest.mark.parametrize("record_id,expected_file", _GUARANTEE_IMPORTABLE_CASES)
    def test_record_routed_to_expected_file(self, run_with_flag, record_id, expected_file):
        needle = record_id.encode()
        for file_label, content in run_with_flag.items():
            found = needle in content
            assert found == (file_label == expected_file), (
                f"{record_id} expected in {expected_file!r}, "
                f"found in {file_label!r}={found}"
            )

    def test_oversized_record_diverted_by_default_no_flags_needed(self, tmp_path):
        # The oversized record is diverted to _error even with NO flags
        # at all -- this is the default, not something --guarantee-
        # importable (or anything else) has to be passed to get.
        src = tmp_path / "kitchen_sink_bib.mrc"
        src.write_bytes(_read("kitchen_sink_bib.mrc").encode("utf-8"))
        out = tmp_path / "out.mrc"
        m.main([str(src), "-o", str(out), "--no-trim-oversized-record"])
        assert b"ks-oversized-ok" not in out.read_bytes()
        assert b"ks-oversized-ok" in (tmp_path / "out_error.mrc").read_bytes()

    def test_allow_oversized_sentinel_restores_old_behavior(self, tmp_path):
        # --allow-oversized-sentinel opts back into keeping the record
        # in the main output, for an import target confirmed to handle
        # the sentinel correctly.
        src = tmp_path / "kitchen_sink_bib.mrc"
        src.write_bytes(_read("kitchen_sink_bib.mrc").encode("utf-8"))
        out = tmp_path / "out.mrc"
        m.main([str(src), "-o", str(out), "--allow-oversized-sentinel",
                "--no-trim-oversized-record"])
        assert b"ks-oversized-ok" in out.read_bytes()
        error_path = tmp_path / "out_error.mrc"
        if error_path.exists():
            assert b"ks-oversized-ok" not in error_path.read_bytes()

    def test_diverted_record_logged_as_unfixable_not_oversized_sentinel_fixed(self, tmp_path):
        src = tmp_path / "kitchen_sink_bib.mrc"
        src.write_bytes(_read("kitchen_sink_bib.mrc").encode("utf-8"))
        out = tmp_path / "out.mrc"
        log_path = tmp_path / "out.log"
        m.main([str(src), "-o", str(out), "--guarantee-importable", "--log", str(log_path),
                "--log-zero", "--no-trim-oversized-record"])
        log_text = _resolve_log(log_path).read_text(encoding="utf-8")
        assert "ks-oversized-ok" in log_text
        assert re.search(r"=== [^\n]*: unfixable ===", log_text)
        # oversized_sentinel_fixed always gets a header (it's an
        # always-on category -- see active_categories), but with
        # --guarantee-importable set it should always show 0 hits: the
        # one record that would have triggered it was diverted to
        # unfixable instead.
        count_match = re.search(
            r"=== [^\n]*: oversized_sentinel_fixed ===\n(?:=== [^\n]*\n)+?"
            r"=== (\d+) record\(s\) ===",
            log_text,
        )
        assert count_match is not None
        assert count_match.group(1) == "0"

    @pytest.mark.parametrize("record_id", ["ks-clean-book", "ks-clean-ejournal"])
    def test_pristine_record_produces_zero_log_entries(self, tmp_path, capsys, record_id):
        # kitchen_sink_bib.mrc's two "ks-clean-*" records exist
        # specifically to prove at least some records come out the other
        # end completely untouched -- every OTHER record in the fixture
        # exists to exercise one defect category, and the real padding
        # records were pulled from a source file chosen BECAUSE it has
        # missing-$a defects (see build_kitchen_sink.py). Isolate the
        # record (full-file conditions, like duplicate_identifier, can't
        # apply to a single unique id) and check the one summary count
        # that's authoritative regardless of which categories are
        # listed in full -- the only way to prove zero across every
        # category at once, not just the ones that print per-record
        # detail.
        with open(_fixture("kitchen_sink_bib.mrc"), "rb") as f:
            data = f.read()
        parts = [p + b"\x1d" for p in data.split(b"\x1d") if p]
        matching = [r for r in parts if record_id.encode() in r]
        assert len(matching) == 1
        src = tmp_path / "single.mrc"
        src.write_bytes(matching[0])
        out = tmp_path / "out.mrc"
        m.main([str(src), "-o", str(out)])
        assert record_id.encode() in out.read_bytes()
        err = capsys.readouterr().err
        count_match = re.search(r"\((\d+) record-level finding\(s\)", err)
        assert count_match is not None
        assert count_match.group(1) == "0"


class TestMissingSubfieldAPatchedInPlace:
    def test_245_missing_a_is_patched_in_place_not_stripped_and_replaced(self, tmp_path):
        # Regression test for record 46032 (u71720) in real data: a 245
        # present but missing its required $a (e.g.
        # "=245 00$h[electronic resource]") keeps its other subfields --
        # $a is added to the existing field rather than the field being
        # stripped by --strip-missing-required-a and rebuilt from
        # scratch (245 is deliberately excluded from required_a_tags.txt
        # for exactly this reason).
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="u71720"),
                m.Field_("245", "00", [("h", "[electronic resource]")]),
            ],
        )
        src = tmp_path / "defective245.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([str(src), "-o", str(out), "--log", str(log)])
        assert rc == 0
        results = m.repair_text(m._read_text(str(out)))
        assert len(results) == 1
        title_fields = [f for f in results[0].fields if f.tag == "245"]
        assert len(title_fields) == 1
        assert title_fields[0].subfields == [("a", "No title"), ("h", "[electronic resource]")]
        # both the patched 245 (added_default_245) and the missing-008
        # default (added_default_008) are FIXED/REQUIRES ATTENTION,
        # listed in full by default
        content = _resolve_log(log).read_text(encoding="utf-8")
        assert "NEEDS REVIEW: added_245_a_to_existing_245" in content
        assert "INFORMATIONAL: added_default_008" in content
        assert _detail_line_marker("added_245_a_to_existing_245").search(content)
        # added_default_008 is summarised in the main log; the record list
        # lives in its own file
        assert "records were missing the required 008" in content
        detail = list(tmp_path.glob("*_added_default_008.txt"))
        assert len(detail) == 1
        assert "added default 008 (was missing)" in detail[0].read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# count_records / --count -- fast record count, no parsing
# ---------------------------------------------------------------------------

class TestCountRecords:
    def test_counts_one_record(self, tmp_path):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[m.Field_("245", "00", [("a", "Title.")])],
        )
        src = tmp_path / "one.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        assert m.count_records(str(src)) == 1

    def test_counts_multiple_records(self, tmp_path):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[m.Field_("245", "00", [("a", "Title.")])],
        )
        raw = m.assemble_marc(parsed) * 5
        src = tmp_path / "five.mrc"
        src.write_bytes(raw)
        assert m.count_records(str(src)) == 5

    def test_counts_across_chunk_boundaries(self, tmp_path):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[m.Field_("500", "  ", [("a", "x" * 500)])],
        )
        raw = m.assemble_marc(parsed) * 20
        src = tmp_path / "chunked.mrc"
        src.write_bytes(raw)
        # force many small reads so a record terminator landing exactly
        # on a chunk boundary is still counted correctly
        assert m.count_records(str(src), chunk_size=17) == 20

    def test_empty_file_counts_zero(self, tmp_path):
        src = tmp_path / "empty.mrc"
        src.write_bytes(b"")
        assert m.count_records(str(src)) == 0

    def test_main_count_flag_prints_count_and_writes_no_output(self, tmp_path, capsys):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[m.Field_("245", "00", [("a", "Title.")])],
        )
        raw = m.assemble_marc(parsed) * 3
        src = tmp_path / "three.mrc"
        src.write_bytes(raw)
        rc = m.main([str(src), "--count"])
        assert rc == 0
        out = capsys.readouterr().out
        assert "3" in out
        assert not (tmp_path / "three_repaired.mrc").exists()


_HOLDINGS_LEADER = _SYNTHETIC_LEADER[:6] + "x" + _SYNTHETIC_LEADER[7:]


class TestSplitBibHoldings:
    def _bib_record(self) -> bytes:
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="rec4"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("245", "00", [("a", "Title.")]),
            ],
        )
        return m.assemble_marc(parsed)

    def _holdings_record(self, ok: bool = True) -> bytes:
        fields = [m.Field_("008", None, None, content="x" * m.HOLDINGS_008_LENGTH)] if ok else []
        parsed = m.ParsedRecord(
            leader=_HOLDINGS_LEADER,
            entries=[],
            fields=fields + [m.Field_("852", "  ", [("a", "Main Library"), ("h", "ABC123")])],
        )
        return m.assemble_marc(parsed)

    def test_classify_bib_or_holdings(self):
        assert m.classify_bib_or_holdings(self._bib_record()) == "bib"
        assert m.classify_bib_or_holdings(self._holdings_record()) == "holdings"
        assert m.classify_bib_or_holdings(b"") == "unclassified"
        authority_leader = _SYNTHETIC_LEADER[:6] + "z" + _SYNTHETIC_LEADER[7:]
        authority = m.assemble_marc(
            m.ParsedRecord(leader=authority_leader, entries=[], fields=[
                m.Field_("100", "1 ", [("a", "Name.")]),
            ])
        )
        assert m.classify_bib_or_holdings(authority) == "unclassified"

    def test_splits_bib_and_holdings_into_separate_files(self, tmp_path):
        raw = self._bib_record() + self._holdings_record() + self._bib_record()
        src = tmp_path / "mixed.mrc"
        src.write_bytes(raw)
        bib_out = tmp_path / "bib.mrc"
        holdings_out = tmp_path / "holdings.mrc"
        unclassified_out = tmp_path / "unclassified.mrc"
        counts = m.split_bib_holdings(
            str(src), str(bib_out), str(holdings_out), str(unclassified_out)
        )
        assert counts == {"bib": 2, "holdings": 1, "unclassified": 0}
        assert m.count_records(str(bib_out)) == 2
        assert m.count_records(str(holdings_out)) == 1
        assert not unclassified_out.exists()

    def test_splits_correctly_across_many_small_chunks(self, tmp_path):
        # Regression test: a tiny chunk_size forces many reads and many
        # buffer compactions, exercising the cursor/compaction logic
        # (rather than a single in-memory buffer) that replaced an
        # earlier, accidentally-quadratic re-slice-on-every-record
        # implementation.
        records = [self._bib_record(), self._holdings_record()] * 15
        raw = b"".join(records)
        src = tmp_path / "many.mrc"
        src.write_bytes(raw)
        bib_out = tmp_path / "bib.mrc"
        holdings_out = tmp_path / "holdings.mrc"
        unclassified_out = tmp_path / "unclassified.mrc"
        counts = m.split_bib_holdings(
            str(src), str(bib_out), str(holdings_out), str(unclassified_out),
            chunk_size=17,
        )
        assert counts == {"bib": 15, "holdings": 15, "unclassified": 0}
        assert m.count_records(str(bib_out)) == 15
        assert m.count_records(str(holdings_out)) == 15

    def test_unclassified_record_is_not_guessed_at(self, tmp_path):
        authority_leader = _SYNTHETIC_LEADER[:6] + "z" + _SYNTHETIC_LEADER[7:]
        parsed = m.ParsedRecord(
            leader=authority_leader, entries=[], fields=[m.Field_("100", "1 ", [("a", "Name.")])]
        )
        raw = self._bib_record() + m.assemble_marc(parsed)
        src = tmp_path / "mixed.mrc"
        src.write_bytes(raw)
        bib_out = tmp_path / "bib.mrc"
        holdings_out = tmp_path / "holdings.mrc"
        unclassified_out = tmp_path / "unclassified.mrc"
        counts = m.split_bib_holdings(
            str(src), str(bib_out), str(holdings_out), str(unclassified_out)
        )
        assert counts == {"bib": 1, "holdings": 0, "unclassified": 1}
        assert unclassified_out.exists()
        assert m.count_records(str(unclassified_out)) == 1

    def test_main_split_flag_writes_expected_files_and_repairs_holdings(self, tmp_path, capsys):
        raw = self._bib_record() + self._holdings_record(ok=False)
        src = tmp_path / "mixed.mrc"
        src.write_bytes(raw)
        rc = m.main([str(src), "--split-bib-holdings"])
        rd = next(tmp_path.glob("mixed_2*Z"))
        assert rc == 0
        assert (rd / "mixed_bib.mrc").exists()
        assert (rd / "mixed_holdings.mrc").exists()
        assert (tmp_path / "mixed_holdings_repaired.mrc").exists()
        assert (tmp_path / "mixed_bib_repaired.mrc").exists()
        assert not (tmp_path / "mixed_repaired.mrc").exists()
        assert m.count_records(str(tmp_path / "mixed_bib_repaired.mrc")) == 1
        out = capsys.readouterr().out
        assert "1 bib record(s)" in out
        assert "1 holdings record(s)" in out
        assert "holdings record(s) repaired" in out
        logs = list(rd.glob("mixed_holdings_repaired_log_*.log"))
        assert len(logs) == 1
        content = logs[0].read_text(encoding="utf-8")
        assert "added_default_008" in content
        repaired = m.count_records(str(tmp_path / "mixed_holdings_repaired.mrc"))
        assert repaired == 1

    def test_main_split_flag_bib_side_is_actually_repaired(self, tmp_path):
        # The bib output from the split isn't just copied through --
        # it goes through the same default repair pipeline a plain
        # `marc_repair.py bib.mrc` run would apply. Use a record with a
        # deliberately bad declared length so Mode 1 has something real
        # to fix, and confirm the *repaired* bib file no longer has it.
        bad_bib = self._bib_record()
        bad_bib = b"00000" + bad_bib[5:]  # corrupt the declared length
        raw = bad_bib + self._holdings_record()
        src = tmp_path / "mixed.mrc"
        src.write_bytes(raw)
        rc = m.main([str(src), "--split-bib-holdings"])
        assert rc == 0
        bib_repaired = tmp_path / "mixed_bib_repaired.mrc"
        assert bib_repaired.exists()
        assert m.count_records(str(bib_repaired)) == 1
        parsed = m.read_intact_record(bib_repaired.read_bytes().decode("utf-8"))
        assert parsed.leader[:5] != "00000"


# ---------------------------------------------------------------------------
# _sniff_record_types / main()'s holdings-misroute guard -- refuse to run
# the default bib pipeline against a holdings-only file, which would
# otherwise silently corrupt it (e.g. forcing every 008 to bib's 40 bytes
# instead of holdings' own 32) -- a real production mistake.
# ---------------------------------------------------------------------------

class TestHoldingsMisrouteGuard:
    def _holdings_record(self) -> bytes:
        parsed = m.ParsedRecord(
            leader=_HOLDINGS_LEADER, entries=[],
            fields=[
                m.Field_("001", None, None, content="hold1"),
                m.Field_("004", None, None, content="ocm123"),
                m.Field_("008", None, None, content="x" * m.HOLDINGS_008_LENGTH),
                m.Field_("852", "  ", [("b", "Main Library"), ("h", "ABC123")]),
            ],
        )
        return m.assemble_marc(parsed)

    def _bib_record(self) -> bytes:
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER, entries=[],
            fields=[m.Field_("001", None, None, content="rec3"), m.Field_("245", "00", [("a", "Title.")])],
        )
        return m.assemble_marc(parsed)

    def test_sniff_record_types_counts_bib_and_holdings(self, tmp_path):
        src = tmp_path / "mixed.mrc"
        src.write_bytes(self._bib_record() * 2 + self._holdings_record() * 3)
        n_bib, n_holdings = m._sniff_record_types(str(src))
        assert (n_bib, n_holdings) == (2, 3)

    def test_holdings_only_file_refused_by_default_pipeline(self, tmp_path, capsys):
        src = tmp_path / "holdings_only.mrc"
        src.write_bytes(self._holdings_record() * 5)
        rc = m.main([str(src), "-o", str(tmp_path / "out.mrc")])
        assert rc == 2
        assert not (tmp_path / "out.mrc").exists()
        err = capsys.readouterr().err
        assert "holdings-only" in err
        assert "--repair-holdings" in err

    def test_holdings_only_file_still_works_via_repair_holdings_flag(self, tmp_path):
        src = tmp_path / "holdings_only.mrc"
        src.write_bytes(self._holdings_record() * 5)
        rc = m.main([str(src), "--repair-holdings"])
        assert rc == 0
        out = tmp_path / "holdings_only_repaired.mrc"
        assert out.exists()
        parsed = m.read_intact_record(
            out.read_bytes().split(b"\x1d")[0].decode("utf-8") + "\x1d"
        )
        field008 = next(f for f in parsed.fields if f.tag == "008")
        assert len(field008.content) == m.HOLDINGS_008_LENGTH

    def test_normal_bib_file_is_unaffected(self, tmp_path):
        src = tmp_path / "bib_only.mrc"
        src.write_bytes(self._bib_record() * 5)
        rc = m.main([str(src), "-o", str(tmp_path / "out.mrc")])
        assert rc == 0
        assert m.count_records(str(tmp_path / "out.mrc")) == 5

    def test_mixed_file_is_unaffected(self, tmp_path):
        # At least one bib-classified record in the sample -- not
        # holdings-only, so the guard must not fire (--split-bib-holdings
        # remains the documented path for a genuinely mixed file, but the
        # guard's job here is only to catch the holdings-ONLY mistake).
        src = tmp_path / "mixed.mrc"
        src.write_bytes(self._bib_record() + self._holdings_record() * 4)
        rc = m.main([str(src), "-o", str(tmp_path / "out.mrc")])
        assert rc == 0


# ---------------------------------------------------------------------------
# INFORMATIONAL categories are never listed in full
# ---------------------------------------------------------------------------

class TestInformationalNeverFull:
    def test_omits_informational_section_by_default(self, tmp_path):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="rec2"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("520", "  ", [("a", "It’s great.")]),
            ],
        )
        src = tmp_path / "rec.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([str(src), "-o", str(out), "--log", str(log)])
        assert rc == 0
        # every entry for this record is informational-only -- the
        # header + count still gets written (every check that ran
        # always gets one), just not the per-record detail line
        content = _resolve_log(log).read_text(encoding="utf-8")
        assert "INFORMATIONAL: normalized_smart_characters" in content
        assert not _detail_line_marker("normalized_smart_characters").search(content)
        # the fix itself still ran, even though it's not listed in full
        results = m.repair_text(m._read_text(str(out)))
        field = next(f for f in results[0].fields if f.tag == "520")
        assert field.subfields == [("a", "It's great.")]

    def test_log_full_cannot_force_an_informational_category_either(self, tmp_path):
        parsed = m.ParsedRecord(
            leader=_SYNTHETIC_LEADER,
            entries=[],
            fields=[
                m.Field_("001", None, None, content="rec1"),
                m.Field_("008", None, None, content="x" * 40),
                m.Field_("520", "  ", [("a", "It’s great.")]),
            ],
        )
        src = tmp_path / "rec.mrc"
        src.write_bytes(m.assemble_marc(parsed))
        out = tmp_path / "out.mrc"
        log = tmp_path / "run.log"
        rc = m.main([
            str(src), "-o", str(out), "--log-full", "normalized_smart_characters",
            "--log", str(log),
        ])
        assert rc == 0
        content = _resolve_log(log).read_text(encoding="utf-8")
        assert "INFORMATIONAL: normalized_smart_characters" in content
        assert not _detail_line_marker("normalized_smart_characters").search(content)


# ---------------------------------------------------------------------------
# write_log -- trimmed output (include_zero) and the no-findings footer
# ---------------------------------------------------------------------------


class TestWriteLogTrimmed:
    ACTIVE = {"padded_indicators", "removed_null_identifier", "typographic_normalization"}

    @staticmethod
    def _entries():
        return [m.LogEntry("removed_null_identifier", True, "ts", 1, "rec1", "x")]

    def test_zero_categories_trimmed_to_footer_by_default(self, tmp_path):
        log = tmp_path / "a.log"
        m.write_log(str(log), self._entries(), active_categories=self.ACTIVE,
                    full_categories=set(), list_clean_checks=True)
        text = log.read_text(encoding="utf-8")
        assert ": removed_null_identifier ===" in text
        assert "=== 0 record(s) ===" not in text
        assert ": padded_indicators ===" not in text
        footer = text.split("=== CHECKS PERFORMED WITH NO FINDINGS (2) ===\n")[1]
        assert "padded_indicators -- " in footer
        assert "typographic_normalization -- " in footer
        assert "removed_null_identifier" not in footer

    def test_include_zero_restores_full_headers_and_no_footer(self, tmp_path):
        log = tmp_path / "a.log"
        m.write_log(str(log), self._entries(), active_categories=self.ACTIVE,
                    full_categories=set(), include_zero=True)
        text = log.read_text(encoding="utf-8")
        assert text.count("=== 0 record(s) ===") == 2
        assert "CHECKS PERFORMED" not in text

    def test_footer_off_by_default(self, tmp_path):
        log = tmp_path / "a.log"
        m.write_log(str(log), self._entries(), active_categories=self.ACTIVE,
                    full_categories=set())
        text = log.read_text(encoding="utf-8")
        assert ": removed_null_identifier ===" in text
        assert "CHECKS PERFORMED" not in text
        assert "padded_indicators" not in text

    def test_inactive_category_in_neither_place(self, tmp_path):
        log = tmp_path / "a.log"
        m.write_log(str(log), self._entries(), active_categories=self.ACTIVE,
                    full_categories=set())
        assert "fixed_marc8_diacritic" not in log.read_text(encoding="utf-8")

    def test_no_findings_at_all_is_footer_only(self, tmp_path):
        log = tmp_path / "a.log"
        m.write_log(str(log), [], active_categories=self.ACTIVE,
                    list_clean_checks=True)
        text = log.read_text(encoding="utf-8")
        assert text.startswith("=== CHECKS PERFORMED WITH NO FINDINGS (3) ===\n")
        assert "\n\n" not in text

    def test_first_sentence(self):
        assert m._first_sentence("One.  Two\nthree. Four.") == "One."
        assert m._first_sentence("no period") == "no period"


class TestLossSplitCategories:
    """A fix that can lose data is logged under its own FIXED/REQUIRES
    ATTENTION category only when it actually did."""

    def test_008_padded_vs_truncated(self):
        from marc_repair_lib import cli
        padded = "008 was 10 bytes (must be exactly 40); padded to 40; original content: 'x'"
        cut = (f"008 was 50 bytes (must be exactly 40); truncated to 40; original "
               f"content: '{'x' * 40}{'y' * 10}'")
        blank_tail = (f"008 was 50 bytes (must be exactly 40); truncated to 40; original "
                      f"content: '{'x' * 40}{' ' * 10}'")
        assert cli._008_length_category(padded) == "fixed_008_length"
        assert cli._008_length_category(cut) == "truncated_008"
        assert cli._008_length_category(blank_tail) == "fixed_008_length"

    def test_duplicate_recode_dropped_vs_kept(self):
        from marc_repair_lib import cli
        kept = "moved duplicate =245 ... to =246 ... -- NO DATA LOSS"
        lost = "moved duplicate =100 ... to =700 ... (dropped $6 link) -- POSSIBLE DATA LOSS"
        assert cli._moved_category(kept) == "moved_duplicate_to_added_entry"
        assert cli._moved_category(lost) == "moved_duplicate_dropped_subfield"

    def test_040_merge_dropped_vs_kept(self):
        from marc_repair_lib import cli
        kept = "merged =040 ... (demoted $a to $d) -- NO DATA LOSS"
        lost = "merged =040 ... (dropped non-agency =040 $a...) -- POSSIBLE DATA LOSS"
        assert cli._merged_040_category(kept) == "merged_duplicate_040"
        assert cli._merged_040_category(lost) == "merged_duplicate_040_dropped_data"

    def test_new_categories_are_fixed_requires_attention_and_listed_in_full(self):
        for cat in ("truncated_008", "merged_duplicate_040_dropped_data", "moved_duplicate_dropped_subfield"):
            assert m._section_for_category(cat)[1] == "FIXED/REQUIRES ATTENTION"
            assert cat in m._ALWAYS_FULL_CATEGORIES

    def test_pdf_intro_sections_follow_log_section_order(self):
        from marc_repair_lib import pdf_log, report
        by_order = {}
        for order, label in list(report._DEDICATED_SECTIONS.values()) + [(0, "NOT FIXED")]:
            by_order[order] = label
        kinds = [by_order[o] for o in sorted(by_order) if o >= -1]
        expected = [pdf_log.kind_title(k).lower() for k in kinds]
        got = [lead.rstrip(".").lower() for lead, _ in pdf_log.INTRO_SECTIONS]
        assert got == expected


class TestLoadabilitySplitCategories:
    """Categories split by what a live FOLIO import showed (2026-12-16)."""

    def test_missing_a_category_splits_7xx_from_the_rest(self):
        from marc_repair_lib import cli
        assert cli._missing_a_category("removed =700  1 $eauthor") == "removed_7xx_missing_a"
        plain = "field_removed_because_missing_a"
        assert cli._missing_a_category("removed =600  10$d1900") == plain
        assert cli._missing_a_category("removed =100  1 $d1900") == plain

    def test_identifier_category_splits_035_from_the_rest(self):
        from marc_repair_lib import cli
        plain = "removed_identifier_whitespace_a"
        assert cli._identifier_ws_category("removed =035  $a ") == "removed_035_whitespace_a"
        for tag in ("019", "020", "022", "024", "028", "074"):
            assert cli._identifier_ws_category(f"removed ={tag}  $a ") == plain

    def test_730_missing_a_is_not_the_failing_7xx_category(self):
        from marc_repair_lib import cli
        assert cli._missing_a_category("removed =711  2 $e") == "removed_7xx_missing_a"
        assert cli._missing_a_category("removed =720  1 $e") == "removed_7xx_missing_a"
        assert cli._missing_a_category("removed =730  0 $x") == "field_removed_because_missing_a"

    def test_only_confirmed_failures_are_labelled_unloadable(self):
        from marc_repair_lib import report
        u = report._CHECK_UNLOADABLE
        assert {"added_default_245", "added_default_008", "invalid_tag",
                "removed_010_whitespace_a", "removed_identifier_whitespace_a",
                "removed_7xx_missing_a"} <= u
        for loads in ("added_245_a_to_existing_245", "fixed_008_length",
                      "removed_non_repeatable_duplicate", "moved_duplicate_to_added_entry",
                      "field_removed_because_missing_a", "removed_035_whitespace_a"):
            assert loads not in u


class TestFlagOnlyMissingA:
    def test_1xx_6xx_flagged_not_removed_but_7xx_removed(self):
        parsed = m.ParsedRecord(
            leader="0" * 24, entries=[],
            fields=[m.Field_("245", "00", [("a", "T")]),
                    m.Field_("600", "10", [("d", "1900-")]),
                    m.Field_("700", "1 ", [("e", "author")])],
        )
        tags = {"600", "700"}
        flagged = m.flag_missing_required_a(parsed, tags - m.REMOVE_IF_MISSING_A_TAGS)
        removed = m.strip_missing_required_a(parsed, tags & m.REMOVE_IF_MISSING_A_TAGS)
        assert len(flagged) == 1 and flagged[0].startswith("==600")
        assert len(removed) == 1 and removed[0].startswith("removed =700")
        assert [f.tag for f in parsed.fields] == ["245", "600"]

    def test_field_with_real_a_is_not_flagged(self):
        parsed = m.ParsedRecord(
            leader="0" * 24, entries=[],
            fields=[m.Field_("650", " 0", [("a", "Topic")])],
        )
        assert m.flag_missing_required_a(parsed, {"650"}) == []


class TestSevenXXNameSubfields:
    @staticmethod
    def _rec(*fields):
        return m.ParsedRecord(leader="0" * 24, entries=[], fields=list(fields))

    def test_700_with_name_subfield_is_kept_and_flagged(self):
        r = self._rec(m.Field_("700", "1 ", [("a", " "), ("d", "1900-"), ("e", "author")]))
        assert m.strip_missing_required_a(r, {"700"}, keep_with_name_text=True) == []
        assert len(m.flag_missing_required_a(r, {"700"})) == 1
        assert [f.tag for f in r.fields] == ["700"]

    def test_700_710_711_with_only_relator_or_id_subfields_removed(self):
        for tag, code in (("700", "e"), ("700", "4"), ("700", "0"), ("710", "e"), ("711", "q"),
                          ("700", "m"), ("710", "x"), ("711", "j"), ("710", "r")):
            r = self._rec(m.Field_(tag, "2 ", [("a", ""), (code, "x1")]))
            out = m.strip_missing_required_a(r, {tag}, keep_with_name_text=True)
            assert len(out) == 1 and r.fields == [], (tag, code)

    def test_720_always_removed_without_a(self):
        r = self._rec(m.Field_("720", "  ", [("e", "author")]))
        assert len(m.strip_missing_required_a(r, {"720"}, keep_with_name_text=True)) == 1

    def test_subfields_that_load_per_tag_match_the_live_test(self):
        from marc_repair_lib.patching import NAME_SUBFIELDS
        assert set(NAME_SUBFIELDS["700"]) == set("bcdfgjklnpqtu")
        assert set(NAME_SUBFIELDS["710"]) == set("bcdfgklnptu")
        assert set(NAME_SUBFIELDS["711"]) == set("cdfgklnptu")
        assert "j" in NAME_SUBFIELDS["700"] and "j" not in NAME_SUBFIELDS["711"]
        assert "q" in NAME_SUBFIELDS["700"] and "q" not in NAME_SUBFIELDS["711"]


class TestUnusable1xxA:
    @staticmethod
    def _rec(*fields):
        return m.ParsedRecord(leader="0" * 24, entries=[], fields=list(fields))

    def test_punctuation_a_with_only_relator_is_removed_but_field_kept(self):
        r = self._rec(m.Field_("100", "1 ", [("a", "."), ("e", "author")]))
        out = m.strip_unusable_1xx_a(r)
        assert len(out) == 1
        assert r.fields[0].subfields == [("e", "author")]

    def test_kept_when_a_name_subfield_is_present(self):
        r = self._rec(m.Field_("100", "1 ", [("a", "."), ("d", "1900-")]))
        assert m.strip_unusable_1xx_a(r) == []
        assert r.fields[0].subfields == [("a", "."), ("d", "1900-")]

    def test_real_a_and_empty_a_untouched_and_111_j_q_do_not_count(self):
        r = self._rec(m.Field_("100", "1 ", [("a", "Smith"), ("e", "author")]),
                      m.Field_("110", "2 ", [("a", ""), ("e", "author")]),
                      m.Field_("111", "2 ", [("a", "."), ("j", "x"), ("q", "y")]))
        out = m.strip_unusable_1xx_a(r)
        assert len(out) == 1 and out[0].startswith("==111")
