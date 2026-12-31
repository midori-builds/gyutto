"""Everything that touches media files: probing, decoding, cutting, encoding."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import av
import imageio_ffmpeg
import numpy as np

from .ranges import Range, pauses

VIDEO_EXTS = {".mkv", ".mp4", ".m4v", ".webm", ".avi", ".mov", ".ts", ".m2ts", ".wmv", ".flv", ".ogm"}
AUDIO_EXTS = {".mp3", ".m4a", ".m4b", ".aac", ".opus", ".ogg", ".flac", ".wav", ".wma", ".mka"}
MEDIA_EXTS = VIDEO_EXTS | AUDIO_EXTS
IMAGE_SUB_CODECS = {"hdmv_pgs_subtitle", "pgssub", "dvd_subtitle", "dvdsub", "dvb_subtitle", "dvbsub", "xsub"}

LANGUAGES = {
    "jpn": "Japanese", "ja": "Japanese", "eng": "English", "en": "English", "kor": "Korean",
    "ko": "Korean", "chi": "Chinese", "zho": "Chinese", "zh": "Chinese", "spa": "Spanish",
    "es": "Spanish", "fre": "French", "fra": "French", "fr": "French", "ger": "German",
    "deu": "German", "de": "German", "por": "Portuguese", "pt": "Portuguese", "ita": "Italian",
    "it": "Italian", "rus": "Russian", "ru": "Russian", "ara": "Arabic", "ar": "Arabic",
}

# name -> (extension, ffmpeg encoder arguments)
FORMATS: dict[str, tuple[str, list[str]]] = {
    "MP3": (".mp3", ["-c:a", "libmp3lame", "-q:a", "3", "-f", "mp3"]),
    "M4A": (".m4a", ["-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", "-f", "ipod"]),
    "Opus": (".opus", ["-c:a", "libopus", "-b:a", "96k", "-f", "opus"]),
    "FLAC": (".flac", ["-c:a", "flac", "-sample_fmt", "s16", "-f", "flac"]),
    "WAV": (".wav", ["-c:a", "pcm_s16le", "-f", "wav"]),
}

FADE_SECONDS = 0.008  # hides clicks at cut points


class Cancelled(Exception):
    pass


class MediaError(Exception):
    """An error whose message is safe to show to the user."""


@dataclass
class Track:
    index: int  # position among streams of the same type, as in ffmpeg's 0:a:N
    language: str = ""
    title: str = ""
    codec: str = ""
    rate: int = 0  # audio only
    channels: int = 0

    @property
    def label(self) -> str:
        language = "" if self.language == "und" else LANGUAGES.get(self.language, self.language)
        name = " · ".join(part for part in (language, self.title) if part)
        return f"{self.index + 1}. {name}" if name else f"Track {self.index + 1}"


@dataclass
class MediaInfo:
    duration: float
    audio: list[Track] = field(default_factory=list)
    subtitles: list[Track] = field(default_factory=list)
    chapters: list[tuple[float, float, str]] = field(default_factory=list)  # start, end, title

    @property
    def default_audio(self) -> int:
        return next((t.index for t in self.audio if t.language in ("jpn", "ja", "jp")), 0)


@dataclass(frozen=True)
class Source:
    """Audio to read: a track of the user's file, or a cleaned copy of it."""

    path: Path
    track: int
    rate: int
    channels: int  # surround is read as stereo; mono stays mono
    input_args: tuple[str, ...] = ()

    @classmethod
    def of(cls, path: Path, track: Track) -> Source:
        return cls(path, track.index, min(track.rate, 48000), min(track.channels, 2))


def probe(path: Path) -> MediaInfo:
    try:
        with av.open(path) as c:
            def track(i, s):
                try:
                    codec = s.codec_context.name
                except AttributeError:
                    codec = ""
                return Track(i, (s.language or "").lower(), s.metadata.get("title", ""), codec)

            audio = [track(i, s) for i, s in enumerate(c.streams.audio)]
            subs = [track(i, s) for i, s in enumerate(c.streams.subtitles)]
            for t, s in zip(audio, c.streams.audio):
                t.rate = s.codec_context.sample_rate or 48000
                t.channels = s.codec_context.channels or 2
            duration = (c.duration or 0) / av.time_base
            offset = (c.start_time or 0) / av.time_base  # our clock starts at 0
            chapters = [
                (float(ch["start"] * ch["time_base"]) - offset, float(ch["end"] * ch["time_base"]) - offset,
                 ch["metadata"].get("title", ""))
                for ch in c.chapters()
            ]
    except (av.error.FFmpegError, OSError, ValueError) as e:
        raise MediaError("Can't read this file") from e
    if not audio:
        raise MediaError("No audio in this file")
    return MediaInfo(duration, audio, subs, chapters)


def ffmpeg_exe() -> str:
    return imageio_ffmpeg.get_ffmpeg_exe()


@contextmanager
def ffmpeg(args: list[str], **popen) -> Iterator[subprocess.Popen]:
    """Run ffmpeg; kill it if the body raises, raise MediaError if it fails."""
    popen.setdefault("stdin", subprocess.DEVNULL)
    if sys.platform == "win32":
        popen["creationflags"] = subprocess.CREATE_NO_WINDOW
    # stderr goes to a file: a pipe nobody reads can fill up and deadlock
    with tempfile.TemporaryFile() as err:
        cmd = [ffmpeg_exe(), "-hide_banner", "-nostats", "-loglevel", "error", "-y", *args]
        proc = subprocess.Popen(cmd, stderr=err, **popen)

        def message() -> str:
            err.seek(0)
            lines = err.read().decode("utf-8", "replace").strip().splitlines()
            return lines[-1] if lines else f"ffmpeg stopped with code {proc.returncode}"

        try:
            yield proc
            if proc.stdin:
                proc.stdin.close()
            if proc.wait() != 0:
                raise MediaError(message())
        except BrokenPipeError as e:  # the encoder died while we were writing
            proc.wait()
            raise MediaError(message()) from e
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            for pipe in (proc.stdin, proc.stdout):
                if pipe:
                    try:
                        pipe.close()
                    except OSError:
                        pass


def decode(
    source: Source, rate: int, channels: int, check: Callable[[], None] = lambda: None
) -> Iterator[np.ndarray]:
    """Yield float32 blocks shaped (samples, channels).

    first_pts/async keep the audio on the container's clock by filling late
    starts and holes with silence. Without that, subtitle times would be off.
    """
    layout = "mono" if channels == 1 else "stereo"
    af = f"aresample={rate}:async=1:first_pts=0:rematrix_maxval=1:out_chlayout={layout}"
    args = [*source.input_args, "-i", str(source.path), "-map", f"0:a:{source.track}", "-af", af, "-f", "f32le", "pipe:1"]
    frame = 4 * channels
    with ffmpeg(args, stdout=subprocess.PIPE) as proc:
        while data := proc.stdout.read(frame * 65536):
            check()
            usable = len(data) - len(data) % frame
            yield np.frombuffer(data[:usable], np.float32).reshape(-1, channels)


def cut_blocks(
    blocks: Iterator[np.ndarray], keep: list[Range], pause: float, rate: int
) -> Iterator[np.ndarray]:
    """Stream only the kept ranges, with tiny fades and pauses between them."""
    fade = max(1, int(FADE_SECONDS * rate))
    segments = [
        (round(s * rate), round(e * rate), round(p * rate))
        for (s, e), p in zip(keep, pauses(keep, pause))
    ]
    i = pos = 0
    for block in blocks:
        end = pos + len(block)
        while i < len(segments):
            s, e, gap = segments[i]
            a, b = max(s, pos), min(e, end)
            if a < b:
                idx = np.arange(a, b)
                ramp = max(1, min(fade, (e - s) // 2))
                gain = np.clip(np.minimum(idx - s, e - 1 - idx) / ramp, 0, 1)
                yield block[a - pos : b - pos] * gain[:, None].astype(np.float32)
            if e > end:
                break
            if gap:
                yield np.zeros((gap, block.shape[1]), np.float32)
            i += 1
        pos = end


def export(
    source: Source,
    keep: list[Range],
    pause: float,
    fmt: str,
    out: Path,
    progress: Callable[[float], None] = lambda f: None,
    check: Callable[[], None] = lambda: None,
) -> float:
    """Write the condensed file and return its length in seconds."""
    rate, channels = source.rate, source.channels
    total = max(1, round(keep[-1][1] * rate))
    seen = written = 0

    def counted():
        nonlocal seen
        for block in decode(source, rate, channels, check):
            yield block
            seen += len(block)
            progress(min(1.0, seen / total))

    out.parent.mkdir(parents=True, exist_ok=True)
    # Write beside the target, then swap in, so a failure never leaves half a file
    fd, tmp = tempfile.mkstemp(prefix=".gyutto-", suffix=".part", dir=out.parent)
    os.close(fd)
    try:
        args = ["-f", "f32le", "-ar", str(rate), "-ac", str(channels), "-i", "pipe:0",
                "-metadata", f"title={out.stem}", *FORMATS[fmt][1], tmp]
        with ffmpeg(args, stdin=subprocess.PIPE) as enc:
            for block in cut_blocks(counted(), keep, pause, rate):
                enc.stdin.write(block.astype(np.float32).tobytes())
                written += len(block)
        if not written:
            raise MediaError("Nothing was left to save")
        if sys.platform != "win32":  # mkstemp files are private; use normal permissions
            umask = os.umask(0)
            os.umask(umask)
            os.chmod(tmp, 0o666 & ~umask)
        os.replace(tmp, out)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return written / rate


def extract_subtitle(path: Path, index: int) -> str:
    args = ["-i", str(path), "-map", f"0:s:{index}", "-c:s", "ass", "-f", "ass", "pipe:1"]
    with ffmpeg(args, stdout=subprocess.PIPE) as proc:
        return proc.stdout.read().decode("utf-8", "replace")
