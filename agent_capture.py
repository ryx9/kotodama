#!/usr/bin/env python3
"""Capture a screen region, OCR it locally, and route it to a T3 chat."""
import argparse
from datetime import datetime
from pathlib import Path

import lib
import omarchy_capture
import t3_bridge


def capture(route):
    output_dir = lib.PROJECT_DIR / "screenshots"
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}.png"
    path = omarchy_capture.capture_screenshot(path)
    if not path:
        return
    t3_bridge.send_capture(path, route=route, context="User-selected screenshot")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("route", choices=["active", "new"], nargs="?", default="active")
    args = parser.parse_args()
    capture(t3_bridge.consume_route(args.route))


if __name__ == "__main__":
    main()
