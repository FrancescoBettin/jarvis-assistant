"""Crea il programma di installazione per il sistema su cui gira, in dist/.

    uv run --no-project --python 3.13 --with pyinstaller==6.22.3 installer/build.py

Contiene il codice dell'ultimo commit, non le modifiche in corso.
"""

import shutil
import subprocess
import sys
from pathlib import Path

import PyInstaller.__main__

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BUILD, DIST = HERE / "build", ROOT / "dist"
NAME = "Installa Jarvis"


def main() -> None:
    shutil.rmtree(BUILD, ignore_errors=True)
    BUILD.mkdir()
    package = BUILD / "jarvis.zip"
    subprocess.run(["git", "archive", "--format=zip", "-o", package, "HEAD"], cwd=ROOT, check=True)
    windows = sys.platform == "win32"
    uv = shutil.copy(Path(shutil.which("uv")).resolve(), BUILD / ("uv.exe" if windows else "uv"))

    options = ["--onefile", f"--icon={ROOT / 'src/jarvis/web/icon.ico'}"]
    if not windows:
        icon = BUILD / "icon.icns"
        source = ROOT / "src/jarvis/web/icon-512.png"
        subprocess.run(["sips", "-s", "format", "icns", source, "--out", icon], check=True)
        options = ["--onedir", f"--icon={icon}", "--osx-bundle-identifier=jarvis.installa"]
    PyInstaller.__main__.run(
        [
            str(HERE / "setup.py"),
            f"--name={NAME}",
            "--windowed",
            "--noconfirm",
            f"--add-data={package}:.",
            f"--add-binary={uv}:.",
            f"--distpath={DIST}",
            f"--workpath={BUILD}",
            f"--specpath={BUILD}",
            *options,
        ]
    )
    if not windows:
        volume = BUILD / "volume"
        volume.mkdir()
        shutil.copytree(DIST / f"{NAME}.app", volume / f"{NAME}.app", symlinks=True)
        subprocess.run(
            ["hdiutil", "create", "-volname", NAME, "-srcfolder", volume, "-ov", "-format", "UDZO",
             DIST / f"{NAME}.dmg"],
            check=True,
        )  # fmt: skip


if __name__ == "__main__":
    main()
