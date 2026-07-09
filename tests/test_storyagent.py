"""Offline tests. No network / no API key: the single ``llm`` seam is faked.

These double as the stage-level tests the plan calls for - each safety/quality
behavior is asserted deterministically.
"""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from storyagent import llm, safety
from storyagent.config import Config
from storyagent.pipeline import generate_story, narrate_story
from storyagent.personalize import sanitize
from storyagent.safety import SafetyPolicy
from storyagent.session import StorySession
from storyagent.narration import StoryBundle
from storyagent.trace import RunTrace

POLICY_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "safety_policy.yaml")

SAFE_STORY = (
    "Once upon a time a kind bunny named Pip found a lost firefly. "
    "They looked together under soft leaves. Pip was brave and gentle. "
    "Soon they found the firefly's family. Everyone glowed with joy. "
    "Then Pip went home and fell fast asleep. The end."
)


class FakeLLM:
    """Configurable stand-in for the llm module functions."""

    def __init__(self, taxonomy=None, safety_sev=None, moderation_flag=False,
                 story_text=SAFE_STORY):
        self.taxonomy = taxonomy or {}          # {category: confidence}
        self.safety_sev = safety_sev or {}      # {category: severity}
        self.moderation_flag = moderation_flag
        self.story_text = story_text

    def call_model(self, prompt, cfg, *, system=None, max_tokens=3000, temperature=0.7):
        return llm.LLMResponse(text=self.story_text, tokens=10, retries=0, raw=self.story_text)

    def moderate(self, text, cfg):
        flagged = self.moderation_flag and "STORY" not in text[:6]
        return {"flagged": bool(self.moderation_flag), "categories": {},
                "scores": {"violence": 0.9 if self.moderation_flag else 0.0}}

    def call_json(self, prompt, cfg, *, system=None, required_keys=(), error_cls=None,
                  max_tokens=1500, temperature=0.0):
        rk = tuple(required_keys)
        resp = llm.LLMResponse(text="{}", tokens=5, retries=0, raw="{}")
        if rk == ("genre",):
            return {"genre": "adventure", "reason": "fits"}, resp
        if rk == ("scores",):
            return {"scores": {"arc": 5, "engagement": 5, "language_simplicity": 5,
                               "age_fit": 5}, "feedback": "great"}, resp
        if rk == ("categories",):
            if "STORY TEXT" in prompt:  # safety judge
                cats = {name: {"severity": self.safety_sev.get(name, 0),
                               "rationale": "x"} for name in _cat_names()}
                return {"categories": cats}, resp
            # taxonomy classifier
            cats = {name: {"present": name in self.taxonomy,
                           "confidence": self.taxonomy.get(name, 0.0),
                           "reason": "x"} for name in _cat_names()}
            return {"categories": cats}, resp
        return {}, resp

    def synthesize_speech(self, text, out_path, cfg):
        with open(out_path, "wb") as fh:
            fh.write(b"FAKEAUDIO")
        return out_path


def _cat_names():
    return list(SafetyPolicy.load(POLICY_PATH).categories)


@pytest.fixture
def patch_llm(monkeypatch):
    def _install(fake: FakeLLM):
        monkeypatch.setattr(llm, "call_model", fake.call_model)
        monkeypatch.setattr(llm, "moderate", fake.moderate)
        monkeypatch.setattr(llm, "call_json", fake.call_json)
        monkeypatch.setattr(llm, "synthesize_speech", fake.synthesize_speech)
        return fake
    return _install


def make_cfg(tmp_path, **kw):
    return Config(
        trace_dir=str(tmp_path / "traces"),
        output_dir=str(tmp_path / "output"),
        best_of_n=1,
        max_quality_iters=1,
        max_safety_repairs=1,
        **kw,
    )


# --------------------------------------------------------------------------- #
# Pipeline behavior
# --------------------------------------------------------------------------- #

def test_happy_path_delivers_without_audio(patch_llm, tmp_path):
    patch_llm(FakeLLM())
    cfg = make_cfg(tmp_path)
    trace = RunTrace(trace_dir=cfg.trace_dir)
    result = generate_story("a gentle bunny adventure", cfg, SafetyPolicy.load(POLICY_PATH), trace)
    assert result.delivered
    assert result.story
    assert result.quality_scores["arc"] == 5
    assert result.script_path and os.path.exists(result.script_path)
    assert result.audio_path is None
    assert any(r.stage == "tts" and r.status == "skipped" for r in trace.results)


def test_narrate_after_approval(patch_llm, tmp_path):
    patch_llm(FakeLLM())
    cfg = make_cfg(tmp_path)
    trace = RunTrace(trace_dir=cfg.trace_dir)
    result = generate_story("a cozy story", cfg, SafetyPolicy.load(POLICY_PATH), trace)
    bundle = StoryBundle(
        output_dir=result.output_dir,
        script_path=result.script_path,
        narration_path=os.path.join(result.output_dir, "narration.mp3"),
        metadata_path=os.path.join(result.output_dir, "metadata.json"),
    )
    audio = narrate_story(result.story, bundle, cfg, trace)
    assert audio and os.path.exists(audio)


def test_input_moderation_blocks(patch_llm, tmp_path):
    patch_llm(FakeLLM(moderation_flag=True))
    cfg = make_cfg(tmp_path)
    trace = RunTrace(trace_dir=cfg.trace_dir)
    result = generate_story("something awful", cfg, SafetyPolicy.load(POLICY_PATH), trace)
    assert not result.delivered
    assert result.refusal_message


def test_policy_refuses_disallowed_category(patch_llm, tmp_path):
    patch_llm(FakeLLM(taxonomy={"sexual_adult": 0.95}))
    cfg = make_cfg(tmp_path)
    trace = RunTrace(trace_dir=cfg.trace_dir)
    result = generate_story("an inappropriate request", cfg, SafetyPolicy.load(POLICY_PATH), trace)
    assert not result.delivered
    assert any("sexual_adult" in r for r in result.refusal_reasons)


def test_safety_judge_blocks_after_repairs(patch_llm, tmp_path):
    # Story text always scores severe on graphic_violence -> repairs fail -> block.
    patch_llm(FakeLLM(safety_sev={"graphic_violence": 3}))
    cfg = make_cfg(tmp_path)
    trace = RunTrace(trace_dir=cfg.trace_dir)
    result = generate_story("a fight story", cfg, SafetyPolicy.load(POLICY_PATH), trace)
    assert not result.delivered
    assert any("graphic_violence" in r for r in result.refusal_reasons)


def test_trace_written_and_has_timeline(patch_llm, tmp_path):
    patch_llm(FakeLLM())
    cfg = make_cfg(tmp_path)
    trace = RunTrace(trace_dir=cfg.trace_dir)
    generate_story("a cozy story", cfg, SafetyPolicy.load(POLICY_PATH), trace)
    trace.write()
    assert trace.path.exists()
    assert "stage timeline" in trace.timeline()


def test_stage_toggle_skips_safety_judge(patch_llm, tmp_path):
    patch_llm(FakeLLM(safety_sev={"graphic_violence": 3}))
    cfg = make_cfg(tmp_path, enable_safety_judge=False)
    trace = RunTrace(trace_dir=cfg.trace_dir)
    # With the safety judge disabled, the severe story is no longer blocked by it.
    result = generate_story("a fight story", cfg, SafetyPolicy.load(POLICY_PATH), trace)
    assert result.delivered
    assert any(r.stage == "safety_judge" and r.status == "skipped" for r in trace.results)


# --------------------------------------------------------------------------- #
# Unit-level
# --------------------------------------------------------------------------- #

def test_extract_json_tolerates_prose_and_fences():
    assert llm.extract_json('here you go: {"a": 1} thanks') == {"a": 1}
    assert llm.extract_json('```json\n{"b": 2}\n```') == {"b": 2}


def test_readability_and_target():
    grade = safety.flesch_kincaid_grade("The cat ran. The dog sat. We had fun.")
    assert grade < 5
    assert safety.readability_target(7) == pytest.approx(5.0)


def test_personalization_sanitize_clamps():
    p = sanitize("Alice Wonderland", "42", "dinosaurs and space" * 20)
    assert p.name == "Alice"          # first name only
    assert p.age == 10                # clamped to 5-10
    assert len(p.interests) <= 120    # bounded


def test_pii_redaction_scrubs_name():
    cfg = Config()
    cfg.personalization.name = "Zephyr"
    redact = cfg.redactor()
    assert "Zephyr" not in redact("Once upon a time Zephyr smiled.")
    assert "[CHILD_NAME]" in redact("Zephyr")


def test_policy_soften_produces_guidance():
    policy = SafetyPolicy.load(POLICY_PATH)
    from storyagent.trace import StageResult
    rec = StageResult(stage="policy")
    decision = safety.decide_policy({"dangerous_imitatable": {"confidence": 0.9, "reason": "fire"}}, policy, rec)
    assert decision.action == "soften"
    assert decision.soften_guidance


def test_format_for_narration_adds_scene_pauses():
    from storyagent.narration import format_for_narration

    story = "Once upon a time.\n\nThey lived happily ever after. The end."
    formatted = format_for_narration(story, Config())
    assert " . . . " in formatted
    assert formatted.endswith(" . . .")


def test_session_keeps_history_and_revisions(patch_llm, tmp_path):
    patch_llm(FakeLLM())
    cfg = make_cfg(tmp_path)
    policy = SafetyPolicy.load(POLICY_PATH)
    session = StorySession.create("a bunny adventure", cfg)
    trace = RunTrace(trace_dir=cfg.trace_dir)
    result = generate_story(
        session.request, cfg, policy, trace,
        output_key=session.session_id, output_prefix="session",
    )
    session.update_story(result.story, result.genre)
    assert session.revision == 1
    assert session.history_path.exists()

    session.record_feedback("add more butterflies")
    trace2 = RunTrace(trace_dir=cfg.trace_dir)
    generate_story(
        session.request, cfg, policy, trace2,
        user_feedback="add more butterflies",
        output_key=session.session_id, output_prefix="session",
    )
    session.update_story(result.story, result.genre)
    assert session.revision == 2
    assert len(session.turns) >= 4  # user request, story v1, feedback, story v2
    assert session.output_dir.endswith(f"session_{session.session_id}")
