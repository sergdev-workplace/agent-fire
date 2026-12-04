"""Клиент OpenAI-совместимого API на поддельном SDK — без сети."""

from typing import Any

import httpx
import openai
import pytest
from openai.types.chat import ChatCompletion

from fire_permit.llm import LLMError, OpenAICompatibleClient
from fire_permit.settings import Settings

SETTINGS = Settings(base_url="http://test/v1", api_key="sk-supersecretkey123", model="test-model")
REQUEST = httpx.Request("POST", "http://test/v1/chat/completions")


def completion(text: str | None = '{"a": 1}', model: str = "test-model-2026") -> ChatCompletion:
    return ChatCompletion.model_validate(
        {
            "id": "x",
            "object": "chat.completion",
            "created": 0,
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": text},
                }
            ],
            "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
        }
    )


def status_error(
    cls: type[openai.APIStatusError], code: int, message: str
) -> openai.APIStatusError:
    return cls(message, response=httpx.Response(code, request=REQUEST), body=None)


class FakeSDK:
    def __init__(self, *outcomes: Any) -> None:
        self.outcomes = list(outcomes)
        self.calls: list[dict[str, Any]] = []
        self.chat = self
        self.completions = self

    def create(self, **kwargs: Any) -> ChatCompletion:
        self.calls.append(kwargs)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def client(*outcomes: Any) -> tuple[OpenAICompatibleClient, FakeSDK]:
    sdk = FakeSDK(*outcomes)
    return OpenAICompatibleClient(SETTINGS, sdk_client=sdk), sdk


def test_successful_call() -> None:
    c, sdk = client(completion())
    reply = c.complete([{"role": "user", "content": "x"}], max_tokens=50)
    assert reply.text == '{"a": 1}'
    assert reply.model == "test-model-2026"
    assert (reply.prompt_tokens, reply.completion_tokens) == (100, 20)
    call = sdk.calls[0]
    assert call["model"] == "test-model"
    assert call["temperature"] == 0
    assert call["response_format"] == {"type": "json_object"}
    assert call["max_tokens"] == 50


def test_drops_rejected_response_format_and_remembers() -> None:
    err = status_error(openai.BadRequestError, 400, "response_format is not supported")
    c, sdk = client(err, completion(), completion())
    c.complete([], max_tokens=10)
    c.complete([], max_tokens=10)
    assert "response_format" in sdk.calls[0]
    assert "response_format" not in sdk.calls[1]
    assert "response_format" not in sdk.calls[2]
    assert sdk.calls[1]["temperature"] == 0


def test_switches_to_max_completion_tokens() -> None:
    err = status_error(openai.BadRequestError, 400, "Unsupported parameter: 'max_tokens'")
    c, sdk = client(err, completion())
    c.complete([], max_tokens=10)
    assert sdk.calls[1]["max_completion_tokens"] == 10
    assert "max_tokens" not in sdk.calls[1]


def test_unnamed_bad_request_retries_without_optional_then_fails() -> None:
    err = lambda: status_error(openai.BadRequestError, 400, "bad request")  # noqa: E731
    c, sdk = client(err(), err())
    with pytest.raises(LLMError) as exc:
        c.complete([], max_tokens=10)
    assert exc.value.kind == "bad_request"
    assert "temperature" not in sdk.calls[1] and "response_format" not in sdk.calls[1]


@pytest.mark.parametrize(
    ("error", "kind"),
    [
        (openai.APITimeoutError(request=REQUEST), "timeout"),
        (openai.APIConnectionError(request=REQUEST), "connection"),
        (status_error(openai.RateLimitError, 429, "slow down"), "rate_limit"),
        (status_error(openai.AuthenticationError, 401, "bad key sk-supersecretkey123"), "auth"),
        (status_error(openai.InternalServerError, 500, "boom"), "http_500"),
    ],
)
def test_errors_are_classified(error: Exception, kind: str) -> None:
    c, _ = client(error)
    with pytest.raises(LLMError) as exc:
        c.complete([], max_tokens=10)
    assert exc.value.kind == kind
    assert "supersecretkey" not in str(exc.value)


def test_secret_is_scrubbed_from_messages() -> None:
    err = status_error(openai.InternalServerError, 503, "key sk-supersecretkey123 overloaded")
    c, _ = client(err)
    with pytest.raises(LLMError) as exc:
        c.complete([], max_tokens=10)
    assert "supersecretkey" not in str(exc.value)


def test_empty_choices_give_empty_text() -> None:
    resp = completion()
    resp.choices = []
    c, _ = client(resp)
    assert c.complete([], max_tokens=10).text is None


def test_null_content() -> None:
    c, _ = client(completion(text=None))
    assert c.complete([], max_tokens=10).text is None


class StrictModelSDK:
    """Как модели с рассуждениями у OpenAI: не принимают temperature=0 и max_tokens.
    Первые запросы всех потоков уходят одновременно (барьер), до того как клиент
    чему-то научился, — так в живом прогоне с --workers 6 и случилась гонка."""

    def __init__(self, threads: int) -> None:
        import threading

        self.barrier = threading.Barrier(threads, timeout=5)
        self.first = threading.local()
        self.chat = self
        self.completions = self

    def create(self, **kwargs: Any) -> ChatCompletion:
        if not getattr(self.first, "done", False):
            self.first.done = True
            self.barrier.wait()
        if "max_tokens" in kwargs:
            raise status_error(
                openai.BadRequestError, 400, "Unsupported parameter: 'max_tokens' is not supported "
                "with this model. Use 'max_completion_tokens' instead."
            )  # fmt: skip
        if kwargs.get("temperature") == 0:
            raise status_error(
                openai.BadRequestError, 400, "Unsupported value: 'temperature' does not support 0 "
                "with this model. Only the default (1) value is supported."
            )  # fmt: skip
        return completion()


def test_parallel_requests_adapt_without_giving_up() -> None:
    from concurrent.futures import ThreadPoolExecutor

    threads = 6
    sdk = StrictModelSDK(threads)
    c = OpenAICompatibleClient(SETTINGS, sdk_client=sdk)
    with ThreadPoolExecutor(threads) as pool:
        replies = list(pool.map(lambda _: c.complete([], max_tokens=10), range(threads)))
    assert all(r.text == '{"a": 1}' for r in replies)
    # отброшено только то, что сервер отверг: response_format остался
    assert all(r.request_params.get("response_format") for r in replies)
    assert all("max_completion_tokens" in r.request_params for r in replies)
