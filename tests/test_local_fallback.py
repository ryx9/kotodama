import unittest
from types import SimpleNamespace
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

    @patch.object(lib, "is_silent", return_value=False)
    @patch.object(lib, "groq_is_reachable", return_value=True)
    @patch.object(lib, "with_retries", side_effect=RuntimeError("invalid Groq key"))
    @patch.object(lib, "transcribe_local", return_value="offline words")
    def test_auto_mode_falls_back_on_groq_authentication_failure(
        self, local_transcribe, _retry, _reachable, _silent
    ):
        with patch.object(lib, "TRANSCRIPTION_MODE", "auto"):
            result = lib.transcribe_and_clean("/tmp/original-recording.wav")
        self.assertEqual(result, "offline words")
        local_transcribe.assert_called_once_with("/tmp/original-recording.wav")

    def test_voxtype_receives_the_original_audio_file(self):
        with (
            patch.object(lib.shutil, "which", return_value="/usr/bin/fake"),
            patch.object(
                lib.subprocess,
                "run",
                return_value=SimpleNamespace(
                    returncode=0, stdout="offline words\n", stderr=""
                ),
            ) as run,
        ):
            result = lib.transcribe_local("/tmp/original-recording.wav")

        self.assertEqual(result, "offline words")
        self.assertEqual(
            run.call_args.args[0],
            ["voxtype", "transcribe", "/tmp/original-recording.wav"],
        )
        self.assertTrue(run.call_args.kwargs["capture_output"])


if __name__ == "__main__":
    unittest.main()
