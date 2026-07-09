"""Runtime configuration + PII redaction.

Everything tunable lives here so behavior can change without touching logic:
stage toggles (for bisection), best-of-N width, iteration caps, thresholds, and
the fixed model name. The API key is loaded from a git-ignored ``.env``.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field, replace
from typing import Optional

try:  # optional dependency; degrade gracefully if missing
    from dotenv import load_dotenv

    load_dotenv()
except Exception:  # noqa: BLE001
    pass

# The assignment forbids changing the story model - keep it fixed everywhere.
STORY_MODEL = "gpt-3.5-turbo"


@dataclass
class Personalization:
    """Opt-in child details. Treated as PII: ephemeral + redacted from traces."""

    name: Optional[str] = None
    age: Optional[int] = None
    interests: Optional[str] = None

    def redaction_terms(self) -> list[str]:
        terms = []
        if self.name:
            terms.append(self.name)
        return terms


@dataclass
class Config:
    # Model / endpoints
    model: str = STORY_MODEL
    # TTS via Deepgram Aura (independent of the OpenAI story model).
    deepgram_voice: str = "aura-2-thalia-en"  # warm, clear; good for read-aloud
    deepgram_speed: float = 0.75  # slower pace for ages 5-10 (range 0.7-1.5)

    # Reliability
    request_timeout: float = 30.0
    max_retries: int = 3
    backoff_base: float = 1.5

    # Story quality engine
    best_of_n: int = 2
    max_quality_iters: int = 2
    quality_min_score: int = 4  # each rubric dimension must be >= this (1-5)

    # Safety
    max_safety_repairs: int = 2
    target_age: int = 7  # tunes readability + vocabulary (5-10)

    # Stage toggles (for bisection / --no-* flags)
    enable_input_moderation: bool = True
    enable_taxonomy: bool = True
    enable_self_critique: bool = True
    enable_best_of_n: bool = True
    enable_quality_judge: bool = True
    enable_safety_judge: bool = True
    enable_output_moderation: bool = True
    enable_readability: bool = True
    # TTS is post-approval only (main.py calls narrate_story); not in pipeline.
    enable_tts: bool = False

    # Observability + delivered artifacts
    trace_dir: str = "traces"
    output_dir: str = "output"
    debug: bool = False

    personalization: Personalization = field(default_factory=Personalization)

    def with_overrides(self, **kwargs) -> "Config":
        return replace(self, **kwargs)

    def redactor(self):
        """Return a function that scrubs child PII from any text we persist."""
        terms = [t for t in self.personalization.redaction_terms() if t]
        patterns = [re.compile(re.escape(t), re.IGNORECASE) for t in terms]

        def _redact(text: str) -> str:
            if not isinstance(text, str):
                return text
            for pat in patterns:
                text = pat.sub("[CHILD_NAME]", text)
            return text

        return _redact


def get_api_key() -> Optional[str]:
    """Read the OpenAI key from the environment (loaded from .env)."""
    key = os.getenv("OPENAI_API_KEY")
    return key.strip() if key else None


def get_deepgram_key() -> Optional[str]:
    """Read the Deepgram key (used for TTS) from the environment."""
    key = os.getenv("DEEPGRAM_API_KEY")
    return key.strip() if key else None
