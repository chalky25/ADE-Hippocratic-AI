"""Interactive story session with persisted chat history.

One session = one stable ``output/session_<id>/`` folder. Revisions update
``story.txt`` in place; ``narration.mp3`` is written only after approval.
"""
from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .config import Config
from .narration import StoryBundle


@dataclass
class ChatTurn:
    role: str  # "user" | "assistant" | "system"
    content: str
    revision: int = 0

    def to_record(self) -> dict:
        return asdict(self)


@dataclass
class StorySession:
    session_id: str
    request: str
    turns: list[ChatTurn] = field(default_factory=list)
    current_story: Optional[str] = None
    genre: Optional[str] = None
    revision: int = 0
    approved: bool = False
    audio_path: Optional[str] = None
    output_dir: str = ""

    @classmethod
    def create(cls, request: str, cfg: Config) -> "StorySession":
        sid = uuid.uuid4().hex[:12]
        out = str(Path(cfg.output_dir) / f"session_{sid}")
        session = cls(session_id=sid, request=request, output_dir=out)
        session.add_turn("user", request, revision=0)
        Path(out).mkdir(parents=True, exist_ok=True)
        return session

    @property
    def history_path(self) -> Path:
        return Path(self.output_dir) / "chat_history.jsonl"

    def add_turn(self, role: str, content: str, revision: int | None = None) -> None:
        rev = self.revision if revision is None else revision
        turn = ChatTurn(role=role, content=content, revision=rev)
        self.turns.append(turn)
        self._append_history(turn)

    def _append_history(self, turn: ChatTurn) -> None:
        Path(self.output_dir).mkdir(parents=True, exist_ok=True)
        rec = turn.to_record()
        rec["timestamp"] = datetime.now(timezone.utc).isoformat()
        with self.history_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def update_story(
        self,
        story: str,
        genre: Optional[str],
    ) -> None:
        """Record a new story draft in session state and chat history."""
        self.current_story = story
        self.genre = genre
        self.revision += 1
        preview = story if len(story) <= 400 else story[:400] + "..."
        self.add_turn(
            "assistant",
            f"[Story v{self.revision}]\n{preview}",
            revision=self.revision,
        )

    def bundle(self) -> StoryBundle:
        """Paths for script + narration in this session folder."""
        out = Path(self.output_dir)
        return StoryBundle(
            output_dir=str(out),
            script_path=str(out / "story.txt"),
            narration_path=str(out / "narration.mp3"),
            metadata_path=str(out / "metadata.json"),
        )

    def record_feedback(self, feedback: str) -> None:
        self.add_turn("user", feedback, revision=self.revision)

    def mark_approved(self, audio_path: Optional[str] = None) -> None:
        self.approved = True
        self.audio_path = audio_path
        self.add_turn(
            "system",
            "Story approved. Narration generated." if audio_path else "Story approved.",
            revision=self.revision,
        )

    def format_history(self) -> str:
        """Human-readable chat history for the CLI."""
        lines = ["", "— Chat history —"]
        for i, t in enumerate(self.turns, 1):
            label = {"user": "You", "assistant": "Storyteller", "system": "System"}.get(
                t.role, t.role
            )
            lines.append(f"  {i}. [{label}] (rev {t.revision})")
            for part in t.content.split("\n"):
                lines.append(f"       {part}")
        lines.append("—" * 40)
        return "\n".join(lines)
