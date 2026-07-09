#!/usr/bin/env python3
"""Copy an approved session folder into samples/ for submission.

Usage:
    python scripts/publish_sample.py output/session_<id> live_princess_and_frog
"""
from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path


def publish(source: Path, name: str, samples_root: Path) -> Path:
    if not source.is_dir():
        raise SystemExit(f"Source not found: {source}")
    for required in ("story.txt", "chat_history.jsonl", "narration.mp3", "metadata.json"):
        if not (source / required).exists():
            raise SystemExit(f"Missing {required} in {source}")

    dest = samples_root / name
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(source, dest)

    meta_path = dest / "metadata.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["script_path"] = f"samples/{name}/story.txt"
    meta["narration_path"] = f"samples/{name}/narration.mp3"
    meta["sample_name"] = name
    meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    return dest


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    p = argparse.ArgumentParser(description="Publish a session folder to samples/")
    p.add_argument("source", help="Path to output/session_<id>/")
    p.add_argument("name", help="Destination folder name under samples/")
    args = p.parse_args()
    dest = publish(Path(args.source), args.name, root / "samples")
    print(f"Published {dest.relative_to(root)}/")


if __name__ == "__main__":
    main()
