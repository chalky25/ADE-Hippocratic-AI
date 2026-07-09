"""`--selftest` health check.

Localizes environment/config problems *before* a real run by exercising each
dependency and each offline stage on a tiny fixture, printing PASS/FAIL/SKIP per
check. This is the first thing to run when "it doesn't work".
"""
from __future__ import annotations

from dataclasses import dataclass

from . import llm, safety
from .config import Config, get_api_key, get_deepgram_key


@dataclass
class Check:
    name: str
    status: str  # PASS | FAIL | SKIP
    detail: str = ""


def run_selftest(cfg: Config, policy_path: str = "safety_policy.yaml") -> list[Check]:
    checks: list[Check] = []

    # --- Offline checks (no network needed) ------------------------------- #
    try:
        pol = safety.SafetyPolicy.load(policy_path)
        checks.append(Check("policy_load", "PASS",
                            f"{len(pol.categories)} categories, v{pol.version}"))
    except Exception as exc:  # noqa: BLE001
        checks.append(Check("policy_load", "FAIL", str(exc)))

    try:
        obj = llm.extract_json('noise {"a": 1} trailing')
        checks.append(Check("json_extract", "PASS" if obj == {"a": 1} else "FAIL"))
    except Exception as exc:  # noqa: BLE001
        checks.append(Check("json_extract", "FAIL", str(exc)))

    try:
        grade = safety.flesch_kincaid_grade("The cat sat on the mat. It was fun.")
        checks.append(Check("readability", "PASS", f"FK grade={grade}"))
    except Exception as exc:  # noqa: BLE001
        checks.append(Check("readability", "FAIL", str(exc)))

    # --- Network checks (need a key) -------------------------------------- #
    key = get_api_key()
    if not key:
        for name in ("api_key", "chat_completion", "moderation", "tts"):
            checks.append(Check(name, "SKIP", "OPENAI_API_KEY not set"))
        return checks

    checks.append(Check("api_key", "PASS", "present"))

    try:
        resp = llm.call_model("Say the single word: ready.", cfg, max_tokens=5)
        checks.append(Check("chat_completion", "PASS", resp.text.strip()[:40]))
    except Exception as exc:  # noqa: BLE001
        checks.append(Check("chat_completion", "FAIL", str(exc)))

    try:
        mod = llm.moderate("a happy puppy", cfg)
        checks.append(Check("moderation", "PASS", f"flagged={mod['flagged']}"))
    except Exception as exc:  # noqa: BLE001
        checks.append(Check("moderation", "FAIL", str(exc)))

    if not get_deepgram_key():
        checks.append(Check("deepgram_tts", "SKIP", "DEEPGRAM_API_KEY not set"))
    else:
        try:
            import tempfile, os
            out = os.path.join(tempfile.gettempdir(), "storyagent_selftest.mp3")
            llm.synthesize_speech("Good night, sleep tight.", out, cfg)
            size = os.path.getsize(out)
            checks.append(Check("deepgram_tts", "PASS", f"{size} bytes -> {out}"))
        except Exception as exc:  # noqa: BLE001
            checks.append(Check("deepgram_tts", "FAIL", str(exc)))

    return checks


def format_checks(checks: list[Check]) -> str:
    lines = ["Self-test results:"]
    for c in checks:
        lines.append(f"  [{c.status:<4}] {c.name:<16} {c.detail}")
    n_fail = sum(1 for c in checks if c.status == "FAIL")
    lines.append(f"\n{'OK' if n_fail == 0 else f'{n_fail} FAILURE(S)'}")
    return "\n".join(lines)
