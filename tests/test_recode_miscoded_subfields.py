"""--recode-miscoded-subfields: guessed recovery of invalid subfield codes and of
headings with no $a, instead of removal. Cases are taken from a real Nashville
State log (records u57283, u634812, u512410, ...)."""
import marc_repair as m
from marc_repair_lib import patching

LEADER = "00000nam a2200000 a 4500"


def _rec(*fields):
    return m.ParsedRecord(leader=LEADER, entries=[], fields=list(fields))


def _f(tag, ind, *subs):
    return m.Field_(tag, ind, list(subs))


def _codes(parsed):
    return [f.subfields for f in parsed.fields]


def _recover(field):
    parsed = _rec(field)
    details = m.recover_invalid_subfield_codes(parsed)
    return parsed.fields[0].subfields, details


def test_uppercase_code_is_lowercased():
    subs, details = _recover(_f("050", "  ", ("a", "Z7164"), ("B", ".L44 G4 2015")))
    assert subs == [("a", "Z7164"), ("b", ".L44 G4 2015")]
    assert details[0].endswith("(uppercase code -> lower)")


def test_uppercase_code_in_999_is_lowercased():
    subs, _ = _recover(_f("999", "  ", ("a", "PS3556.L875"), ("B", "C65 2013"), ("w", "LC")))
    assert subs[1] == ("b", "C65 2013")


def test_uppercase_code_followed_by_text_in_650():
    subs, _ = _recover(_f("650", " 0", ("a", "Race relations"), ("X", "Social life")))
    assert subs[1] == ("x", "Social life")


def test_doubled_delimiter():
    subs, details = _recover(_f("020", "  ", ("a", "0831752769 :"), ("$", "c2.95")))
    assert subs == [("a", "0831752769 :"), ("c", "2.95")]
    assert details[0].endswith("(doubled $ removed)")


def test_999_volume_joined_to_call_number():
    subs, details = _recover(
        _f("999", "  ", ("a", "PE1112 .E364 2016 "), ("V", ".2"), ("w", "LC")))
    assert subs == [("a", "PE1112 .E364 2016 V.2"), ("w", "LC")]
    assert details[0].endswith("(volume joined to $a)")


def test_999_volume_word_and_missing_space():
    subs, _ = _recover(_f("999", "  ", ("a", "PS3523 .O97 2000"), ("V", "OL. 2")))
    assert subs == [("a", "PS3523 .O97 2000 VOL. 2")]


def test_lost_code_after_slash_in_245_is_c():
    subs, details = _recover(_f("245", "  ", ("a", "VR headset /"), ("V", "ibe.")))
    assert subs == [("a", "VR headset /"), ("c", "Vibe.")]
    assert details[0].endswith("(code lost; guessed $c)")


def test_lost_bracket_in_245_is_h():
    subs, _ = _recover(_f("245", "  ", ("a", "Title"), ("[", "videorecording] /"), ("c", "X.")))
    assert subs[1] == ("h", "[videorecording] /")


def test_lost_code_in_650_is_x_or_v():
    subs, _ = _recover(_f("650", " 0", ("a", "Mothers"), ("z", "New Zealand"), ("D", "rama.")))
    assert subs[2] == ("x", "Drama.")
    subs, _ = _recover(_f("650", " 0", ("a", "Pianists"), ("F", "iction.")))
    assert subs[1] == ("v", "Fiction.")


def test_lost_code_first_subfield_without_a_is_a():
    subs, _ = _recover(_f("520", "  ", ("I", "n Saigon in 1963, two young Americans")))
    assert subs == [("a", "In Saigon in 1963, two young Americans")]


def test_lost_code_in_050_starting_with_dot_is_b():
    subs, _ = _recover(_f("050", "  ", ("a", "U43"), (".", "U4 H33 2006")))
    assert subs[1] == ("b", ".U4 H33 2006")


def test_lost_title_in_700_is_t():
    subs, _ = _recover(_f("700", "1 ", ("a", "Smith, Jo"), ("T", "he double standard.")))
    assert subs[1] == ("t", "The double standard.")


def test_punctuation_only_not_recovered_then_removed():
    parsed = _rec(_f("650", " 0", ("a", "X"), (".", "")))
    assert m.recover_invalid_subfield_codes(parsed) == []
    assert len(m.strip_invalid_subfield_codes(parsed)) == 1


# --- headings with no $a -----------------------------------------------------------------
TAGS = {"130", "240", "650", "651", "655"}


def test_130_t_becomes_a():
    parsed = _rec(_f("130", "0 ", ("t", "New Princeton encyclopedia of poetry and poetics."),
                     ("k", "Selections.")))
    details = m.recover_missing_a(parsed, TAGS)
    assert parsed.fields[0].subfields == [
        ("a", "New Princeton encyclopedia of poetry and poetics."), ("k", "Selections.")]
    assert details[0].endswith("($t miscoded; now $a)")
    assert m.strip_missing_required_a(parsed, TAGS) == []
    assert len(parsed.fields) == 1


def test_240_t_becomes_a():
    parsed = _rec(_f("240", "10", ("t", "Poems."), ("l", "English")))
    m.recover_missing_a(parsed, TAGS)
    assert parsed.fields[0].subfields[0] == ("a", "Poems.")


def test_650_sole_text_subfield_becomes_a():
    for subs, want in ((("z", "United States."), "United States."), (("v", "Fiction."), "Fiction.")):
        parsed = _rec(_f("650", " 0", subs))
        details = m.recover_missing_a(parsed, TAGS)
        assert parsed.fields[0].subfields == [("a", want)]
        assert details[0].endswith("(sole text; now $a)")


def test_missing_a_not_recovered_when_ambiguous():
    for field in (_f("650", " 0", ("z", "Ireland"), ("z", "Dublin")),
                  _f("655", " 7", ("2", "fast"), ("0", "(OCoLC)fst01710450")),
                  _f("130", "0 ", ("t", "A"), ("t", "B")),
                  _f("130", "0 ", ("k", "Selections."))):
        parsed = _rec(field)
        assert m.recover_missing_a(parsed, TAGS) == []
        assert len(m.strip_missing_required_a(parsed, TAGS)) == 1


def test_missing_a_respects_required_tag_list():
    parsed = _rec(_f("130", "0 ", ("t", "Title.")))
    assert m.recover_missing_a(parsed, {"650"}) == []


def test_context_is_short():
    for ctx in (patching._CTX_UPPERCASE, patching._CTX_DOUBLED, patching._CTX_VOLUME,
                patching._CTX_T_TO_A, patching._CTX_SOLE_TEXT, "code lost; guessed $x"):
        assert len(ctx) <= 25, ctx


def test_949_volume_joined_too():
    subs, _ = _recover(_f("949", "  ", ("a", "E99.C53 P6 1998"), ("V", ". 1"), ("w", "LC")))
    assert subs == [("a", "E99.C53 P6 1998 V. 1"), ("w", "LC")]


def test_publisher_initials_are_not_a_code():
    subs, details = _recover(_f("260", "  ", ("a", "New York :"), ("G", ".P. Putnam & Co.,")))
    assert subs == [("a", "New York :"), ("b", "G.P. Putnam & Co.,")]
    assert details[0].endswith("(code lost; guessed $b)")


def test_non_medium_bracket_in_245_is_not_guessed():
    parsed = _rec(_f("245", "10", ("a", "Title"), ("[", "Clarksville] :")))
    assert m.recover_invalid_subfield_codes(parsed) == []
