#!/usr/bin/env python3
"""Use Omarchy's screenshot flow and copy its result into Kotodama's workspace."""
import argparse
import os
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

import lib

SCREENSHOT_DIR = Path(
    os.environ.get("OMASNAP_SCREENSHOT_DIR")
    or os.environ.get("OMARCHY_SCREENSHOT_DIR")
    or Path.home() / "Pictures" / "Screenshots"
).expanduser()


def _clipboard_image():
    if not shutil.which("wl-paste"):
        return None
    result = subprocess.run(
        ["wl-paste", "--type", "image/png"],
        capture_output=True,
        check=False,
        timeout=5,
    )
    return result.stdout if result.returncode == 0 and result.stdout else None


def capture_screenshot(target_path=None):
    if not shutil.which("omarchy"):
        raise RuntimeError("Omarchy screenshot capture requires the omarchy command.")
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    before = {
        path: path.stat().st_mtime_ns
        for path in SCREENSHOT_DIR.glob("*.png")
        if path.is_file()
    }
    previous_clipboard = _clipboard_image()
    result = subprocess.run(
        ["omarchy", "capture", "screenshot", "region"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode:
        detail = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(f"Omarchy screenshot capture failed: {detail or result.returncode}")

    candidates = [
        path
        for path in SCREENSHOT_DIR.glob("*.png")
        if path.is_file()
        and path.stat().st_mtime_ns > before.get(path, 0)
    ]
    source = max(candidates, key=lambda path: path.stat().st_mtime_ns) if candidates else None

    if source is None:
        image = _clipboard_image()
        if image and image != previous_clipboard:
            target_path = Path(target_path) if target_path else (
                lib.PROJECT_DIR
                / "screenshots"
                / f"{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}.png"
            )
            target_path.parent.mkdir(parents=True, exist_ok=True)
            target_path.write_bytes(image)
            return target_path
        return None

    if target_path is None:
        return source
    target_path = Path(target_path)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    if source.resolve() != target_path.resolve():
        shutil.copy2(source, target_path)
    return target_path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", nargs="?")
    args = parser.parse_args()
    path = capture_screenshot(args.target)
    if path:
        print(path)


if __name__ == "__main__":
    main()
