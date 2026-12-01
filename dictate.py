#!/usr/bin/env python3
import argparse
import json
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

    # Move the audio somewhere unique before queueing: the job may not run for
    # a while if segments are ahead of it, and .state/recording.wav is reused by
    # the very next recording.
    PENDING_DIR.mkdir(parents=True, exist_ok=True)
    snapshot = PENDING_DIR / f"{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}.wav"
    WAV_FILE.rename(snapshot)
    _write_metadata(snapshot, route, project)

    # Queued, not spawned: dictation shares the one worker with session
    # segments, so the two can never hit Groq at the same moment.
    jobs.submit(
        "dictate",
        label=snapshot.name,
        wav_path=str(snapshot),
        route=route,
        project=project,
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


def _read_metadata(wav_path):
    try:
        metadata = json.loads(Path(wav_path).with_suffix(".json").read_text())
    except (FileNotFoundError, ValueError):
        return {}
    return metadata if isinstance(metadata, dict) else {}


def _write_metadata(wav_path, route, project):
    metadata = {"route": route}
    if project:
        metadata["project"] = str(project)
    Path(wav_path).with_suffix(".json").write_text(json.dumps(metadata))


def process_recording(wav_path=None, route=None, project=None):
    wav_path = Path(wav_path) if wav_path else WAV_FILE
    if not wav_path.exists():
        return
    metadata = _read_metadata(wav_path)
    route = route or metadata.get("route", "active")
    project = project or metadata.get("project") or t3_bridge.target_project()
    _write_metadata(wav_path, route, project)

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
    lib.copy_to_clipboard(cleaned)
    t3_bridge.send(cleaned, route=route, title="Voice dictation", project=project)
    audio_note = f"; audio kept as {archived.name}" if archived else ""
    lib.log(f"dictate: transcribed {len(cleaned)} chars to clipboard{audio_note}")
    preview = cleaned if len(cleaned) < 120 else cleaned[:117] + "..."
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
        process_recording(
            wav,
            route=metadata.get("route"),
            project=metadata.get("project"),
        )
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
