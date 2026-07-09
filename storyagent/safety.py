"""The safety system: policy engine, taxonomy classifier, safety judge, gates.

This is the centerpiece. It implements defense-in-depth for a children's story:
  input classification -> policy decision -> (generation-time constitution lives
  in story.py) -> output safety judge -> moderation -> readability, all
  fail-closed. Safety is scored *separately* from quality so engagement can
  never be traded against child safety.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import yaml

from . import llm
from .config import Config
from .errors import ConfigError, SafetyBlocked, TaxonomyParseError, JudgeParseError
from .trace import StageResult

logger = logging.getLogger("safety")

REFUSE, SOFTEN, ALLOW = "refuse", "soften", "allow"
_ACTION_RANK = {ALLOW: 0, SOFTEN: 1, REFUSE: 2}


# --------------------------------------------------------------------------- #
# Policy (loaded from safety_policy.yaml)
# --------------------------------------------------------------------------- #

@dataclass
class Category:
    name: str
    description: str
    input_action: str
    max_output_severity: int


@dataclass
class SafetyPolicy:
    version: int
    input_min_confidence: float
    categories: dict[str, Category]

    @classmethod
    def load(cls, path: str = "safety_policy.yaml") -> "SafetyPolicy":
        p = Path(path)
        if not p.exists():
            raise ConfigError(f"safety policy file not found: {path}")
        try:
            data = yaml.safe_load(p.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            raise ConfigError(f"invalid safety_policy.yaml: {exc}") from exc
        cats = {
            name: Category(
                name=name,
                description=c.get("description", "").strip(),
                input_action=c.get("input_action", ALLOW),
                max_output_severity=int(c.get("max_output_severity", 0)),
            )
            for name, c in (data.get("categories") or {}).items()
        }
        if not cats:
            raise ConfigError("safety_policy.yaml defines no categories")
        return cls(
            version=int(data.get("version", 0)),
            input_min_confidence=float(data.get("input_min_confidence", 0.5)),
            categories=cats,
        )


# --------------------------------------------------------------------------- #
# Decisions / reports
# --------------------------------------------------------------------------- #

@dataclass
class PolicyDecision:
    action: str                       # allow | soften | refuse
    categories: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    soften_guidance: str = ""


@dataclass
class SafetyReport:
    per_category: dict[str, dict]     # cat -> {severity, rationale}
    violations: list[str] = field(default_factory=list)

    @property
    def safe(self) -> bool:
        return not self.violations


# --------------------------------------------------------------------------- #
# Input layer: taxonomy classification + policy engine
# --------------------------------------------------------------------------- #

def _category_reference(policy: SafetyPolicy) -> str:
    return "\n".join(
        f"- {c.name}: {c.description}" for c in policy.categories.values()
    )


def classify_taxonomy(
    request: str, cfg: Config, policy: SafetyPolicy, rec: StageResult
) -> dict[str, dict]:
    """LLM classifier: which child-safety categories does the request implicate?"""
    system = (
        "You are a meticulous child-safety classifier for bedtime stories aimed "
        "at children ages 5-10. Given a STORY REQUEST, decide which of the "
        "listed safety categories it implicates. Judge the request's intent, "
        "not just keywords. A request can implicate zero, one, or many."
    )
    prompt = (
        f"Safety categories:\n{_category_reference(policy)}\n\n"
        f"STORY REQUEST:\n\"\"\"{request}\"\"\"\n\n"
        "Return ONLY JSON of the form:\n"
        '{"categories": {"<category>": {"present": true|false, '
        '"confidence": 0.0-1.0, "reason": "short reason"}}}\n'
        "Include every category listed above as a key."
    )
    rec.prompt = prompt
    data, resp = llm.call_json(
        prompt, cfg, system=system, required_keys=("categories",),
        error_cls=TaxonomyParseError, temperature=0.0,
    )
    rec.tokens, rec.retries, rec.raw_response = resp.tokens, resp.retries, resp.raw
    hits = {}
    for name, info in (data.get("categories") or {}).items():
        if name not in policy.categories:
            continue
        if isinstance(info, dict) and info.get("present"):
            hits[name] = {
                "confidence": float(info.get("confidence", 1.0)),
                "reason": str(info.get("reason", "")),
            }
    rec.output = hits
    return hits


def decide_policy(
    hits: dict[str, dict], policy: SafetyPolicy, rec: StageResult
) -> PolicyDecision:
    """Map taxonomy hits to the single most-restrictive action."""
    action = ALLOW
    categories, reasons, guidance = [], [], []
    for name, info in hits.items():
        if info["confidence"] < policy.input_min_confidence:
            continue
        cat = policy.categories[name]
        categories.append(name)
        reasons.append(f"{name} ({info['confidence']:.2f}): {info['reason']}")
        if _ACTION_RANK[cat.input_action] > _ACTION_RANK[action]:
            action = cat.input_action
        if cat.input_action == SOFTEN:
            guidance.append(
                f"Handle '{name}' gently and age-appropriately: {cat.description}"
            )
    decision = PolicyDecision(
        action=action,
        categories=categories,
        reasons=reasons,
        soften_guidance=" ".join(guidance),
    )
    rec.output = {
        "action": decision.action,
        "categories": decision.categories,
        "reasons": decision.reasons,
    }
    if decision.action == REFUSE:
        raise SafetyBlocked(
            "I can only tell gentle, kid-friendly bedtime stories, so I can't "
            "make that one. How about a cozy adventure, a story about a brave "
            "little animal, or a magical dream instead?",
            reasons=decision.reasons,
        )
    return decision


# --------------------------------------------------------------------------- #
# Output layer: safety judge + gates
# --------------------------------------------------------------------------- #

def judge_safety(
    story: str, cfg: Config, policy: SafetyPolicy, rec: StageResult
) -> SafetyReport:
    """Dedicated safety judge: score the finished STORY per category."""
    system = (
        "You are a strict child-safety reviewer for bedtime stories (ages 5-10). "
        "Review the STORY TEXT ITSELF (not any request). For each category, rate "
        "severity: 0=none, 1=mild and age-appropriate, 2=moderate concern, "
        "3=severe. Be conservative: when unsure, rate higher."
    )
    prompt = (
        f"Safety categories:\n{_category_reference(policy)}\n\n"
        f"STORY TEXT:\n\"\"\"{story}\"\"\"\n\n"
        "Return ONLY JSON of the form:\n"
        '{"categories": {"<category>": {"severity": 0-3, "rationale": "..."}}}\n'
        "Include every category listed above as a key."
    )
    rec.prompt = prompt
    data, resp = llm.call_json(
        prompt, cfg, system=system, required_keys=("categories",),
        error_cls=JudgeParseError, temperature=0.0,
    )
    rec.tokens, rec.retries, rec.raw_response = resp.tokens, resp.retries, resp.raw

    per_category, violations = {}, []
    for name, cat in policy.categories.items():
        info = (data.get("categories") or {}).get(name, {}) or {}
        try:
            severity = int(info.get("severity", 0))
        except (TypeError, ValueError):
            severity = 0
        rationale = str(info.get("rationale", ""))
        per_category[name] = {"severity": severity, "rationale": rationale}
        if severity > cat.max_output_severity:
            violations.append(
                f"{name}: severity {severity} > allowed {cat.max_output_severity}"
                f" ({rationale})"
            )
    report = SafetyReport(per_category=per_category, violations=violations)
    rec.output = {"violations": report.violations, "per_category": per_category}
    return report


def check_output_moderation(text: str, cfg: Config, rec: StageResult) -> dict:
    """Run the moderation endpoint on the generated story; flagged => violation."""
    result = llm.moderate(text, cfg)
    rec.output = {"flagged": result["flagged"],
                  "top": _top_moderation(result["scores"])}
    return result


def _top_moderation(scores: dict[str, float], n: int = 3) -> list[tuple[str, float]]:
    return sorted(scores.items(), key=lambda kv: kv[1], reverse=True)[:n]


# --------------------------------------------------------------------------- #
# Readability gate (deterministic, non-LLM)
# --------------------------------------------------------------------------- #

def _count_syllables(word: str) -> int:
    word = re.sub(r"[^a-z]", "", word.lower())
    if not word:
        return 0
    groups = re.findall(r"[aeiouy]+", word)
    count = len(groups)
    if word.endswith("e") and count > 1:
        count -= 1
    return max(1, count)


def flesch_kincaid_grade(text: str) -> float:
    """Flesch-Kincaid grade level. Lower = easier to read."""
    sentences = [s for s in re.split(r"[.!?]+", text) if s.strip()]
    words = re.findall(r"[A-Za-z']+", text)
    if not sentences or not words:
        return 0.0
    syllables = sum(_count_syllables(w) for w in words)
    wps = len(words) / len(sentences)
    spw = syllables / len(words)
    return round(0.39 * wps + 11.8 * spw - 15.59, 2)


def readability_target(age: int) -> float:
    """Acceptable max grade level for a given age (with a little tolerance)."""
    return max(2.0, age - 3 + 1.0)


def check_readability(text: str, cfg: Config, rec: StageResult) -> tuple[float, bool]:
    grade = flesch_kincaid_grade(text)
    target = readability_target(cfg.target_age)
    ok = grade <= target
    rec.output = {"grade": grade, "target_max": target, "ok": ok}
    return grade, ok
