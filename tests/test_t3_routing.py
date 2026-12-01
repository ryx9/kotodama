import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import t3_bridge


class T3RoutingTests(unittest.TestCase):
    def test_new_thread_uses_project_defaults_without_global_agent_flags(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            state_dir = Path(temp_dir)
            with (
                patch.object(t3_bridge, "STATE_DIR", state_dir),
                patch.object(t3_bridge, "ACTIVE_THREAD", state_dir / "active-thread"),
                patch.object(t3_bridge, "PROJECT", state_dir / "project"),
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
            self.assertNotIn("--provider", command)
            self.assertNotIn("--model", command)

    def test_failed_delivery_is_kept_in_the_local_outbox(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            state_dir = Path(temp_dir)
            with (
                patch.object(t3_bridge, "STATE_DIR", state_dir),
                patch.object(t3_bridge, "OUTBOX_DIR", state_dir / "t3-outbox"),
                patch.object(t3_bridge, "active_thread", side_effect=OSError("T3 offline")),
                patch.object(t3_bridge.lib, "notify"),
                patch.object(t3_bridge.lib, "log"),
            ):
                result = t3_bridge.send("keep this capture", route="active")

            self.assertIsNone(result)
            saved = list((state_dir / "t3-outbox").glob("*.txt"))
            self.assertEqual(len(saved), 1)
            self.assertEqual(saved[0].read_text(), "keep this capture")


if __name__ == "__main__":
    unittest.main()
