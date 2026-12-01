import unittest
from unittest.mock import patch

import lib


class LocalFallbackTests(unittest.TestCase):
    @patch.object(lib, "is_silent", return_value=False)
    @patch.object(lib, "groq_is_reachable", return_value=False)
    @patch.object(lib, "transcribe_local", return_value="offline words")
    def test_auto_mode_uses_voxtype_when_groq_is_unavailable(
        self, local_transcribe, _reachable, _silent
    ):
        with patch.object(lib, "TRANSCRIPTION_MODE", "auto"):
            result = lib.transcribe_and_clean("/tmp/audio.wav")
        self.assertEqual(result, "offline words")
        local_transcribe.assert_called_once_with("/tmp/audio.wav")

    @patch.object(lib, "is_silent", return_value=False)
    @patch.object(lib, "groq_is_reachable", return_value=True)
    @patch.object(lib, "with_retries", side_effect=ConnectionError("offline"))
    @patch.object(lib, "transcribe_local", return_value="offline words")
    def test_network_failure_after_probe_falls_back_to_voxtype(
        self, local_transcribe, _retry, _reachable, _silent
    ):
        with patch.object(lib, "TRANSCRIPTION_MODE", "auto"):
            result = lib.transcribe_and_clean("/tmp/audio.wav")
        self.assertEqual(result, "offline words")
        local_transcribe.assert_called_once_with("/tmp/audio.wav")


if __name__ == "__main__":
    unittest.main()
