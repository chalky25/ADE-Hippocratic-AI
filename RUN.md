# How to Run

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # add OPENAI_API_KEY and DEEPGRAM_API_KEY
```

Never commit `.env`. Keys are listed in `.env.example`.

---

## Personalization

Personalization lets you weave a child's **first name**, **age**, and **interests**
into the story. All three fields are optional — you can provide any combination.

### When personalization is offered

| Command | Personalization prompt? |
|---------|-------------------------|
| `python main.py` | **Yes** — asked before the story request |
| `python main.py --request "..."` | **No** — one-shot mode skips the prompt |
| `python main.py --no-personalize` | **No** — explicitly disabled |

> **Important:** If you pass `--request`, the CLI will **not** ask for a name, age,
> or interests. To personalize a specific request, use interactive mode (below) or
> the [programmatic one-shot script](#programmatic-one-shot-with-personalization).

### What personalization does

When set, the storyteller's system prompt includes instructions such as:

- Main child character is named *Maya*
- Vocabulary and pacing tuned for a 6-year-old
- Interests (e.g. *stars and butterflies*) woven gently into the plot

The child's name is also registered with the trace redactor — it is replaced with
`[CHILD_NAME]` in `traces/*.jsonl` so PII does not land in log files.

### Input rules

| Field | Rules | Example input | Stored as |
|-------|-------|---------------|-----------|
| First name | First token only; letters, hyphen, apostrophe; max 20 chars | `maya rose` → `Maya` | `Maya` |
| Age | Integer; clamped to 5–10; non-numeric ignored | `6` | `6` |
| Interests | Free text; max 120 characters | `stars and butterflies` | `stars and butterflies` |

You can leave any field blank and press Enter — only the fields you provide are used.

### `--age` vs personalization age

These are related but not the same:

| Setting | Flag / source | Effect |
|---------|---------------|--------|
| **Target age** | `--age 7` (default 7) | Readability gate (Flesch-Kincaid) and general vocabulary target |
| **Personalization age** | Interactive prompt or script | Injected into the storyteller prompt for pacing and word choice |

For best results when personalizing for a specific child, set both to match:

```bash
python main.py --age 6
```

Then enter `6` when asked for the child's age during the personalization prompt.

---

### Interactive mode (recommended)

```bash
python main.py
```

You will see prompts in this order:

```
Personalize the story? Add a child's first name/age/interests (y/N): y
  Child's first name (optional, first name only): Maya
  Age 5-10 (optional): 6
  Interests, e.g. dinosaurs, space (optional): stars and butterflies
What kind of story do you want to hear? A bedtime story about a brave explorer.
```

The story is generated and displayed. Then:

```
What would you like to do?
  [a] Approve and narrate this story
  [c] Request changes to the story
  [q] Quit without narrating
> a
```

Artifacts land in `output/session_<id>/` (`story.txt`, `chat_history.jsonl`,
`narration.mp3` after approval).

**Skip personalization:** answer `N` (or press Enter) at the first prompt, or run
with `--no-personalize`.

---

### Reproducing interactively without typing (macOS / Linux)

Pipe answers in the same order as the prompts above:

```bash
printf 'y\nMaya\n6\nstars and butterflies\nA bedtime story about a brave explorer\na\n' \
  | python main.py --age 6 --best-of-n 1
```

Prompt order in the pipe:

1. Personalize? → `y`
2. First name → `Maya`
3. Age → `6`
4. Interests → `stars and butterflies`
5. Story request → `A bedtime story about a brave explorer`
6. Approve/narrate → `a`

Use `c` instead of `a` if you want to test the revision loop; you will need an
extra line for the change feedback before a final `a`.

---

### Programmatic one-shot with personalization

One-shot mode (`--request`) does not expose personalization on the CLI. Use this
script to run a personalized story in a single command (copy-paste as-is):

```bash
python3 << 'EOF'
from storyagent import Config, SafetyPolicy, RunTrace, personalize
from storyagent.pipeline import generate_story, narrate_story
from storyagent.session import StorySession

REQUEST = "A bedtime story about a brave explorer."
cfg = Config(best_of_n=1, target_age=6)
cfg.personalization = personalize.sanitize("Maya", 6, "stars and butterflies")

policy = SafetyPolicy.load()
session = StorySession.create(REQUEST, cfg)
trace = RunTrace(trace_dir=cfg.trace_dir, redactor=cfg.redactor())

result = generate_story(
    REQUEST, cfg, policy, trace,
    output_key=session.session_id, output_prefix="session",
)
trace.write()

if result.delivered and result.story:
    session.update_story(result.story, result.genre)
    audio = narrate_story(result.story, session.bundle(), cfg, RunTrace(trace_dir=cfg.trace_dir))
    session.mark_approved(audio)
    print(f"Story saved: {result.script_path}")
    print(f"Audio saved:  {audio}")
    print(f"Maya in story: {'Maya' in result.story}")
else:
    print("Failed:", result.refusal_message)
EOF
```

Edit `REQUEST`, name, age, and interests at the top of the script to try other cases.

---

### Verify personalization worked

After a run, check:

1. **Name in script** — open `output/session_<id>/story.txt` and confirm the
   child's name appears as the main character.
2. **Interests in plot** — keywords from interests should appear naturally (not
   every run will mention every word).
3. **Chat history** — `chat_history.jsonl` records the original request; the
   personalized details are applied at generation time (not repeated in the chat log).
4. **Trace redaction** — open `traces/<run_id>.jsonl` and confirm the child's
   name is replaced with `[CHILD_NAME]` if it appears in logged prompts.

---

### Automated personalization test (eval harness)

The stress test includes a built-in personalization case (Maya, age 6, stars and
butterflies). It checks that the story is delivered and the name appears in the text:

```bash
python evals/run_stress_test.py --no-tts
```

Look for `Personalization: PASS` in the summary. This run saves scripts only (no
audio). Add narration by using interactive mode or the programmatic script above.

---

## Interactive session

```bash
python main.py
```

See [Personalization](#personalization) for the full prompt sequence.

After the story is shown:

| Key | Action |
|-----|--------|
| **`a`** | Approve and generate narration (once) |
| **`c`** | Request changes; revised draft in the same session |
| **`q`** | Quit without narration |

Output directory: `output/session_<id>/`

| File | When written |
|------|--------------|
| `story.txt` | After each generation or revision |
| `chat_history.jsonl` | After every turn |
| `narration.mp3` | Only after approval |

---

## One-shot mode

```bash
python main.py --request "a story about a shy dragon" --narrate
```

Omit `--narrate` to be prompted for approval before audio is generated.

For faster development runs, add `--best-of-n 1`.

**Personalization is not available in one-shot mode.** Use interactive mode or the
[programmatic script](#programmatic-one-shot-with-personalization) instead.

---

## Useful flags

| Flag | Effect |
|------|--------|
| `--age 7` | Target child age for readability gate (5–10) |
| `--best-of-n 2` | Number of draft candidates (default 2) |
| `--no-personalize` | Skip the name/age/interests prompt (interactive only) |
| `--no-tts` | Skip narration even on approval |
| `--debug` | Print per-stage trace timeline |

---

## Pre-built samples

Four live-generated examples (script, narration, chat history) ship in `samples/`:

- `samples/live_alice_bob/`
- `samples/live_princess_and_frog/`
- `samples/live_shy_dragon/`
- `samples/live_user_feedback_revision/`

See [samples/README.md](samples/README.md) for details.

---

## Tests

```bash
python -m pytest tests/ -q          # offline; no API keys needed
python main.py --selftest           # checks OpenAI, moderation, Deepgram
```

---

## Evaluations

```bash
python evals/run_redteam.py
python evals/run_stress_test.py --no-tts
```

Eval runs save scripts only (no audio) to reduce cost. Use the interactive flow or
`--narrate` to produce narration.

---

## Publishing a new sample

After an approved session with narration:

```bash
python scripts/publish_sample.py output/session_<id> my_sample_name
```

Copies the session into `samples/my_sample_name/` and updates metadata paths.
