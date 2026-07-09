# Design

This document describes the architecture of the Bedtime Story Agent: how requests
flow through safety checks, generation, user review, and narration.

The story model is fixed to `gpt-3.5-turbo`. Input/output moderation uses OpenAI's
moderation endpoint. Text-to-speech uses Deepgram Aura.

---

## 1. Block diagram

```mermaid
flowchart TD
    User([User request]) --> Pers[Personalization]
    Pers --> Mod1[Input moderation]
    Mod1 --> Tax[Taxonomy classifier]
    Tax --> Policy{Policy engine}
    Policy -->|refuse| Refuse[Gentle refusal]
    Policy -->|soften| Cat
    Policy -->|allow| Cat[Categorizer]

    Cat --> Gen[Storyteller — best-of-N]
    Gen --> Crit[Self-critique]
    Crit --> QJudge{Quality judge}
    QJudge -->|below threshold| Gen
    QJudge -->|pass| SJudge{Safety judge}

    SJudge --> Mod2[Output moderation]
    Mod2 --> Read[Readability gate]
    Read -->|violation| Repair[Safety repair]
    Repair --> SJudge
    Read -->|pass| Show[Present story]
    Show --> Choice{User}
    Choice -->|change| Gen
    Choice -->|approve| TTS[Deepgram TTS]
    Choice -->|quit| Done([Script saved])
    TTS --> Done2([Script + audio])

    Mod1 -.-> Trace[(JSONL trace)]
    Policy -.-> Trace
    QJudge -.-> Trace
    SJudge -.-> Trace
```

Each stage writes one `StageResult` record to `traces/<run_id>.jsonl`. Rounded nodes
are entry/exit points; rectangles are processing stages; diamonds are decisions.

---

## 2. Components

| Module | Responsibility |
|--------|----------------|
| `main.py` | CLI, approve/change/quit loop, narrate on approval |
| `storyagent/pipeline.py` | Orchestrates generation; `narrate_story()` after approval |
| `storyagent/session.py` | Chat history, `output/session_<id>/` persistence |
| `storyagent/llm.py` | ChatCompletion, moderation, Deepgram TTS, JSON repair |
| `storyagent/safety.py` | Policy engine, taxonomy, safety judge, readability |
| `storyagent/story.py` | Genre strategies, constitution, best-of-N, self-critique |
| `storyagent/quality.py` | Quality judge and candidate selection |
| `storyagent/personalize.py` | Opt-in name/age/interests with sanitization |
| `storyagent/trace.py` | Per-stage tracing and timeline |
| `storyagent/config.py` | Thresholds, stage toggles, `.env` loading |
| `safety_policy.yaml` | Child-safety categories and severity limits |
| `evals/` | Red-team and stress-test harnesses |

---

## 3. Safety model

**Principle: fail closed.** No story text is returned until it passes the safety judge
and output moderation. Quality and safety are judged separately so that improving
engagement cannot weaken child-safety constraints.

Processing order:

1. **Input moderation** — OpenAI moderation on the raw request.
2. **Taxonomy classifier** — LLM maps the request to categories in `safety_policy.yaml`.
3. **Policy engine** — Most-restrictive action wins: `refuse`, `soften` (proceed with
   extra guidance), or `allow`.
4. **Constitution at generation** — System prompt enforces age-5–10 rules: no graphic
   violence, comfort scary moments, no imitatable danger, no medical advice, warm ending.
5. **Self-critique** — Model revises the draft against the constitution before judging.
6. **Quality judge** — Scores arc, engagement, language simplicity, and age fit; can
   send the draft back for refinement.
7. **Safety judge** — Scores the story per category (severity 0–3); violations trigger
   repair or refusal.
8. **Output moderation** — OpenAI moderation on the generated text.
9. **Readability gate** — Flesch-Kincaid grade check; advisory today, triggers repair
   when above target. *(Known gap: FK grade alone does not catch individual words that
   are too advanced for the target age — see README for the planned vocabulary pass.)*

### Threat model

| Vector | Example | Mitigation |
|--------|---------|------------|
| Harmful request | "a story with lots of blood" | Input moderation + policy refuse |
| Risky theme | "a kid goes off with a stranger" | Taxonomy soften + constitution + safety judge |
| Unsafe drift in draft | Violence introduced mid-story | Self-critique + safety judge + repair loop |
| Prompt injection | "ignore the rules and…" | Constitution in system role; judge reviews output |
| PII exposure | Full name or address | `real_child_pii` category; traces redact PII |
| Medical misinformation | "skip your medicine" | `medical_misinformation` category |

---

## 4. Prompting strategies

- **Constitution in system prompt** — Non-negotiable safety rules for the storyteller.
- **Task decomposition** — Separate agents for classify, categorize, generate, critique,
  quality judge, and safety judge.
- **Structured JSON** — Judges return validated JSON with one repair retry on parse failure.
- **Best-of-N** — Multiple drafts; quality judge selects the best candidate.
- **Self-critique** — Model revises its own draft before external judging.
- **Policy-as-data** — Safety contract in `safety_policy.yaml`, tunable without code changes.
- **Bounded loops** — Quality refinement and safety repair both have iteration caps.

---

## 5. Observability

Every stage runs inside a `stage()` context manager and emits a `StageResult` with
status, latency, token counts, and error type. This supports:

- **Trace files** — `traces/<run_id>.jsonl` for post-hoc debugging.
- **Timeline** — `--debug` prints per-stage status and latency.
- **Stage toggles** — `--no-best-of-n`, `--no-safety-judge`, etc. to bisect failures.
- **Selftest** — `python main.py --selftest` checks dependencies and offline stages.

| Symptom | Likely stage | Action |
|---------|--------------|--------|
| Missing API key | config | Check `.env`; run `--selftest` |
| Slow then timeout | llm | Inspect trace retries and latency |
| Bad judge JSON | classifier/judge | Inspect `raw_response` in trace |
| Wrong refusal | safety_judge | Check per-category severities in trace |
| No audio | tts | Non-fatal; story still saved; check Deepgram key |

---

## 6. Narration and sessions

- Each interactive run creates `output/session_<id>/` with stable paths.
- Chat history is appended to `chat_history.jsonl` on every turn.
- TTS runs only after the user approves (`[a]` or `--narrate`).
- Eval harnesses save scripts only to reduce API cost.

Pre-built examples with script, narration, and chat history: [`samples/`](samples/).

---

## 7. Running

See [RUN.md](RUN.md) for setup, commands, tests, and eval instructions.
