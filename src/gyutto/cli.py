"""gyutto-cli: the same processing without the window."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .core import media, pipeline
from .core.edits import Edit, put
from .core.ranges import format_time, parse_time


def skip_range(text: str) -> tuple[float, float]:
    try:
        start, end = (parse_time(t) for t in text.split("-"))
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} should look like 1:30-3:00")
    if end <= start:
        raise argparse.ArgumentTypeError(f"{text!r} ends before it starts")
    return start, end


def benchmark() -> None:
    from .core import music

    print("Preparing the model...")
    model = music.simplify(music.ensure_model())
    print("Timing each option (this can take a minute)...")
    for name, (seconds, error) in music.benchmark(model).items():
        episode = seconds * 23 * 60 * music.RATE / music.CHUNK / 60
        print(f"  {name:20} {seconds:6.2f} s per chunk, up to {episode:4.1f} min for a "
              f"23-minute episode, error {error:.5f}")


def main() -> None:
    d = pipeline.Settings()
    p = argparse.ArgumentParser(description="Condense media down to just the speech.")
    p.add_argument("paths", nargs="*", type=Path, help="files or folders")
    p.add_argument("-f", "--format", choices=[f.lower() for f in media.FORMATS], default="mp3")
    p.add_argument("-o", "--output-dir", default="", help="default: next to each original")
    p.add_argument("--skip", type=skip_range, action="append", metavar="START-END",
                   help="e.g. 1:30-3:00; repeatable; applies to every file given")
    p.add_argument("--ignore-chapters", action="store_true",
                   help="keep OP/ED chapters, which are cut by default")
    p.add_argument("--subs", type=Path, help="cut by this subtitle file (single input only)")
    p.add_argument("--track", type=int, help="audio track number, starting at 1")
    p.add_argument("--padding", type=float, default=d.padding)
    p.add_argument("--join-gap", type=float, default=d.join_gap)
    p.add_argument("--pause", type=float, default=d.pause)
    p.add_argument("--threshold", type=float, default=d.threshold, help="0-1; lower finds more")
    p.add_argument("--remove-music", action="store_true",
                   help="keep only voices (slower; downloads a 64 MB model the first time)")
    p.add_argument("--benchmark", action="store_true",
                   help="time music removal on this machine's hardware, then exit")
    a = p.parse_args()
    if a.benchmark:
        return benchmark()

    fmt = next(f for f in media.FORMATS if f.lower() == a.format)
    settings = pipeline.Settings(fmt, a.output_dir, a.padding, a.join_gap, a.pause, a.threshold,
                                 a.remove_music)
    files = pipeline.collect(a.paths)
    if not files:
        p.error("no media files found")
    if a.subs and len(files) > 1:
        p.error("--subs works with a single file")

    failed = 0
    for path in files:
        job = pipeline.Job(path)
        try:
            job.load()
            if a.track is not None:
                if not 1 <= a.track <= len(job.info.audio):
                    raise media.MediaError(f"No audio track {a.track}")
                job.audio_track = a.track - 1
            if a.subs:
                job.source = f"file:{a.subs.resolve()}"
            if a.ignore_chapters:
                job.edits = tuple(e for e in job.edits if e.origin != "chapter")
            for start, end in a.skip or []:
                job.edits = put(job.edits, Edit(start, end))
            pipeline.run(job, settings)
            print(f"{path.name}: {format_time(round(job.in_length))} -> "
                  f"{format_time(round(job.out_length))}  {job.output}")
        except (media.MediaError, OSError) as e:
            failed += 1
            print(f"{path.name}: {e}", file=sys.stderr)
        job.forget_audio()
    sys.exit(bool(failed))


if __name__ == "__main__":
    main()
