"""run_dir_for: one folder per run, named after the input plus the run timestamp."""
import os

from marc_repair_lib.report import run_dir_for


def test_folder_named_after_input_plus_timestamp(tmp_path):
    d = run_dir_for(str(tmp_path / "bib.mrc"), "20261221T190109Z")
    assert d == str(tmp_path / "bib_20261221T190109Z")
    assert os.path.isdir(d)


def test_extensionless_input_never_clashes(tmp_path):
    src = tmp_path / "bib"
    src.write_bytes(b"")
    d = run_dir_for(str(src), "20261221T190109Z")
    assert d == str(tmp_path / "bib_20261221T190109Z")
    assert os.path.isdir(d)
