"""The one LLM call: fact sheet in, three drafts out. The provider is switchable.

LLM_PROVIDER picks the model family (default: gemma, unless only ANTHROPIC_API_KEY is set):

  gemma   Google's open Gemma model. GEMMA_API_KEY decides the route:
            AIza...  -> Google AI Studio / Gemini API   (model: gemma-4-26b-a4b-it)
            hf_...   -> Hugging Face Inference router     (model: google/gemma-3-27b-it)
          GEMMA_BASE_URL (optional) points at any OpenAI-compatible server instead, e.g. Ollama.
          GEMMA_MODEL overrides the model name.
  claude  Anthropic Claude via the official SDK, with structured output (ANTHROPIC_API_KEY).

Whatever the provider, the drafts go through the same guardrails afterwards, so a weaker model
can only cause more retries and template fallbacks, never an unchecked reply.
"""
from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Optional

from ..models import AgentDrafts
from . import prompts

MAX_TOKENS = 8000
GOOGLE_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
HF_URL = "https://router.huggingface.co/v1/chat/completions"


class LLMError(Exception):
    pass


def _load_env() -> None:
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        pass


def provider() -> str:
    _load_env()
    p = (os.getenv("LLM_PROVIDER") or "").strip().lower()
    if p in ("gemma", "claude"):
        return p
    if os.getenv("GEMMA_API_KEY") or os.getenv("GEMMA_BASE_URL"):
        return "gemma"
    return "claude" if (os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN")) else "gemma"


def _gemma_route() -> str:
    if os.getenv("GEMMA_BASE_URL"):
        return "openai"
    key = os.getenv("GEMMA_API_KEY", "")
    return "hf" if key.startswith("hf_") else "google"


def name() -> str:
    return "Gemma" if provider() == "gemma" else "Claude"


def model_name() -> str:
    if provider() == "claude":
        return os.getenv("WISMO_MODEL", "claude-opus-5-5")
    route = _gemma_route()
    return os.getenv("GEMMA_MODEL") or ("google/gemma-3-27b-it" if route == "hf" else "gemma-4-26b-a4b-it")


def available() -> bool:
    """True when credentials for the selected provider are configured."""
    if provider() == "gemma":
        return bool(os.getenv("GEMMA_API_KEY") or os.getenv("GEMMA_BASE_URL"))
    return bool(os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN"))


def _history(history) -> list[tuple[str, str]]:
    turns = [("user" if r == "user" else "assistant", t) for r, t in (history or [])[-6:]]
    while turns and turns[0][0] != "user":
        turns = turns[1:]
    return turns


# ---------------------------------------------------------------- Claude
def _claude(user_block, history, previous, feedback, client, budget=None):
    import anthropic

    client = client or anthropic.Anthropic(max_retries=0)
    messages = [{"role": r, "content": t} for r, t in history]
    messages.append({"role": "user", "content": user_block})
    if previous is not None and feedback:
        messages.append({"role": "assistant", "content": previous})
        messages.append({"role": "user", "content": feedback})
    try:
        resp = client.beta.messages.parse(
            model=os.getenv("WISMO_MODEL", "claude-opus-5-5"),
            max_tokens=MAX_TOKENS,
            system=prompts.SYSTEM_PROMPT,
            messages=messages,
            output_format=AgentDrafts,
            output_config={"effort": os.getenv("WISMO_EFFORT", "low")},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            **({"timeout": budget} if budget else {}),
        )
    except anthropic.AuthenticationError as e:
        raise LLMError(f"authentication failed: {e}") from e
    except anthropic.RateLimitError as e:
        raise LLMError(f"rate limited: {e}") from e
    except anthropic.APIStatusError as e:
        raise LLMError(f"API error {e.status_code}: {e}") from e
    except anthropic.APIConnectionError as e:
        raise LLMError(f"connection error: {e}") from e
    if resp.stop_reason == "refusal":
        raise LLMError("the model declined this request")
    if resp.stop_reason == "max_tokens":
        raise LLMError("the reply was cut off (max_tokens)")
    out = resp.parsed_output
    if out is None:
        raise LLMError("no structured output returned")
    return out, resp.content


# ---------------------------------------------------------------- Gemma
def _gemma(user_block, history, previous, feedback, budget=None):
    # Gemma has no separate system role on these APIs, so the instructions lead the first user turn.
    turns = list(history)
    first = f"{prompts.SYSTEM_PROMPT}\n\n{prompts.JSON_OUTPUT_INSTRUCTIONS}\n\n{user_block}"
    turns.append(("user", first if not history else f"{prompts.JSON_OUTPUT_INSTRUCTIONS}\n\n{user_block}"))
    if history:
        turns[0] = ("user", f"{prompts.SYSTEM_PROMPT}\n\n{turns[0][1]}")
    if previous is not None and feedback:
        turns.append(("assistant", previous))
        turns.append(("user", feedback + "\n\nReply with only the JSON object."))

    start = time.monotonic()
    text = _gemma_call(turns, budget)
    try:
        return parse_drafts(text), text
    except ValueError as e:
        turns += [("assistant", text), ("user", f"That was not valid JSON in the required shape ({e}). "
                                                "Reply with only the JSON object, nothing else.")]
        text = _gemma_call(turns, None if budget is None else budget - (time.monotonic() - start))
        try:
            return parse_drafts(text), text
        except ValueError as e2:
            raise LLMError(f"Gemma did not return valid JSON: {e2}") from e2


class _Busy(LLMError):
    """The model is overloaded or rate limited (429/500/503): worth retrying or switching model."""


def _gemma_call(turns: list[tuple[str, str]], budget: Optional[float] = None) -> str:
    """Call Gemma. Google's free Gemma endpoints return random "busy" (503) errors under load,
    so on a busy error we retry quickly, alternating between the main and the backup model."""
    import time

    # Measured on the free tier: "busy" answers come back in 1-2 s, real answers in about 12 s.
    # So retry the fast model quickly, and stop once the time budget is spent.
    main = model_name()
    backup = os.getenv("GEMMA_FALLBACK_MODEL", "")
    budget = budget if budget is not None else float(os.getenv("LLM_TIME_BUDGET", "30"))
    delays = (0, 0.5, 1.0, 1.5, 2.0, 2.5)
    plan = [(backup if backup and i % 2 else main, d) for i, d in enumerate(delays)]
    start, last = time.monotonic(), None
    for model, delay in plan:
        remaining = budget - (time.monotonic() - start)
        if remaining < 3:
            break
        if delay:
            time.sleep(min(delay, remaining))
            remaining = budget - (time.monotonic() - start)
            if remaining < 3:
                break
        try:
            return _gemma_once(turns, model, timeout=min(25.0, remaining))
        except _Busy as e:
            last = e
    raise LLMError(f"Gemma is busy right now: {last}")


def _gemma_once(turns: list[tuple[str, str]], model: str, timeout: float = 25.0) -> str:
    import httpx

    route, key = _gemma_route(), os.getenv("GEMMA_API_KEY", "")
    try:
        if route == "google":
            gen = {"temperature": 0.2, "maxOutputTokens": 4000}
            thinking = os.getenv("GEMMA_THINKING", "minimal")   # Gemma 4 reasons at length unless told not to
            if thinking:
                gen["thinkingConfig"] = {"thinkingLevel": thinking}
            body = {"contents": [{"role": "model" if r == "assistant" else "user", "parts": [{"text": t}]} for r, t in turns],
                    "generationConfig": gen}
            r = httpx.post(GOOGLE_URL.format(model=model), json=body, headers={"x-goog-api-key": key}, timeout=timeout)
            if r.status_code == 400 and "thinking" in r.text.lower() and thinking:
                gen.pop("thinkingConfig")      # a model that doesn't support the setting: ask again without it
                r = httpx.post(GOOGLE_URL.format(model=model), json=body, headers={"x-goog-api-key": key}, timeout=timeout)
            _raise_for(r)
            parts = r.json()["candidates"][0]["content"].get("parts", [])
            return "".join(p.get("text", "") for p in parts if not p.get("thought"))
        url = HF_URL if route == "hf" else os.getenv("GEMMA_BASE_URL").rstrip("/") + "/chat/completions"
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        body = {"model": model, "messages": [{"role": r, "content": t} for r, t in turns],
                "temperature": 0.2, "max_tokens": MAX_TOKENS}
        r = httpx.post(url, json=body, headers=headers, timeout=timeout)
        _raise_for(r)
        return r.json()["choices"][0]["message"]["content"] or ""
    except httpx.TimeoutException as e:
        raise _Busy(f"timed out: {e}") from e
    except httpx.HTTPError as e:
        raise LLMError(f"connection error: {e}") from e
    except (KeyError, IndexError, TypeError) as e:
        raise LLMError(f"unexpected response shape: {e}") from e


def _raise_for(r) -> None:
    if r.status_code in (401, 403):
        raise LLMError(f"authentication failed ({r.status_code}): {r.text[:200]}")
    if r.status_code in (429, 500, 502, 503, 504):
        raise _Busy(f"model busy ({r.status_code}): {r.text[:160]}")
    if r.status_code >= 400:
        raise LLMError(f"API error {r.status_code}: {r.text[:300]}")


def parse_drafts(text: str) -> AgentDrafts:
    """Pull the JSON object out of a model reply (tolerating code fences and stray text) and validate it."""
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip(), flags=re.I)
    start, end = t.find("{"), t.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object found")
    try:
        obj = json.loads(t[start:end + 1])
    except json.JSONDecodeError as e:
        raise ValueError(f"invalid JSON: {e.msg}") from e
    if not isinstance(obj, dict):
        raise ValueError("top level is not an object")
    for aud in ("consumer", "seller", "partner"):
        draft = obj.get(aud) or {"sentences": []}
        if isinstance(draft, list):
            draft = {"sentences": draft}
        for s in draft.get("sentences", []):
            if isinstance(s, dict) and isinstance(s.get("fact_ids"), str):
                s["fact_ids"] = [x for x in re.split(r"[,\s]+", s["fact_ids"]) if x]
        obj[aud] = draft
    try:
        return AgentDrafts.model_validate(obj)
    except Exception as e:  # pydantic ValidationError
        raise ValueError(f"wrong shape: {str(e).splitlines()[0]}") from e
