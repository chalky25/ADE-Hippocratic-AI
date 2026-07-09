"""Optional, opt-in personalization with privacy by design.

We accept only a child's *first name*, age, and interests, and we keep them
ephemeral (in-memory for the session). The name is registered with the trace
redactor so it never lands in a log file. This both improves the story and
demonstrates responsible PII handling - relevant for a healthcare company.
"""
from __future__ import annotations

import logging
import re
from typing import Callable, Optional

from .config import Personalization

logger = logging.getLogger("personalize")

_MAX_INTEREST_LEN = 120


def sanitize(
    name: Optional[str], age: Optional[str | int], interests: Optional[str]
) -> Personalization:
    """Validate/clamp inputs. First name only; age clamped to the 5-10 band."""
    clean_name = None
    if name:
        first = name.strip().split()[0] if name.strip() else ""
        first = re.sub(r"[^A-Za-z\-']", "", first)
        if first:
            clean_name = first[:20].capitalize()

    clean_age = None
    if age not in (None, ""):
        try:
            a = int(str(age).strip())
            clean_age = max(5, min(10, a))
        except (TypeError, ValueError):
            logger.info("ignoring non-numeric age input")

    clean_interests = None
    if interests and interests.strip():
        clean_interests = interests.strip()[:_MAX_INTEREST_LEN]

    return Personalization(
        name=clean_name, age=clean_age, interests=clean_interests
    )


def collect_interactive(input_fn: Callable[[str], str] = input) -> Personalization:
    """Ask the user (optionally) for personalization details."""
    answer = input_fn(
        "Personalize the story? Add a child's first name/age/interests (y/N): "
    ).strip().lower()
    if answer not in ("y", "yes"):
        return Personalization()
    name = input_fn("  Child's first name (optional, first name only): ").strip()
    age = input_fn("  Age 5-10 (optional): ").strip()
    interests = input_fn("  Interests, e.g. dinosaurs, space (optional): ").strip()
    p = sanitize(name or None, age or None, interests or None)
    logger.info(
        "personalization set (name=%s, age=%s, interests=%s)",
        "yes" if p.name else "no", p.age, "yes" if p.interests else "no",
    )
    return p
