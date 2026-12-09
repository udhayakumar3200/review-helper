"""LLM clients. Every caller falls back to rule-based logic when no LLM is set or a call fails,
so the service keeps working on the free tier even when a quota runs out."""
import json
import logging
import re

import httpx

from app.config import get_settings

log = logging.getLogger(__name__)


class LLMError(Exception):
    pass


class BaseLLM:
    name = "base"

    def complete(self, system: str, user: str, json_mode: bool = False, temperature: float = 0.4) -> str:
        raise NotImplementedError

    def complete_json(self, system: str, user: str) -> dict:
        raw = self.complete(system, user, json_mode=True, temperature=0.1)
        return parse_json(raw)


def parse_json(raw: str) -> dict:
    raw = raw.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", raw, re.S)
    if fence:
        raw = fence.group(1).strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", raw, re.S)
        if match:
            return json.loads(match.group(0))
        raise LLMError(f"Model did not return JSON: {raw[:200]}")


class GeminiLLM(BaseLLM):
    name = "gemini"

    def __init__(self, api_key: str, model: str):
        self.api_key, self.model = api_key, model

    def complete(self, system, user, json_mode=False, temperature=0.4):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"temperature": temperature},
        }
        if json_mode:
            body["generationConfig"]["responseMimeType"] = "application/json"
        r = httpx.post(url, params={"key": self.api_key}, json=body, timeout=60)
        if r.status_code != 200:
            raise LLMError(f"Gemini {r.status_code}: {r.text[:300]}")
        data = r.json()
        try:
            return "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
        except (KeyError, IndexError) as e:
            raise LLMError(f"Gemini returned no text: {data}") from e


class OpenAICompatLLM(BaseLLM):
    """Works with OpenAI, Groq, OpenRouter, Together, or a local Ollama server (base URL .../v1)."""

    name = "openai"

    def __init__(self, base_url: str, api_key: str, model: str):
        self.base_url, self.api_key, self.model = base_url.rstrip("/"), api_key, model

    def complete(self, system, user, json_mode=False, temperature=0.4):
        body = {
            "model": self.model,
            "temperature": temperature,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        r = httpx.post(f"{self.base_url}/chat/completions", json=body, headers=headers, timeout=60)
        if r.status_code != 200:
            raise LLMError(f"LLM {r.status_code}: {r.text[:300]}")
        return r.json()["choices"][0]["message"]["content"]


def get_llm() -> BaseLLM | None:
    """Returns None in mock mode; callers then use the rule-based fallback."""
    s = get_settings()
    if s.llm_provider == "gemini" and s.gemini_api_key:
        return GeminiLLM(s.gemini_api_key, s.gemini_model)
    if s.llm_provider == "openai":
        return OpenAICompatLLM(s.openai_base_url, s.openai_api_key, s.openai_model)
    return None


def try_json(system: str, user: str) -> dict | None:
    llm = get_llm()
    if not llm:
        return None
    try:
        return llm.complete_json(system, user)
    except Exception as e:  # quota, network, bad JSON
        log.warning("LLM JSON call failed, using fallback: %s", e)
        return None


def try_text(system: str, user: str, temperature: float = 0.5) -> str | None:
    llm = get_llm()
    if not llm:
        return None
    try:
        return llm.complete(system, user, temperature=temperature).strip()
    except Exception as e:
        log.warning("LLM text call failed, using fallback: %s", e)
        return None
