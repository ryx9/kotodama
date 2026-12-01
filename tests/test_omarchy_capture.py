import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import omarchy_capture


class OmarchyCaptureTests(unittest.TestCase):
    def test_uses_omarchy_and_copies_its_saved_image_to_target(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source_dir = root / "Pictures" / "Screenshots"
            source_dir.mkdir(parents=True)
            target = root / "kotodama" / "session" / "001.png"
            source = source_dir / "20261202-001.png"

            def capture(command, **_kwargs):
                self.assertEqual(command[:4], ["omarchy", "capture", "screenshot", "region"])
                source.write_bytes(b"png-capture")
                return SimpleNamespace(returncode=0, stdout="", stderr="")

            with (
                patch.object(omarchy_capture, "SCREENSHOT_DIR", source_dir),
                patch("omarchy_capture.shutil.which", return_value="/usr/bin/omarchy"),
                patch.object(omarchy_capture, "_clipboard_image", return_value=None),
                patch.object(omarchy_capture.subprocess, "run", side_effect=capture),
            ):
                result = omarchy_capture.capture_screenshot(target)

            self.assertEqual(result, target)
            self.assertEqual(target.read_bytes(), b"png-capture")

    def test_cancelled_capture_does_not_reuse_an_old_clipboard_image(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            source_dir = Path(temp_dir)
            with (
                patch.object(omarchy_capture, "SCREENSHOT_DIR", source_dir),
                patch("omarchy_capture.shutil.which", return_value="/usr/bin/omarchy"),
                patch.object(omarchy_capture, "_clipboard_image", return_value=b"old image"),
                patch.object(
                    omarchy_capture.subprocess,
                    "run",
                    return_value=SimpleNamespace(returncode=0, stdout="", stderr=""),
                ),
            ):
                self.assertIsNone(omarchy_capture.capture_screenshot())


if __name__ == "__main__":
    unittest.main()
