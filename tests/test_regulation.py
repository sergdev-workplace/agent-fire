from pathlib import Path

import pytest
import yaml

from fire_permit.regulation import (
    ENV_VAR,
    RegulationError,
    default_regulation_path,
    load_regulation,
    parse_regulation,
)

from factories import REGULATION, REPO_ROOT

CONFIG = REPO_ROOT / "config" / "regulation.yaml"


def config_data() -> dict:
    return yaml.safe_load(CONFIG.read_text(encoding="utf-8"))


def test_shipped_regulation_loads() -> None:
    assert [r.id for r in REGULATION.rules][:7] == ["П1", "П2", "П3", "П4", "П5", "П6", "П7"]
    assert str(REGULATION.work_date) == "2026-10-15"
    assert REGULATION.rule("П6").params == {"height_threshold_m": 1.8}


def test_unknown_rule_without_check_is_rejected() -> None:
    data = config_data()
    data["rules"].append({"id": "П99", "title": "t", "text": "t"})
    with pytest.raises(RegulationError, match="П99"):
        parse_regulation(yaml.safe_dump(data, allow_unicode=True))


def test_missing_rule_is_rejected() -> None:
    data = config_data()
    data["rules"] = [r for r in data["rules"] if r["id"] != "П4"]
    with pytest.raises(RegulationError, match="enabled: false"):
        parse_regulation(yaml.safe_dump(data, allow_unicode=True))


def test_missing_param_is_rejected() -> None:
    data = config_data()
    next(r for r in data["rules"] if r["id"] == "П5")["params"] = {}
    with pytest.raises(RegulationError, match="max_wind_ms"):
        parse_regulation(yaml.safe_dump(data, allow_unicode=True))


def test_unknown_param_is_rejected() -> None:
    data = config_data()
    next(r for r in data["rules"] if r["id"] == "П5")["params"]["max_wind"] = 5
    with pytest.raises(RegulationError, match="max_wind"):
        parse_regulation(yaml.safe_dump(data, allow_unicode=True))


@pytest.mark.parametrize("text", ["", "- a\n- b", "version: [", "version: x\n"])
def test_broken_yaml_is_rejected(text: str) -> None:
    with pytest.raises(RegulationError):
        parse_regulation(text)


def test_bad_tolerance_is_rejected() -> None:
    data = config_data()
    data["approx_tolerance"] = 2
    with pytest.raises(RegulationError):
        parse_regulation(yaml.safe_dump(data, allow_unicode=True))


def test_missing_file_gives_clear_error(tmp_path: Path) -> None:
    with pytest.raises(RegulationError, match="не удалось прочитать"):
        load_regulation(tmp_path / "nope.yaml")


def test_env_var_overrides_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    custom = tmp_path / "reg.yaml"
    custom.write_text(CONFIG.read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setenv(ENV_VAR, str(custom))
    assert default_regulation_path() == custom
    assert load_regulation().version == REGULATION.version


def test_default_path_found_from_other_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ENV_VAR, raising=False)
    monkeypatch.chdir(tmp_path)
    assert default_regulation_path().is_file()
