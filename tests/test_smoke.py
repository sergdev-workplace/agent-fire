from fire_permit import __version__
from fire_permit.__main__ import main


def test_version_is_set() -> None:
    assert __version__


def test_cli_runs_without_args() -> None:
    assert main([]) == 0
