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
   - press **Edit** to change what gets kept
3. Tick **Remove music** if you want the background music gone.
4. Press **Start**. Double-click a finished file's name to play the result.

Edits are remembered per file, so you can close the app and carry on later.

## Editing

In the edit window, lit up means you'll hear it.

- Drag across the waveform, then choose **Cut** (C) or **Keep** (K).
- Click a highlighted part and press Delete to cut it, or drag its edges.
- Drag the two flags on the ruler to set where the audio starts and ends.
- Space plays only the highlighted parts, so you hear the result.
- Pinch, or Ctrl/Cmd + scroll, to zoom. Shift + click extends the selection.

Chapters named OP, Opening, ED or Ending are cut automatically. Remove them from the list to
keep them. Your changes stay in place if you switch settings or subtitles.

## Removing music

This drops the background music. Some sound effects may go too. Singing counts as a voice,
so cut the OP, ED and insert songs yourself. The first run downloads a 64 MB model.
It's much slower than plain cutting. The app times your processor and graphics chip once, then
uses the fastest. `uv run gyutto-cli --benchmark` shows those times.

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

## Releases

`.github/workflows/tests.yml` tests every push on macOS and Windows. To make a release:

1. Raise the version with `uv version --bump minor` (or `patch`), then commit and push it.
2. Tag that commit with the same number and push the tag: `git tag v0.2.0`, `git push origin v0.2.0`
3. `release.yml` builds both apps and puts them in a draft release. Check it, then publish it.

The apps aren't signed, so macOS and Windows warn about them the first time they're opened.

## Code layout

- `src/gyutto/core/`: all processing, with no UI code
  - `ranges.py`: the keep list, which every way of cutting feeds into
  - `edits.py`: the user's cuts and keeps, and chapter detection
  - `playback.py`: waveform data and playback
  - `vad.py`, `subs.py`: the two ways to find speech
  - `music.py`: music removal
  - `media.py`: reading, cutting and encoding
  - `pipeline.py`: runs one job from start to finish
  - `store.py`: remembers per-file edits
- `src/gyutto/ui/`: the PySide6 window
- `tests/`: run with `uv run pytest`

Speech detection uses [Silero VAD](https://github.com/snakers4/silero-vad) (MIT, licence in
`src/gyutto/data/`).

Music removal uses the UVR-MDX-NET-Voc_FT model from
[Ultimate Vocal Remover](https://github.com/Anjok07/ultimatevocalremovergui) by Anjok07,
aufr33 and contributors, built on [MDX-Net](https://github.com/kuielab/mdx-net) by KUIELab.
The model is downloaded from UVR's own release page and isn't part of this repo.

Icons are from [Lucide](https://lucide.dev) (ISC, licence in `src/gyutto/data/icons/`).
