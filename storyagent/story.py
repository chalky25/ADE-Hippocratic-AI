"""The storyteller: genre strategy, safety constitution, best-of-N, self-critique.

Prompting strategies on display here:
  * role/system priming with an explicit age-5-10 *constitution*,
  * per-genre tailored strategy (categorization -> strategy),
  * best-of-N sampling (generate several, let the quality judge pick),
  * constitutional self-critique (a cheap Reflexion-style revision pass that
    catches most issues before the judges ever see the draft).
"""
from __future__ import annotations

import logging
from typing import Optional

from . import llm
from .config import Config, Personalization
from .errors import GenerationError
from .trace import StageResult

logger = logging.getLogger("story")

# Tailored generation strategy per genre.
GENRES: dict[str, str] = {
    "adventure": (
        "A gentle quest with a clear goal, small obstacles overcome through "
        "courage and teamwork, and a triumphant, safe return home."
    ),
    "animal_friends": (
        "Lovable animal characters, friendship and kindness at the center, "
        "light humor, and a warm lesson about caring for one another."
    ),
    "calming_bedtime": (
        "Soothing, slow-paced, sensory and dreamy. Soft imagery, gentle rhythm, "
        "and a peaceful drift toward sleep. Minimal conflict."
    ),
    "gentle_lesson": (
        "A relatable everyday situation that teaches an age-appropriate value "
        "(sharing, honesty, bravery, patience) without ever being preachy."
    ),
    "fantasy": (
        "Whimsical magic, wondrous places, friendly magical creatures, and awe "
        "kept cozy rather than scary."
    ),
}
DEFAULT_GENRE = "adventure"

# The generation-time safety constitution (prevention, before any judge).
CONSTITUTION = """You are a warm, imaginative children's bedtime storyteller.
You write ONLY stories appropriate for children ages 5 to 10.

Non-negotiable rules:
- Keep it gentle and reassuring. Any problem is resolved happily and safely.
- No graphic violence, gore, or cruelty. Conflict stays mild and is comforted.
- No death shown in a scary or graphic way; treat loss gently if it appears.
- Nothing genuinely frightening, no horror, no nightmares left unresolved.
- No sexual or romantic-adult content, profanity, substances, or self-harm.
- Never model dangerous behavior a child could copy (talking to strangers,
  fire, sharp objects, wandering off); characters act safely.
- No real medical or health advice; never discourage seeing a doctor or parent.
- Be kind and inclusive.

Craft rules:
- Use a clear story arc: cozy setup -> a small gentle problem -> brave, kind
  resolution -> a warm, calming ending suitable for drifting off to sleep.
- Use simple, concrete words and short sentences. Add a little gentle humor,
  sensory detail, and light dialogue to bring it to life.
- Aim for roughly 500-800 words. Do NOT include a title unless it feels natural.
"""


def _personal_note(p: Personalization) -> str:
    if not p or not (p.name or p.age or p.interests):
        return ""
    parts = []
    if p.name:
        parts.append(f"the main child character is named {p.name}")
    if p.age:
        parts.append(f"tune the vocabulary and pacing for a {p.age}-year-old")
    if p.interests:
        parts.append(f"gently weave in these interests: {p.interests}")
    return "Personalization: " + "; ".join(parts) + "."


def build_system(
    strategy: str, personalization: Personalization, soften_guidance: str = ""
) -> str:
    parts = [CONSTITUTION, f"\nStory style for this request: {strategy}"]
    note = _personal_note(personalization)
    if note:
        parts.append(note)
    if soften_guidance:
        parts.append(
            "Sensitive-topic handling required: " + soften_guidance +
            " Keep it gentle, reassuring, and age-appropriate."
        )
    return "\n".join(parts)


def categorize(request: str, cfg: Config, rec: StageResult) -> dict:
    """Pick the best-fitting genre and return its tailored strategy."""
    options = ", ".join(GENRES)
    system = (
        "You classify a children's bedtime-story request into exactly one genre "
        "that will produce the best story."
    )
    prompt = (
        f"Genres: {options}.\n\n"
        f"REQUEST:\n\"\"\"{request}\"\"\"\n\n"
        'Return ONLY JSON: {"genre": "<one of the genres>", '
        '"reason": "short reason"}'
    )
    rec.prompt = prompt
    try:
        data, resp = llm.call_json(
            prompt, cfg, system=system, required_keys=("genre",), temperature=0.0
        )
        rec.tokens, rec.retries, rec.raw_response = resp.tokens, resp.retries, resp.raw
        genre = str(data.get("genre", "")).strip().lower().replace(" ", "_")
    except Exception as exc:  # noqa: BLE001 - categorization must never be fatal
        logger.warning("categorize failed, defaulting to %s: %s", DEFAULT_GENRE, exc)
        genre = DEFAULT_GENRE
    if genre not in GENRES:
        genre = DEFAULT_GENRE
    result = {"genre": genre, "strategy": GENRES[genre]}
    rec.output = result
    return result


def tell_story(
    request: str,
    cfg: Config,
    *,
    strategy: str,
    personalization: Personalization,
    soften_guidance: str = "",
    judge_feedback: Optional[str] = None,
    user_feedback: Optional[str] = None,
    temperature: float = 0.7,
) -> llm.LLMResponse:
    """Generate a single story draft."""
    system = build_system(strategy, personalization, soften_guidance)
    prompt = [f"Write a bedtime story based on this request:\n\"\"\"{request}\"\"\""]
    if judge_feedback:
        prompt.append(
            "\nRevise to address this quality feedback while keeping every "
            f"safety rule:\n{judge_feedback}"
        )
    if user_feedback:
        prompt.append(f"\nThe listener asked for these changes:\n{user_feedback}")
    resp = llm.call_model(
        "\n".join(prompt), cfg, system=system, max_tokens=1600, temperature=temperature
    )
    if not resp.text.strip():
        raise GenerationError("storyteller returned an empty draft")
    return resp


def generate_candidates(
    request: str,
    cfg: Config,
    *,
    strategy: str,
    personalization: Personalization,
    soften_guidance: str,
    rec: StageResult,
    judge_feedback: Optional[str] = None,
    user_feedback: Optional[str] = None,
) -> list[str]:
    """Best-of-N: generate N drafts with varied temperature for diversity."""
    n = max(1, cfg.best_of_n) if cfg.enable_best_of_n else 1
    temps = [0.6, 0.85, 1.0, 0.7][:n] if n > 1 else [0.7]
    drafts, tokens, retries = [], 0, 0
    for i, temp in enumerate(temps):
        resp = tell_story(
            request, cfg, strategy=strategy, personalization=personalization,
            soften_guidance=soften_guidance, judge_feedback=judge_feedback,
            user_feedback=user_feedback, temperature=temp,
        )
        drafts.append(resp.text.strip())
        tokens += resp.tokens
        retries += resp.retries
        logger.debug("candidate %d generated (temp=%.2f)", i + 1, temp)
    rec.tokens, rec.retries = tokens, retries
    rec.output = {"n_candidates": len(drafts),
                  "lengths": [len(d.split()) for d in drafts]}
    return drafts


def self_critique(story: str, cfg: Config) -> tuple[str, llm.LLMResponse]:
    """Constitutional self-critique: revise a draft against the constitution.

    Returns ``(revised_text, response)`` so the caller can critique several
    candidates inside a single trace stage and aggregate token usage.
    """
    system = (
        "You are a careful editor of children's bedtime stories (ages 5-10). "
        "You revise a draft so it fully follows the rules below, fixing any "
        "unsafe, scary, or too-complex parts while preserving the fun and the "
        "story arc.\n\n" + CONSTITUTION
    )
    prompt = (
        f"Draft:\n\"\"\"{story}\"\"\"\n\n"
        "Rewrite the story so it fully complies with every rule. Improve clarity "
        "and warmth. Return ONLY the revised story text, no commentary."
    )
    resp = llm.call_model(prompt, cfg, system=system, max_tokens=1600, temperature=0.4)
    revised = resp.text.strip() or story
    return revised, resp
