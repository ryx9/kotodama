import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import dictate
import lib
import session


class DictationAudioTests(unittest.TestCase):
    def test_failed_dictation_retry_keeps_its_original_t3_project(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            failed = root / "failed"
            failed.mkdir()
            wav = failed / "recording.wav"
            wav.write_bytes(b"saved audio")
            wav.with_suffix(".json").write_text(
                json.dumps({"route": "new", "project": str(root / "target")})
            )
            with (
                patch.object(dictate, "FAILED_DIR", failed),
                patch.object(dictate, "PENDING_DIR", root / "pending"),
                patch.object(dictate, "process_recording") as process,
            ):
                dictate.retry_failed()

            process.assert_called_once_with(
                wav, route="new", project=str(root / "target")
            )

    def test_recording_refuses_to_overwrite_existing_audio(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            wav = Path(temp_dir) / "recording.wav"
            wav.write_bytes(b"keep this audio")
            with patch.object(lib.subprocess, "Popen") as popen:
                with self.assertRaises(FileExistsError):
                    lib.start_pw_record(wav)
            popen.assert_not_called()
            self.assertEqual(wav.read_bytes(), b"keep this audio")

    def test_short_dictation_is_moved_to_failed_storage(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            wav = root / "recording.wav"
            wav.write_bytes(b"short audio")
            pid_file = root / "dictation.pid"
            route_file = root / "dictation.route"
            project_file = root / "dictation.project"
            failed_dir = root / "failed"
            pid_file.write_text("123")
            route_file.write_text("active")
            project_file.write_text(str(root / "target"))

            with (
                patch.object(dictate, "WAV_FILE", wav),
                patch.object(dictate, "PID_FILE", pid_file),
                patch.object(dictate, "ROUTE_FILE", route_file),
                patch.object(dictate, "PROJECT_FILE", project_file),
                patch.object(dictate, "FAILED_DIR", failed_dir),
                patch.object(dictate.lib, "PROJECT_DIR", root),
                patch.object(dictate.lib, "stop_pw_record"),
                patch.object(dictate.lib, "notify"),
                patch.object(dictate.lib, "log"),
            ):
                dictate.stop_recording_and_process()

            recovered = list(failed_dir.glob("*.wav"))
            self.assertEqual(len(recovered), 1)
            self.assertEqual(recovered[0].read_bytes(), b"short audio")
            self.assertEqual(
                json.loads(recovered[0].with_suffix(".json").read_text())["project"],
                str(root / "target"),
            )
            self.assertFalse(wav.exists())

    def test_short_session_segment_is_kept_for_session_archival(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            wav = root / "segment.wav"
            wav.write_bytes(b"short session audio")
            pid_file = root / "session.pid"
            pid_file.write_text("123")

            with (
                patch.object(session, "WAV_FILE", wav),
                patch.object(session, "PID_FILE", pid_file),
                patch.object(session.lib, "stop_pw_record"),
                patch.object(session.lib, "log"),
            ):
                result = session.stop_recording_segment()

            self.assertEqual(result, wav)
            self.assertEqual(wav.read_bytes(), b"short session audio")

    def test_session_retry_keeps_its_original_t3_project(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            session_dir = root / "session-1"
            audio_dir = session_dir / "audio"
            audio_dir.mkdir(parents=True)
            wav = audio_dir / "001.wav"
            wav.write_bytes(b"saved audio")
            wav.with_suffix(".json").write_text(
                json.dumps({"route": "new", "project": str(root / "target")})
            )
            (session_dir / "transcripts").mkdir()

            with (
                patch.object(session, "SESSIONS_DIR", root),
                patch.object(session, "finalize") as finalize,
            ):
                session.retry_pending("session-1")

            finalize.assert_called_once_with(
                "session-1",
                "001",
                wav,
                route="new",
                project=str(root / "target"),
            )

    def test_successful_transcription_archives_audio_before_t3_delivery(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            pending = root / "pending" / "recording.wav"
            pending.parent.mkdir()
            pending.write_bytes(b"recorded audio")
            archive = root / "archive"

            def send(*args, **kwargs):
                archived = list(archive.glob("*.wav"))
                self.assertEqual(len(archived), 1)
                self.assertEqual(archived[0].read_bytes(), b"recorded audio")
                return None

            with (
                patch.object(dictate, "ARCHIVE_DIR", archive),
                patch.object(dictate.lib, "PROJECT_DIR", root),
                patch.object(dictate.lib, "KEEP_AUDIO", True),
                patch.object(dictate.lib, "transcribe_and_clean", return_value="hello"),
                patch.object(dictate.lib, "copy_to_clipboard"),
                patch.object(dictate.lib, "notify"),
                patch.object(dictate.lib, "log"),
                patch.object(dictate.t3_bridge, "send", side_effect=send),
            ):
                dictate.process_recording(pending)

            self.assertFalse(pending.exists())
            self.assertEqual(len(list(archive.glob("*.wav"))), 1)

    def test_no_speech_still_archives_audio(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            pending = root / "pending" / "recording.wav"
            pending.parent.mkdir()
            pending.write_bytes(b"quiet audio")
            archive = root / "archive"

            with (
                patch.object(dictate, "ARCHIVE_DIR", archive),
                patch.object(dictate.lib, "PROJECT_DIR", root),
                patch.object(dictate.lib, "KEEP_AUDIO", True),
                patch.object(dictate.lib, "transcribe_and_clean", return_value=None),
                patch.object(dictate.lib, "notify"),
                patch.object(dictate.lib, "log"),
            ):
                dictate.process_recording(pending)

            archived = list(archive.glob("*.wav"))
            self.assertEqual(len(archived), 1)
            self.assertEqual(archived[0].read_bytes(), b"quiet audio")


if __name__ == "__main__":
    unittest.main()
