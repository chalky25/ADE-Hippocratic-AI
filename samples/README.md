# Sample outputs

Examples for graders: **live-generated** bundles (script + Deepgram narration + chat history)
and hand-written reference stories.

## Live examples (script + narration + chat history)

Each folder below was produced by `python main.py` with approve-then-narrate (`--narrate`
for one-shot, or **`a`** in interactive mode). Every bundle contains:

| File | Description |
|------|-------------|
| `story.txt` | Final approved script |
| `narration.mp3` | Deepgram read-aloud (generated only after approval) |
| `chat_history.jsonl` | Full conversation (request, drafts, approval) |
| `metadata.json` | Genre, quality scores, readability |

| Folder | Request | Highlights |
|--------|---------|------------|
| [`live_alice_bob/`](live_alice_bob/) | Alice and her cat friend Bob | Assignment example; fantasy genre |
| [`live_princess_and_frog/`](live_princess_and_frog/) | Princess and the frog | Classic fairy-tale retelling |
| [`live_shy_dragon/`](live_shy_dragon/) | Shy dragon makes friends | Gentle lesson; perfect quality scores |
| [`live_user_feedback_revision/`](live_user_feedback_revision/) | User requests changes mid-session | Shows **`[c]` revision loop** — two story drafts before approval |

## Hand-written reference stories

Markdown files illustrate target tone and structure (no audio):

- `alice_and_bob_cat.md` — fantasy
- `shy_dragon.md` — gentle lesson
- `calming_moon.md` — calming bedtime
- `redteam_report_example.txt` — example safety-eval report

## Regenerating live samples

Requires `OPENAI_API_KEY` and `DEEPGRAM_API_KEY` in `.env`:

```bash
python main.py --request "A story about a shy dragon who learns to make friends" \
  --narrate --best-of-n 1 --no-personalize
python scripts/publish_sample.py output/session_<id> live_shy_dragon
```

Eval/stress runs (`evals/run_stress_test.py`) save **scripts only** (no audio) to save API cost.
