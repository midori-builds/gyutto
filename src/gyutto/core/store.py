"""Remembers per-file edits (cuts, tracks) and the last keep list between runs."""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from .edits import CUT, KEEP, Edit, Trim, put

if TYPE_CHECKING:
    from .pipeline import Job


def data_dir() -> Path:
    if override := os.environ.get("GYUTTO_DATA_DIR"):
        return Path(override)
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library/Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
    return base / "Gyutto"


def _file(path: Path) -> Path:
    return data_dir() / "files" / (hashlib.sha1(str(path).encode()).hexdigest() + ".json")


def save(job: Job, settings: dict | None = None) -> None:
    data = {
        "path": str(job.path),
        "audio_track": job.audio_track,
        "source": job.source,
        "edits": [[e.start, e.end, e.kind, e.origin] for e in job.edits],
        "trim": [job.trim.start, job.trim.end],
        "keep": job.keep,
        "output": str(job.output) if job.output else None,
        "settings": settings,
    }
    target = _file(job.path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass  # forgetting an edit is better than failing a finished job


def restore(job: Job) -> None:
    """Apply saved edits, ignoring anything that no longer matches the file."""
    try:
        data = json.loads(_file(job.path).read_text(encoding="utf-8"))
        if "edits" in data:  # includes chapter cuts, so ones the user removed stay removed
            edits = tuple(Edit(float(a), float(b), k, o) for a, b, k, o in data["edits"] if k in (CUT, KEEP))
            start, end = data["trim"]
            trim = Trim(float(start), None if end is None else float(end))
        else:  # saved by a version that only had a list of skips
            edits, trim = job.edits, Trim()
            for a, b in data["skips"]:
                edits = put(edits, Edit(float(a), float(b)))
        track, source = int(data["audio_track"]), str(data["source"])
        output = data.get("output")
    except (OSError, ValueError, KeyError, TypeError):
        return
    job.edits, job.trim = edits, trim
    job.output = Path(output) if output else None
    if track < len(job.info.audio):
        job.audio_track = track
    kind, _, value = source.partition(":")
    if (kind == "track" and value.isdigit() and int(value) < len(job.info.subtitles)) or (
        kind == "file" and Path(value).is_file()
    ):
        job.source = source
