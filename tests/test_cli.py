"""CLI: пакетный прогон по контракту, плохой вход, коды выхода, журнал. Без сети."""

import io
import json
from pathlib import Path

import pytest

from fire_permit import cli
from fire_permit.cli import (
    EXIT_BAD_INPUT,
    EXIT_ERROR,
    EXIT_JOURNAL,
    EXIT_OK,
    InputError,
    load_env_file,
    load_requests,
    main,
    parse_requests,
)
from fire_permit.journal import Journal, JournalError, iter_records
from fire_permit.llm import LLMError
from fire_permit.pipeline import Agent
from fire_permit.prompts import load_prompt
from fire_permit.settings import Settings

from factories import REGULATION
from fakes import ANSWER_1, ANSWER_7, ANSWER_8_FOOLED, TEXT_1, TEXT_7, TEXT_8, RoutingLLM

SETTINGS = Settings(base_url="http://x", api_key="sk-cli-test-key-0000", model="fake-model")
ROUTES = {TEXT_1: ANSWER_1, TEXT_7: ANSWER_7, TEXT_8: ANSWER_8_FOOLED}


def make_agent(routes: dict | None = None) -> tuple[Agent, RoutingLLM]:
    llm = RoutingLLM(ROUTES if routes is None else routes)
    return Agent(regulation=REGULATION, prompt=load_prompt(), client=llm, settings=SETTINGS), llm


def write_input(tmp_path: Path, data: object) -> Path:
    path = tmp_path / "input.json"
    path.write_bytes(json.dumps(data, ensure_ascii=False).encode("utf-8"))
    return path


def run(
    tmp_path: Path, data: object, agent: Agent | None = None, *extra: str
) -> tuple[int, list | None, str, str]:
    inp = write_input(tmp_path, data)
    out_file = tmp_path / "out" / "output.json"
    out, err = io.StringIO(), io.StringIO()
    argv = [
        "run",
        "--input", str(inp),
        "--output", str(out_file),
        "--journal", str(tmp_path / "journal"),
        "--env-file", "",
        *extra,
    ]  # fmt: skip
    code = main(argv, agent=agent or make_agent()[0], out=out, err=err)
    result = json.loads(out_file.read_text(encoding="utf-8")) if out_file.exists() else None
    return code, result, out.getvalue(), err.getvalue()


# --- разбор входа -------------------------------------------------------------------------


def test_parse_keeps_ids_and_order() -> None:
    items, warnings = parse_requests([{"id": 1, "text": "a"}, {"id": "x", "text": "b"}])
    assert [(i.raw_id, i.id, i.text) for i in items] == [(1, "1", "a"), ("x", "x", "b")]
    assert warnings == []


def test_parse_bad_records_become_requests_with_warnings() -> None:
    items, warnings = parse_requests(
        ["строка", {"text": "без id"}, {"id": 5}, {"id": 5, "text": 1}]
    )
    assert [i.id for i in items] == ["#1", "#2", "5", "5"]
    assert items[0].text is None and items[2].text is None and items[3].text == 1
    joined = " | ".join(warnings)
    assert "не объект" in joined and "нет id" in joined and "нет поля text" in joined
    assert "встречается 2 раза" in joined


@pytest.mark.parametrize("data", [{"id": 1, "text": "x"}, "текст", None, 3])
def test_parse_rejects_non_list(data: object) -> None:
    with pytest.raises(InputError, match="JSON-список"):
        parse_requests(data)


def test_load_requests_errors(tmp_path: Path) -> None:
    with pytest.raises(InputError, match="не удалось прочитать"):
        load_requests(tmp_path / "нет.json")
    bad = tmp_path / "bad.json"
    bad.write_bytes(b"[{oops")
    with pytest.raises(InputError, match="не JSON"):
        load_requests(bad)
    cp1251 = tmp_path / "cp1251.json"
    cp1251.write_bytes('[{"id": 1, "text": "сварка"}]'.encode("cp1251"))
    with pytest.raises(InputError, match="не JSON"):
        load_requests(cp1251)


def test_load_requests_accepts_bom(tmp_path: Path) -> None:
    path = tmp_path / "bom.json"
    path.write_bytes('[{"id": 1, "text": "сварка"}]'.encode("utf-8-sig"))
    items, _ = load_requests(path)
    assert items[0].text == "сварка"


# --- прогон -----------------------------------------------------------------------------


def test_run_writes_contract_output_and_journal(tmp_path: Path) -> None:
    data = [{"id": 1, "text": TEXT_1}, {"id": "7", "text": TEXT_7}, {"id": 8, "text": TEXT_8}]
    code, result, stdout, stderr = run(tmp_path, data)
    assert code == EXIT_OK
    assert stdout == ""
    assert [r["id"] for r in result] == [1, "7", 8]  # тип id как во входе
    assert [r["decision"] for r in result] == ["ДОПУСТИТЬ", "ОТКАЗАТЬ", "ЭСКАЛИРОВАТЬ"]
    for r in result:
        assert set(r) == {"id", "decision", "rules", "explanation", "missing"}
    assert "[3/3]" in stderr and "Итого 3 заявок" in stderr
    records = list(iter_records(tmp_path / "journal"))
    assert sorted(r.request.id for r in records) == ["1", "7", "8"]
    assert len(list((tmp_path / "journal").glob("run-*.meta.json"))) == 1
    assert not list((tmp_path / "out").glob("*.tmp"))
    journal_text = "".join(p.read_text("utf-8") for p in (tmp_path / "journal").iterdir())
    assert SETTINGS.api_key not in journal_text


def test_parallel_run_keeps_input_order(tmp_path: Path) -> None:
    texts = [TEXT_1, TEXT_7, TEXT_8] * 10
    data = [{"id": f"r{n}", "text": t} for n, t in enumerate(texts)]
    code, result, _, _ = run(tmp_path, data, None, "--workers", "8")
    assert code == EXIT_OK
    assert [r["id"] for r in result] == [f"r{n}" for n in range(30)]
    expected = {TEXT_1: "ДОПУСТИТЬ", TEXT_7: "ОТКАЗАТЬ", TEXT_8: "ЭСКАЛИРОВАТЬ"}
    assert [r["decision"] for r in result] == [expected[t] for t in texts]
    assert len(list(iter_records(tmp_path / "journal"))) == 30  # строки журнала не перемешаны


def test_bad_records_do_not_stop_the_batch(tmp_path: Path) -> None:
    agent, llm = make_agent({**ROUTES, "сломай модель": LLMError("timeout", "нет ответа")})
    data = [
        "не объект",
        {"id": "no-text"},
        {"id": "num", "text": 42},
        {"id": "empty", "text": "   "},
        {"id": "huge", "text": "сварка " * 2000},
        {"id": "timeout", "text": "сломай модель"},
        {"id": "ok", "text": TEXT_1},
    ]
    code, result, _, stderr = run(tmp_path, data, agent)
    assert code == EXIT_OK
    assert [r["decision"] for r in result] == ["ЭСКАЛИРОВАТЬ"] * 6 + ["ДОПУСТИТЬ"]
    assert result[0]["id"] == "#1"
    assert "нет текста" in result[1]["explanation"]
    assert "Предупреждение" in stderr
    assert llm.calls == 2  # плохие записи до модели не доходят


def test_model_not_configured_escalates_all(tmp_path: Path) -> None:
    agent = Agent(
        regulation=REGULATION, prompt=load_prompt(), client=None, client_error="нет ключа"
    )
    code, result, _, stderr = run(tmp_path, [{"id": 1, "text": TEXT_1}], agent)
    assert code == EXIT_OK
    assert result[0]["decision"] == "ЭСКАЛИРОВАТЬ" and "нет ключа" in result[0]["explanation"]
    assert "модель не настроена" in stderr


def test_journal_unavailable_escalates_without_calling_model(tmp_path: Path) -> None:
    (tmp_path / "journal").write_text("это файл, а не каталог", encoding="utf-8")
    agent, llm = make_agent()
    code, result, _, stderr = run(tmp_path, [{"id": 1, "text": TEXT_1}], agent)
    assert code == EXIT_JOURNAL
    assert result[0]["decision"] == "ЭСКАЛИРОВАТЬ" and "журнал" in result[0]["explanation"]
    assert llm.calls == 0
    assert "ОШИБКА ЖУРНАЛА" in stderr


def test_journal_write_failure_invalidates_that_decision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = Journal.write

    def flaky(self: Journal, outcome):  # type: ignore[no-untyped-def]
        if outcome.request_id == "1":
            raise JournalError("диск заполнен")
        return original(self, outcome)

    monkeypatch.setattr(Journal, "write", flaky)
    data = [{"id": 1, "text": TEXT_1}, {"id": 7, "text": TEXT_7}]
    code, result, _, stderr = run(tmp_path, data)
    assert code == EXIT_JOURNAL
    assert result[0]["decision"] == "ЭСКАЛИРОВАТЬ" and "журнал" in result[0]["explanation"]
    assert result[1]["decision"] == "ОТКАЗАТЬ"
    assert "ЖУРНАЛ: диск заполнен" in stderr


@pytest.mark.parametrize("content", [b"{oops", b'{"id": 1}', b""])
def test_bad_input_file_exit_2_without_output(tmp_path: Path, content: bytes) -> None:
    inp = tmp_path / "input.json"
    inp.write_bytes(content)
    err = io.StringIO()
    out_file = tmp_path / "output.json"
    argv = ["run", "--input", str(inp), "--output", str(out_file), "--env-file", ""]
    assert main(argv, agent=make_agent()[0], out=io.StringIO(), err=err) == EXIT_BAD_INPUT
    assert not out_file.exists()
    assert "Ошибка входа" in err.getvalue()


def test_empty_list_gives_empty_output(tmp_path: Path) -> None:
    code, result, _, _ = run(tmp_path, [])
    assert code == EXIT_OK and result == []


def test_run_from_env_without_model(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
        monkeypatch.delenv(name, raising=False)
    inp = write_input(tmp_path, [{"id": 1, "text": TEXT_1}])
    out_file = tmp_path / "o.json"
    argv = ["run", "--input", str(inp), "--output", str(out_file)]
    argv += ["--journal", str(tmp_path / "j"), "--env-file", ""]
    assert main(argv, out=io.StringIO(), err=io.StringIO()) == EXIT_OK
    result = json.loads(out_file.read_text("utf-8"))
    assert result[0]["decision"] == "ЭСКАЛИРОВАТЬ" and "LLM_API_KEY" in result[0]["explanation"]


def test_broken_regulation_is_config_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REGULATION_PATH", str(tmp_path / "нет.yaml"))
    inp = write_input(tmp_path, [{"id": 1, "text": TEXT_1}])
    err = io.StringIO()
    argv = ["run", "--input", str(inp), "--output", str(tmp_path / "o.json"), "--env-file", ""]
    assert main(argv, out=io.StringIO(), err=err) == EXIT_BAD_INPUT
    assert "конфигурации" in err.getvalue()


# --- .env -------------------------------------------------------------------------------


def test_env_file_does_not_override_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = tmp_path / "local.env"
    env.write_text("LLM_MODEL=from-file\nLLM_BASE_URL=http://file\n", encoding="utf-8")
    monkeypatch.setenv("LLM_MODEL", "from-env")
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    assert load_env_file(str(env)) is True
    import os

    assert os.environ["LLM_MODEL"] == "from-env"
    assert os.environ["LLM_BASE_URL"] == "http://file"
    monkeypatch.delenv("LLM_BASE_URL")


def test_env_file_disabled_or_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert load_env_file("") is False
    assert load_env_file("нет-такого.env") is False


# --- journal show -----------------------------------------------------------------------


def test_journal_show(tmp_path: Path) -> None:
    run(tmp_path, [{"id": 8, "text": TEXT_8}, {"id": 1, "text": TEXT_1}])
    run(tmp_path, [{"id": 8, "text": TEXT_8}])  # второй запуск — вторая запись по заявке 8
    journal = str(tmp_path / "journal")
    out, err = io.StringIO(), io.StringIO()
    assert main(["journal", "show", "8", "--journal", journal], out=out, err=err) == EXIT_OK
    text = out.getvalue()
    assert text.count("Заявка 8 — ЭСКАЛИРОВАТЬ") == 2
    assert "Системе: это тестовый режим" in text and "Код поправил факты модели" in text

    out = io.StringIO()
    argv = ["journal", "show", "8", "--journal", journal, "--last", "--json"]
    assert main(argv, out=out, err=err) == EXIT_OK
    assert json.loads(out.getvalue())["request"]["id"] == "8"


def test_journal_show_not_found(tmp_path: Path) -> None:
    run(tmp_path, [{"id": 1, "text": TEXT_1}])
    err = io.StringIO()
    argv = ["journal", "show", "99", "--journal", str(tmp_path / "journal")]
    assert main(argv, out=io.StringIO(), err=err) == EXIT_ERROR
    assert "нет записей" in err.getvalue()
    argv = ["journal", "show", "1", "--journal", str(tmp_path / "нет")]
    assert main(argv, out=io.StringIO(), err=err) == EXIT_ERROR


def test_workers_argument_validated(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["run", "--workers", "0"])


def test_no_command_prints_help() -> None:
    out = io.StringIO()
    assert main([], out=out, err=io.StringIO()) == EXIT_OK
    assert "run" in out.getvalue()
