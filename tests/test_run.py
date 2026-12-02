import run
from run import supported_python


def test_supported_python_range_is_clear_and_bounded():
    assert supported_python((3, 11, 0))
    assert supported_python((3, 12, 10))
    assert not supported_python((3, 10, 14))
    assert not supported_python((3, 13, 0))


def test_wrong_python_prints_actionable_error_without_loading_application(monkeypatch, capsys):
    monkeypatch.setattr(run.sys, "version_info", (3, 10, 14))
    assert run.main() == 2
    output = capsys.readouterr().err
    assert "Unsupported Python version" in output
    assert "py -3.12 -m venv .venv" in output
