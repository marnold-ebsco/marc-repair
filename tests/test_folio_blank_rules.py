"""FOLIO's notion of a blank / unusable value, measured by live Data Import loads.

Part 4 load, 2026-12-18 (bugfest-sunflower, job 32412): "blank" is Java trim()
(characters <= U+0020), NOT Unicode whitespace; contributor names also lose
trailing . , before the emptiness check, but "-", "()" and digits survive.
"""

import pytest

import marc_repair as m


def _rec(*fields):
    return m.ParsedRecord(leader="0" * 24, entries=[], fields=list(fields))


BLANK = [" ", "\t", "\n", " \t ", "\x01"]
NOT_BLANK = ["\u00a0", "\u3000", "\u200b"]


class TestIdentifierBlank:
    @pytest.mark.parametrize("tag", ["019", "020", "022", "024", "028", "074"])
    @pytest.mark.parametrize("val", BLANK)
    def test_blank_a_removed(self, tag, val):
        parsed = _rec(m.Field_(tag, "  ", [("a", val), ("z", "1")]))
        assert len(m.strip_whitespace_only_identifier_a(parsed)) == 1
        assert parsed.fields[0].subfields == [("z", "1")]

    @pytest.mark.parametrize("tag", ["019", "020", "022", "024", "028", "074"])
    @pytest.mark.parametrize("val", NOT_BLANK + ["", "."])
    def test_non_blank_a_left_alone(self, tag, val):
        parsed = _rec(m.Field_(tag, "  ", [("a", val)]))
        assert m.strip_whitespace_only_identifier_a(parsed) == []
        assert len(parsed.fields) == 1

    @pytest.mark.parametrize("val", BLANK)
    def test_010_blank_removed(self, val):
        parsed = _rec(m.Field_("010", "  ", [("a", val), ("z", "70185211")]))
        assert len(m.strip_whitespace_only_010_a(parsed)) == 1

    @pytest.mark.parametrize("val", NOT_BLANK + ["", "."])
    def test_010_non_blank_left_alone(self, val):
        parsed = _rec(m.Field_("010", "  ", [("a", val)]))
        assert m.strip_whitespace_only_010_a(parsed) == []


class TestFolioNameUnusable:
    @pytest.mark.parametrize("val", BLANK + [".", ",", "\\", " . ", " , ", " \\ "])
    def test_unusable(self, val):
        assert m._folio_name_unusable(val)

    @pytest.mark.parametrize("val", ["-", "()", "0", "1", "x", "Smith", "\u00a0",
                                     "\u3000", "\u200b", "-.", "..", ".,", ". ,", "\x7f",
                                     ";", ":", "/", "=", "+", "!", "?", "*", "&", "#", "%",
                                     "~", "_", "|", "<", ">", "^", "$", "`", '"', "'", "[", "]"])
    def test_usable(self, val):
        # live loads 2026-12-18 (part 5): only ONE trailing . , or \\ is stripped
        assert not m._folio_name_unusable(val)


class TestContributorRules:
    @pytest.mark.parametrize("tag", ["100", "110", "111"])
    @pytest.mark.parametrize("val", BLANK + [".", ",", "\\", " , "])
    def test_1xx_junk_a_removed(self, tag, val):
        parsed = _rec(m.Field_(tag, "1 ", [("a", val)]))
        assert len(m.strip_unusable_1xx_a(parsed)) == 1
        assert parsed.fields[0].subfields == []

    @pytest.mark.parametrize("tag", ["100", "110", "111"])
    @pytest.mark.parametrize("val", ["-", "()", "1", "\u00a0", "\u3000", "\u200b", "", ";",
                                     "/", "=", "+", "..", ".,", ". ,", "-.", "\x7f"])
    def test_1xx_loadable_a_untouched(self, tag, val):
        parsed = _rec(m.Field_(tag, "1 ", [("a", val)]))
        assert m.strip_unusable_1xx_a(parsed) == []

    @pytest.mark.parametrize("tag", ["700", "710", "711", "720"])
    @pytest.mark.parametrize("val", [",", "\t", " ", ".", "\\", " , ", "\x01"])
    def test_7xx_junk_a_alone_removed(self, tag, val):
        parsed = _rec(m.Field_(tag, "1 ", [("a", val)]))
        assert len(m.strip_missing_required_a(parsed, {tag}, keep_with_name_text=True)) == 1
        assert parsed.fields == []

    @pytest.mark.parametrize("tag", ["700", "710", "711", "720"])
    @pytest.mark.parametrize("val", ["-", "()", "0", "1", "x", "\u00a0", "\u200b", ";", ":",
                                     "/", "=", "+", "..", ".,", ". ,", "-.", "\x7f"])
    def test_7xx_loadable_a_kept(self, tag, val):
        parsed = _rec(m.Field_(tag, "1 ", [("a", val)]))
        assert m.strip_missing_required_a(parsed, {tag}, keep_with_name_text=True) == []
        assert len(parsed.fields) == 1

    @pytest.mark.parametrize("tag,code", [("700", "d"), ("710", "b"), ("711", "c")])
    def test_7xx_name_subfield_text_rule(self, tag, code):
        for val, kept in (("1", True), ("\u00a0", True), (".", False), (" ", False),
                          ("\\", False), (";", True), ("+", True), ("..", True)):
            parsed = _rec(m.Field_(tag, "1 ", [(code, val)]))
            m.strip_missing_required_a(parsed, {tag}, keep_with_name_text=True)
            assert bool(parsed.fields) is kept, (tag, val)

    def test_7xx_blank_a_with_real_name_subfield_kept(self):
        parsed = _rec(m.Field_("700", "1 ", [("a", " "), ("d", "1900-")]))
        assert m.strip_missing_required_a(parsed, {"700"}, keep_with_name_text=True) == []

    def test_holdings_style_call_still_uses_punctuation_rule(self):
        parsed = _rec(m.Field_("853", "  ", [("a", "-")]))
        assert len(m.strip_missing_required_a(parsed, {"853"})) == 1


class TestRemove1xxWithoutName:
    """A 100/110/111 with no usable name: Trillium rejects the record (live load 2026-12-18)."""

    @pytest.mark.parametrize("tag", ["100", "110", "111"])
    @pytest.mark.parametrize("a", [None, "", " ", ".", ",", "\\", " , ", "\t"])
    def test_removed_when_no_name_and_only_relator_like_subfields(self, tag, a):
        subs = ([("a", a)] if a is not None else []) + [("e", "author"), ("0", "n 79"), ("4", "aut")]
        parsed = _rec(m.Field_(tag, "1 ", subs))
        out = m.remove_1xx_without_name(parsed)
        assert len(out) == 1 and out[0].startswith(f"removed ={tag}")
        assert parsed.fields == []

    @pytest.mark.parametrize("tag", ["100", "110", "111"])
    @pytest.mark.parametrize("a", ["Smith, Jane,", "-", "()", "..", "\u00a0", "1"])
    def test_kept_with_a_usable_name(self, tag, a):
        parsed = _rec(m.Field_(tag, "1 ", [("a", a), ("e", "author")]))
        assert m.remove_1xx_without_name(parsed) == []
        assert len(parsed.fields) == 1

    @pytest.mark.parametrize("tag,code", [("100", "d"), ("100", "q"), ("110", "b"), ("111", "c")])
    def test_kept_with_a_name_bearing_subfield(self, tag, code):
        parsed = _rec(m.Field_(tag, "1 ", [("a", ""), (code, "1900-")]))
        assert m.remove_1xx_without_name(parsed) == []
        assert len(parsed.fields) == 1

    def test_111_j_and_q_do_not_count_but_100_q_does(self):
        r = _rec(m.Field_("111", "2 ", [("j", "x"), ("q", "y")]),
                 m.Field_("100", "1 ", [("q", "(Jane)")]))
        out = m.remove_1xx_without_name(r)
        assert len(out) == 1 and out[0].startswith("removed =111")
        assert [f.tag for f in r.fields] == ["100"]

    def test_other_tags_and_empty_fields_left_alone(self):
        r = _rec(m.Field_("700", "1 ", [("e", "author")]),
                 m.Field_("130", "0 ", [("e", "x")]),
                 m.Field_("100", "1 ", [("a", "")]))
        assert m.remove_1xx_without_name(r) == []
        assert len(r.fields) == 3

    def test_run_removes_the_field_and_the_switch_turns_it_off(self, tmp_path):
        def rec(rid):
            fields = [m.Field_("001", None, None, content=rid),
                      m.Field_("008", None, None, content="210101s2021    xxu           000 0 eng d"),
                      m.Field_("100", "1 ", [("a", ""), ("e", "author")]),
                      m.Field_("245", "00", [("a", "Title.")])]
            return m.assemble_marc(m.ParsedRecord(leader="00000nam a2200000 a 4500", entries=[],
                                                  fields=fields))
        src = tmp_path / "in.mrc"
        src.write_bytes(rec("r1"))
        for flag, expect in (("--remove-1xx-without-name", False), ("--no-remove-1xx-without-name", True)):
            out, log = tmp_path / f"out{expect}.mrc", tmp_path / f"run{expect}.log"
            assert m.main([str(src), "-o", str(out), "--no-profile", "--source-system", "other",
                           flag, "--log", str(log)]) == 0
            parsed = m.repair_text(m._read_text(str(out)))[0]
            assert any(f.tag == "100" for f in parsed.fields) is expect
