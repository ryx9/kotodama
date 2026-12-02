import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import dictate
import picker
import session_browser
import t3_bridge


class PickerTests(unittest.TestCase):
    def test_terminal_response_detection_distinguishes_auto_replies_from_keys(self):
        self.assertTrue(picker.is_terminal_response(b"\x1b]11;rgb:1e1e/1e1e/2e2e\x07"))
        self.assertTrue(picker.is_terminal_response(b"\x1b]11;rgb:1e1e/1e1e/2e2e\x1b\\"))
        self.assertTrue(picker.is_terminal_response(b"\x1b[12;34R"))
        self.assertTrue(picker.is_terminal_response(b"\x1b[?62;22c"))
        self.assertTrue(picker.is_terminal_response(b"\x1b[I"))

        # Real user keypresses must disarm the idle timeout.
        self.assertFalse(picker.is_terminal_response(b"\r"))
        self.assertFalse(picker.is_terminal_response(b"a"))
        self.assertFalse(picker.is_terminal_response(b"\x1b"))
        self.assertFalse(picker.is_terminal_response(b"\x1b[A"))
        self.assertFalse(picker.is_terminal_response(b"\x1b[B"))
        self.assertFalse(picker.is_terminal_response(b"\x03"))

    def test_terminal_pick_uses_floating_terminal_and_reads_result(self):
        launched = {}

        def fake_popen(cmd, **kwargs):
            launched["cmd"] = cmd
            job_dir = Path(cmd[-1])
            request = json.loads((job_dir / "request.json").read_text())
            launched["request"] = request
            (job_dir / "picker.pid").write_text(str(os.getpid()))
            (job_dir / "result.json").write_text(
                json.dumps({"choice": "Chat B", "status": "selected"})
            )
            return SimpleNamespace(poll=lambda: 0)

        with (
            patch.object(
                session_browser.shutil,
                "which",
                side_effect=lambda name: "/usr/bin/omarchy-launch-terminal"
                if name == "omarchy-launch-terminal"
                else None,
            ),
            patch.object(session_browser.subprocess, "Popen", side_effect=fake_popen),
        ):
            choice, status = session_browser.terminal_pick(
                ["Chat A", "Chat B"],
                "Kotodama chat",
                header="Pick one",
                timeout=8.0,
            )

        self.assertEqual(choice, "Chat B")
        self.assertEqual(status, "selected")
        self.assertEqual(launched["cmd"][0], "omarchy-launch-terminal")
        self.assertIn("--app-id=org.omarchy.kotodama-picker", launched["cmd"])
        self.assertEqual(launched["request"]["options"], ["Chat A", "Chat B"])
        self.assertEqual(launched["request"]["timeout"], 8.0)

    def test_rofi_pick_delegates_to_terminal_pick(self):
        with patch.object(
            session_browser, "terminal_pick", return_value=("Item 1", "selected")
        ) as pick:
            result = session_browser.rofi_pick(["Item 1"], "Prompt")
        self.assertEqual(result, "Item 1")
        pick.assert_called_once_with(["Item 1"], "Prompt", header=None, timeout=None)


class T3FocusAndPromptTests(unittest.TestCase):
    def test_is_t3_focused_requires_t3_window_on_active_workspace(self):
        t3_win = json.dumps(
            {
                "class": "com.t3tools.T3Code",
                "mapped": True,
                "hidden": False,
                "workspace": {"id": 1},
            }
        )
        ws1 = json.dumps({"id": 1})
        ws2 = json.dumps({"id": 2})
        zen_win = json.dumps(
            {
                "class": "zen",
                "mapped": True,
                "hidden": False,
                "workspace": {"id": 2},
            }
        )

        with patch.object(t3_bridge.shutil, "which", return_value="/usr/bin/hyprctl"):
            with patch.object(
                t3_bridge,
                "_run",
                side_effect=[
                    SimpleNamespace(returncode=0, stdout=t3_win),
                    SimpleNamespace(returncode=0, stdout=ws1),
                ],
            ):
                self.assertTrue(t3_bridge.is_t3_focused())

            # Different workspace -> False
            with patch.object(
                t3_bridge,
                "_run",
                side_effect=[
                    SimpleNamespace(returncode=0, stdout=t3_win),
                    SimpleNamespace(returncode=0, stdout=ws2),
                ],
            ):
                self.assertFalse(t3_bridge.is_t3_focused())

            # Non-T3 window -> False
            with patch.object(
                t3_bridge,
                "_run",
                side_effect=[
                    SimpleNamespace(returncode=0, stdout=zen_win),
                    SimpleNamespace(returncode=0, stdout=ws2),
                ],
            ):
                self.assertFalse(t3_bridge.is_t3_focused())

    def test_prompt_kotodama_chat_defaults_to_new_on_timeout(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            with (
                patch.object(t3_bridge, "KOTODAMA_PROJECT", root),
                patch.object(
                    t3_bridge,
                    "list_kotodama_threads",
                    return_value=[("Chat 1 — idle — tid-1", "tid-1", "Chat 1")],
                ),
                patch.object(t3_bridge, "active_thread", return_value="tid-1"),
                patch("session_browser.terminal_pick", return_value=(None, "timeout")) as pick,
                patch.object(t3_bridge.lib, "notify") as notify,
            ):
                result = t3_bridge.prompt_kotodama_chat(timeout=8.0)

        self.assertEqual(result["delivery"], "t3")
        self.assertEqual(result["route"], "new")
        self.assertIsNone(result["thread_id"])
        self.assertEqual(result["status"], "timeout")
        options = pick.call_args.args[0]
        self.assertEqual(options[0], t3_bridge.NEW_CHAT_LABEL)
        self.assertTrue(options[1].startswith("★ "))
        self.assertEqual(options[-1], t3_bridge.CLIPBOARD_ONLY_LABEL)
        notify.assert_called_once()

    def test_prompt_kotodama_chat_pins_selected_existing_chat(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            state_dir = root / ".state"
            with (
                patch.object(t3_bridge, "KOTODAMA_PROJECT", root),
                patch.object(t3_bridge, "STATE_DIR", state_dir),
                patch.object(t3_bridge, "ACTIVE_THREAD", state_dir / "active-thread"),
                patch.object(t3_bridge, "NEXT_ROUTE", state_dir / "next-route"),
                patch.object(
                    t3_bridge,
                    "list_kotodama_threads",
                    return_value=[("Chat 1 — idle — tid-1", "tid-1", "Chat 1")],
                ),
                patch.object(t3_bridge, "active_thread", return_value=None),
                patch(
                    "session_browser.terminal_pick",
                    return_value=("Chat 1 — idle — tid-1", "selected"),
                ),
                patch.object(t3_bridge.lib, "notify"),
            ):
                result = t3_bridge.prompt_kotodama_chat(timeout=8.0)

            self.assertEqual(result["delivery"], "t3")
            self.assertEqual(result["route"], "active")
            self.assertEqual(result["thread_id"], "tid-1")
            self.assertEqual((state_dir / "active-thread").read_text(), "tid-1")

    def test_dictation_pastes_into_t3_when_focused_without_prompting(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            wav = root / "dictation.wav"
            wav.write_bytes(b"x" * 2048)
            pid_file = root / "dictation.pid"
            route_file = root / "dictation.route"
            project_file = root / "dictation.project"
            pending_dir = root / "pending"
            pid_file.write_text("123")
            route_file.write_text("active")
            project_file.write_text(str(root))

            with (
                patch.object(dictate, "WAV_FILE", wav),
                patch.object(dictate, "PID_FILE", pid_file),
                patch.object(dictate, "ROUTE_FILE", route_file),
                patch.object(dictate, "PROJECT_FILE", project_file),
                patch.object(dictate, "PENDING_DIR", pending_dir),
                patch.object(dictate.lib, "stop_pw_record"),
                patch.object(dictate.t3_bridge, "is_t3_focused", return_value=True),
                patch.object(dictate.t3_bridge, "prompt_kotodama_chat") as prompt,
                patch.object(dictate.jobs, "submit") as submit,
            ):
                dictate.stop_recording_and_process()

            prompt.assert_not_called()
            submit.assert_called_once()
            self.assertEqual(submit.call_args.kwargs["delivery"], "paste-t3")

    def test_dictation_prompts_for_kotodama_chat_when_t3_not_focused(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            wav = root / "dictation.wav"
            wav.write_bytes(b"x" * 2048)
            pid_file = root / "dictation.pid"
            route_file = root / "dictation.route"
            project_file = root / "dictation.project"
            pending_dir = root / "pending"
            pid_file.write_text("123")
            route_file.write_text("active")
            project_file.write_text(str(root))

            prompt_result = {
                "delivery": "t3",
                "route": "active",
                "project": str(root / "kotodama"),
                "thread_id": "tid-42",
                "status": "selected",
            }
            with (
                patch.object(dictate, "WAV_FILE", wav),
                patch.object(dictate, "PID_FILE", pid_file),
                patch.object(dictate, "ROUTE_FILE", route_file),
                patch.object(dictate, "PROJECT_FILE", project_file),
                patch.object(dictate, "PENDING_DIR", pending_dir),
                patch.object(dictate.lib, "stop_pw_record"),
                patch.object(dictate.t3_bridge, "is_t3_focused", return_value=False),
                patch.object(
                    dictate.t3_bridge, "prompt_kotodama_chat", return_value=prompt_result
                ) as prompt,
                patch.object(dictate.jobs, "submit") as submit,
            ):
                dictate.stop_recording_and_process()

            prompt.assert_called_once()
            submit.assert_called_once()
            self.assertEqual(submit.call_args.kwargs["delivery"], "t3")
            self.assertEqual(submit.call_args.kwargs["thread_id"], "tid-42")
            self.assertEqual(submit.call_args.kwargs["project"], str(root / "kotodama"))

    def test_process_recording_paste_t3_does_not_call_t3_send(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            pending = root / "pending" / "recording.wav"
            pending.parent.mkdir()
            pending.write_bytes(b"recorded audio")
            archive = root / "archive"

            with (
                patch.object(dictate, "ARCHIVE_DIR", archive),
                patch.object(dictate.lib, "PROJECT_DIR", root),
                patch.object(dictate.lib, "KEEP_AUDIO", True),
                patch.object(dictate.lib, "transcribe_and_clean", return_value="dictated text"),
                patch.object(dictate.lib, "notify") as notify,
                patch.object(dictate.lib, "log"),
                patch.object(
                    dictate.t3_bridge, "paste_into_focused_t3", return_value=True
                ) as paste,
                patch.object(dictate.t3_bridge, "send") as send,
            ):
                dictate.process_recording(pending, delivery="paste-t3")

            paste.assert_called_once_with("dictated text")
            send.assert_not_called()
            notify.assert_any_call("Pasted into T3", "dictated text")


    def test_make_dictation_title_uses_vn_prefix_and_task_summary(self):
        self.assertEqual(
            dictate.make_dictation_title(
                "Hey, can you please fix the floating terminal picker timeout?"
            ),
            "VN: Fix the floating terminal picker timeout?",
        )
        self.assertEqual(
            dictate.make_dictation_title(
                "Refactor the auth middleware. Also update the README."
            ),
            "VN: Refactor the auth middleware",
        )
        long_title = dictate.make_dictation_title(
            "Create a PDF with two columns: one for the ticket and the other for the student name to whom the ticket is assigned."
        )
        self.assertTrue(long_title.startswith("VN: Create a PDF with two columns"))
        self.assertTrue(long_title.endswith("…"))
        self.assertLessEqual(len(long_title), dictate._TITLE_MAX_LEN)
        self.assertEqual(dictate.make_dictation_title("   "), "VN: New task")

    def test_process_recording_sends_vn_task_title_instead_of_voice_dictation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            pending = root / "pending" / "recording.wav"
            pending.parent.mkdir()
            pending.write_bytes(b"recorded audio")
            archive = root / "archive"

            with (
                patch.object(dictate, "ARCHIVE_DIR", archive),
                patch.object(dictate.lib, "PROJECT_DIR", root),
                patch.object(dictate.lib, "KEEP_AUDIO", True),
                patch.object(
                    dictate.lib,
                    "transcribe_and_clean",
                    return_value="Please add retry logic to the webhook handler.",
                ),
                patch.object(dictate.lib, "copy_to_clipboard"),
                patch.object(dictate.lib, "notify"),
                patch.object(dictate.lib, "log"),
                patch.object(dictate.t3_bridge, "send") as send,
            ):
                dictate.process_recording(pending, route="new", delivery="t3")

            send.assert_called_once()
            self.assertEqual(
                send.call_args.kwargs["title"],
                "VN: Add retry logic to the webhook handler",
            )


if __name__ == "__main__":
    unittest.main()
