#!/usr/bin/env python3
"""Route Kotodama captures to a project-scoped T3 Code thread."""
import argparse
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import lib

PROJECT = Path(os.environ.get("KOTODAMA_T3_PROJECT", str(lib.PROJECT_DIR))).expanduser()
STATE_DIR = lib.STATE_DIR
ACTIVE_THREAD = STATE_DIR / "active-thread"
NEXT_ROUTE = STATE_DIR / "next-route"
OUTBOX_DIR = STATE_DIR / "t3-outbox"


def _run(args, *, input_text=None, check=True, timeout=45):
    return subprocess.run(
        args,
        input=input_text,
        text=True,
        capture_output=True,
        check=check,
        timeout=timeout,
    )


def set_next_route(route):
    if route not in {"active", "new"}:
        raise ValueError("Route must be active or new")
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    NEXT_ROUTE.write_text(route)
    lib.notify("T3 routing", f"Next Kotodama capture will use a {route} chat.")


def consume_route(default="active"):
    try:
        route = NEXT_ROUTE.read_text().strip()
    except FileNotFoundError:
        return default
    NEXT_ROUTE.unlink(missing_ok=True)
    return route if route in {"active", "new"} else default


def _thread_exists(thread_id):
    if not thread_id:
        return False
    result = _run(
        ["t3", "thread", "show", thread_id, "--json"],
        check=False,
        timeout=10,
    )
    return result.returncode == 0


def active_thread():
    try:
        pinned = ACTIVE_THREAD.read_text().strip()
    except FileNotFoundError:
        pinned = ""
    if _thread_exists(pinned):
        return pinned
    if pinned:
        ACTIVE_THREAD.unlink(missing_ok=True)
    return None


def select_active_thread():
    result = _run(
        ["t3", "thread", "list", "--project", str(PROJECT), "--json"],
        timeout=15,
    )
    payload = json.loads(result.stdout)
    threads = payload if isinstance(payload, list) else payload.get("threads", [])
    entries = []
    for thread in threads:
        thread_id = thread.get("threadId")
        if not thread_id:
            continue
        title = " ".join((thread.get("title") or "Untitled T3 chat").split())
        status = thread.get("status") or "unknown"
        label = f"{title[:64]} — {status} — {thread_id[:8]}"
        entries.append((label, thread_id, title))

    if not entries:
        lib.notify("T3 chats", "No chats exist in the Kotodama project yet.")
        return None

    from session_browser import rofi_pick

    choice = rofi_pick([label for label, _, _ in entries], "Kotodama T3 chat")
    selected = next((entry for entry in entries if entry[0] == choice), None)
    if selected is None:
        return None

    _, thread_id, title = selected
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    ACTIVE_THREAD.write_text(thread_id)
    NEXT_ROUTE.unlink(missing_ok=True)
    lib.notify("Kotodama active chat", title)
    return thread_id


def _start_thread(message, title):
    command = ["t3", "thread", "start"]
    provider = os.environ.get("KOTODAMA_T3_PROVIDER", "").strip()
    model = os.environ.get("KOTODAMA_T3_MODEL", "").strip()
    if provider or model:
        if not provider or not model:
            raise RuntimeError("Set both KOTODAMA_T3_PROVIDER and KOTODAMA_T3_MODEL, or neither.")
        command.extend(["--provider", provider, "--model", model])
    command.extend([str(PROJECT), "-", "--title", title, "--json"])
    result = _run(command, input_text=message, timeout=60)
    thread_id = json.loads(result.stdout).get("threadId")
    if not thread_id:
        raise RuntimeError(f"T3 did not return a thread ID: {result.stdout.strip()}")
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    ACTIVE_THREAD.write_text(thread_id)
    return thread_id


def _save_outbox(message, error):
    OUTBOX_DIR.mkdir(parents=True, exist_ok=True)
    path = OUTBOX_DIR / f"{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}.txt"
    path.write_text(message)
    lib.log(f"T3 delivery failed; saved message to {path}: {error}")
    lib.notify("T3 unavailable", f"Capture saved to {path.name}; see Kotodama's local outbox.")
    return path


def send(message, route="active", title=None, persist_on_failure=True):
    message = message.strip()
    if not message:
        return None
    if route not in {"active", "new"}:
        raise ValueError("Route must be active or new")
    first_line = next((line.strip() for line in message.splitlines() if line.strip()), "Kotodama capture")
    title = (title or first_line)[:80]
    try:
        if route == "new":
            thread_id = _start_thread(message, title)
        else:
            thread_id = active_thread()
            if thread_id:
                _run(
                    ["t3", "thread", "send", thread_id, "-"],
                    input_text=message,
                    timeout=60,
                )
            else:
                thread_id = _start_thread(message, title)
    except (OSError, subprocess.SubprocessError, ValueError, RuntimeError) as exc:
        detail = getattr(exc, "stderr", None) or getattr(exc, "stdout", None) or str(exc)
        if persist_on_failure:
            _save_outbox(message, detail)
        return None
    lib.notify("Sent to T3", f"Thread {thread_id[:8]}")
    return thread_id


def send_capture(path, *, route="active", context="Screenshot for analysis"):
    path = Path(path).resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Screenshot not found: {path}")
    result = _run(["tesseract", str(path), "stdout", "-l", "eng"], check=False, timeout=60)
    ocr = result.stdout.strip() if result.returncode == 0 else ""
    rel_path = path.relative_to(PROJECT) if path.is_relative_to(PROJECT) else path
    message = (
        f"{context}. Inspect the screenshot image at `{rel_path}` in the Kotodama project. "
        "Use the image itself as the source of truth; OCR text may be imperfect."
    )
    if ocr:
        message += f"\n\nOCR text:\n```\n{ocr[:20000]}\n```"
    else:
        message += "\n\nOCR found no readable text."
    return send(message, route=route, title=f"Screenshot: {path.name}")


def open_t3(route="active"):
    if route == "new":
        set_next_route("new")
    else:
        NEXT_ROUTE.unlink(missing_ok=True)
    subprocess.Popen(
        ["t3", "app", str(PROJECT)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def retry_outbox():
    if not OUTBOX_DIR.exists():
        return
    for path in sorted(OUTBOX_DIR.glob("*.txt")):
        message = path.read_text()
        if send(
            message,
            route="active",
            title=f"Recovered capture: {path.stem}",
            persist_on_failure=False,
        ):
            path.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p_send = sub.add_parser("send")
    p_send.add_argument("--route", choices=["active", "new"], default="active")
    p_send.add_argument("--title")
    p_capture = sub.add_parser("capture")
    p_capture.add_argument("path")
    p_capture.add_argument("--route", choices=["active", "new"], default="active")
    p_capture.add_argument("--context", default="Screenshot for analysis")
    p_open = sub.add_parser("open")
    p_open.add_argument("route", choices=["active", "new"], default="active", nargs="?")
    sub.add_parser("select-active")
    p_set = sub.add_parser("set-active")
    p_set.add_argument("thread_id")
    sub.add_parser("clear-active")
    sub.add_parser("retry-outbox")
    args = parser.parse_args()

    if args.command == "send":
        send(sys.stdin.read(), route=args.route, title=args.title)
    elif args.command == "capture":
        send_capture(args.path, route=args.route, context=args.context)
    elif args.command == "open":
        open_t3(args.route)
    elif args.command == "select-active":
        if select_active_thread():
            open_t3("active")
    elif args.command == "set-active":
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        ACTIVE_THREAD.write_text(args.thread_id)
    elif args.command == "clear-active":
        ACTIVE_THREAD.unlink(missing_ok=True)
    elif args.command == "retry-outbox":
        retry_outbox()


if __name__ == "__main__":
    main()
