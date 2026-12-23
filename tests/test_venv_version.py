import sys

from marc_repair_lib import self_update as su


def _cfg(tmp_path, line):
    (tmp_path / "pyvenv.cfg").write_text(line + "\n")
    return str(tmp_path)


def test_mismatch(tmp_path):
    msg = su.venv_mismatch_message(_cfg(tmp_path, "version = 3.14.7"), (3, 15))
    assert "3.14" in msg and "3.15" in msg and "--recreate-venv" in msg


def test_match(tmp_path):
    cfg = _cfg(tmp_path, "version_info = 3.15.3.final.0")
    assert su.venv_mismatch_message(cfg, (3, 15)) is None


def test_no_cfg(tmp_path):
    assert su.venv_mismatch_message(str(tmp_path), (3, 15)) is None


def test_garbage_cfg(tmp_path):
    assert su.venv_mismatch_message(_cfg(tmp_path, "version = x"), (3, 15)) is None


def test_not_in_venv(monkeypatch):
    monkeypatch.setattr(sys, "base_prefix", sys.prefix)
    assert su.venv_built_version() is None
