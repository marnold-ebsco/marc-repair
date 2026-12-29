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


# --- a literal "|" in the source that became a delimiter (real psu_a records) ---

def test_pipe_in_publisher_is_restored_not_made_a_code():
    subs, details = _recover(_f("264", " 1", ("a", "Boston :"), ("b", "De"),
                                ("G", " Press,"), ("c", "2018.")))
    assert subs == [("a", "Boston :"), ("b", "De|G Press,"), ("c", "2018.")]
    assert details[0].endswith("(pipe restored in text)")


def test_pipe_cases_whose_text_starts_lowercase_are_kept_not_removed():
    subs, _ = _recover(_f("264", " 1", ("a", "Leiden ;"), ("b", "Brill"),
                          ("S", "ense,"), ("c", "[2020]")))
    assert subs[1] == ("b", "Brill|Sense,")
    subs, _ = _recover(_f("100", "1 ", ("a", "Udupa, Sahana"),
                          ("D", "attatreyan, Ethiraj Gabriel.")))
    assert subs == [("a", "Udupa, Sahana|Dattatreyan, Ethiraj Gabriel.")]


def test_pipe_with_punctuation_only_data():
    subs, _ = _recover(_f("264", " 1", ("a", "Vienna :"), ("b", "Ambra"),
                          ("V", ","), ("c", "[2013]")))
    assert subs[1] == ("b", "Ambra|V,")


def test_two_pipes_in_one_subfield_are_both_restored():
    subs, details = _recover(_f("505", "0 ", ("a", "Ent"), ("L", "os -- Grenzen"),
                                ("L", "os. Die")))
    assert subs == [("a", "Ent|Los -- Grenzen|Los. Die")]
    assert len(details) == 2


def test_real_uppercase_codes_and_lost_codes_are_not_taken_for_pipes():
    # prev ends on a letter but the text after the code is capital-led: a real code
    subs, _ = _recover(_f("650", " 0", ("a", "History"), ("X", "Race relations")))
    assert subs == [("a", "History"), ("x", "Race relations")]
    # prev ends on a digit
    subs, _ = _recover(_f("050", " 4", ("a", "PE1628"), ("B", ".L44 G4 2015")))
    assert subs[1] == ("b", ".L44 G4 2015")
    # prev ends on ISBD punctuation: a lost code, guessed as before
    subs, details = _recover(_f("264", " 1", ("a", "Berlin ;"), ("a", "New York :"),
                                ("W", "alter de Gruyter,")))
    assert subs[2] == ("b", "Walter de Gruyter,")
    assert details[0].endswith("(code lost; guessed $b)")


def test_pipe_not_joined_onto_a_control_subfield():
    subs, _ = _recover(_f("650", " 0", ("a", "Dogs"), ("0", "sh85038780"), ("S", "ense,")))
    assert ("0", "sh85038780") in subs and not any("|" in d for _, d in subs)


def test_a_structural_lost_code_guess_wins_over_the_pipe_reading():
    # where the field predicts a missing subfield (a 650 after $z, a 700 with no $t)
    # the bad subfield is a lost code, whatever precedes it (Nashville cases)
    subs, _ = _recover(_f("650", " 0", ("a", "Mothers"), ("z", "New Zealand"), ("D", "rama.")))
    assert subs[2] == ("x", "Drama.")
    subs, _ = _recover(_f("700", "1 ", ("a", "Smith, Jo"), ("T", "he double standard.")))
    assert subs[1] == ("t", "The double standard.")


def test_pipe_is_restored_in_any_field_with_no_structural_slot():
    # same rule, no tag list: a 6XX/7XX with no slot for a lost code gets the pipe back
    subs, _ = _recover(_f("710", "2 ", ("a", "Brill"), ("t", "Main"), ("S", "ense,")))
    assert subs[1] == ("t", "Main|Sense,")
    subs, _ = _recover(_f("490", "1 ", ("a", "Series"), ("V", " 2")))
    assert subs == [("a", "Series|V 2")]


def test_first_subfield_without_a_is_a_lost_a_not_a_lowercase_code():
    subs, details = _recover(_f("040", "  ", ("D", "LC"), ("c", "DLC")))
    assert subs == [("a", "DLC"), ("c", "DLC")]
    assert details[0].endswith("(code lost; guessed $a)")
    subs, _ = _recover(_f("050", " 0", ("P", "E1628"), ("b", ".A6227 1993")))
    assert subs[0] == ("a", "PE1628")
    subs, _ = _recover(_f("440", " 0", ("D", "HHS publication ;"), ("v", "no. 83")))
    assert subs[0] == ("a", "DHHS publication ;")
    # with an $a later in the field it is still an uppercase code
    subs, _ = _recover(_f("050", "  ", ("B", ".L44 G4 2015"), ("a", "Z7164")))
    assert subs[0] == ("b", ".L44 G4 2015")
