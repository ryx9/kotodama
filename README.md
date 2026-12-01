# Kotodama

Kotodama is a local-first voice, screenshot, OCR, and T3 Code capture tool for
Hyprland. This is a personal fork of
[Shad0wKillar/kotodama](https://github.com/Shad0wKillar/kotodama), retaining its
queued dictation and linked screenshot/transcript sessions.

## What it does

- Uses Groq Whisper and Groq cleanup while configured and reachable.
- Automatically falls back to the local engine configured in
  [voxtype](https://github.com/patchedsoul/voxtype) when Groq is unavailable or
  no key is configured. `KOTODAMA_TRANSCRIPTION_MODE=local` forces local mode;
  `groq` forces cloud mode.
- Captures selected screenshots locally, runs Tesseract OCR, and sends the
  screenshot path plus extracted text to a Kotodama T3 thread.
- Sends dictation and session transcripts into the selected T3 thread. Images
  stay in the local project; the T3 agent can inspect them from its workspace.
- Keeps T3 provider/model choices project-scoped. It never changes global T3
  agent defaults. Optional `KOTODAMA_T3_PROVIDER` and `KOTODAMA_T3_MODEL`
  settings only apply when Kotodama creates a thread.

Groq requests carry audio/transcripts only when Groq is selected. Screen
captures are not uploaded to Groq. T3 delivery uses the local `t3` CLI and
configured T3 project/provider.

## Install on Omarchy

Dependencies: `uv`, `t3`, `voxtype`, `pw-record`, `omarchy`, `tesseract`,
`wl-copy`/`wl-paste`, Hyprland, and a running T3 Code service.
`satty`, `imv`, and `cliphist` enable annotation and image browsing; the
session browser uses rofi or the installed Zenity fallback.

```sh
omarchy pkg add satty imv cliphist
cd ~/dev/personal/kotodama
./install.sh
```

The installer syncs the Python environment, creates the private
`~/.config/kotodama/.env`, registers this directory as a T3 project if needed,
and adds managed bindings to `~/.config/hypr/bindings.lua`. It does not set a
global agent provider or model. Put your Groq key in
`~/.config/kotodama/.env` (permissions are set to `600`):

```dotenv
GROQ_API_KEY=gsk_...
KOTODAMA_TRANSCRIPTION_MODE=auto
KOTODAMA_KEEP_AUDIO=1
```

Kotodama also reads a project `.env` for backwards compatibility, but keep
personal keys in the config directory. `.env` files are gitignored.

Screenshot capture uses `omarchy capture screenshot region`, preserving
Omarchy's region selection, save, clipboard, and notification behavior. OCR
runs locally on that same saved image so the image and extracted text always
refer to the same capture.

## Keybindings

| Key | Action |
|---|---|
| `Super+H` | Toggle dictation to the active Kotodama T3 chat |
| `Super+Shift+H` | Toggle dictation to a new T3 chat |
| `Shift+Print Screen` | Select a screenshot, OCR it, send to active chat |
| `Ctrl+Shift+Print Screen` | Select a screenshot, OCR it, send to a new chat |
| `Super+R` | Start/end a recording + screenshot session |
| `Super+Shift+R` | Add a screenshot to the current session/chat |
| `Super+Alt+Shift+R` | Split the current transcript and continue recording |
| `Super+Alt+O` | Browse saved sessions |
| `Super+Shift+K` | Choose the active Kotodama T3 chat |
| `Super+Ctrl+Shift+K` | Mark the next capture for a new T3 chat, then open T3 |
| `Print Screen` | Normal Omarchy screenshot to clipboard and Pictures |

`Print Screen` stays a plain Omarchy screenshot; `Shift+Print` and
`Ctrl+Shift+Print` send it to the active or a new T3 chat. Existing
`Super+Print` color picker and `Super+Ctrl+Print` OCR shortcuts are preserved.

The T3 CLI does not expose which thread is selected in its UI. Kotodama
therefore uses an explicit active-thread pin instead of guessing the newest
project thread. Use `Super+Shift+K` to select the intended Kotodama chat; if no
thread is pinned, an active capture starts a new chat rather than silently
targeting a different one. `t3_bridge.py set-active <thread-id>` can pin a
specific thread directly.

Dictation audio is kept in `.state/dictation-archive/` after successful
processing; failed or interrupted recordings stay in
`.state/failed-dictations/` or `.state/pending-audio/`. With transcription mode
`auto`, any Groq transcription failure falls back to Voxtype using the same
saved WAV file. If T3 delivery fails, the transcript is saved in
`.state/t3-outbox/`; retry saved messages with
`uv run python t3_bridge.py retry-outbox`.

## Existing Kotodama workflows

The original standalone screenshot, clipboard picker, session recording,
transcript splitting, browser, Groq queue, retry handling, and rate-limit
handling remain available. Recordings and captures are local files in
`sessions/` and `screenshots/`, which are excluded from Git.

```sh
uv run python dictate.py toggle
uv run python session.py toggle
uv run python session.py screenshot
uv run python session.py split
uv run python session.py pending
uv run python jobs.py status
```

To remove only the bindings and virtual environment installed by this fork:

```sh
./uninstall.sh
```

This leaves your Groq key, T3 project, recordings, screenshots, and project
directory untouched.
