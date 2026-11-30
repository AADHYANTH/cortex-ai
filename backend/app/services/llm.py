"""OpenAI-compatible chat client with retries, timeouts and cost accounting.

Used for generation, query rewriting, reranking and the optional LLM judge in
the evaluation harness. Every call reports token usage and cost so the trace
table and evaluation can attribute spend per request.
"""

import asyncio
import json
import random
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

import httpx

from app.services.model_config import LLMConfig

_RETRY_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}


class LLMError(RuntimeError):
    """A model call failed after retries (or returned an unusable body)."""


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0


@dataclass
class LLMResponse:
    content: str
    usage: Usage
    model: str
    latency_ms: int
    attempts: int = 1
    finish_reason: str = ""


@dataclass
class StreamResult:
    content: str = ""
    usage: Usage = field(default_factory=Usage)
    model: str = ""
    latency_ms: int = 0
    attempts: int = 1


def _headers(config: LLMConfig) -> dict:
    headers = {"Content-Type": "application/json"}
    if config.api_key:
        headers["Authorization"] = f"Bearer {config.api_key}"
    return headers


def _usage_from(data: dict, config: LLMConfig) -> Usage:
    usage = data.get("usage") or {}
    prompt = int(usage.get("prompt_tokens") or 0)
    completion = int(usage.get("completion_tokens") or 0)
    if not prompt:
        prompt = int(usage.get("input_tokens") or 0)
    if not completion:
        completion = int(usage.get("output_tokens") or 0)
    return Usage(prompt, completion, config.cost(prompt, completion))


def _backoff(attempt: int) -> float:
    return min(8.0, 0.5 * 2**attempt) + random.uniform(0, 0.25)


async def complete(
    config: LLMConfig,
    messages: list[dict],
    *,
    json_mode: bool = False,
    max_tokens: int | None = None,
    temperature: float | None = None,
) -> LLMResponse:
    if not config.enabled:
        raise LLMError("No language model is configured")
    payload = {
        "model": config.model,
        "messages": messages,
        "temperature": config.temperature if temperature is None else temperature,
        "max_tokens": max_tokens or config.max_tokens,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    url = f"{config.base_url.rstrip('/')}/chat/completions"
    started = time.perf_counter()
    last_error: Exception | None = None
    async with httpx.AsyncClient(timeout=config.timeout_seconds) as client:
        for attempt in range(config.max_retries + 1):
            try:
                response = await client.post(url, headers=_headers(config), json=payload)
                if response.status_code in _RETRY_STATUS and attempt < config.max_retries:
                    last_error = LLMError(f"HTTP {response.status_code}: {response.text[:200]}")
                    await asyncio.sleep(_backoff(attempt))
                    continue
                response.raise_for_status()
                data = response.json()
                choice = (data.get("choices") or [{}])[0]
                content = (choice.get("message") or {}).get("content") or ""
                if not content.strip():
                    raise LLMError("Model returned an empty completion")
                return LLMResponse(
                    content=content,
                    usage=_usage_from(data, config),
                    model=data.get("model") or config.model,
                    latency_ms=int((time.perf_counter() - started) * 1000),
                    attempts=attempt + 1,
                    finish_reason=choice.get("finish_reason") or "",
                )
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_error = exc
                if attempt < config.max_retries:
                    await asyncio.sleep(_backoff(attempt))
                    continue
            except (httpx.HTTPStatusError, json.JSONDecodeError) as exc:
                last_error = exc
                break
    raise LLMError(f"Model call failed: {type(last_error).__name__}: {last_error}")


def parse_json_object(text: str) -> dict:
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = stripped.strip("`")
        if stripped.lower().startswith("json"):
            stripped = stripped[4:]
    start = stripped.find("{")
    end = stripped.rfind("}")
    if start == -1 or end == -1:
        raise LLMError("Model did not return a JSON object")
    try:
        return json.loads(stripped[start : end + 1])
    except json.JSONDecodeError as exc:
        raise LLMError(f"Model returned malformed JSON: {exc}") from exc


async def stream(
    config: LLMConfig, messages: list[dict], *, max_tokens: int | None = None
) -> AsyncIterator[dict]:
    """Yield ``{"delta": text}`` events, then one ``{"done": StreamResult}``.

    A failure before the first token is retried; a failure mid-stream is raised
    so the caller can fall back instead of inventing the rest of the answer.
    """
    if not config.enabled:
        raise LLMError("No language model is configured")
    payload = {
        "model": config.model,
        "messages": messages,
        "temperature": config.temperature,
        "max_tokens": max_tokens or config.max_tokens,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    url = f"{config.base_url.rstrip('/')}/chat/completions"
    started = time.perf_counter()
    last_error: Exception | None = None
    for attempt in range(config.max_retries + 1):
        result = StreamResult(model=config.model, attempts=attempt + 1)
        try:
            async with httpx.AsyncClient(timeout=config.timeout_seconds) as client:
                async with client.stream(
                    "POST", url, headers=_headers(config), json=payload
                ) as response:
                    if response.status_code in _RETRY_STATUS and attempt < config.max_retries:
                        await response.aread()
                        last_error = LLMError(f"HTTP {response.status_code}")
                        await asyncio.sleep(_backoff(attempt))
                        continue
                    if response.status_code >= 400:
                        body = (await response.aread()).decode("utf-8", "ignore")
                        raise LLMError(f"HTTP {response.status_code}: {body[:200]}")
                    async for line in response.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if not data or data == "[DONE]":
                            continue
                        try:
                            chunk = json.loads(data)
                        except json.JSONDecodeError:
                            continue
                        if chunk.get("usage"):
                            usage = chunk["usage"]
                            prompt = int(usage.get("prompt_tokens") or 0)
                            completion = int(usage.get("completion_tokens") or 0)
                            result.usage = Usage(
                                prompt, completion, config.cost(prompt, completion)
                            )
                        for choice in chunk.get("choices") or []:
                            delta = (choice.get("delta") or {}).get("content") or ""
                            if delta:
                                result.content += delta
                                yield {"delta": delta}
            result.latency_ms = int((time.perf_counter() - started) * 1000)
            yield {"done": result}
            return
        except (httpx.TimeoutException, httpx.TransportError, LLMError) as exc:
            last_error = exc
            if result.content:
                raise LLMError(f"Stream failed mid-answer: {exc}") from exc
            if attempt < config.max_retries:
                await asyncio.sleep(_backoff(attempt))
                continue
            raise LLMError(f"Model stream failed: {type(exc).__name__}: {exc}") from exc
    raise LLMError(f"Model stream failed: {last_error}")
