#!/usr/bin/env python3
import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

import jobs
import lib
import t3_bridge

PID_FILE = lib.STATE_DIR / "dictation.pid"
WAV_FILE = lib.STATE_DIR / "dictation.wav"
ROUTE_FILE = lib.STATE_DIR / "dictation.route"
PROJECT_FILE = lib.STATE_DIR / "dictation.project"
SESSION_FILE = lib.STATE_DIR / "current_session"
FAILED_DIR = lib.STATE_DIR / "failed-dictations"
PENDING_DIR = lib.STATE_DIR / "pending-audio"
ARCHIVE_DIR = lib.STATE_DIR / "dictation-archive"


def start_recording(route="active"):
    lib.STATE_DIR.mkdir(exist_ok=True)
    if PID_FILE.exists():
        print("Already recording.", file=sys.stderr)
        return
    if SESSION_FILE.exists():
        lib.notify("Session recording active", "Use the session split key to start a new segment.")
        return
    if WAV_FILE.exists():
        kept = keep_failed_audio(WAV_FILE)
        lib.notify("Previous audio recovered", f"Saved as {kept.name}; retry it with './dictate.py retry'.")
    route = t3_bridge.consume_route(route)
    project = t3_bridge.target_project()
    pid = lib.start_pw_record(WAV_FILE)
    PID_FILE.write_text(str(pid))
    ROUTE_FILE.write_text(route)
    PROJECT_FILE.write_text(str(project))
    lib.notify("Dictation", "Recording... press again to stop")


def _resolve_delivery(route, project):
    if route == "new":
        return {
            "delivery": "t3",
            "route": "new",
            "project": project or str(t3_bridge.KOTODAMA_PROJECT),
            "thread_id": None,
        }
    if t3_bridge.is_t3_focused():
        return {
            "delivery": "paste-t3",
            "route": "active",
            "project": project,
            "thread_id": None,
        }
    return t3_bridge.prompt_kotodama_chat()


def stop_recording_and_process():
    if not PID_FILE.exists():
        print("Not recording.", file=sys.stderr)
        return
    pid = int(PID_FILE.read_text())
    route = ROUTE_FILE.read_text().strip() if ROUTE_FILE.exists() else "active"
    project = PROJECT_FILE.read_text().strip() if PROJECT_FILE.exists() else None
    lib.stop_pw_record(pid)
    PID_FILE.unlink(missing_ok=True)
    ROUTE_FILE.unlink(missing_ok=True)
    PROJECT_FILE.unlink(missing_ok=True)

    if not WAV_FILE.exists():
        lib.log("dictate: recording file was not created")
        lib.notify("Dictation", "No audio file was created.")
        return
    if WAV_FILE.stat().st_size < 1000:
        _write_metadata(WAV_FILE, route, project)
        kept = keep_failed_audio(WAV_FILE)
        lib.log(f"dictate: very short recording kept at {kept.relative_to(lib.PROJECT_DIR)}")
        lib.notify("Dictation", f"Very short audio kept as {kept.name}.")
        return

    # Move the audio somewhere unique before prompting or queueing: the job may
    # not run for a while, and .state/dictation.wav is reused by the next one.
    PENDING_DIR.mkdir(parents=True, exist_ok=True)
    snapshot = PENDING_DIR / f"{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}.wav"
    WAV_FILE.rename(snapshot)

    target = _resolve_delivery(route, project)
    route = target["route"]
    project = target.get("project")
    thread_id = target.get("thread_id")
    delivery = target.get("delivery", "t3")

    _write_metadata(snapshot, route, project, thread_id=thread_id, delivery=delivery)

    # Queued, not spawned: dictation shares the one worker with session
    # segments, so the two can never hit Groq at the same moment.
    jobs.submit(
        "dictate",
        label=snapshot.name,
        wav_path=str(snapshot),
        route=route,
        project=project,
        thread_id=thread_id,
        delivery=delivery,
    )


def keep_failed_audio(wav_path):
    """Move audio we could not transcribe somewhere it will not be overwritten."""
    FAILED_DIR.mkdir(parents=True, exist_ok=True)
    dest = FAILED_DIR / f"{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}.wav"
    wav_path.rename(dest)
    metadata = Path(wav_path).with_suffix(".json")
    if metadata.exists():
        metadata.rename(dest.with_suffix(".json"))
    lib.log(f"dictate: audio kept at {dest.relative_to(lib.PROJECT_DIR)}")
    return dest


def archive_audio(wav_path):
    """Keep successfully processed audio out of the retry queue."""
    wav_path = Path(wav_path)
    if not wav_path.exists():
        return None
    if not lib.KEEP_AUDIO:
        wav_path.unlink()
        wav_path.with_suffix(".json").unlink(missing_ok=True)
        return None
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    dest = ARCHIVE_DIR / f"{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}-{wav_path.name}"
    wav_path.rename(dest)
    metadata = wav_path.with_suffix(".json")
    if metadata.exists():
        metadata.rename(dest.with_suffix(".json"))
    lib.log(f"dictate: audio archived at {dest.relative_to(lib.PROJECT_DIR)}")
    return dest



_TITLE_PREFIX = "VN: "
_TITLE_MAX_LEN = 64
_LEADING_FILLER_RE = re.compile(
    r"^(?:(?:hey|hi|okay|ok|so|um|uh|please)[,\s]+)*"
    r"(?:(?:can you|could you|would you|will you|i want you to|i need you to|help me|please)\s+)+",
    re.IGNORECASE,
)


def make_dictation_title(text, prefix=_TITLE_PREFIX, max_len=_TITLE_MAX_LEN):
    """Build a short task-based thread title prefixed with 'VN: '."""
    collapsed = " ".join((text or "").split())
    if not collapsed:
        return f"{prefix}New task"

    # Prefer the first sentence/clause when the dictation has multiple sentences.
    first_sentence = re.split(r"(?<=[.!?])\s+", collapsed, maxsplit=1)[0].strip()
    candidate = first_sentence or collapsed

    # Avoid duplicating the prefix if the user already spoke it.
    candidate = re.sub(r"^vn:\s*", "", candidate, flags=re.IGNORECASE).strip()

    # Trim conversational lead-in if meaningful task words remain.
    trimmed = _LEADING_FILLER_RE.sub("", candidate).strip()
    if len(trimmed) >= 6:
        candidate = trimmed

    # Strip trailing period/comma/colon/semicolon while keeping ? or !
    candidate = candidate.rstrip(".,;:—- ").strip()
    if not candidate:
        return f"{prefix}New task"

    candidate = candidate[0].upper() + candidate[1:]

    budget = max(12, max_len - len(prefix))
    if len(candidate) > budget:
        cut = candidate[: budget - 1].rsplit(" ", 1)[0].rstrip(".,;:—- ")
        candidate = (cut or candidate[: budget - 1]).rstrip() + "…"

    return f"{prefix}{candidate}"


def _read_metadata(wav_path):
    try:
        metadata = json.loads(Path(wav_path).with_suffix(".json").read_text())
    except (FileNotFoundError, ValueError):
        return {}
    return metadata if isinstance(metadata, dict) else {}


def _write_metadata(wav_path, route, project, *, thread_id=None, delivery=None):
    metadata = {"route": route}
    if project:
        metadata["project"] = str(project)
    if thread_id:
        metadata["thread_id"] = thread_id
    if delivery:
        metadata["delivery"] = delivery
    Path(wav_path).with_suffix(".json").write_text(json.dumps(metadata))


def process_recording(wav_path=None, route=None, project=None, thread_id=None, delivery=None):
    wav_path = Path(wav_path) if wav_path else WAV_FILE
    if not wav_path.exists():
        return
    metadata = _read_metadata(wav_path)
    route = route or metadata.get("route", "active")
    project = project or metadata.get("project") or t3_bridge.target_project()
    thread_id = thread_id if thread_id is not None else metadata.get("thread_id")
    delivery = delivery or metadata.get("delivery", "t3")
    _write_metadata(wav_path, route, project, thread_id=thread_id, delivery=delivery)

    lib.notify("Dictation", "Transcribing...")
    try:
        cleaned = lib.transcribe_and_clean(wav_path, context={"kind": "dictate"})
    except Exception as exc:
        title, body, retryable = lib.describe_error(exc)
        lib.log(f"dictate: GAVE UP — {title}: {body}", exc)
        lib.record_failure("dictate", exc, wav_path=str(wav_path), kind="dictate")
        kept = wav_path if wav_path.parent == FAILED_DIR else keep_failed_audio(wav_path)
        hint = "Retry with './dictate.py retry'." if retryable else ""
        lib.notify(f"Dictation failed: {title}", f"{body} Audio kept as {kept.name}. {hint}")
        return

    if cleaned is None:
        lib.log("dictate: no speech detected")
        archived = archive_audio(wav_path)
        if archived:
            lib.notify("Dictation", f"No speech detected; audio kept as {archived.name}.")
        else:
            lib.notify("Dictation", "No speech detected.")
        return

    archived = archive_audio(wav_path)
    audio_note = f"; audio kept as {archived.name}" if archived else ""
    preview = cleaned if len(cleaned) < 120 else cleaned[:117] + "..."

    if delivery == "paste-t3":
        if t3_bridge.paste_into_focused_t3(cleaned):
            lib.log(f"dictate: pasted {len(cleaned)} chars into focused T3{audio_note}")
            lib.notify("Pasted into T3", preview)
        else:
            lib.log(f"dictate: copied {len(cleaned)} chars to clipboard (T3 unfocused){audio_note}")
            lib.notify("Copied to clipboard", "Switched away from T3; press Ctrl+V in T3 to paste.")
        print(cleaned)
        return

    lib.copy_to_clipboard(cleaned)
    if delivery != "clipboard":
        t3_bridge.send(
            cleaned,
            route=route,
            title=make_dictation_title(cleaned),
            project=project,
            thread_id=thread_id,
        )
    lib.log(f"dictate: transcribed {len(cleaned)} chars to clipboard{audio_note}")
    lib.notify("Copied to clipboard", preview)
    print(cleaned)


def retry_failed():
    stashed = sorted(FAILED_DIR.glob("*.wav")) if FAILED_DIR.exists() else []
    stashed += sorted(PENDING_DIR.glob("*.wav")) if PENDING_DIR.exists() else []
    if not stashed:
        print("No failed dictations waiting.")
        return
    print(f"Retrying {len(stashed)} dictation(s)...\n")
    for wav in stashed:
        print(f"  {wav.name} ... ", end="", flush=True)
        metadata = _read_metadata(wav)
        kwargs = {
            "route": metadata.get("route"),
            "project": metadata.get("project"),
        }
        if metadata.get("thread_id") is not None:
            kwargs["thread_id"] = metadata.get("thread_id")
        if metadata.get("delivery") is not None:
            kwargs["delivery"] = metadata.get("delivery")
        process_recording(wav, **kwargs)
        print("gone (recovered)" if not wav.exists() else "still failing")


def toggle(route="active"):
    if PID_FILE.exists():
        stop_recording_and_process()
    else:
        start_recording(route)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["start", "stop", "toggle", "process", "retry"])
    parser.add_argument("--route", choices=["active", "new"], default="active")
    args = parser.parse_args()

    if args.command == "start":
        start_recording(args.route)
    elif args.command == "stop":
        stop_recording_and_process()
    elif args.command == "toggle":
        toggle(args.route)
    elif args.command == "process":
        process_recording()
    else:
        retry_failed()


if __name__ == "__main__":
    main()
