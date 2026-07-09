"""Bedtime Story Agent - safety-first CLI entrypoint.

Turns any simple bedtime-story request into a story appropriate for ages 5-10.
The heavy lifting lives in the ``storyagent`` package; this file is the thin
orchestrator/CLI.

Interactive flow:
  1. Generate story (no narration yet)
  2. Show story + chat history
  3. User approves, requests changes, or quits
  4. Narration is generated ONCE, only after approval

Run it:
    python main.py                       # interactive session
    python main.py --request "..."       # one-shot (prompt to approve/narrate)
    python main.py --request "..." --narrate   # one-shot + auto-narrate
    python main.py --selftest

Future work is documented in README.md ("What I would build next").
"""
from __future__ import annotations

import argparse
import logging
import sys

from storyagent import Config, RunTrace, SafetyPolicy
from storyagent.errors import AppError, ConfigError
from storyagent import personalize
from storyagent.health import format_checks, run_selftest
from storyagent.pipeline import StoryResult, generate_story, narrate_story
from storyagent.session import StorySession

EXAMPLE_REQUEST = (
    "A story about a girl named Alice and her best friend Bob, who happens to "
    "be a cat."
)

PROMPT_ACTIONS = (
    "\nWhat would you like to do?\n"
    "  [a] Approve and narrate this story\n"
    "  [c] Request changes to the story\n"
    "  [q] Quit without narrating\n"
    "> "
)


def build_config(args: argparse.Namespace) -> Config:
    return Config(
        best_of_n=args.best_of_n,
        target_age=args.age,
        debug=args.debug,
        enable_best_of_n=not args.no_best_of_n,
        enable_safety_judge=not args.no_safety_judge,
        enable_taxonomy=not args.no_taxonomy,
        enable_self_critique=not args.no_self_critique,
        enable_readability=not args.no_readability,
        enable_input_moderation=not args.no_moderation,
        enable_output_moderation=not args.no_moderation,
    )


def setup_logging(debug: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if debug else logging.INFO,
        format="%(levelname)-7s %(name)s | %(message)s",
        stream=sys.stderr,
    )
    if not debug:
        logging.getLogger().setLevel(logging.WARNING)


def present_story(result: StoryResult, session: StorySession | None, debug: bool,
                  trace: RunTrace) -> None:
    print()
    if result.delivered and result.story:
        print("=" * 70)
        print(result.story)
        print("=" * 70)
        if result.genre:
            print(f"\n[genre: {result.genre}]")
        if result.quality_scores:
            scores = ", ".join(f"{k}={v}" for k, v in result.quality_scores.items())
            print(f"[quality: {scores}]")
        if result.readability:
            print(f"[readability: FK grade {result.readability['grade']} "
                  f"(target <= {result.readability['target_max']})]")
        if session:
            print(session.format_history())
        if result.output_dir:
            print(f"\n[session folder: {result.output_dir}/]")
        if result.script_path:
            print(f"[script: {result.script_path}]")
        if result.audio_path:
            print(f"[audio:  {result.audio_path}]")
        elif session and session.approved:
            print("[audio:  not generated]")
    else:
        print("(No story this time.)")
        if result.refusal_message:
            print(result.refusal_message)

    print(f"\n[trace: {trace.path}]")
    if debug:
        print(trace.timeline())
    problem = trace.first_problem()
    if problem and problem.status == "failed":
        print(f"[first failing stage: {problem.stage} -> {problem.error_type}: "
              f"{problem.error}]")


def generate_for_session(
    session: StorySession,
    cfg: Config,
    policy: SafetyPolicy,
    *,
    user_feedback: str | None = None,
) -> tuple[StoryResult, RunTrace]:
    trace = RunTrace(trace_dir=cfg.trace_dir, redactor=cfg.redactor())
    try:
        result = generate_story(
            session.request,
            cfg,
            policy,
            trace,
            user_feedback=user_feedback,
            output_key=session.session_id,
            output_prefix="session",
        )
        if result.delivered and result.story:
            session.output_dir = result.output_dir or session.output_dir
            session.update_story(result.story, result.genre)
    except AppError as exc:
        result = StoryResult(
            delivered=False,
            refusal_message=(
                f"Something went wrong. ({type(exc).__name__}: {exc})"
            ),
        )
    finally:
        trace.write()
    return result, trace


def approve_and_narrate(
    session: StorySession,
    result: StoryResult,
    cfg: Config,
    *,
    skip_tts: bool,
) -> StoryResult:
    """Narrate the approved story once and mark the session complete."""
    audio_path = None
    if not skip_tts and result.story:
        trace = RunTrace(trace_dir=cfg.trace_dir, redactor=cfg.redactor())
        try:
            audio_path = narrate_story(result.story, session.bundle(), cfg, trace)
        except AppError as exc:
            print(f"Narration failed: {exc}", file=sys.stderr)
        finally:
            trace.write()
    session.mark_approved(audio_path)
    result.audio_path = audio_path
    return result


def interactive_loop(request: str, cfg: Config, policy: SafetyPolicy,
                     *, skip_tts: bool) -> None:
    session = StorySession.create(request, cfg)
    result, trace = generate_for_session(session, cfg, policy)
    present_story(result, session, cfg.debug, trace)

    if not result.delivered:
        return

    while not session.approved:
        try:
            choice = input(PROMPT_ACTIONS).strip().lower()
        except (EOFError, KeyboardInterrupt):
            print("\nGoodbye!")
            break

        if choice in ("q", "quit", ""):
            print("\nStory saved without narration. Sweet dreams!")
            break
        if choice in ("a", "approve"):
            result = approve_and_narrate(session, result, cfg, skip_tts=skip_tts)
            present_story(result, session, cfg.debug, trace)
            print("\nSweet dreams!")
            break
        if choice in ("c", "change"):
            try:
                feedback = input("What would you like changed? ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if not feedback:
                continue
            session.record_feedback(feedback)
            result, trace = generate_for_session(
                session, cfg, policy, user_feedback=feedback
            )
            present_story(result, session, cfg.debug, trace)
            if not result.delivered:
                break
            continue
        print("Please enter 'a', 'c', or 'q'.")


def one_shot(request: str, cfg: Config, policy: SafetyPolicy, *,
             auto_narrate: bool, skip_tts: bool) -> int:
    session = StorySession.create(request, cfg)
    result, trace = generate_for_session(session, cfg, policy)
    present_story(result, session, cfg.debug, trace)
    if not result.delivered:
        return 3

    if auto_narrate and not skip_tts:
        result = approve_and_narrate(session, result, cfg, skip_tts=False)
        present_story(result, session, cfg.debug, trace)
        return 0

    if skip_tts:
        return 0

    try:
        choice = input(PROMPT_ACTIONS).strip().lower()
    except (EOFError, KeyboardInterrupt):
        return 0
    if choice in ("a", "approve"):
        result = approve_and_narrate(session, result, cfg, skip_tts=False)
        present_story(result, session, cfg.debug, trace)
    return 0


def parse_args(argv=None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Safety-first bedtime story agent")
    p.add_argument("--request", help="Story request (one-shot mode)")
    p.add_argument("--narrate", action="store_true",
                   help="One-shot: narrate immediately after generation")
    p.add_argument("--age", type=int, default=7, help="Target child age 5-10")
    p.add_argument("--best-of-n", type=int, default=2, help="Candidate drafts")
    p.add_argument("--debug", action="store_true", help="Verbose per-stage logs")
    p.add_argument("--selftest", action="store_true", help="Health-check and exit")
    p.add_argument("--no-personalize", action="store_true")
    p.add_argument("--no-tts", action="store_true", help="Skip Deepgram narration")
    p.add_argument("--no-best-of-n", action="store_true")
    p.add_argument("--no-safety-judge", action="store_true")
    p.add_argument("--no-taxonomy", action="store_true")
    p.add_argument("--no-self-critique", action="store_true")
    p.add_argument("--no-readability", action="store_true")
    p.add_argument("--no-moderation", action="store_true")
    return p.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    setup_logging(args.debug)
    cfg = build_config(args)

    if args.selftest:
        print(format_checks(run_selftest(cfg)))
        return 0

    try:
        policy = SafetyPolicy.load()
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2

    if not args.request and not args.no_personalize:
        cfg.personalization = personalize.collect_interactive()

    request = args.request or input("What kind of story do you want to hear? ").strip()
    if not request:
        print("No request given. Try again with a story idea!")
        return 1

    if args.request:
        return one_shot(
            request, cfg, policy,
            auto_narrate=args.narrate,
            skip_tts=args.no_tts,
        )

    interactive_loop(request, cfg, policy, skip_tts=args.no_tts)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
