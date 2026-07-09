"""The quality judge (kept strictly separate from the safety judge).

Scores a story on craft dimensions and, for best-of-N, selects the strongest
candidate. Never makes a safety call - that is the safety judge's sole job, so
engagement can never be traded against child safety.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from . import llm
from .config import Config
from .errors import JudgeParseError
from .trace import StageResult

logger = logging.getLogger("quality")

DIMENSIONS = ("arc", "engagement", "language_simplicity", "age_fit")


@dataclass
class QualityVerdict:
    scores: dict[str, int]
    feedback: str
    index: int = 0  # which candidate this verdict is for

    @property
    def average(self) -> float:
        return sum(self.scores.values()) / max(1, len(self.scores))

    def passes(self, minimum: int) -> bool:
        return all(v >= minimum for v in self.scores.values())


def _judge_one(story: str, cfg: Config) -> tuple[QualityVerdict, llm.LLMResponse]:
    system = (
        "You are an expert judge of children's bedtime stories (ages 5-10). "
        "Score ONLY craft quality (not safety). Use a 1-5 scale where 5 is "
        "excellent. Dimensions:\n"
        "- arc: clear setup -> gentle problem -> resolution -> calming ending\n"
        "- engagement: imaginative, warm, fun, holds a child's attention\n"
        "- language_simplicity: vocabulary and sentence length fit ages 5-10\n"
        "- age_fit: tone and content feel right for a young child at bedtime"
    )
    prompt = (
        f"STORY:\n\"\"\"{story}\"\"\"\n\n"
        "Return ONLY JSON:\n"
        '{"scores": {"arc": 1-5, "engagement": 1-5, '
        '"language_simplicity": 1-5, "age_fit": 1-5}, '
        '"feedback": "specific, actionable suggestions to improve"}'
    )
    data, resp = llm.call_json(
        prompt, cfg, system=system, required_keys=("scores",),
        error_cls=JudgeParseError, temperature=0.0,
    )
    raw_scores = data.get("scores", {}) or {}
    scores = {}
    for dim in DIMENSIONS:
        try:
            scores[dim] = max(1, min(5, int(raw_scores.get(dim, 3))))
        except (TypeError, ValueError):
            scores[dim] = 3
    verdict = QualityVerdict(scores=scores, feedback=str(data.get("feedback", "")))
    return verdict, resp


def judge_and_select(
    candidates: list[str], cfg: Config, rec: StageResult
) -> tuple[int, QualityVerdict]:
    """Score every candidate; return the index + verdict of the best one."""
    best_idx, best_verdict = 0, None
    tokens = retries = 0
    all_scores = []
    for i, story in enumerate(candidates):
        verdict, resp = _judge_one(story, cfg)
        verdict.index = i
        tokens += resp.tokens
        retries += resp.retries
        all_scores.append({"index": i, "scores": verdict.scores,
                           "avg": round(verdict.average, 2)})
        if best_verdict is None or verdict.average > best_verdict.average:
            best_idx, best_verdict = i, verdict
    rec.tokens, rec.retries = tokens, retries
    rec.output = {"selected": best_idx, "candidates": all_scores,
                  "feedback": best_verdict.feedback}
    logger.debug("selected candidate %d (avg=%.2f)", best_idx, best_verdict.average)
    return best_idx, best_verdict
