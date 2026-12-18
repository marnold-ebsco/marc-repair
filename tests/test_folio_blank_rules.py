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
