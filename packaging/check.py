"""Start the packaged app in self-test mode and fail if anything is missing from it."""

import subprocess
import sys
import tempfile
from pathlib import Path

dist = Path(__file__).parent.parent / "dist"
app = {
    "darwin": dist / "Gyutto.app/Contents/MacOS/Gyutto",
    "win32": dist / "Gyutto/Gyutto.exe",
}.get(sys.platform, dist / "Gyutto/Gyutto")

with tempfile.TemporaryDirectory() as folder:
    report = Path(folder) / "report.txt"
    code = subprocess.run([app, "--self-test", report], timeout=180).returncode
    print(report.read_text(encoding="utf-8") if report.exists() else "The app didn't get far enough to report")
sys.exit(code)
