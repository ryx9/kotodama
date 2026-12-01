#!/usr/bin/env python3
"""Route Kotodama captures to a project-scoped T3 Code thread."""
import argparse
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import lib

KOTODAMA_PROJECT = Path(lib.PROJECT_DIR).expanduser().resolve()
PROJECT = Path(os.environ.get("KOTODAMA_T3_PROJECT", str(KOTODAMA_PROJECT))).expanduser().resolve()
STATE_DIR = lib.STATE_DIR
ACTIVE_THREAD = STATE_DIR / "active-thread"
NEXT_ROUTE = STATE_DIR / "next-route"
OUTBOX_DIR = STATE_DIR / "t3-outbox"
SELECTED_PROJECT_FILE = STATE_DIR / "selected-t3-project"
LAST_PROJECT_FILE = STATE_DIR / "latest-t3-project"


@dataclass(frozen=True)
class T3Project:
    project_id: str
    title: str
    workspace_root: Path
    last_activity: str
    default_model_selection: dict | None


def _registry_path():
    home = Path(os.environ.get("T3CODE_HOME", str(Path.home() / ".t3"))).expanduser()
    return home / "userdata" / "statev2.sqlite"


def list_t3_projects():
    """Read T3's local project registry without modifying its state."""
    database = _registry_path()
    if not database.is_file():
        return []
    try:
        with closing(
            sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True, timeout=1)
        ) as db:
            rows = db.execute(
                """
                SELECT p.project_id, p.title, p.workspace_root,
                       MAX(
                           COALESCE(MAX(t.updated_at), ''),
                           COALESCE(p.pinned_at, ''),
                           COALESCE(p.updated_at, ''),
                           COALESCE(p.created_at, '')
                       ) AS last_activity,
                       p.default_model_selection_json
                FROM projection_projects AS p
                LEFT JOIN projection_threads AS t
                    ON t.project_id = p.project_id AND t.deleted_at IS NULL
                WHERE p.deleted_at IS NULL AND p.archived_at IS NULL
                GROUP BY p.project_id
                ORDER BY last_activity DESC, p.title COLLATE NOCASE
                """
            ).fetchall()
    except sqlite3.Error as exc:
        lib.log(f"T3 project registry could not be read from {database}: {exc}", exc)
        lib.notify("T3 projects unavailable", "Could not read T3's local project registry.")
        return []

    projects = []
    for project_id, title, root, activity, model_json in rows:
        if not root:
            continue
        workspace_root = Path(root).expanduser()
        if not workspace_root.is_dir():
            continue
        try:
            model_selection = json.loads(model_json) if model_json else None
        except (TypeError, ValueError) as exc:
            lib.log(f"Ignoring invalid T3 model selection for project {project_id}: {exc}", exc)
            model_selection = None
        projects.append(
            T3Project(
                project_id=str(project_id),
                title=title or workspace_root.name,
                workspace_root=workspace_root.resolve(),
                last_activity=activity or "",
                default_model_selection=model_selection,
            )
        )
    return projects


def latest_project():
    projects = list_t3_projects()
    if projects:
        return projects[0].workspace_root
    try:
        last_used_text = LAST_PROJECT_FILE.read_text().strip()
        if last_used_text:
            last_used = Path(last_used_text).expanduser()
            if last_used.is_dir():
                return last_used.resolve()
    except FileNotFoundError:
        pass
    return PROJECT


def default_project():
    configured = os.environ.get("KOTODAMA_T3_PROJECT", "").strip()
    if configured and Path(configured).expanduser().is_dir():
        return Path(configured).expanduser().resolve()
    return latest_project()


def target_project():
    """Return an explicit project selection, or the latest registered/used one."""
    try:
        selected_text = SELECTED_PROJECT_FILE.read_text().strip()
    except FileNotFoundError:
        selected_text = ""
    selected = Path(selected_text).expanduser() if selected_text else None
    if selected is not None:
        if selected.is_dir():
            return selected.resolve()
        SELECTED_PROJECT_FILE.unlink(missing_ok=True)
        lib.log(f"Selected T3 project no longer exists: {selected}")
        lib.notify("T3 project changed", "The selected project is unavailable; using the latest project.")

    return default_project()


def _remember_project(project):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    LAST_PROJECT_FILE.write_text(str(Path(project).resolve()))


def _same_project(left, right):
    return Path(left).expanduser().resolve() == Path(right).expanduser().resolve()


def _project_info(project):
    project = Path(project).expanduser().resolve()
    return next(
        (item for item in list_t3_projects() if item.workspace_root == project),
        None,
    )


def _model_flags(project):
    info = _project_info(project)
    selection = info.default_model_selection if info else None
    if selection is not None and not isinstance(selection, dict):
        lib.log(f"Ignoring invalid T3 model selection for project {project}")
        selection = None
    provider = (selection or {}).get("instanceId") or (selection or {}).get("provider")
    model = (selection or {}).get("model")
    provider = provider if isinstance(provider, str) else ""
    model = model if isinstance(model, str) else ""
    if not provider and not model:
        provider = os.environ.get("KOTODAMA_T3_PROVIDER", "").strip()
        model = os.environ.get("KOTODAMA_T3_MODEL", "").strip()
    if provider or model:
        if not provider or not model:
            raise RuntimeError(
                f"T3 project {project} needs both a provider and model selection."
            )
        return ["--provider", provider, "--model", model]
    return []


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


def active_thread(project=None):
    project = Path(project or target_project()).expanduser().resolve()
    if not _same_project(project, KOTODAMA_PROJECT):
        return None
    try:
        pinned = ACTIVE_THREAD.read_text().strip()
    except FileNotFoundError:
        pinned = ""
    if _thread_exists(pinned):
        return pinned
    if pinned:
        ACTIVE_THREAD.unlink(missing_ok=True)
    return None


def select_active_thread(project=None):
    project = Path(project or target_project()).expanduser().resolve()
    if not _same_project(project, KOTODAMA_PROJECT):
        lib.notify(
            "External T3 project",
            "Kotodama creates a new chat for external projects; existing chats are not selected.",
        )
        return None
    result = _run(
        ["t3", "thread", "list", "--project", str(project), "--json"],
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


def select_project():
    projects = list_t3_projects()
    current_default = default_project()
    if not any(item.workspace_root == current_default for item in projects):
        projects.insert(
            0,
            T3Project("", current_default.name or str(current_default), current_default, "", None),
        )

    default_project_entry = next(
        (item for item in projects if item.workspace_root == current_default),
        projects[0],
    )
    default_label = f"Use latest project: {default_project_entry.title}"
    labels = [default_label]
    choices = {default_label: None}
    for item in projects:
        label = f"{item.title} — {item.workspace_root}"
        if label not in choices:
            labels.append(label)
            choices[label] = item.workspace_root

    from session_browser import rofi_pick

    choice = rofi_pick(labels, "T3 project for Kotodama")
    if choice not in choices:
        return None
    selected = choices[choice]
    if selected is None:
        SELECTED_PROJECT_FILE.unlink(missing_ok=True)
        project = default_project()
    else:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        SELECTED_PROJECT_FILE.write_text(str(selected))
        project = selected
    _remember_project(project)
    lib.notify("Kotodama T3 project", str(project))
    return Path(project).resolve()


def select_target():
    project = select_project()
    if project is None:
        return None
    if _same_project(project, KOTODAMA_PROJECT):
        select_active_thread(project)
    else:
        lib.notify(
            "External T3 project",
            "Captures will start a new chat there; existing project chats are left untouched.",
        )
    open_t3("active", project=project)
    return project


def use_latest_project():
    SELECTED_PROJECT_FILE.unlink(missing_ok=True)
    project = default_project()
    _remember_project(project)
    lib.notify("Kotodama T3 project", f"Using latest project: {project}")
    return project


def _start_thread(message, title, project=None):
    project = Path(project or target_project()).expanduser().resolve()
    command = ["t3", "thread", "start"]
    command.extend(_model_flags(project))
    command.extend([str(project), "-", "--title", title, "--json"])
    result = _run(command, input_text=message, timeout=60)
    thread_id = json.loads(result.stdout).get("threadId")
    if not thread_id:
        raise RuntimeError(f"T3 did not return a thread ID: {result.stdout.strip()}")
    if _same_project(project, KOTODAMA_PROJECT):
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        ACTIVE_THREAD.write_text(thread_id)
    _remember_project(project)
    return thread_id


def _save_outbox(message, error, *, project, route):
    OUTBOX_DIR.mkdir(parents=True, exist_ok=True)
    path = OUTBOX_DIR / f"{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}.txt"
    path.with_suffix(".json").write_text(json.dumps({"project": str(project), "route": route}))
    path.write_text(message)
    lib.log(f"T3 delivery failed; saved message to {path}: {error}")
    lib.notify("T3 unavailable", f"Capture saved to {path.name}; see Kotodama's local outbox.")
    return path


def send(message, route="active", title=None, persist_on_failure=True, project=None):
    message = message.strip()
    if not message:
        return None
    if route not in {"active", "new"}:
        raise ValueError("Route must be active or new")
    project = Path(project or target_project()).expanduser().resolve()
    first_line = next((line.strip() for line in message.splitlines() if line.strip()), "Kotodama capture")
    title = (title or first_line)[:80]
    try:
        if route == "new" or not _same_project(project, KOTODAMA_PROJECT):
            thread_id = _start_thread(message, title, project=project)
        else:
            thread_id = active_thread(project)
            if thread_id:
                _run(
                    ["t3", "thread", "send", thread_id, "-"],
                    input_text=message,
                    timeout=60,
                )
            else:
                thread_id = _start_thread(message, title, project=project)
    except (OSError, subprocess.SubprocessError, ValueError, RuntimeError) as exc:
        detail = getattr(exc, "stderr", None) or getattr(exc, "stdout", None) or str(exc)
        if persist_on_failure:
            _save_outbox(message, detail, project=project, route=route)
        return None
    _remember_project(project)
    lib.notify("Sent to T3", f"Thread {thread_id[:8]}")
    return thread_id


def send_capture(path, *, route="active", context="Screenshot for analysis", project=None):
    path = Path(path).resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Screenshot not found: {path}")
    project = Path(project or target_project()).expanduser().resolve()
    result = _run(["tesseract", str(path), "stdout", "-l", "eng"], check=False, timeout=60)
    ocr = result.stdout.strip() if result.returncode == 0 else ""
    rel_path = path.relative_to(project) if path.is_relative_to(project) else path
    message = (
        f"{context}. Inspect the screenshot image at `{rel_path}`. "
        "Use the image itself as the source of truth; OCR text may be imperfect."
    )
    if ocr:
        message += f"\n\nOCR text:\n```\n{ocr[:20000]}\n```"
    else:
        message += "\n\nOCR found no readable text."
    return send(message, route=route, title=f"Screenshot: {path.name}", project=project)


def open_t3(route="active", project=None):
    if route == "new":
        set_next_route("new")
    else:
        NEXT_ROUTE.unlink(missing_ok=True)
    subprocess.Popen(
        ["t3", "app", str(Path(project or target_project()).expanduser().resolve())],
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
        metadata_path = path.with_suffix(".json")
        try:
            metadata = json.loads(metadata_path.read_text())
        except (FileNotFoundError, ValueError):
            metadata = {}
        if not isinstance(metadata, dict):
            metadata = {}
        route = metadata.get("route", "active")
        if route not in {"active", "new"}:
            route = "active"
        if send(
            message,
            route=route,
            title=f"Recovered capture: {path.stem}",
            persist_on_failure=False,
            project=metadata.get("project"),
        ):
            path.unlink()
            metadata_path.unlink(missing_ok=True)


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
    sub.add_parser("select-project")
    sub.add_parser("use-latest")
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
    elif args.command == "select-project":
        select_target()
    elif args.command == "use-latest":
        use_latest_project()
    elif args.command == "set-active":
        if not _same_project(target_project(), KOTODAMA_PROJECT):
            raise SystemExit("Existing T3 chats can only be pinned in the Kotodama project.")
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        ACTIVE_THREAD.write_text(args.thread_id)
    elif args.command == "clear-active":
        ACTIVE_THREAD.unlink(missing_ok=True)
    elif args.command == "retry-outbox":
        retry_outbox()


if __name__ == "__main__":
    main()
