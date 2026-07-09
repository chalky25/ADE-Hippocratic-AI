# Bedtime Story Agent

A CLI agent that turns a child's bedtime-story request into a safe, age-appropriate
story (ages 5–10). The user can revise the draft, approve it, and hear it read aloud.
Safety is enforced at every stage—not only at generation time.

**Model:** `gpt-3.5-turbo` (unchanged per assignment). **Narration:** Deepgram Aura TTS,
generated only after the user approves the final script.

## What it does

1. **Accepts a request** — optionally personalized with a first name, age, and interests.
2. **Classifies and routes** — maps the request to a genre (fantasy, gentle lesson, calming
   bedtime, etc.) and applies a tailored generation strategy.
3. **Generates with guardrails** — input moderation, a child-safety taxonomy, policy rules,
   best-of-N drafting, self-critique, a quality judge, and a separate safety judge.
4. **Shows the story** — prints the script and a persisted chat history.
5. **Iterates on feedback** — the user can request changes (`[c]`) before approving.
6. **Narrates on approval** — Deepgram TTS runs once when the user approves (`[a]`).

Each run saves artifacts under `output/session_<id>/`: `story.txt`, `chat_history.jsonl`,
and `narration.mp3` (audio only after approval).

Four complete examples (script + narration + chat history) are in [`samples/`](samples/).

## Quick start

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env    # add OPENAI_API_KEY and DEEPGRAM_API_KEY — never commit .env
python main.py
```

One-shot with immediate narration:

```bash
python main.py --request "A story about a shy dragon" --narrate --best-of-n 1
```

See [RUN.md](RUN.md) for the full command reference, tests, and evals.

## Documentation

| File | Contents |
|------|----------|
| [RUN.md](RUN.md) | Setup, CLI usage, tests, eval harness |
| [DESIGN.md](DESIGN.md) | Architecture diagram, safety model, component map |
| [samples/](samples/) | Live-generated stories with narration and chat history |

## Project layout

| Path | Role |
|------|------|
| `main.py` | Interactive CLI (`[a]` approve, `[c]` change, `[q]` quit) |
| `storyagent/` | Pipeline, safety, quality judge, session, TTS |
| `safety_policy.yaml` | Child-safety taxonomy and policy thresholds |
| `evals/` | Red-team suite (13 cases) and criteria stress test |
| `tests/` | 14 offline unit tests (no API keys required) |

## Assignment requirements

| Requirement | Where |
|-------------|-------|
| LLM judge improves story quality | `storyagent/quality.py` |
| System block diagram | [DESIGN.md](DESIGN.md) |
| Model unchanged (`gpt-3.5-turbo`) | `storyagent/config.py` |
| User feedback and revisions | `main.py` interactive loop |
| Categorize request + tailored strategy | `storyagent/story.py` |
| No API key in submission | `.env` gitignored; use `.env.example` |

## What I would build next

Given two more hours, I would prioritize:

1. **Age-appropriate vocabulary enforcement** — Today the readability gate measures
   Flesch-Kincaid grade, but stories can still slip in words too advanced for young
   listeners (e.g. "compassionate," "overwhelmed"). I would add a vocabulary pass that
   flags out-of-list words against an age-banded lexicon and triggers a rewrite before
   delivery.

2. **Interactive UI with a storyteller avatar** — Replace the terminal with a simple web
   or tablet UI: a friendly AI avatar the child can talk to, an audio player for
   narration, and buttons for "tell me another," "change the ending," and approve.
   The existing session and pipeline would stay; only the presentation layer changes.

3. **Human review queue for borderline safety scores** — Route stories where the safety
   judge returns ambiguous severities to a reviewer instead of auto-delivering or
   auto-refusing.

4. **Golden-set regression in CI** — Pin a small set of requests and expected outcomes
   (genre, refusal, key phrases) so prompt or policy changes cannot silently regress
   quality or safety.

## Do not submit

- `.env` (contains API keys)
- `.venv/`, `output/`, `traces/`, `evals/results/`

---

<details>
<summary>Original Hippocratic AI assignment brief</summary>

# Hippocratic AI Coding Assignment

Welcome to the [Hippocratic AI](https://www.hippocraticai.com) coding assignment.

## Instructions

Take any simple bedtime story request and use prompting to tell a story appropriate
for ages 5 to 10.

- Incorporate an LLM judge to improve the quality of the story
- Provide a block diagram of the system you create
- Do not change the OpenAI model being used
- Use your own OpenAI key, but do not include it in your submission
- You may change any code or add any files

## Rules

- Open-ended assignment; use any resources available to you at work (no other humans,
  no unlicensed code)
- You must be able to explain how the code works
- **Do not push API keys to GitHub** — OpenAI will automatically revoke them

## Evaluation

- Efficacy of the system to create a good story
- Comfort writing Python
- Prompting and agent-design strategies
- Quality of generated stories
- Problem decomposition
- Operating in an open-ended environment

</details>
