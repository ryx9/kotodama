import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import t3_bridge


class T3RoutingTests(unittest.TestCase):
    def test_latest_project_prefers_registry_and_falls_back_to_last_target(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            last_target = root / "last-target"
            registry_latest = root / "registry-latest"
            last_target.mkdir()
            registry_latest.mkdir()
            registered = t3_bridge.T3Project(
                "latest", "Latest", registry_latest, "2026-02-01", None
            )
            with (
                patch.object(t3_bridge, "LAST_PROJECT_FILE", root / "latest-project"),
                patch.object(t3_bridge, "list_t3_projects", return_value=[registered]),
            ):
                t3_bridge.LAST_PROJECT_FILE.write_text(str(last_target))
                self.assertEqual(t3_bridge.latest_project(), registry_latest)
                with patch.object(t3_bridge, "list_t3_projects", return_value=[]):
                    self.assertEqual(t3_bridge.latest_project(), last_target)

    def test_registry_projects_are_sorted_by_latest_activity(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            older = root / "older"
            newer = root / "newer"
            older.mkdir()
            newer.mkdir()
            database = root / "statev2.sqlite"
            with sqlite3.connect(database) as db:
                db.executescript(
                    """
                    CREATE TABLE projection_projects (
                        project_id TEXT, title TEXT, workspace_root TEXT,
                        pinned_at TEXT, updated_at TEXT, created_at TEXT,
                        deleted_at TEXT, archived_at TEXT,
                        default_model_selection_json TEXT
                    );
                    CREATE TABLE projection_threads (
                        project_id TEXT, updated_at TEXT, deleted_at TEXT
                    );
                    """
                )
                db.executemany(
                    "INSERT INTO projection_projects VALUES (?, ?, ?, NULL, ?, ?, NULL, NULL, NULL)",
                    [
                        ("old", "Older", str(older), "2026-01-01", "2025-01-01"),
                        ("new", "Newer", str(newer), "2026-02-01", "2025-01-01"),
                    ],
                )
            with patch.object(t3_bridge, "_registry_path", return_value=database):
                projects = t3_bridge.list_t3_projects()

            self.assertEqual([project.workspace_root for project in projects], [newer, older])

    def test_explicit_project_selection_overrides_latest(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            selected = root / "selected"
            selected.mkdir()
            with (
                patch.object(t3_bridge, "SELECTED_PROJECT_FILE", root / "selected-project"),
                patch.object(t3_bridge, "PROJECT", root),
                patch.object(t3_bridge, "list_t3_projects", return_value=[]),
                patch.dict("os.environ", {"KOTODAMA_T3_PROJECT": ""}),
            ):
                t3_bridge.SELECTED_PROJECT_FILE.write_text(str(selected))
                self.assertEqual(t3_bridge.target_project(), selected)

    def test_registered_project_model_overrides_kotodama_fallback(self):
        project = Path("/tmp/other-t3-project")
        info = t3_bridge.T3Project(
            "other",
            "Other",
            project,
            "2026-02-01",
            {"instanceId": "project-provider", "model": "project-model"},
        )
        with (
            patch.object(t3_bridge, "list_t3_projects", return_value=[info]),
            patch.dict(
                "os.environ",
                {
                    "KOTODAMA_T3_PROVIDER": "kotodama-provider",
                    "KOTODAMA_T3_MODEL": "kotodama-model",
                },
            ),
        ):
            self.assertEqual(
                t3_bridge._model_flags(project),
                ["--provider", "project-provider", "--model", "project-model"],
            )

    def test_project_picker_persists_an_explicit_project_choice(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            latest = root / "latest"
            selected = root / "selected"
            latest.mkdir()
            selected.mkdir()
            projects = [
                t3_bridge.T3Project("latest", "Latest", latest, "2026-02-01", None),
                t3_bridge.T3Project("selected", "Selected", selected, "2026-01-01", None),
            ]
            state_dir = root / ".state"
            selection_file = state_dir / "selected-project"
            with (
                patch.object(t3_bridge, "STATE_DIR", state_dir),
                patch.object(t3_bridge, "SELECTED_PROJECT_FILE", selection_file),
                patch.object(t3_bridge, "LAST_PROJECT_FILE", state_dir / "last-project"),
                patch.object(t3_bridge, "list_t3_projects", return_value=projects),
                patch.object(t3_bridge, "default_project", return_value=latest),
                patch("session_browser.rofi_pick", return_value=f"Selected — {selected}"),
                patch.object(t3_bridge.lib, "notify"),
            ):
                result = t3_bridge.select_project()
                self.assertEqual(t3_bridge.target_project(), selected)

            self.assertEqual(result, selected)
            self.assertEqual(selection_file.read_text(), str(selected))

    def test_new_kotodama_thread_defaults_to_antigravity(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            state_dir = Path(temp_dir)
            with (
                patch.object(t3_bridge, "STATE_DIR", state_dir),
                patch.object(t3_bridge, "ACTIVE_THREAD", state_dir / "active-thread"),
                patch.object(t3_bridge, "PROJECT", state_dir / "project"),
                patch.object(t3_bridge, "KOTODAMA_PROJECT", state_dir / "project"),
                patch.object(t3_bridge, "LAST_PROJECT_FILE", state_dir / "latest-project"),
                patch.object(t3_bridge, "SELECTED_PROJECT_FILE", state_dir / "selected-project"),
                patch.object(t3_bridge, "list_t3_projects", return_value=[]),
                patch.object(t3_bridge, "_default_antigravity_model", return_value="gemini-4-neon"),
                patch.dict(
                    "os.environ",
                    {"KOTODAMA_T3_PROVIDER": "", "KOTODAMA_T3_MODEL": ""},
                ),
                patch.object(
                    t3_bridge,
                    "_run",
                    return_value=SimpleNamespace(
                        stdout=json.dumps({"threadId": "thread-1"})
                    ),
                ) as run,
            ):
                thread_id = t3_bridge._start_thread("hello", "Kotodama test")

            self.assertEqual(thread_id, "thread-1")
            self.assertEqual((state_dir / "active-thread").read_text(), "thread-1")
            command = run.call_args.args[0]
            self.assertEqual(command[3:7], ["--provider", "antigravity", "--model", "gemini-4-neon"])

    def test_active_thread_does_not_guess_from_latest_project_thread(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            state_dir = Path(temp_dir)
            with (
                patch.object(t3_bridge, "STATE_DIR", state_dir),
                patch.object(t3_bridge, "ACTIVE_THREAD", state_dir / "active-thread"),
                patch.object(t3_bridge, "KOTODAMA_PROJECT", state_dir),
                patch.object(t3_bridge, "_run") as run,
            ):
                self.assertIsNone(t3_bridge.active_thread(state_dir))
            run.assert_not_called()

    def test_select_active_thread_pins_the_user_choice(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            state_dir = Path(temp_dir)
            label = "Current chat — idle — thread-1"
            payload = [{"threadId": "thread-1234", "title": "Current chat", "status": "idle"}]
            with (
                patch.object(t3_bridge, "STATE_DIR", state_dir),
                patch.object(t3_bridge, "ACTIVE_THREAD", state_dir / "active-thread"),
                patch.object(t3_bridge, "NEXT_ROUTE", state_dir / "next-route"),
                patch.object(t3_bridge, "KOTODAMA_PROJECT", state_dir),
                patch.object(t3_bridge, "target_project", return_value=state_dir),
                patch.object(
                    t3_bridge,
                    "_run",
                    return_value=SimpleNamespace(stdout=json.dumps(payload)),
                ),
                patch("session_browser.rofi_pick", return_value=label),
                patch.object(t3_bridge.lib, "notify"),
            ):
                selected = t3_bridge.select_active_thread()

            self.assertEqual(selected, "thread-1234")
            self.assertEqual((state_dir / "active-thread").read_text(), "thread-1234")

    def test_external_project_active_route_always_starts_a_new_chat(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            kotodama = root / "kotodama"
            external = root / "external"
            kotodama.mkdir()
            external.mkdir()
            with (
                patch.object(t3_bridge, "KOTODAMA_PROJECT", kotodama),
                patch.object(t3_bridge, "STATE_DIR", root / ".state"),
                patch.object(t3_bridge, "LAST_PROJECT_FILE", root / ".state/latest-project"),
                patch.object(t3_bridge, "target_project", return_value=external),
                patch.object(t3_bridge, "active_thread") as active_thread,
                patch.object(t3_bridge, "_start_thread", return_value="new-thread") as start,
                patch.object(t3_bridge.lib, "notify"),
            ):
                result = t3_bridge.send("send to this project", route="active")

            self.assertEqual(result, "new-thread")
            active_thread.assert_not_called()
            start.assert_called_once_with(
                "send to this project", "send to this project", project=external
            )

    def test_capture_targets_selected_project_and_includes_absolute_image_path(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            project = root / "external"
            project.mkdir()
            screenshot = root / "capture.png"
            screenshot.write_bytes(b"png")
            with (
                patch.object(
                    t3_bridge,
                    "_run",
                    return_value=SimpleNamespace(stdout="recognized text", returncode=0),
                ),
                patch.object(t3_bridge, "send", return_value="thread-1") as send,
            ):
                result = t3_bridge.send_capture(
                    screenshot, project=project, context="User screenshot"
                )

            self.assertEqual(result, "thread-1")
            message = send.call_args.args[0]
            self.assertIn(str(screenshot), message)
            self.assertNotIn("in the Kotodama project", message)
            self.assertEqual(send.call_args.kwargs["project"], project)

    def test_failed_delivery_is_kept_in_the_local_outbox(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            state_dir = Path(temp_dir)
            project = state_dir / "project"
            project.mkdir()
            with (
                patch.object(t3_bridge, "STATE_DIR", state_dir),
                patch.object(t3_bridge, "OUTBOX_DIR", state_dir / "t3-outbox"),
                patch.object(t3_bridge, "KOTODAMA_PROJECT", project),
                patch.object(t3_bridge, "target_project", return_value=project),
                patch.object(t3_bridge, "active_thread", side_effect=OSError("T3 offline")),
                patch.object(t3_bridge.lib, "notify"),
                patch.object(t3_bridge.lib, "log"),
            ):
                result = t3_bridge.send("keep this capture", route="active")

            self.assertIsNone(result)
            saved = list((state_dir / "t3-outbox").glob("*.txt"))
            self.assertEqual(len(saved), 1)
            self.assertEqual(saved[0].read_text(), "keep this capture")
            metadata = json.loads(saved[0].with_suffix(".json").read_text())
            self.assertEqual(metadata["project"], str(project))
            self.assertEqual(metadata["route"], "active")


if __name__ == "__main__":
    unittest.main()
