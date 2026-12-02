#!/usr/bin/env python3
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import lib

SESSIONS_DIR = lib.PROJECT_DIR / "sessions"
PICKER_SCRIPT = lib.PROJECT_DIR / "picker.py"
DEFAULT_PICKER_APP_ID = "org.omarchy.kotodama-picker"

BACK_TO_SESSIONS = "<- back to sessions"
QUIT = "<- quit"


def _picker_app_id():
    return os.environ.get("KOTODAMA_PICKER_APP_ID", DEFAULT_PICKER_APP_ID).strip() or DEFAULT_PICKER_APP_ID


def _floating_terminal_command(app_id, script_args):
    if shutil.which("omarchy-launch-terminal"):
        return [
            "omarchy-launch-terminal",
            f"--dir={lib.PROJECT_DIR}",
            f"--app-id={app_id}",
            "--",
            *script_args,
        ]
    if shutil.which("xdg-terminal-exec"):
        return ["xdg-terminal-exec", f"--app-id={app_id}", "--", *script_args]
    if shutil.which("kitty"):
        return ["kitty", "--class", app_id, "--", *script_args]
    if shutil.which("foot"):
        return ["foot", f"--app-id={app_id}", *script_args]
    if shutil.which("alacritty"):
        return ["alacritty", "--class", app_id, "-e", *script_args]
    return None


def _pid_alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _picker_env():
    env = os.environ.copy()
    if env.get("NO_COLOR") == "1" and env.get("PAGER") == "cat":
        env.pop("NO_COLOR", None)
        env.pop("PAGER", None)
        if env.get("GIT_PAGER") == "cat":
            env.pop("GIT_PAGER", None)
    return env


def terminal_pick(options, prompt, *, header=None, timeout=None):
    """Pick an option inside a floating terminal window.

    Returns ``(choice, status)`` where ``status`` is ``"selected"``,
    ``"timeout"``, or ``"cancelled"``.
    """
    if not options:
        return None, "cancelled"

    app_id = _picker_app_id()
    with tempfile.TemporaryDirectory(prefix="kotodama-pick-") as tmp:
        job_dir = Path(tmp)
        (job_dir / "request.json").write_text(
            json.dumps(
                {
                    "options": list(options),
                    "prompt": prompt,
                    "header": header,
                    "timeout": timeout,
                }
            )
        )
        cmd = _floating_terminal_command(
            app_id,
            [sys.executable, str(PICKER_SCRIPT), str(job_dir)],
        )
        if cmd is None:
            raise RuntimeError("Floating terminal picker requires omarchy-launch-terminal or a terminal emulator.")

        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=_picker_env(),
            start_new_session=True,
        )

        result_path = job_dir / "result.json"
        pid_path = job_dir / "picker.pid"
        started_at = time.monotonic()
        picker_pid = None

        while True:
            if result_path.exists():
                try:
                    data = json.loads(result_path.read_text())
                except (OSError, ValueError):
                    return None, "cancelled"
                choice = data.get("choice")
                status = data.get("status") or ("selected" if choice else "cancelled")
                return (choice or None), status

            if picker_pid is None and pid_path.exists():
                try:
                    picker_pid = int(pid_path.read_text().strip())
                except (OSError, ValueError):
                    picker_pid = None

            if picker_pid is not None and not _pid_alive(picker_pid):
                # Give atomic result write a tiny moment before concluding cancellation.
                time.sleep(0.05)
                if result_path.exists():
                    continue
                return None, "cancelled"

            if picker_pid is None and time.monotonic() - started_at > 10.0:
                if proc.poll() is not None:
                    return None, "cancelled"
                if time.monotonic() - started_at > 15.0:
                    return None, "cancelled"

            time.sleep(0.05)


def rofi_pick(options, prompt, *, header=None, timeout=None):
    """Select an option in a floating terminal window."""
    choice, _ = terminal_pick(options, prompt, header=header, timeout=timeout)
    return choice


def session_summary(sdir):
    n_shots = len(list((sdir / "screenshots").glob("*.png"))) if (sdir / "screenshots").exists() else 0
    n_texts = len(list((sdir / "transcripts").glob("*.txt"))) if (sdir / "transcripts").exists() else 0
    return f"{sdir.name}  —  {n_shots} screenshot(s), {n_texts} transcript(s)"


def view_and_copy_screenshots(shots):
    lib.notify("Screenshots", "Left/Right arrows to browse, Enter to copy the shown one and close, q to close without copying")
    subprocess.run(
        [
            "imv",
            "-f",
            "-c",
            'bind <Return> exec wl-copy < "$imv_current_file" && kill $imv_pid',
            *[str(p) for p in shots],
        ]
    )


def copy_transcript(path):
    text = path.read_text()
    lib.copy_to_clipboard(text)
    preview = text if len(text) < 120 else text[:117] + "..."
    lib.notify("Copied to clipboard", preview)


def browse_session(sid, sdir):
    """Returns 'back' if the user asked to go back to the session list,
    or 'done' once an actual copy action has been taken."""
    while True:
        shots = sorted((sdir / "screenshots").glob("*.png")) if (sdir / "screenshots").exists() else []
        texts = sorted((sdir / "transcripts").glob("*.txt")) if (sdir / "transcripts").exists() else []

        options = []
        if shots:
            options.append(f"screenshots ({len(shots)}) - view & copy")
        for p in texts:
            preview = p.read_text().strip().replace("\n", " ")
            preview = preview if len(preview) < 60 else preview[:57] + "..."
            options.append(f"transcript {p.stem}: {preview}")
        options.append(BACK_TO_SESSIONS)

        choice = rofi_pick(options, sid)
        if not choice or choice == BACK_TO_SESSIONS:
            return "back"

        if choice.startswith("screenshots"):
            view_and_copy_screenshots(shots)
        else:
            stem = choice.split()[1].rstrip(":")
            copy_transcript(sdir / "transcripts" / f"{stem}.txt")
        return "done"


def main():
    while True:
        if not SESSIONS_DIR.exists():
            lib.notify("Sessions", "No sessions yet.")
            return
        sessions = sorted(SESSIONS_DIR.iterdir(), reverse=True)
        if not sessions:
            lib.notify("Sessions", "No sessions yet.")
            return

        labels = [session_summary(s) for s in sessions] + [QUIT]
        choice = rofi_pick(labels, "session")
        if not choice or choice == QUIT:
            return

        sid = choice.split()[0]
        result = browse_session(sid, SESSIONS_DIR / sid)
        if result == "done":
            return
        # else "back" -> loop and show the session list again


if __name__ == "__main__":
    main()
