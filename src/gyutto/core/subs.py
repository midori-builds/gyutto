"""Turn subtitle files into speech ranges, ignoring lines nobody says."""

from __future__ import annotations

import codecs
import re
from pathlib import Path

import pysubs2

from .media import MediaError, extract_subtitle
from .ranges import Range, normalize

SUB_EXTS = {".srt", ".ass", ".ssa", ".vtt"}

# "OP", "Signs", "ED_romaji"... but not "Opal" or "Fred"
_NOT_SPEECH_STYLE = re.compile(
    r"(?<![a-z])(op|ed|signs?|songs?|opening|ending|karaoke|kara|lyrics?|titles?|typeset(ting)?|credits?)(?![a-z])",
    re.IGNORECASE,
)
# Whole line is a sound description: （ドアの音）, [music]
_BRACKETS_ONLY = re.compile(r"^(\s*(\([^)]*\)|（[^）]*）|\[[^\]]*\]|［[^］]*］|【[^】]*】)\s*)+$")
_MUSIC = re.compile(r"^\s*[♪♫♬～〜]")


def read_text(path: Path) -> str:
    data = path.read_bytes()
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16")
    for encoding in ("utf-8-sig", "cp932", "euc_jp"):  # older JP subs are often Shift-JIS
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            pass
    return data.decode("latin-1")


def speech_ranges(text: str) -> list[Range]:
    try:
        events = pysubs2.SSAFile.from_string(text).events
    except Exception as e:  # pysubs2 raises many types on malformed input
        raise MediaError("Can't read these subtitles") from e

    def spoken(ev) -> bool:
        line = ev.plaintext.replace("\n", " ").strip()
        return bool(
            line and not ev.is_comment and not ev.is_drawing
            and not _BRACKETS_ONLY.match(line) and not _MUSIC.match(line)
        )

    lines = [ev for ev in events if spoken(ev)]
    # If the style filter would remove everything, the names mean something else here
    lines = [ev for ev in lines if not _NOT_SPEECH_STYLE.search(ev.style)] or lines
    return normalize([(ev.start / 1000, ev.end / 1000) for ev in lines])


def from_file(path: Path) -> list[Range]:
    try:
        text = read_text(path)
    except OSError as e:
        raise MediaError("Can't open the subtitle file") from e
    return speech_ranges(text)


def from_track(video: Path, index: int) -> list[Range]:
    return speech_ranges(extract_subtitle(video, index))


def find_beside(video: Path) -> list[Path]:
    """episode.srt and episode.ja.srt next to episode.mkv."""
    try:
        return sorted(
            p for p in video.parent.iterdir()
            if p.suffix.lower() in SUB_EXTS and (p.stem == video.stem or p.name.startswith(video.stem + "."))
        )
    except OSError:
        return []
