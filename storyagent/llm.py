"""LLM access layer: chat completion, moderation, TTS, and JSON extraction.

Design choices that matter for a deployment engineer:
  * The story/judge reasoning uses the *legacy* ``openai.ChatCompletion`` API
    (pinned ``openai<1.0``) so the assignment's fixed model is untouched.
  * Every network call has retries with exponential backoff + a timeout, and
    returns an ``LLMResponse`` carrying tokens/retries/raw so the trace is rich.
  * TTS uses a raw HTTP call to Deepgram's /v1/speak (Aura), keeping it
    independent of the pinned SDK version and easy to disable.
  * ``call_json`` does schema-checked parsing with exactly one repair-retry, so
    "the judge returned bad JSON" is a recoverable, well-typed event.

Other modules import this as ``from . import llm`` and call ``llm.call_model``
so tests can monkeypatch a single seam without real network access.
"""
from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional

from .config import Config, get_api_key
from .errors import ConfigError, LLMError, LLMTimeout, ModerationError, ParseError

logger = logging.getLogger("llm")

# Error class names that should NOT be retried (retrying won't help).
_NON_RETRYABLE = {"AuthenticationError", "InvalidRequestError", "PermissionError"}


@dataclass
class LLMResponse:
    text: str
    tokens: int = 0
    retries: int = 0
    raw: Any = None


def _require_key() -> str:
    key = get_api_key()
    if not key:
        raise ConfigError(
            "OPENAI_API_KEY is not set. Copy .env.example to .env and add your key."
        )
    return key


def _with_retries(fn: Callable[[], Any], cfg: Config, what: str) -> Any:
    """Run ``fn`` with exponential backoff. Classifies the final failure."""
    last_exc: Optional[Exception] = None
    for attempt in range(cfg.max_retries):
        try:
            return fn(), attempt
        except Exception as exc:  # noqa: BLE001 - classify below
            name = type(exc).__name__
            last_exc = exc
            if name in _NON_RETRYABLE:
                logger.error("%s failed (non-retryable %s): %s", what, name, exc)
                raise LLMError(f"{what} failed: {exc}") from exc
            sleep = cfg.backoff_base ** attempt
            logger.warning(
                "%s attempt %d/%d failed (%s): %s - retrying in %.1fs",
                what, attempt + 1, cfg.max_retries, name, exc, sleep,
            )
            if attempt + 1 < cfg.max_retries:
                time.sleep(sleep)
    raise LLMTimeout(f"{what} exhausted {cfg.max_retries} retries: {last_exc}")


def call_model(
    prompt: str,
    cfg: Config,
    *,
    system: Optional[str] = None,
    max_tokens: int = 3000,
    temperature: float = 0.7,
) -> LLMResponse:
    """One chat completion against the fixed story model (legacy API)."""
    import openai  # imported lazily so the module loads without the 0.x SDK

    openai.api_key = _require_key()
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    def _do():
        return openai.ChatCompletion.create(
            model=cfg.model,
            messages=messages,
            stream=False,
            max_tokens=max_tokens,
            temperature=temperature,
            request_timeout=cfg.request_timeout,
        )

    resp, retries = _with_retries(_do, cfg, "chat completion")
    text = resp.choices[0].message["content"]
    tokens = 0
    try:
        tokens = int(resp["usage"]["total_tokens"])
    except Exception:  # noqa: BLE001 - usage is best-effort
        pass
    return LLMResponse(text=text, tokens=tokens, retries=retries, raw=text)


def moderate(text: str, cfg: Config) -> dict:
    """Call the moderation endpoint (separate from the story model)."""
    import openai

    openai.api_key = _require_key()

    def _do():
        return openai.Moderation.create(input=text)

    try:
        resp, _ = _with_retries(_do, cfg, "moderation")
    except (LLMError, LLMTimeout) as exc:
        raise ModerationError(str(exc)) from exc
    result = resp["results"][0]
    return {
        "flagged": bool(result["flagged"]),
        "categories": {k: bool(v) for k, v in result["categories"].items()},
        "scores": {k: float(v) for k, v in result["category_scores"].items()},
    }


def synthesize_speech(text: str, out_path: str, cfg: Config) -> str:
    """Generate narration audio via Deepgram's TTS (Aura) REST endpoint.

    Uses ``cfg.deepgram_speed`` (default 0.75 for children's read-aloud) and
    chunks long narration at scene breaks so nothing is silently truncated.
    """
    import requests

    from .config import get_deepgram_key
    from .narration import chunk_for_tts

    key = get_deepgram_key()
    if not key:
        raise ConfigError(
            "DEEPGRAM_API_KEY is not set. Add it to .env to enable narration."
        )

    chunks = chunk_for_tts(text)
    audio_parts: list[bytes] = []

    for i, chunk in enumerate(chunks):
        def _do(c=chunk):
            r = requests.post(
                "https://api.deepgram.com/v1/speak",
                params={
                    "model": cfg.deepgram_voice,
                    "speed": str(cfg.deepgram_speed),
                },
                headers={
                    "Authorization": f"Token {key}",
                    "Content-Type": "application/json",
                },
                json={"text": c},
                timeout=cfg.request_timeout,
            )
            r.raise_for_status()
            return r.content

        part, _ = _with_retries(_do, cfg, f"deepgram tts chunk {i + 1}/{len(chunks)}")
        audio_parts.append(part)

    with open(out_path, "wb") as fh:
        for part in audio_parts:
            fh.write(part)
    return out_path


# --------------------------------------------------------------------------- #
# Structured-output helpers
# --------------------------------------------------------------------------- #

_JSON_RE = re.compile(r"\{.*\}", re.DOTALL)


def extract_json(text: str) -> dict:
    """Pull the first JSON object out of a model response.

    Tolerates ```json fences and leading/trailing prose. Raises ParseError
    (with the raw text) if nothing parseable is found.
    """
    candidate = text.strip()
    if candidate.startswith("```"):
        candidate = candidate.strip("`")
        candidate = re.sub(r"^json\s*", "", candidate, flags=re.IGNORECASE)
    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        pass
    match = _JSON_RE.search(text)
    if match:
        try:
            return json.loads(match.group(0))
        except json.JSONDecodeError as exc:
            raise ParseError(f"invalid JSON: {exc}", raw=text) from exc
    raise ParseError("no JSON object found in model output", raw=text)


def call_json(
    prompt: str,
    cfg: Config,
    *,
    system: Optional[str] = None,
    required_keys: Iterable[str] = (),
    error_cls: type[ParseError] = ParseError,
    max_tokens: int = 1500,
    temperature: float = 0.0,
) -> tuple[dict, LLMResponse]:
    """Call the model expecting JSON; validate keys; one repair-retry on failure.

    Returns ``(parsed_dict, aggregated_LLMResponse)``. The aggregated response's
    ``tokens``/``retries`` include the repair attempt so the trace stays honest.
    """
    resp = call_model(
        prompt, cfg, system=system, max_tokens=max_tokens, temperature=temperature
    )
    total_tokens = resp.tokens
    total_retries = resp.retries
    try:
        data = extract_json(resp.text)
        _check_keys(data, required_keys, error_cls, resp.text)
        return data, resp
    except ParseError as first_err:
        logger.warning("JSON parse failed, attempting one repair: %s", first_err)
        repair_prompt = (
            "Your previous reply was not valid JSON or was missing required "
            f"fields. Required keys: {list(required_keys)}. Reply with ONLY a "
            "single valid JSON object, no prose, no code fences.\n\n"
            f"Previous reply:\n{resp.text}"
        )
        repair = call_model(
            repair_prompt, cfg, system=system, max_tokens=max_tokens, temperature=0.0
        )
        total_tokens += repair.tokens
        total_retries += repair.retries + 1
        try:
            data = extract_json(repair.text)
            _check_keys(data, required_keys, error_cls, repair.text)
        except ParseError as exc:
            raise error_cls(str(exc), raw=repair.text) from exc
        agg = LLMResponse(
            text=repair.text, tokens=total_tokens, retries=total_retries, raw=repair.text
        )
        return data, agg
    finally:
        resp.tokens = total_tokens
        resp.retries = total_retries


def _check_keys(data: dict, required: Iterable[str], error_cls, raw: str) -> None:
    if not isinstance(data, dict):
        raise error_cls("expected a JSON object", raw=raw)
    missing = [k for k in required if k not in data]
    if missing:
        raise error_cls(f"missing required keys: {missing}", raw=raw)
