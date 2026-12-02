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
  screenshot path plus extracted text to the selected T3 project.
- Sends dictation and session transcripts to the selected Kotodama chat, or to
  new chats in other projects. Screenshots remain in Kotodama's local
  `screenshots/` directory; external project repositories are not modified.
- Uses Antigravity (`antigravity` / `gemini-4-neon`) as the default for the
  Kotodama project (overridable via `KOTODAMA_T3_PROVIDER` /
  `KOTODAMA_T3_MODEL`), while respecting each external T3 project's own default;
  global T3 agent defaults are never changed.

Groq requests carry audio/transcripts only when Groq is selected. Screen
captures are not uploaded to Groq. T3 delivery uses the local `t3` CLI and
the selected registered T3 project/provider.

## Install on Omarchy

Dependencies: `uv`, `t3`, `voxtype`, `pw-record`, `omarchy`, `tesseract`,
`wl-copy`/`wl-paste`, Hyprland, and a running T3 Code service.
`satty`, `imv`, and `cliphist` enable annotation and image browsing; chat, project, and session pickers open in a floating terminal window (`fzf`).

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
| `Super+H` | Toggle dictation: pastes into focused T3 composer if T3 is focused on the current workspace, otherwise prompts in a floating terminal for the Kotodama chat (defaults to new after 8s idle) |
| `Super+Shift+H` | Toggle dictation to a new T3 chat |
| `Shift+Print Screen` | Select a screenshot, OCR it, send to the active Kotodama chat or a new external-project chat |
| `Ctrl+Shift+Print Screen` | Select a screenshot, OCR it, send to a new chat |
| `Super+R` | Start/end a recording + screenshot session |
| `Super+Shift+R` | Add a screenshot to the current session/chat |
| `Super+Alt+Shift+R` | Split the current transcript and continue recording |
| `Super+Alt+O` | Browse saved sessions |
| `Super+Shift+K` | Choose a T3 project; choose a Kotodama chat when targeting Kotodama |
| `Super+Ctrl+Shift+K` | Open the selected/default project and make the next capture start a new chat |
| `Print Screen` | Normal Omarchy screenshot to clipboard and Pictures |

`Print Screen` stays a plain Omarchy screenshot; `Shift+Print` and
`Ctrl+Shift+Print` send it to the active Kotodama chat or create a new chat for
an external project. `Ctrl+Shift+Print` always creates a new chat. Existing
`Super+Print` color picker and `Super+Ctrl+Print` OCR shortcuts are preserved.

`Super+Shift+K` lists registered T3 projects. Kotodama defaults to the most
recently active project in T3's local registry (remembering the last target if
the registry is unavailable). Choose a project to make it the persistent
target; choose `Use latest project` to clear that override, or run
`uv run python t3_bridge.py use-latest`.

For the Kotodama project, the picker also lets you pin a specific chat because
the T3 CLI cannot identify the thread selected in its UI. If no Kotodama chat
is pinned, an active capture starts a new one instead of guessing. Any other
project is **new-chat-only**: each capture starts a fresh thread and never
sends into or changes an existing external chat. `Super+Ctrl+Shift+K` opens
the selected/default project and marks the next capture as new; this is useful
for starting a fresh Kotodama chat as well.

The project choice is local to Kotodama. Voice recordings capture their target
when recording starts, and queued or retried recordings retain that project
and route. Screenshot OCR text and the saved image path are sent to T3; the
image is not copied into an unrelated project repository.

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
