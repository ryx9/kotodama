#!/usr/bin/env python3
"""Floating-terminal interactive picker backed by fzf with optional idle timeout."""
import fcntl
import json
import os
import pty
import re
import select
import shutil
import signal
import subprocess
import sys
import termios
import threading
import time
import tty
from pathlib import Path

_TERMINAL_REPLY_RE = re.compile(
    rb"^(?:"
    rb"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"  # OSC replies (e.g. bg/fg color)
    rb"|\x1b\[[0-9;]*R"                      # CPR cursor position reply
    rb"|\x1b\[[?>=][0-9;]*[cu]"              # Device attributes / kitty keyboard query reply
    rb"|\x1bP[^\x1b]*\x1b\\"                 # DCS reply
    rb"|\x1b\[[IO]"                          # Focus in / focus out events
    rb")+$"
)


def is_terminal_response(data: bytes) -> bool:
    """Return True if bytes look solely like automatic terminal query replies."""
    if not data:
        return True
    return bool(_TERMINAL_REPLY_RE.match(data))


def _write_result(job_dir: Path, choice: str | None, status: str) -> None:
    result_path = job_dir / "result.json"
    if result_path.exists():
        return
    tmp = job_dir / ".result.json.tmp"
    tmp.write_text(json.dumps({"choice": choice, "status": status}))
    tmp.replace(result_path)


def _copy_winsize(src_fd: int, dst_fd: int) -> None:
    try:
        winsize = fcntl.ioctl(src_fd, termios.TIOCGWINSZ, b"\x00" * 8)
        fcntl.ioctl(dst_fd, termios.TIOCSWINSZ, winsize)
    except OSError:
        pass


def _run_fzf(options: list[str], prompt: str, header: str | None, timeout: float | None):
    cmd = [
        "fzf",
        "--prompt",
        f"{prompt} > ",
        "--height",
        "100%",
        "--layout",
        "reverse",
        "--border",
        "rounded",
        "--info",
        "inline",
        "--no-multi",
        "--cycle",
    ]
    if header:
        cmd.extend(["--header", header])

    payload = ("\n".join(options) + "\n").encode("utf-8")

    # Without a timeout, let fzf own the terminal directly.
    if timeout is None or timeout <= 0:
        proc = subprocess.run(cmd, input=payload, stdout=subprocess.PIPE)
        if proc.returncode == 0:
            choice = proc.stdout.decode("utf-8", errors="replace").strip()
            return (choice or None), ("selected" if choice else "cancelled")
        return None, "cancelled"

    # With an idle timeout, proxy fzf's controlling tty through a PTY so any
    # real user keypress immediately disarms the timeout.
    tty_fd = os.open("/dev/tty", os.O_RDWR | os.O_NOCTTY)
    master_fd, slave_fd = pty.openpty()
    old_termios = None
    proc = None
    timed_out = False
    stdout_chunks: list[bytes] = []

    def _on_winch(_signum, _frame):
        _copy_winsize(tty_fd, master_fd)
        if proc is not None and proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGWINCH)
            except OSError:
                pass

    prev_winch = signal.getsignal(signal.SIGWINCH)
    try:
        _copy_winsize(tty_fd, slave_fd)
        old_termios = termios.tcgetattr(tty_fd)
        tty.setraw(tty_fd)
        signal.signal(signal.SIGWINCH, _on_winch)

        def _attach_ctty():
            os.setsid()
            fcntl.ioctl(slave_fd, termios.TIOCSCTTY, 0)

        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=slave_fd,
            preexec_fn=_attach_ctty,
            close_fds=True,
        )
        os.close(slave_fd)
        slave_fd = -1

        def _feed_stdin():
            try:
                if proc.stdin is not None:
                    proc.stdin.write(payload)
                    proc.stdin.close()
            except OSError:
                pass

        def _drain_stdout():
            try:
                if proc.stdout is not None:
                    stdout_chunks.append(proc.stdout.read())
                    proc.stdout.close()
            except OSError:
                pass

        t_in = threading.Thread(target=_feed_stdin, daemon=True)
        t_out = threading.Thread(target=_drain_stdout, daemon=True)
        t_in.start()
        t_out.start()

        deadline = time.monotonic() + float(timeout)
        while True:
            if proc.poll() is not None:
                break
            now = time.monotonic()
            if deadline is not None and now >= deadline:
                timed_out = True
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except OSError:
                    proc.terminate()
                break
            wait = 0.05 if deadline is None else max(0.01, min(0.05, deadline - now))
            try:
                ready, _, _ = select.select([tty_fd, master_fd], [], [], wait)
            except InterruptedError:
                continue

            if master_fd in ready:
                try:
                    data = os.read(master_fd, 4096)
                except OSError:
                    data = b""
                if not data:
                    if proc.poll() is not None:
                        break
                else:
                    os.write(tty_fd, data)

            if tty_fd in ready:
                try:
                    data = os.read(tty_fd, 4096)
                except OSError:
                    data = b""
                if data:
                    if deadline is not None and not is_terminal_response(data):
                        deadline = None
                    try:
                        os.write(master_fd, data)
                    except OSError:
                        pass

        try:
            proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                proc.kill()
            proc.wait(timeout=1.0)

        t_out.join(timeout=1.0)
    finally:
        signal.signal(signal.SIGWINCH, prev_winch)
        if old_termios is not None:
            try:
                termios.tcsetattr(tty_fd, termios.TCSADRAIN, old_termios)
            except OSError:
                pass
        for fd in (master_fd, slave_fd, tty_fd):
            if fd >= 0:
                try:
                    os.close(fd)
                except OSError:
                    pass

    if timed_out:
        return None, "timeout"
    if proc is not None and proc.returncode == 0:
        choice = b"".join(stdout_chunks).decode("utf-8", errors="replace").strip()
        return (choice or None), ("selected" if choice else "cancelled")
    return None, "cancelled"


def _run_numbered_fallback(
    options: list[str], prompt: str, header: str | None, timeout: float | None
):
    print(f"=== {prompt} ===")
    if header:
        print(header)
    for idx, opt in enumerate(options, start=1):
        print(f"  {idx}. {opt}")
    print("\nEnter number (blank = 1, q = cancel): ", end="", flush=True)
    if timeout is not None and timeout > 0:
        ready, _, _ = select.select([sys.stdin], [], [], timeout)
        if not ready:
            return None, "timeout"
    line = sys.stdin.readline()
    if not line:
        return None, "cancelled"
    text = line.strip()
    if text.lower() in {"q", "quit"}:
        return None, "cancelled"
    if not text:
        return options[0], "selected"
    if text.isdigit():
        idx = int(text) - 1
        if 0 <= idx < len(options):
            return options[idx], "selected"
    return None, "cancelled"


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: picker.py <job_dir>", file=sys.stderr)
        return 2
    job_dir = Path(sys.argv[1])
    (job_dir / "picker.pid").write_text(str(os.getpid()))

    def _on_signal(_signum, _frame):
        _write_result(job_dir, None, "cancelled")
        raise SystemExit(130)

    signal.signal(signal.SIGHUP, _on_signal)
    signal.signal(signal.SIGTERM, _on_signal)

    try:
        request = json.loads((job_dir / "request.json").read_text())
        options = request.get("options") or []
        prompt = request.get("prompt") or "Kotodama"
        header = request.get("header")
        timeout = request.get("timeout")
        if not options:
            _write_result(job_dir, None, "cancelled")
            return 0
        if shutil.which("fzf"):
            choice, status = _run_fzf(options, prompt, header, timeout)
        else:
            choice, status = _run_numbered_fallback(options, prompt, header, timeout)
        _write_result(job_dir, choice, status)
        return 0
    except KeyboardInterrupt:
        _write_result(job_dir, None, "cancelled")
        return 130
    except Exception:
        _write_result(job_dir, None, "cancelled")
        raise
    finally:
        _write_result(job_dir, None, "cancelled")


if __name__ == "__main__":
    raise SystemExit(main())
