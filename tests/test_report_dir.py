"""report_dir_for: logs/PDFs/txt reports go in a folder named after the input."""
import os

from marc_repair_lib.report import report_dir_for


def test_folder_named_after_input_without_extension(tmp_path):
    d = report_dir_for(str(tmp_path / "bib.mrc"))
    assert d == str(tmp_path / "bib")
    assert os.path.isdir(d)


def test_extensionless_input_gets_folder_suffix(tmp_path):
    src = tmp_path / "bib"
    src.write_bytes(b"")
    d = report_dir_for(str(src))
    assert d == str(tmp_path / "bib_folder")
    assert os.path.isdir(d)
