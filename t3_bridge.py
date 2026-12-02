#!/usr/bin/env python3
"""Route Kotodama captures to a project-scoped T3 Code thread."""
import argparse
import json
import os
import shutil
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

DEFAULT_KOTODAMA_PROVIDER = "antigravity"
DEFAULT_ANTIGRAVITY_MODEL = "gemini-4-neon"
DEFAULT_CHAT_PROMPT_TIMEOUT = 8.0

NEW_CHAT_LABEL = "+ New Kotodama chat (default)"
CLIPBOARD_ONLY_LABEL = "✗ Clipboard only (skip T3)"


@dataclass(frozen=True)
class T3Project:
    project_id: str
    title: str
    workspace_root: Path
    last_activity: str
    default_model_selection: dict | None


def _t3_home():
    return Path(os.environ.get("T3CODE_HOME", str(Path.home() / ".t3"))).expanduser()


def _registry_path():
    return _t3_home() / "userdata" / "statev2.sqlite"


def _default_antigravity_model():
    cache_file = _t3_home() / "caches" / "antigravity.json"
    try:
        payload = json.loads(cache_file.read_text())
    except (FileNotFoundError, OSError, ValueError):
        return DEFAULT_ANTIGRAVITY_MODEL
    models = payload.get("models") if isinstance(payload, dict) else None
    if isinstance(models, list):
        for entry in models:
            if isinstance(entry, dict) and entry.get("isDefault") and entry.get("slug"):
                return str(entry["slug"])
        for entry in models:
            if isinstance(entry, dict) and entry.get("slug"):
                return str(entry["slug"])
    return DEFAULT_ANTIGRAVITY_MODEL


def list_t3_projects():
    """Read T3's local project registry without modifying its state."""
    database = _registry_path()
    if not database.is_file():
        return []
    try:
        with closing(
            sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True, timeout=1)
        ) as db:
            tables = {
                row[0]
                for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                ).fetchall()
            }
            thread_table = (
                "orchestration_v2_projection_threads"
                if "orchestration_v2_projection_threads" in tables
                else "projection_threads"
            )
            rows = db.execute(
                f"""
                SELECT p.project_id, p.title, p.workspace_root,
                       MAX(
                           COALESCE(MAX(t.updated_at), ''),
                           COALESCE(p.pinned_at, ''),
                           COALESCE(p.updated_at, ''),
                           COALESCE(p.created_at, '')
                       ) AS last_activity,
                       p.default_model_selection_json
                FROM projection_projects AS p
                LEFT JOIN {thread_table} AS t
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
    project = Path(project).expanduser().resolve()
    info = _project_info(project)
    selection = info.default_model_selection if info else None
    if selection is not None and not isinstance(selection, dict):
        lib.log(f"Ignoring invalid T3 model selection for project {project}")
        selection = None
    proj_provider = (selection or {}).get("instanceId") or (selection or {}).get("provider")
    proj_model = (selection or {}).get("model")
    proj_provider = proj_provider if isinstance(proj_provider, str) else ""
    proj_model = proj_model if isinstance(proj_model, str) else ""

    env_provider = os.environ.get("KOTODAMA_T3_PROVIDER", "").strip()
    env_model = os.environ.get("KOTODAMA_T3_MODEL", "").strip()

    if _same_project(project, KOTODAMA_PROJECT):
        if env_provider or env_model:
            provider = env_provider or DEFAULT_KOTODAMA_PROVIDER
            model = env_model or (
                _default_antigravity_model() if provider == DEFAULT_KOTODAMA_PROVIDER else ""
            )
        elif proj_provider or proj_model:
            provider, model = proj_provider, proj_model
        else:
            provider = DEFAULT_KOTODAMA_PROVIDER
            model = _default_antigravity_model()
    else:
        provider, model = proj_provider, proj_model
        if not provider and not model:
            provider = env_provider
            model = env_model
            if provider == DEFAULT_KOTODAMA_PROVIDER and not model:
                model = _default_antigravity_model()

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


def _is_t3_window_class(window_class):
    value = (window_class or "").strip().lower()
    return value == "com.t3tools.t3code" or "t3code" in value or "t3-code" in value


def is_t3_focused():
    """Return True if T3 Code is the focused window on the active Hyprland workspace."""
    if not shutil.which("hyprctl"):
        return False
    try:
        win_proc = _run(["hyprctl", "activewindow", "-j"], check=False, timeout=2)
        ws_proc = _run(["hyprctl", "activeworkspace", "-j"], check=False, timeout=2)
    except (OSError, subprocess.SubprocessError):
        return False
    if win_proc.returncode != 0 or not win_proc.stdout.strip():
        return False
    try:
        window = json.loads(win_proc.stdout)
    except ValueError:
        return False
    if not isinstance(window, dict) or not window:
        return False
    if window.get("mapped") is False or window.get("hidden") is True:
        return False
    window_class = window.get("class") or window.get("initialClass") or ""
    if not _is_t3_window_class(window_class):
        return False
    if ws_proc.returncode == 0 and ws_proc.stdout.strip():
        try:
            workspace = json.loads(ws_proc.stdout)
        except ValueError:
            workspace = None
        if isinstance(workspace, dict):
            win_ws_id = (window.get("workspace") or {}).get("id")
            cur_ws_id = workspace.get("id")
            if win_ws_id is not None and cur_ws_id is not None and win_ws_id != cur_ws_id:
                return False
    return True


def paste_into_focused_t3(text):
    """Copy text to clipboard and paste it into T3 if T3 is still focused."""
    text = text.strip()
    if not text:
        return False
    lib.copy_to_clipboard(text)
    if not is_t3_focused():
        return False
    if shutil.which("hyprctl"):
        proc = _run(["hyprctl", "dispatch", "o.universal_paste"], check=False, timeout=3)
        if proc.returncode == 0:
            return True
    if shutil.which("wtype"):
        proc = _run(["wtype", "-M", "ctrl", "-k", "v", "-m", "ctrl"], check=False, timeout=3)
        if proc.returncode == 0:
            return True
    return False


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


def list_kotodama_threads(project=None):
    """Return list of (label, thread_id, title) for the Kotodama project."""
    project = Path(project or KOTODAMA_PROJECT).expanduser().resolve()
    try:
        result = _run(
            ["t3", "thread", "list", "--project", str(project), "--json"],
            timeout=15,
        )
        payload = json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        lib.log(f"Could not list Kotodama threads: {exc}", exc)
        return []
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
    return entries


def _prompt_timeout(timeout=None):
    if timeout is not None:
        return float(timeout)
    raw = os.environ.get("KOTODAMA_CHAT_PROMPT_TIMEOUT", str(DEFAULT_CHAT_PROMPT_TIMEOUT)).strip()
    try:
        value = float(raw)
        return value if value > 0 else DEFAULT_CHAT_PROMPT_TIMEOUT
    except ValueError:
        return DEFAULT_CHAT_PROMPT_TIMEOUT


def prompt_kotodama_chat(timeout=None, project=None):
    """Ask in a floating terminal which Kotodama chat should receive a dictation.

    Defaults to a new Kotodama chat if the user does not respond within the
    idle timeout or dismisses the prompt.
    """
    project = Path(project or KOTODAMA_PROJECT).expanduser().resolve()
    idle_timeout = _prompt_timeout(timeout)
    entries = list_kotodama_threads(project)
    pinned = active_thread(project) if entries else None

    labels = [NEW_CHAT_LABEL]
    choices = {}

    if pinned:
        for label, thread_id, title in entries:
            if thread_id == pinned:
                pinned_label = f"★ {label}"
                labels.append(pinned_label)
                choices[pinned_label] = (thread_id, title)
                break
    for label, thread_id, title in entries:
        if thread_id == pinned:
            continue
        if label not in choices:
            labels.append(label)
            choices[label] = (thread_id, title)

    labels.append(CLIPBOARD_ONLY_LABEL)

    from session_browser import terminal_pick

    header = (
        f"Enter = select • auto-new chat in {int(idle_timeout)}s if idle • Esc = new chat"
    )
    choice, status = terminal_pick(
        labels,
        "Kotodama chat",
        header=header,
        timeout=idle_timeout,
    )

    if choice == CLIPBOARD_ONLY_LABEL:
        return {
            "delivery": "clipboard",
            "route": "active",
            "project": str(project),
            "thread_id": None,
            "status": status,
        }

    if choice in choices:
        thread_id, title = choices[choice]
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        ACTIVE_THREAD.write_text(thread_id)
        NEXT_ROUTE.unlink(missing_ok=True)
        lib.notify("Kotodama chat", title)
        return {
            "delivery": "t3",
            "route": "active",
            "project": str(project),
            "thread_id": thread_id,
            "status": status,
        }

    if status == "timeout":
        lib.notify("Kotodama dictation", "No response — sending to new Kotodama chat")
    return {
        "delivery": "t3",
        "route": "new",
        "project": str(project),
        "thread_id": None,
        "status": status,
    }


def select_active_thread(project=None):
    project = Path(project or target_project()).expanduser().resolve()
    if not _same_project(project, KOTODAMA_PROJECT):
        lib.notify(
            "External T3 project",
            "Kotodama creates a new chat for external projects; existing chats are not selected.",
        )
        return None
    entries = list_kotodama_threads(project)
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


def _save_outbox(message, error, *, project, route, thread_id=None, title=None):
    OUTBOX_DIR.mkdir(parents=True, exist_ok=True)
    path = OUTBOX_DIR / f"{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}.txt"
    payload = {"project": str(project), "route": route}
    if thread_id:
        payload["thread_id"] = thread_id
    if title:
        payload["title"] = title
    path.with_suffix(".json").write_text(json.dumps(payload))
    path.write_text(message)
    lib.log(f"T3 delivery failed; saved message to {path}: {error}")
    lib.notify("T3 unavailable", f"Capture saved to {path.name}; see Kotodama's local outbox.")
    return path


def send(message, route="active", title=None, persist_on_failure=True, project=None, thread_id=None):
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
            resolved_thread_id = _start_thread(message, title, project=project)
        else:
            resolved_thread_id = thread_id if (thread_id and _thread_exists(thread_id)) else active_thread(project)
            if resolved_thread_id:
                _run(
                    ["t3", "thread", "send", resolved_thread_id, "-"],
                    input_text=message,
                    timeout=60,
                )
                STATE_DIR.mkdir(parents=True, exist_ok=True)
                ACTIVE_THREAD.write_text(resolved_thread_id)
            else:
                resolved_thread_id = _start_thread(message, title, project=project)
    except (OSError, subprocess.SubprocessError, ValueError, RuntimeError) as exc:
        detail = getattr(exc, "stderr", None) or getattr(exc, "stdout", None) or str(exc)
        if persist_on_failure:
            _save_outbox(message, detail, project=project, route=route, thread_id=thread_id, title=title)
        return None
    _remember_project(project)
    lib.notify("Sent to T3", f"Thread {resolved_thread_id[:8]}")
    return resolved_thread_id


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
            title=metadata.get("title") or f"Recovered capture: {path.stem}",
            persist_on_failure=False,
            project=metadata.get("project"),
            thread_id=metadata.get("thread_id"),
        ):
            path.unlink()
            metadata_path.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p_send = sub.add_parser("send")
    p_send.add_argument("--route", choices=["active", "new"], default="active")
    p_send.add_argument("--title")
    p_send.add_argument("--thread-id")
    p_capture = sub.add_parser("capture")
    p_capture.add_argument("path")
    p_capture.add_argument("--route", choices=["active", "new"], default="active")
    p_capture.add_argument("--context", default="Screenshot for analysis")
    p_open = sub.add_parser("open")
    p_open.add_argument("route", choices=["active", "new"], default="active", nargs="?")
    sub.add_parser("select-active")
    sub.add_parser("select-project")
    sub.add_parser("prompt-chat")
    sub.add_parser("use-latest")
    p_set = sub.add_parser("set-active")
    p_set.add_argument("thread_id")
    sub.add_parser("clear-active")
    sub.add_parser("retry-outbox")
    args = parser.parse_args()

    if args.command == "send":
        send(sys.stdin.read(), route=args.route, title=args.title, thread_id=args.thread_id)
    elif args.command == "capture":
        send_capture(args.path, route=args.route, context=args.context)
    elif args.command == "open":
        open_t3(args.route)
    elif args.command == "select-active":
        if select_active_thread():
            open_t3("active")
    elif args.command == "select-project":
        select_target()
    elif args.command == "prompt-chat":
        print(json.dumps(prompt_kotodama_chat()))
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
