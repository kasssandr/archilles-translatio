"""Language-model connections: Gemini, Anthropic and anything that speaks the
OpenAI chat interface (OpenAI, OpenRouter, Ollama, LM Studio).

One call: a system text, a list of parts (text or PNG image), back comes text
and token usage. Overload and rate limits are waited out with backoff.
"""

from __future__ import annotations

import base64
import re
import time
from dataclasses import dataclass, field

import httpx

PROVIDERS = ("gemini", "anthropic", "openai")


class ModelError(Exception):
    pass


@dataclass
class Reply:
    text: str
    tokens_in: int = 0
    tokens_out: int = 0
    raw: dict = field(default_factory=dict, repr=False)


class QuotaError(ModelError):
    """The provider's quota is used up for longer than is worth waiting:
    every further call fails the same way."""


def _quota_words(r: httpx.Response) -> str:
    """The provider's own words, short: which limit, and when it lifts."""
    try:
        msg = str(r.json().get("error", {}).get("message", ""))
    except ValueError:
        msg = r.text
    what = re.search(r"description: ([^.\n]+)", msg) or re.search(r"Quota exceeded for metric: ([^\n]+)", msg)
    limit = re.search(r"limit: (\d+)", msg)
    when = re.search(r"retry in ((?:\d+h)?(?:\d+m)?)", msg)
    parts = [what.group(1).strip() if what else "quota used up"]
    if limit:
        parts.append(f"limit {limit.group(1)}")
    if when and when.group(1):
        parts.append(f"retry in {when.group(1)}")
    return "HTTP 429: " + "; ".join(parts)


def _retry_after(r: httpx.Response) -> float | None:
    """How long the provider asks to wait; None when it says nothing.
    A daily quota counts as forever."""
    try:
        err = r.json().get("error", {})
    except ValueError:
        err = {}
    wait = None
    for d in err.get("details", []) if isinstance(err, dict) else []:
        t = str(d.get("@type", ""))
        if t.endswith("QuotaFailure") and any("PerDay" in str(v.get("quotaId", "")) for v in d.get("violations", [])):
            return float("inf")
        if t.endswith("RetryInfo"):
            try:
                wait = float(str(d.get("retryDelay", "")).rstrip("s"))
            except ValueError:
                pass
    if wait is None and r.headers.get("retry-after", "").isdigit():
        wait = float(r.headers["retry-after"])
    return wait


def _post(url: str, *, headers: dict, payload: dict, retries: int = 5, timeout: float = 300) -> dict:
    delay = 4.0
    for attempt in range(retries + 1):
        try:
            r = httpx.post(url, headers=headers, json=payload, timeout=timeout)
        except httpx.TransportError as e:
            if attempt == retries:
                raise ModelError(f"connection failed: {e}") from e
        else:
            if r.status_code < 400:
                return r.json()
            if r.status_code == 429:
                wait = _retry_after(r)
                if wait is not None and wait > 120:
                    raise QuotaError(_quota_words(r))
                if wait is not None:
                    delay = max(delay, wait + 1)
            if r.status_code not in (408, 429, 500, 502, 503, 504, 529) or attempt == retries:
                raise ModelError(f"HTTP {r.status_code}: {r.text[:500]}")
        time.sleep(delay)
        delay = min(delay * 2, 60)
    raise ModelError("unreachable")


def complete(provider: str, conf: dict, model: str, system: str, parts: list[dict], *,
             max_tokens: int = 8192, temperature: float = 0.1, json_out: bool = False,
             thinking: str | None = None) -> Reply:
    """``parts``: ``{"text": str}`` or ``{"png": bytes}``.

    ``thinking`` ("low", "high"): how long a thinking model may reason before
    it answers. A Gemini model counts its thinking against ``max_tokens``: left
    to itself on a hard text it can spend the whole budget on thinking and
    give back nothing. A model that knows no such setting is asked without it."""
    if provider == "gemini":
        return _gemini(conf, model, system, parts, max_tokens, temperature, json_out, thinking)
    if provider == "anthropic":
        return _anthropic(conf, model, system, parts, max_tokens, temperature)
    if provider == "openai":
        return _openai(conf, model, system, parts, max_tokens, temperature, json_out)
    raise ModelError(f"unknown provider {provider!r}")


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _gemini(conf, model, system, parts, max_tokens, temperature, json_out, thinking=None) -> Reply:
    key = conf.get("api_key") or ""
    if not key:
        raise ModelError("no Gemini API key set")
    gparts = [{"text": p["text"]} if "text" in p else
              {"inline_data": {"mime_type": "image/png", "data": _b64(p["png"])}} for p in parts]
    gen = {"maxOutputTokens": max_tokens, "temperature": temperature}
    if json_out:
        gen["responseMimeType"] = "application/json"
    if thinking:
        gen["thinkingConfig"] = {"thinkingLevel": thinking}
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    payload = {"systemInstruction": {"parts": [{"text": system}]},
               "contents": [{"role": "user", "parts": gparts}],
               "generationConfig": gen}
    try:
        data = _post(url, headers={"x-goog-api-key": key}, payload=payload)
    except ModelError as e:
        if not (thinking and str(e).startswith("HTTP 400") and "thinking" in str(e).lower()):
            raise
        gen.pop("thinkingConfig")                 # a model that does not think, or not so
        data = _post(url, headers={"x-goog-api-key": key}, payload=payload)
    cands = data.get("candidates") or []
    if not cands:
        raise ModelError(f"no answer: {str(data.get('promptFeedback', data))[:300]}")
    text = "".join(p.get("text", "") for p in cands[0].get("content", {}).get("parts", []))
    u = data.get("usageMetadata", {})
    if not text.strip():
        raise ModelError(_empty_words(cands[0].get("finishReason"), u))
    return Reply(text, u.get("promptTokenCount", 0), u.get("candidatesTokenCount", 0), data)


def _empty_words(reason: str | None, usage: dict) -> str:
    """Why an answer came back empty, in words the person can act on."""
    thought = usage.get("thoughtsTokenCount") or 0
    if reason == "MAX_TOKENS":
        return (f"empty answer: the output limit was reached"
                + (f", {thought} tokens of it spent on thinking" if thought else ""))
    return f"empty answer (finish reason {reason or 'none'})"


def _anthropic(conf, model, system, parts, max_tokens, temperature) -> Reply:
    key = conf.get("api_key") or ""
    if not key:
        raise ModelError("no Anthropic API key set")
    content = [{"type": "text", "text": p["text"]} if "text" in p else
               {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                            "data": _b64(p["png"])}} for p in parts]
    data = _post("https://api.anthropic.com/v1/messages",
                 headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
                 payload={"model": model, "system": system, "max_tokens": max_tokens,
                          "temperature": temperature,
                          "messages": [{"role": "user", "content": content}]})
    text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
    u = data.get("usage", {})
    return Reply(text, u.get("input_tokens", 0), u.get("output_tokens", 0), data)


def _openai(conf, model, system, parts, max_tokens, temperature, json_out) -> Reply:
    base = (conf.get("base_url") or "https://api.openai.com/v1").rstrip("/")
    headers = {"Authorization": f"Bearer {conf['api_key']}"} if conf.get("api_key") else {}
    content = [{"type": "text", "text": p["text"]} if "text" in p else
               {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{_b64(p['png'])}"}}
               for p in parts]
    payload = {"model": model, "max_completion_tokens": max_tokens, "temperature": temperature,
               "messages": [{"role": "system", "content": system},
                            {"role": "user", "content": content}]}
    if json_out:
        payload["response_format"] = {"type": "json_object"}
    data = _post(f"{base}/chat/completions", headers=headers, payload=payload)
    choices = data.get("choices") or []
    if not choices:
        raise ModelError(f"no answer: {str(data)[:300]}")
    u = data.get("usage", {})
    return Reply(choices[0]["message"].get("content") or "", u.get("prompt_tokens", 0),
                 u.get("completion_tokens", 0), data)


# Rough token estimates for the cost preview, before any call is made.
IMAGE_TOKENS = 1300


def estimate_tokens(text: str) -> int:
    return max(1, round(len(text) / 3.5))
