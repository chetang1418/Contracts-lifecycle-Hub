"""LLM provider clients: request shape and response parsing (HTTP mocked; no real API calls)."""
import json

import httpx
import pytest

from app.config import Settings
from app.llm import AnthropicClient, GeminiClient, LLMError, OpenAICompatibleClient, make_llm

MESSAGES = [{"role": "user", "content": "Hi"}, {"role": "assistant", "content": "Hello"},
            {"role": "user", "content": "What is due?"}]


def transport(capture: dict, body: dict, status: int = 200):
    def handler(request: httpx.Request):
        capture["url"] = str(request.url)
        capture["headers"] = dict(request.headers)
        capture["json"] = json.loads(request.content)
        return httpx.Response(status, json=body)
    return httpx.MockTransport(handler)


def test_gemini_request_and_response():
    cap = {}
    body = {"candidates": [{"content": {"parts": [{"text": "Two "}, {"text": "deliverables."}]}}]}
    client = GeminiClient("k", "gemini-flash-latest", transport=transport(cap, body))
    assert client.complete("SYSTEM", MESSAGES) == "Two deliverables."
    assert cap["url"].endswith("/v1beta/models/gemini-flash-latest:generateContent")
    assert cap["headers"]["x-goog-api-key"] == "k"
    assert cap["json"]["systemInstruction"]["parts"][0]["text"] == "SYSTEM"
    assert [c["role"] for c in cap["json"]["contents"]] == ["user", "model", "user"]


def test_anthropic_request_and_response():
    cap = {}
    client = AnthropicClient("k", "claude-haiku-5-5",
                             transport=transport(cap, {"content": [{"type": "text", "text": "Done."}]}))
    assert client.complete("SYSTEM", MESSAGES) == "Done."
    assert cap["url"] == "https://api.anthropic.com/v1/messages"
    assert cap["headers"]["x-api-key"] == "k" and cap["headers"]["anthropic-version"] == "2023-06-01"
    assert cap["json"]["system"] == "SYSTEM" and cap["json"]["messages"] == MESSAGES


def test_openai_compatible_request_and_response():
    cap = {}
    client = OpenAICompatibleClient("k", "llama-3.3-70b", "https://api.groq.com/openai/v1",
                                    transport=transport(cap, {"choices": [{"message": {"content": "OK"}}]}))
    assert client.complete("SYSTEM", MESSAGES) == "OK"
    assert cap["url"] == "https://api.groq.com/openai/v1/chat/completions"
    assert cap["headers"]["authorization"] == "Bearer k"
    assert cap["json"]["messages"][0] == {"role": "system", "content": "SYSTEM"}


def test_provider_errors_raise_llm_error():
    client = GeminiClient("k", "m", transport=transport({}, {"error": {"message": "quota"}}, status=429))
    with pytest.raises(LLMError, match="429"):
        client.complete("S", MESSAGES)


def test_factory(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert make_llm(Settings()) is None                                    # not configured -> search-only mode
    monkeypatch.setenv("GEMINI_API_KEY", "from-env")
    llm = make_llm(Settings(llm_provider="gemini"))
    assert isinstance(llm, GeminiClient) and llm.api_key == "from-env"
    assert isinstance(make_llm(Settings(llm_provider="anthropic", llm_api_key="x")), AnthropicClient)
