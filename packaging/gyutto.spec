# Build with: uv run --group build pyinstaller packaging/gyutto.spec --noconfirm
# Result: dist/Gyutto.app on macOS, dist/Gyutto/ on Windows and Linux.
import sys
import tomllib
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

root = Path(SPECPATH).parent
version = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]

a = Analysis(
    [str(root / "packaging/launch.py")],
    pathex=[str(root / "src")],
    datas=collect_data_files("gyutto") + collect_data_files("certifi"),
    hiddenimports=["sounddevice", "onnx"],  # only imported when first needed
    excludes=["tkinter", "pytest"],
)
exe = EXE(
    PYZ(a.pure), a.scripts, exclude_binaries=True, name="Gyutto", console=False,
    icon=str(root / "packaging/icon.png"),
)
app = COLLECT(exe, a.binaries, a.datas, name="Gyutto")

if sys.platform == "darwin":
    app = BUNDLE(
        app, name="Gyutto.app", icon=str(root / "packaging/icon.png"),
        bundle_identifier="io.github.gyutto", version=version,
        info_plist={"NSRequiresAquaSystemAppearance": False, "LSMinimumSystemVersion": "14.0"},
    )
