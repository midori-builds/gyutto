# Gyutto ぎゅっと

Squeezes videos and audio down to just the spoken parts, for language immersion.
Runs on macOS (Apple Silicon) and Windows.

## Run it

1. Install [uv](https://docs.astral.sh/uv/), which fetches Python and everything else:
   - macOS: `brew install uv`
   - Windows: `winget install astral-sh.uv`
2. Open a terminal in this folder and run:

   ```
   uv run gyutto
   ```

The first run downloads the dependencies. FFmpeg comes with them.

## Use it

1. Drop files or folders onto the window.
2. Optionally, for each file:
   - pick the audio track (Japanese is chosen when it's labelled)
   - cut using subtitles instead of speech detection
   - press **Edit** to list sections to skip, such as the OP and ED
3. Press **Start**. Double-click a finished file's name to play the result.

Edits are remembered per file, so you can close the app and carry on later.

## If the result sounds off

| Problem | Change |
|---|---|
| Quiet lines are missing | Speech sensitivity: High |
| Music or noise is left in | Speech sensitivity: Low |
| Words are clipped | More padding |
| Choppy | A larger "Join lines closer than" |
| Lines run into each other | A longer pause |

Changing these and pressing Start again is quick, because speech detection isn't repeated
while the app stays open.

## Command line

```
uv run gyutto-cli "Episode 01.mkv" --skip 1:30-3:00 --format opus
uv run gyutto-cli --help
```

## Code layout

- `src/gyutto/core/`: all processing, with no UI code
  - `ranges.py`: the keep list, which every way of cutting feeds into
  - `vad.py`, `subs.py`: the two ways to find speech
  - `media.py`: reading, cutting and encoding
  - `pipeline.py`: runs one job from start to finish
  - `store.py`: remembers per-file edits
- `src/gyutto/ui/`: the PySide6 window
- `tests/`: run with `uv run pytest`

Speech detection uses [Silero VAD](https://github.com/snakers4/silero-vad) (MIT, licence in
`src/gyutto/data/`).
