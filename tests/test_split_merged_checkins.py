"""split_merged_checkins.py: merged Sierra check-in records -> holdings + bib files."""
import os
import sys

import builtins
import glob

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import split_merged_checkins as sm  # noqa: E402

SF = "\x1f"
LEADER = "00000ny   22000000n 4500"


def merged(b_num="1846213", check="3", ocn="ocm01514286", f007="ta", form=" ", extra=None):
    bib008 = "750806c19399999nyumr1p       0   a0eng d"
    bib008 = bib008[:23] + form + bib008[24:]
    fields = [
        ("001", ocn), ("001", ".c10106698"), ("001", "3015"),
        ("003", "DLC"), ("003", " "),
        ("004", f".b{b_num}{check}"), ("004", "89890"),
        ("005", "20131121161453.0"), ("005", "20260522104833"),
        ("007", f007),
        ("008", bib008), ("008", "9404274u    6   2003uu" + " " * 18),
        ("245", f"00{SF}aArt in America."),
        ("650", f" 0{SF}aArt"),
        ("852", f"1 {SF}a {SF}bape"),
        ("856", f"40{SF}uhttp://example.org"),
        ("863", f"  {SF}8100.1{SF}a104-107"),
        ("907", f"  {SF}a.b{b_num}{check}{SF}b09-30-26"),
        ("998", f"  {SF}aa"),
    ]
    return sm.build_record(LEADER, fields + (extra or []))


def write(path, *records):
    path.write_bytes(b"".join(records))


def read(path):
    return [sm.parse_record(t) for t in sm.iter_raw_records(str(path))]


def by_tag(fields, tag):
    return [v for t, v in fields if t == tag]


def test_split_routes_fields(tmp_path):
    src = tmp_path / "in.mrc"
    write(src, merged())
    sm.run(str(src), [], str(tmp_path), log=lambda *_: None)
    (hl, hf), = read(tmp_path / "in_holdings.mrc")
    (bl, bf), = read(tmp_path / "in_bibs.mrc")
    assert by_tag(hf, "001") == [".c10106698"]
    assert by_tag(hf, "004") == ["1846213"]
    assert by_tag(hf, "005") == ["20260522104833"]
    assert by_tag(hf, "007") == ["ta"]
    assert by_tag(hf, "008")[0].startswith("9404274u")
    assert not by_tag(hf, "003") and not by_tag(hf, "245") and not by_tag(hf, "907")
    assert by_tag(hf, "852") and by_tag(hf, "863") and by_tag(hf, "856")
    assert by_tag(bf, "001") == ["ocm01514286"]
    assert by_tag(bf, "003") == ["DLC"]
    assert by_tag(bf, "004") == [] and by_tag(bf, "007") == []
    assert by_tag(bf, "005") == ["20131121161453.0"]
    assert by_tag(bf, "245") and by_tag(bf, "650") and by_tag(bf, "856")
    assert not by_tag(bf, "852") and not by_tag(bf, "863")
    assert by_tag(bf, "907")[0].startswith(f"  {SF}a1846213{SF}b")
    assert hl[6] == "y" and bl[6:8] == "as"


def test_non_print_bib_keeps_007_too(tmp_path):
    src = tmp_path / "in.mrc"
    write(src, merged(f007="hd           ", form="a"))
    sm.run(str(src), [], str(tmp_path), log=lambda *_: None)
    (_, bf), = read(tmp_path / "in_bibs.mrc")
    assert by_tag(bf, "007") == ["hd           "]


def test_existing_bibs_only_missing_bibs_written(tmp_path):
    src = tmp_path / "in.mrc"
    write(src, merged("1846213", "3"), merged("1846213", "3", f007="tz"),
          merged("1916198", "5", ocn="ocm08099271"))
    existing = tmp_path / "bibs.mrc"
    write(existing, sm.build_record("00000nam a2200000 a 4500",
                                    [("001", "x"), ("907", f"  {SF}a1846213")]))
    result = sm.run(str(src), [str(existing)], str(tmp_path), log=lambda *_: None)
    assert result["holdings"] == 3 and result["distinct"] == 2 and result["missing"] == 1
    bibs = read(tmp_path / "in_bibs.mrc")
    assert len(bibs) == 1 and by_tag(bibs[0][1], "907")[0].startswith(f"  {SF}a1916198")
    assert "1916198" in (tmp_path / "in_split_report.txt").read_text(encoding="utf-8")


def test_without_existing_file_one_bib_per_distinct_number(tmp_path):
    src = tmp_path / "in.mrc"
    write(src, merged("1846213", "3"), merged("1846213", "3", f007="tz"))
    result = sm.run(str(src), [], str(tmp_path), log=lambda *_: None)
    assert result["holdings"] == 2 and result["bibs"] == 1


def test_bytes_not_reencoded(tmp_path):
    src = tmp_path / "in.mrc"
    raw = merged(extra=[("500", f"  {SF}aCaf\x1b(B\xe2e")])
    write(src, raw)
    sm.run(str(src), [], str(tmp_path), log=lambda *_: None)
    out = (tmp_path / "in_bibs.mrc").read_bytes()
    assert b"Caf\x1b(B\xe2e" in out


def test_bare_number():
    assert sm.bare_number(".b18462133") == "1846213"
    assert sm.bare_number(".b1913373x") == "1913373"
    assert sm.bare_number("89890") is None


def test_missing_input(tmp_path):
    assert sm.main([str(tmp_path / "nope.mrc")]) == 2


@pytest.mark.parametrize("value,expected", [
    ("9404274u    6   2003uu                  ", True),
    ("750806c19399999nyumr1p       0   a0eng d", False),
])
def test_holdings_008_layout(value, expected):
    assert sm.looks_like_holdings_008(value) is expected


def test_scan_file_counts_merged(tmp_path):
    src = tmp_path / "in.mrc"
    plain = sm.build_record(LEADER, [("001", ".c1"), ("004", "1"), ("852", f"1 {SF}ax")])
    write(src, merged(), plain)
    assert sm.scan_file(str(src)) == (2, 1)


def test_prompt_defaults_to_input_folder(tmp_path):
    src = tmp_path / "in.mrc"
    existing, out_dir = sm.prompt_for_options(str(src), [], None, ask=lambda _p: "")
    assert existing == [] and out_dir == str(tmp_path)


def test_prompt_reasks_for_a_missing_file(tmp_path, capsys):
    good = tmp_path / "bibs.mrc"
    good.write_bytes(b"")
    answers = iter(["nope.mrc", str(good), str(tmp_path / "out")])
    existing, out_dir = sm.prompt_for_options(
        str(tmp_path / "in.mrc"), [], None, ask=lambda _p: next(answers))
    assert existing == [str(good)] and out_dir == str(tmp_path / "out")


class _Tty:
    def isatty(self):
        return True

    def read(self, *_a):
        return ""


def _fake_input(answers):
    def fake(prompt=""):
        for key, value in answers.items():
            if key in prompt:
                return value
        return ""
    return fake


def test_marc_repair_notes_merged_records_without_a_terminal(tmp_path, capsys):
    import marc_repair as m
    src = tmp_path / "in.mrc"
    write(src, merged())
    m.main([str(src), "--no-profile", "--repair-holdings", "--source-system", "other"])
    err = capsys.readouterr().err
    assert "MERGED into one record" in err and "split_merged_checkins" in err
    assert not (tmp_path / "in_holdings.mrc").exists()
    logs = glob.glob(str(tmp_path / "in_2*" / "*.log"))
    assert logs and "merged_bib_holdings_record" in open(logs[0], encoding="utf-8").read()


def test_marc_repair_hands_off_then_repairs_both(tmp_path, monkeypatch):
    import marc_repair as m
    src = tmp_path / "in.mrc"
    write(src, merged("1916198", "5"))
    existing = tmp_path / "bibs.mrc"
    write(existing, sm.build_record("00000nam a2200000 a 4500",
                                    [("001", "x"), ("907", f"  {SF}a1846213")]))
    monkeypatch.setattr(sys, "stdin", _Tty())
    monkeypatch.setattr(builtins, "input", _fake_input({
        "Split them": "y", "Bib file": str(existing), "Output folder": "",
    }))
    code = m.main([str(src), "--no-profile", "--source-system", "other"])
    assert code == 0
    assert (tmp_path / "in_holdings.mrc").exists() and (tmp_path / "in_bibs.mrc").exists()
    assert (tmp_path / "in_holdings_repaired.mrc").exists()
    assert (tmp_path / "in_bibs_repaired.mrc").exists()


def test_marc_repair_decline_carries_on(tmp_path, monkeypatch):
    import marc_repair as m
    src = tmp_path / "in.mrc"
    write(src, merged())
    monkeypatch.setattr(sys, "stdin", _Tty())
    monkeypatch.setattr(builtins, "input", _fake_input({"Split them": "n"}))
    m.main([str(src), "--no-profile", "--repair-holdings", "--source-system", "other"])
    assert not (tmp_path / "in_holdings.mrc").exists()
    assert (tmp_path / "in_repaired.mrc").exists()


def test_switch_turns_the_check_off(tmp_path, capsys):
    import marc_repair as m
    src = tmp_path / "in.mrc"
    write(src, merged())
    m.main([str(src), "--no-profile", "--repair-holdings", "--source-system", "other",
            "--no-check-merged-checkin-records"])
    assert "MERGED into one record" not in capsys.readouterr().err


def test_note_even_when_the_tool_is_not_installed(tmp_path, capsys, monkeypatch):
    import marc_repair as m
    src = tmp_path / "in.mrc"
    write(src, merged())
    monkeypatch.setitem(sys.modules, "split_merged_checkins", None)   # import fails
    m.main([str(src), "--no-profile", "--repair-holdings", "--source-system", "other"])
    err = capsys.readouterr().err
    assert "MERGED into one record" in err and "run install.sh again" in err


def test_deleted_records_question_comes_before_the_split_offer(tmp_path, monkeypatch):
    import marc_repair as m
    src = tmp_path / "in.mrc"
    write(src, merged())
    asked = []

    def fake(prompt=""):
        asked.append(prompt)
        return "n" if "Split them" in prompt else ""
    monkeypatch.setattr(sys, "stdin", _Tty())
    monkeypatch.setattr(builtins, "input", fake)
    m.main([str(src), "--no-profile", "--repair-holdings", "--source-system", "other"])
    keys = [("deleted" if "Remove deleted" in q else "split") for q in asked
            if "Remove deleted" in q or "Split them" in q]
    assert keys == ["deleted", "split"]
