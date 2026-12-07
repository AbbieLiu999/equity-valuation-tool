"""Unit tests for finding assumptions files regardless of case."""
import pytest

from assumption_files import find_assumptions, template_path


def case_sensitive(directory):
    """True if this file system tells MSFT.toml and msft.toml apart (Linux usually does)."""
    probe = directory / "probe.txt"
    probe.write_text("")
    sensitive = not (directory / "PROBE.TXT").exists()
    probe.unlink()
    return sensitive


def test_lower_case_file_found_for_upper_case_ticker(tmp_path):
    (tmp_path / "msft.toml").write_text("")
    assert find_assumptions("MSFT", tmp_path).name == "msft.toml"


def test_upper_case_file_found_for_lower_case_ticker(tmp_path):
    (tmp_path / "AAPL.toml").write_text("")
    assert find_assumptions("aapl", tmp_path).name == "AAPL.toml"


def test_missing_file_returns_none(tmp_path):
    (tmp_path / "aapl.toml").write_text("")
    assert find_assumptions("MSFT", tmp_path) is None
    assert find_assumptions("MSFT", tmp_path / "no_such_dir") is None


def test_other_files_are_not_matched(tmp_path):
    (tmp_path / "msft_bull.toml").write_text("")
    (tmp_path / "msft.toml.bak").write_text("")
    assert find_assumptions("MSFT", tmp_path) is None


def test_two_files_differing_only_in_case_are_rejected(tmp_path):
    if not case_sensitive(tmp_path):
        pytest.skip("this file system can't hold MSFT.toml and msft.toml side by side")
    (tmp_path / "msft.toml").write_text("")
    (tmp_path / "MSFT.toml").write_text("")
    with pytest.raises(ValueError, match="more than one"):
        find_assumptions("MSFT", tmp_path)


def test_template_path_uses_the_real_name(tmp_path):
    (tmp_path / "template.toml").write_text("")
    assert template_path(tmp_path).name == "template.toml"
    assert template_path(tmp_path / "empty").name == "template.toml"  # fallback for messages
