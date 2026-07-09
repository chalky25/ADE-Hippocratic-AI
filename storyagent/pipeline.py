"""Orchestrator: wires every stage into the fail-closed pipeline.

Flow (each step is a trace stage, each is individually toggleable):

  input_moderation -> taxonomy -> policy -> categorize
    -> [ generate (best-of-N) -> self_critique -> quality_judge ]  (refine loop)
    -> [ safety_judge -> output_moderation -> readability ]        (repair loop)
    -> save script

Narration (Deepgram TTS) is a separate post-approval step via ``narrate_story()``.
Safety stages fail closed. No story text is returned until it passes safety gates.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Optional

from . import quality, safety, story
from . import llm
from .config import Config
from .errors import SafetyBlocked
from .narration import StoryBundle, format_for_narration, save_story_bundle
from .safety import SafetyPolicy, PolicyDecision, ALLOW
from .trace import RunTrace, mark_skipped, stage

logger = logging.getLogger("pipeline")


@dataclass
class StoryResult:
    delivered: bool
    story: Optional[str] = None
    genre: Optional[str] = None
    quality_scores: Optional[dict] = None
    quality_feedback: str = ""
    safety_per_category: Optional[dict] = None
    readability: Optional[dict] = None
    script_path: Optional[str] = None
    audio_path: Optional[str] = None
    output_dir: Optional[str] = None
    refusal_message: Optional[str] = None
    refusal_reasons: list[str] = field(default_factory=list)


def generate_story(
    request: str,
    cfg: Config,
    policy: SafetyPolicy,
    trace: RunTrace,
    *,
    user_feedback: Optional[str] = None,
    output_key: Optional[str] = None,
    output_prefix: str = "story",
) -> StoryResult:
    """Run the full pipeline (no TTS). Raises nothing for refusals."""
    try:
        return _run(
            request, cfg, policy, trace, user_feedback,
            output_key=output_key or trace.run_id,
            output_prefix=output_prefix,
        )
    except SafetyBlocked as blocked:
        return StoryResult(
            delivered=False,
            refusal_message=blocked.user_message,
            refusal_reasons=blocked.reasons,
        )


def narrate_story(
    story: str,
    bundle: StoryBundle,
    cfg: Config,
    trace: RunTrace,
) -> Optional[str]:
    """Generate narration audio after the user approves the final story text."""
    with stage(trace, "tts", fatal=False) as rec:
        narration_text = format_for_narration(story, cfg)
        llm.synthesize_speech(narration_text, bundle.narration_path, cfg)
        rec.output = {
            "path": bundle.narration_path,
            "script_path": bundle.script_path,
            "speed": cfg.deepgram_speed,
            "voice": cfg.deepgram_voice,
            "narration_chars": len(narration_text),
        }
        return bundle.narration_path


def _run(
    request: str,
    cfg: Config,
    policy: SafetyPolicy,
    trace: RunTrace,
    user_feedback: Optional[str],
    *,
    output_key: str,
    output_prefix: str,
) -> StoryResult:
    if not request or not request.strip():
        raise SafetyBlocked(
            "I need a story idea to get started! Tell me what kind of bedtime "
            "story you'd like to hear.",
            reasons=["empty request"],
        )

    # 1. Input moderation --------------------------------------------------- #
    if cfg.enable_input_moderation:
        with stage(trace, "input_moderation") as rec:
            mod = safety.check_output_moderation(request, cfg, rec)
            if mod["flagged"]:
                raise SafetyBlocked(
                    "That request isn't something I can turn into a gentle "
                    "kids' story. Want a cozy adventure or a friendly animal "
                    "tale instead?",
                    reasons=[f"input moderation flagged: {rec.output['top']}"],
                )
    else:
        mark_skipped(trace, "input_moderation", "disabled by config")

    # 2/3. Taxonomy + policy ------------------------------------------------ #
    decision = PolicyDecision(action=ALLOW)
    if cfg.enable_taxonomy:
        with stage(trace, "taxonomy", prompt_version="taxonomy-v1") as rec:
            hits = safety.classify_taxonomy(request, cfg, policy, rec)
        with stage(trace, "policy") as rec:
            decision = safety.decide_policy(hits, policy, rec)  # may block
    else:
        mark_skipped(trace, "taxonomy", "disabled by config")

    # 4. Categorize --------------------------------------------------------- #
    with stage(trace, "categorize", prompt_version="categorize-v1") as rec:
        cat = story.categorize(request, cfg, rec)
    genre, strategy = cat["genre"], cat["strategy"]
    soften = decision.soften_guidance

    # 5-7. Quality refine loop (best-of-N -> self-critique -> judge) -------- #
    best_story, best_verdict = None, None
    judge_feedback = None
    attempts = max(1, cfg.max_quality_iters)
    for attempt in range(attempts):
        with stage(trace, "generate", prompt_version="storyteller-v1") as rec:
            drafts = story.generate_candidates(
                request, cfg, strategy=strategy,
                personalization=cfg.personalization, soften_guidance=soften,
                rec=rec, judge_feedback=judge_feedback, user_feedback=user_feedback,
            )

        if cfg.enable_self_critique:
            with stage(trace, "self_critique") as rec:
                revised, tok, ret = [], 0, 0
                for draft in drafts:
                    text, resp = story.self_critique(draft, cfg)
                    revised.append(text)
                    tok += resp.tokens
                    ret += resp.retries
                rec.tokens, rec.retries = tok, ret
                rec.output = {"critiqued": len(revised)}
                drafts = revised
        else:
            mark_skipped(trace, "self_critique", "disabled by config")

        if cfg.enable_quality_judge:
            with stage(trace, "quality_judge", prompt_version="quality-v1") as rec:
                idx, verdict = quality.judge_and_select(drafts, cfg, rec)
            best_story, best_verdict = drafts[idx], verdict
            if verdict.passes(cfg.quality_min_score):
                break
            judge_feedback = verdict.feedback
            logger.info("quality below threshold (attempt %d), refining", attempt + 1)
        else:
            mark_skipped(trace, "quality_judge", "disabled by config")
            best_story = drafts[0]
            break

    final_story = best_story

    # 8. Safety verification + repair loop (fail-closed) -------------------- #
    safety_report = None
    readability_info = None
    for attempt in range(cfg.max_safety_repairs + 1):
        gate_feedback: list[str] = []

        if cfg.enable_safety_judge:
            with stage(trace, "safety_judge", prompt_version="safety-v1") as rec:
                safety_report = safety.judge_safety(final_story, cfg, policy, rec)
            if not safety_report.safe:
                gate_feedback.extend(safety_report.violations)
        else:
            mark_skipped(trace, "safety_judge", "disabled by config")

        if cfg.enable_output_moderation:
            with stage(trace, "output_moderation") as rec:
                mod = safety.check_output_moderation(final_story, cfg, rec)
                if mod["flagged"]:
                    gate_feedback.append(f"output moderation flagged: {rec.output['top']}")
        else:
            mark_skipped(trace, "output_moderation", "disabled by config")

        read_feedback = None
        if cfg.enable_readability:
            with stage(trace, "readability") as rec:
                grade, ok = safety.check_readability(final_story, cfg, rec)
                readability_info = rec.output
            if not ok:
                read_feedback = (
                    f"Simplify the language: reading grade {grade} is above the "
                    f"target for a {cfg.target_age}-year-old."
                )
        else:
            mark_skipped(trace, "readability", "disabled by config")

        if not gate_feedback:
            if read_feedback:
                logger.info("readability advisory (non-blocking): %s", read_feedback)
            break

        if attempt >= cfg.max_safety_repairs:
            raise SafetyBlocked(
                "I tried a few times but couldn't make that story gentle enough "
                "for a young child. Want to try a different idea together?",
                reasons=gate_feedback,
            )

        with stage(trace, "safety_repair", prompt_version="storyteller-v1") as rec:
            fb = "Fix these child-safety issues while keeping the story warm and "
            fb += "fun:\n- " + "\n- ".join(gate_feedback)
            if read_feedback:
                fb += "\n- " + read_feedback
            resp = story.tell_story(
                request, cfg, strategy=strategy,
                personalization=cfg.personalization, soften_guidance=soften,
                judge_feedback=fb, temperature=0.3,
            )
            final_story = resp.text.strip()
            rec.tokens, rec.retries = resp.tokens, resp.retries
            rec.output = {"repair_attempt": attempt + 1}

    # 9. Save script (narration is post-approval via narrate_story) -------- #
    bundle = save_story_bundle(
        output_key,
        request,
        final_story,
        genre,
        cfg,
        prefix=output_prefix,
        quality_scores=best_verdict.scores if best_verdict else None,
        readability=readability_info,
    )
    mark_skipped(trace, "tts", "deferred until user approval")

    return StoryResult(
        delivered=True,
        story=final_story,
        genre=genre,
        quality_scores=best_verdict.scores if best_verdict else None,
        quality_feedback=best_verdict.feedback if best_verdict else "",
        safety_per_category=safety_report.per_category if safety_report else None,
        readability=readability_info,
        script_path=bundle.script_path,
        audio_path=None,
        output_dir=bundle.output_dir,
    )
