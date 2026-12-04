"""Версия агента — одна: в пакете, в метаданных установки, в CLI и в журнале."""

import io
import re
import tomllib
from importlib.metadata import version
from pathlib import Path

import pytest

from fire_permit import __version__
from fire_permit.cli import main

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_version_is_semver() -> None:
    assert re.fullmatch(r"\d+\.\d+\.\d+", __version__)


def test_pyproject_takes_version_from_package() -> None:
    project = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert "version" not in project["project"] and "version" in project["project"]["dynamic"]
    attr = project["tool"]["setuptools"]["dynamic"]["version"]["attr"]
    assert attr == "fire_permit.__version__"


def test_installed_metadata_matches() -> None:
    assert version("fire-permit-agent") == __version__  # иначе переустановить: pip install -e .


def test_changelog_has_current_version() -> None:
    text = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert f"## [{__version__}]" in text


def test_cli_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["--version"], out=io.StringIO(), err=io.StringIO())
    assert __version__ in capsys.readouterr().out
