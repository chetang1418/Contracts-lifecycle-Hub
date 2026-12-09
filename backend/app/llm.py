"""Generative AI model clients over plain HTTP (no vendor SDKs, keeps serverless bundles small).

Provider is chosen by CLM_LLM_PROVIDER: "auto" (default) picks the first key found among
GEMINI_API_KEY, ANTHROPIC_API_KEY, OPENAI_API_KEY; "gemini", "anthropic", "openai" (any
OpenAI-compatible endpoint, e.g. Groq or a local Ollama via CLM_LLM_BASE_URL); or "none".
With no model configured the assistant runs in search-only mode.
"""
import os
from typing import Protocol

import httpx

from .config import Settings

DEFAULT_MODELS = {
    "gemini": "gemini-flash-latest",   # Google alias that tracks the current Flash model
    "anthropic": "claude-haiku-5-5",
}
TIMEOUT = httpx.Timeout(60.0, connect=10.0)


class LLMError(RuntimeError):
    pass


class LLMClient(Protocol):
    def complete(self, system: str, messages: list[dict]) -> str: ...


class _HTTPClient:
    provider = "llm"

    def __init__(self, api_key: str, model: str, transport: httpx.BaseTransport | None = None):
        self.api_key, self.model, self.transport = api_key, model, transport

    def _post(self, url: str, headers: dict, payload: dict) -> dict:
        with httpx.Client(timeout=TIMEOUT, transport=self.transport) as http:
            r = http.post(url, headers=headers, json=payload)
        if r.status_code >= 400:
            raise LLMError(f"{self.provider} API error {r.status_code}: {r.text[:300]}")
        return r.json()


class GeminiClient(_HTTPClient):
    provider = "gemini"

    def complete(self, system: str, messages: list[dict]) -> str:
        payload = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
                         for m in messages],
            "generationConfig": {"temperature": 0.2},
        }
        data = self._post(f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent",
                          {"x-goog-api-key": self.api_key}, payload)
        try:
            return "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"]).strip()
        except (KeyError, IndexError) as exc:
            raise LLMError(f"Unexpected Gemini response: {str(data)[:300]}") from exc


class AnthropicClient(_HTTPClient):
    provider = "anthropic"

    def complete(self, system: str, messages: list[dict]) -> str:
        data = self._post("https://api.anthropic.com/v1/messages",
                          {"x-api-key": self.api_key, "anthropic-version": "2023-06-01"},
                          {"model": self.model, "max_tokens": 1024, "system": system, "messages": messages,
                           "temperature": 0.2})
        return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text").strip()


class OpenAICompatibleClient(_HTTPClient):
    provider = "openai"

    def __init__(self, api_key: str, model: str, base_url: str, transport: httpx.BaseTransport | None = None):
        super().__init__(api_key, model, transport)
        self.base_url = base_url.rstrip("/")

    def complete(self, system: str, messages: list[dict]) -> str:
        data = self._post(f"{self.base_url}/chat/completions", {"Authorization": f"Bearer {self.api_key}"},
                          {"model": self.model, "temperature": 0.2,
                           "messages": [{"role": "system", "content": system}, *messages]})
        try:
            return data["choices"][0]["message"]["content"].strip()
        except (KeyError, IndexError) as exc:
            raise LLMError(f"Unexpected response: {str(data)[:300]}") from exc


ENV_KEYS = {"gemini": "GEMINI_API_KEY", "anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}


def make_llm(settings: Settings) -> LLMClient | None:
    provider = settings.llm_provider
    if provider == "none":
        return None
    if provider == "auto":
        provider = next((p for p, env in ENV_KEYS.items() if os.environ.get(env)), None)
        if provider is None and not settings.llm_api_key:
            return None
        provider = provider or "gemini"
    key = settings.llm_api_key or os.environ.get(ENV_KEYS[provider], "")
    if not key and provider != "openai":
        return None
    model = settings.llm_model or DEFAULT_MODELS.get(provider)
    if provider == "gemini":
        return GeminiClient(key, model)
    if provider == "anthropic":
        return AnthropicClient(key, model)
    if not model:
        raise RuntimeError("Set CLM_LLM_MODEL for the openai-compatible provider")
    return OpenAICompatibleClient(key, model, settings.llm_base_url or "https://api.openai.com/v1")
