"""Bedtime narration: pacing helpers + saving script + audio together.

Children's read-aloud needs slower speech and deliberate pauses between scenes.
Deepgram Aura supports a ``speed`` query param (0.7-1.5) and responds to
punctuation / ``. . .`` silent-pause markers in the text.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from .config import Config


# Pause inserted between story paragraphs (Deepgram silent-pause convention).
_SCENE_BREAK = " . . . "


@dataclass
class StoryBundle:
    """Paths for one delivered story (script + optional narration)."""

    output_dir: str
    script_path: str
    narration_path: str
    metadata_path: str


def format_for_narration(story: str, cfg: Config) -> str:
    """Rewrite the story text so TTS reads slowly with natural bedtime pauses.

    Techniques (per Deepgram TTS prompting docs):
      * ``speed`` is set separately on the API call (see config.deepgram_speed).
      * Paragraph breaks become longer silent pauses (``. . .``).
      * Each sentence ends with clear punctuation so the model breathes.
      * A gentle trailing pause before the closing line helps children wind down.
    """
    text = story.strip()
    if not text:
        return text

    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    if not paragraphs:
        paragraphs = [text]

    formatted_paras: list[str] = []
    for para in paragraphs:
        # Split into sentences and rejoin with a single space (clean cadence).
        sentences = re.split(r"(?<=[.!?])\s+", para)
        cleaned = []
        for sent in sentences:
            sent = sent.strip()
            if not sent:
                continue
            if sent[-1] not in ".!?":
                sent += "."
            cleaned.append(sent)
        if cleaned:
            formatted_paras.append(" ".join(cleaned))

    if not formatted_paras:
        return text

    # Scene breaks: silent pause between paragraphs.
    body = _SCENE_BREAK.join(formatted_paras)

    # Extra pause before a classic bedtime close, if present.
    closing_markers = ("the end", "good night", "sweet dreams", "sleep tight")
    lower = body.lower()
    for marker in closing_markers:
        idx = lower.rfind(marker)
        if idx != -1 and idx > len(body) // 2:
            before = body[:idx].rstrip()
            after = body[idx:].lstrip()
            body = before + " . . . . " + after
            break

    # Trailing pause so the last line doesn't feel rushed.
    return body + " . . ."


def chunk_for_tts(narration_text: str, max_chars: int = 1400) -> list[str]:
    """Split formatted narration at scene breaks so each API call stays under limit."""
    if len(narration_text) <= max_chars:
        return [narration_text]

    parts = narration_text.split(_SCENE_BREAK)
    chunks: list[str] = []
    current = ""
    for part in parts:
        segment = part if not current else _SCENE_BREAK + part
        if len(current) + len(segment) <= max_chars:
            current += segment
        else:
            if current:
                chunks.append(current.strip())
            current = part
    if current:
        chunks.append(current.strip())
    return chunks or [narration_text[:max_chars]]


def story_output_dir(cfg: Config, key: str, prefix: str = "story") -> Path:
    return Path(cfg.output_dir) / f"{prefix}_{key}"


def save_story_bundle(
    key: str,
    request: str,
    story: str,
    genre: Optional[str],
    cfg: Config,
    *,
    prefix: str = "story",
    quality_scores: Optional[dict] = None,
    readability: Optional[dict] = None,
) -> StoryBundle:
    """Persist the readable script under ``output/<prefix>_<key>/``."""
    out = story_output_dir(cfg, key, prefix)
    out.mkdir(parents=True, exist_ok=True)

    script_path = out / "story.txt"
    narration_path = out / "narration.mp3"
    metadata_path = out / "metadata.json"

    header = []
    if genre:
        header.append(f"Genre: {genre}")
    header.append(f"Request: {request}")
    header.append("-" * 60)
    script_path.write_text("\n".join(header) + "\n\n" + story.strip() + "\n", encoding="utf-8")

    meta: dict[str, Any] = {
        "key": key,
        "prefix": prefix,
        "request": request,
        "genre": genre,
        "word_count": len(story.split()),
        "quality_scores": quality_scores,
        "readability": readability,
        "script_path": str(script_path),
        "narration_path": str(narration_path),
    }
    metadata_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")

    return StoryBundle(
        output_dir=str(out),
        script_path=str(script_path),
        narration_path=str(narration_path),
        metadata_path=str(metadata_path),
    )
