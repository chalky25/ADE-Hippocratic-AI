"""Typed error taxonomy.

Every failure in the pipeline is one of these types, so a failure is never a
bare traceback: the orchestrator can name the stage and the cause, and the
audit trace records ``error_type`` for fast triage.
"""
from __future__ import annotations


class AppError(Exception):
    """Base class for every error this application raises on purpose."""


class ConfigError(AppError):
    """Missing/invalid configuration (e.g. no API key, bad policy file)."""


class LLMTimeout(AppError):
    """The model call exhausted its retries/timeout budget."""


class LLMError(AppError):
    """The model call failed for a non-timeout reason (API/network/etc.)."""


class ParseError(AppError):
    """A model was asked for structured JSON and did not return valid JSON.

    Carries the offending raw text so it shows up in logs and the trace.
    """

    def __init__(self, message: str, raw: str | None = None):
        super().__init__(message)
        self.raw = raw


class TaxonomyParseError(ParseError):
    """The safety taxonomy classifier returned unparseable output."""


class JudgeParseError(ParseError):
    """A judge (quality or safety) returned unparseable output."""


class GenerationError(AppError):
    """The storyteller failed to produce a usable draft."""


class ModerationError(AppError):
    """The moderation endpoint failed (treated as fatal -> fail closed)."""


class SafetyBlocked(AppError):
    """Control-flow signal: content was refused/blocked by a safety layer.

    Not a bug - a deliberate, expected outcome. Carries a kid-friendly message
    and the machine-readable reasons for the audit trail.
    """

    def __init__(self, user_message: str, reasons: list[str] | None = None):
        super().__init__(user_message)
        self.user_message = user_message
        self.reasons = reasons or []
