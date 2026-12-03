import json

import pytest

from fire_permit.logic.model_output import ModelOutputError, extract_json_object, parse_facts

from factories import good

VALID = good().model_dump_json()


@pytest.mark.parametrize(
    "text",
    [
        VALID,
        f"```json\n{VALID}\n```",
        f"Вот результат:\n{VALID}\nГотово.",
        f"<think>сначала {{подумаю}}</think>\n{VALID}",
        f"  \n{VALID}\n  ",
    ],
)
def test_parse_facts_accepts_wrapped_json(text: str) -> None:
    assert parse_facts(text) == good()


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (None, "пустой"),
        ("", "пустой"),
        ("   ", "пустой"),
        ("ДОПУСТИТЬ", "нет JSON"),
        ("[1, 2]", "не объект"),
        (VALID[: len(VALID) // 2], "оборван"),
        ('{"a": 1', "оборван"),
    ],
)
def test_garbage_is_rejected(text: str | None, message: str) -> None:
    with pytest.raises(ModelOutputError, match=message):
        parse_facts(text)


def test_schema_violation_is_described() -> None:
    data = json.loads(VALID)
    data["decision"] = "ДОПУСТИТЬ"
    data["extinguisher"]["value"] = "maybe"
    del data["observer"]
    with pytest.raises(ModelOutputError) as exc:
        parse_facts(json.dumps(data, ensure_ascii=False))
    msg = str(exc.value)
    assert "decision" in msg and "extinguisher.value" in msg and "observer" in msg


def test_braces_inside_strings_are_handled() -> None:
    assert extract_json_object('текст {"a": "x } y { z"} хвост') == {"a": "x } y { z"}


def test_first_parsable_object_wins() -> None:
    assert extract_json_object('{не json} {"a": 1}') == {"a": 1}
