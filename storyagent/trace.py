"""Stage contract + per-run audit trace.

The whole pipeline is a sequence of *stages*. Every stage produces exactly one
``StageResult`` with the same shape, which means one uniform way to log, test,
and inspect any stage. A ``RunTrace`` collects those results under a single
``run_id``, writes them as JSONL, and prints a stage-timeline summary so a
failing stage is obvious at a glance.
"""
from __future__ import annotations

import json
import logging
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterator

from .errors import AppError, SafetyBlocked

# Stage lifecycle states.
OK = "ok"           # completed normally
FAILED = "failed"   # raised an unexpected/typed error
SKIPPED = "skipped"  # intentionally not run (toggle off / optional dep missing)
BLOCKED = "blocked"  # a safety layer refused the content (expected outcome)


@dataclass
class StageResult:
    """Uniform result for one pipeline stage."""

    stage: str
    status: str = OK
    output: Any = None
    error: str | None = None
    error_type: str | None = None
    latency_ms: float = 0.0
    tokens: int = 0
    retries: int = 0
    prompt: str | None = None
    prompt_version: str | None = None
    raw_response: str | None = None

    def to_record(self, redactor=None) -> dict:
        rec = asdict(self)
        if redactor is not None:
            for key in ("prompt", "raw_response"):
                if rec.get(key):
                    rec[key] = redactor(rec[key])
            if isinstance(rec.get("output"), str):
                rec["output"] = redactor(rec["output"])
        return rec


@dataclass
class RunTrace:
    """Collects StageResults for a single run and persists them."""

    run_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    trace_dir: str = "traces"
    redactor: Any = None  # callable(str) -> str, applied to persisted text
    results: list[StageResult] = field(default_factory=list)

    def add(self, result: StageResult) -> None:
        self.results.append(result)

    @property
    def path(self) -> Path:
        return Path(self.trace_dir) / f"{self.run_id}.jsonl"

    def write(self) -> None:
        """Persist every stage record as one JSON object per line."""
        Path(self.trace_dir).mkdir(parents=True, exist_ok=True)
        with self.path.open("w", encoding="utf-8") as fh:
            for res in self.results:
                rec = res.to_record(self.redactor)
                rec["run_id"] = self.run_id
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def first_problem(self) -> StageResult | None:
        """The first stage that did not complete cleanly - the thing to fix."""
        for res in self.results:
            if res.status in (FAILED, BLOCKED):
                return res
        return None

    def timeline(self) -> str:
        """Human-readable stage timeline: status, latency, tokens per stage."""
        lines = [f"Run {self.run_id} - stage timeline:"]
        header = f"  {'stage':<22} {'status':<8} {'ms':>8} {'tokens':>7}"
        lines.append(header)
        lines.append("  " + "-" * (len(header) - 2))
        for res in self.results:
            lines.append(
                f"  {res.stage:<22} {res.status:<8} "
                f"{res.latency_ms:>8.0f} {res.tokens:>7}"
            )
        total_ms = sum(r.latency_ms for r in self.results)
        total_tok = sum(r.tokens for r in self.results)
        lines.append("  " + "-" * (len(header) - 2))
        lines.append(f"  {'TOTAL':<22} {'':<8} {total_ms:>8.0f} {total_tok:>7}")
        return "\n".join(lines)


@contextmanager
def stage(
    trace: RunTrace,
    name: str,
    *,
    fatal: bool = True,
    prompt_version: str | None = None,
) -> Iterator[StageResult]:
    """Run one stage with uniform timing, logging, and error capture.

    Usage::

        with stage(trace, "categorize") as rec:
            rec.output = do_work()

    The body fills ``rec.output`` (and optionally prompt/tokens/raw_response).
    Exceptions are turned into a FAILED/BLOCKED record. ``fatal=False`` lets an
    optional stage degrade gracefully instead of aborting the run.
    """
    logger = logging.getLogger(f"stage.{name}")
    rec = StageResult(stage=name, prompt_version=prompt_version)
    start = time.perf_counter()
    try:
        logger.debug("start")
        yield rec
        logger.debug("ok (%.0f ms, %d tokens)", _elapsed(start), rec.tokens)
    except SafetyBlocked as exc:
        rec.status = BLOCKED
        rec.error = exc.user_message
        rec.error_type = type(exc).__name__
        logger.warning("blocked: %s", "; ".join(exc.reasons) or exc.user_message)
        raise
    except AppError as exc:
        rec.status = FAILED
        rec.error = str(exc)
        rec.error_type = type(exc).__name__
        logger.error("failed (%s): %s", rec.error_type, rec.error)
        if fatal:
            raise
    except Exception as exc:  # noqa: BLE001 - capture-and-label unexpected errors
        rec.status = FAILED
        rec.error = str(exc)
        rec.error_type = type(exc).__name__
        logger.exception("unexpected failure in stage %s", name)
        if fatal:
            raise
    finally:
        rec.latency_ms = _elapsed(start)
        trace.add(rec)


def _elapsed(start: float) -> float:
    return (time.perf_counter() - start) * 1000.0


def mark_skipped(trace: RunTrace, name: str, reason: str) -> StageResult:
    """Record a stage that was intentionally not run."""
    rec = StageResult(stage=name, status=SKIPPED, error=reason)
    trace.add(rec)
    logging.getLogger(f"stage.{name}").info("skipped: %s", reason)
    return rec
