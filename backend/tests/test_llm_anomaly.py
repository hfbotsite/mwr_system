"""An abnormal answer of the AI provider is a readable provider failure (LLMError),
never an unhandled exception that reaches the user as a bare HTTP 500."""

import httpx
import pytest

from app.services.llm import LLMAdapter, LLMError


def _adapter(answer) -> LLMAdapter:
    def handler(request: httpx.Request) -> httpx.Response:
        if isinstance(answer, str):
            return httpx.Response(200, text=answer)
        return httpx.Response(200, json=answer)

    return LLMAdapter(transport=httpx.MockTransport(handler))


def _content(value) -> dict:
    return {"choices": [{"message": {"content": value}}], "usage": {}}


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        ("<html>Bad gateway</html>", "non-JSON"),
        (["not", "an", "object"], "unexpected payload"),
        (_content(None), "no text"),
        (_content([{"type": "text", "text": "{}"}]), "no text"),
    ],
)
async def test_abnormal_answer_is_a_readable_provider_error(
    monkeypatch, answer, reason
) -> None:
    import tests.test_llm_adapter as base

    base._enable_llm(monkeypatch)
    with pytest.raises(LLMError, match=reason):
        await _adapter(answer).generate("Отдых летом в Новой Зеландии", "ru")
