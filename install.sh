#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"
CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"
HYPR_DIR="$CONFIG_HOME/hypr"
LUA_BINDINGS="$HYPR_DIR/bindings.lua"
HYPRLAND_CONF="$HYPR_DIR/hyprland.conf"
KOTODAMA_CONF="$HYPR_DIR/kotodama.conf"
CONFIG_DIR="$CONFIG_HOME/kotodama"

command -v uv >/dev/null 2>&1 || {
    echo "uv is required. Install it with your package manager, then rerun this script." >&2
    exit 1
}

echo "==> Setting up Kotodama's Python environment..."
uv sync

mkdir -p "$CONFIG_DIR" "$DIR/.state"
if [[ ! -f "$CONFIG_DIR/.env" ]]; then
    cat >"$CONFIG_DIR/.env" <<'EOF'
# Groq is used when configured and online. Without it, Kotodama uses voxtype locally.
GROQ_API_KEY=
KOTODAMA_KEEP_AUDIO=1
# KOTODAMA_TRANSCRIPTION_MODE=auto
# KOTODAMA_T3_PROJECT=
# KOTODAMA_T3_PROVIDER=
# KOTODAMA_T3_MODEL=
EOF
    chmod 600 "$CONFIG_DIR/.env"
fi

for cmd in t3 voxtype pw-record omarchy tesseract wl-copy wl-paste; do
    if ! command -v "$cmd" >/dev/null 2>&1; then
        echo "Missing command: $cmd (install it with: omarchy pkg add <package>)" >&2
    fi
done

if command -v t3 >/dev/null 2>&1; then
    if ! project_output="$(t3 project add "$DIR" --title "Kotodama" 2>&1)"; then
        if [[ "$project_output" == *ProjectAlreadyExistsError* ]]; then
            echo "Kotodama is already registered as a T3 project."
        else
            printf '%s\n' "$project_output" >&2
            exit 1
        fi
    else
        printf '%s\n' "$project_output"
    fi
fi

LUA_BEGIN="-- BEGIN KOTODAMA KEYBINDINGS"
LUA_END="-- END KOTODAMA KEYBINDINGS"
CONF_BEGIN="# BEGIN KOTODAMA KEYBINDINGS"
CONF_END="# END KOTODAMA KEYBINDINGS"
CLIP_BEGIN="-- BEGIN KOTODAMA CLIPHIST WATCHER"
CLIP_END="-- END KOTODAMA CLIPHIST WATCHER"

remove_block() {
    local file="$1" begin="$2" end="$3" tmp
    [[ -f "$file" ]] || return 0
    tmp="$(mktemp)"
    awk -v begin="$begin" -v end="$end" '
        $0 == begin { skip=1; next }
        $0 == end { skip=0; next }
        !skip { print }
    ' "$file" >"$tmp"
    cat "$tmp" >"$file"
    rm -f "$tmp"
}

if [[ -f "$LUA_BINDINGS" ]]; then
    mkdir -p "$HYPR_DIR"
    remove_block "$LUA_BINDINGS" "$LUA_BEGIN" "$LUA_END"
    # Remove the bindings written by the earlier Auralis setup, leaving other
    # user customizations untouched.
    tmp="$(mktemp)"
    awk '
        /-- Auralis: voice, OCR, and explicit T3 routing/ { skip=1; next }
        skip && /^o\.(rebind|bind)\(/ { next }
        skip { skip=0 }
        /^o\.bind\("SUPER \+ SHIFT \+ S", nil, "omarchy-capture-screenshot"\)$/ { next }
        { print }
    ' "$LUA_BINDINGS" >"$tmp"
    cat "$tmp" >"$LUA_BINDINGS"
    rm -f "$tmp"
    cat >>"$LUA_BINDINGS" <<EOF

$LUA_BEGIN
local kotodamaDir = [[$DIR]]
local kotodamaPy = [[$DIR/.venv/bin/python]]
local function kotodama(script, args)
  return kotodamaPy .. " " .. kotodamaDir .. "/" .. script .. " " .. (args or "")
end
-- Keep Print as the only ordinary screenshot shortcut.
hl.unbind("SUPER + CTRL + ALT + C")
o.rebind("SUPER + H", "Kotodama dictation to active T3 chat", kotodama("dictate.py", "toggle --route active"))
o.bind("SUPER + SHIFT + H", "Kotodama dictation to new T3 chat", kotodama("dictate.py", "toggle --route new"))
o.bind("SHIFT + PRINT", "Kotodama screenshot to active T3 chat", kotodama("agent_capture.py", "active"))
o.bind("CTRL + SHIFT + PRINT", "Kotodama screenshot to new T3 chat", kotodama("agent_capture.py", "new"))
o.bind("SUPER + R", "Kotodama session record and screenshot", kotodama("session.py", "toggle"))
o.bind("SUPER + SHIFT + R", "Kotodama session screenshot", kotodama("session.py", "screenshot"))
o.bind("SUPER + ALT + SHIFT + R", "Kotodama split transcript segment", kotodama("session.py", "split"))
o.bind("SUPER + ALT + O", "Kotodama browse sessions", kotodama("session_browser.py"))
o.bind("SUPER + SHIFT + K", "Select active Kotodama T3 chat", kotodama("t3_bridge.py", "select-active"))
o.bind("SUPER + CTRL + SHIFT + K", "Route next capture to a new T3 chat", kotodama("t3_bridge.py", "open new"))
$LUA_END
EOF
    echo "Installed Kotodama bindings in $LUA_BINDINGS"
elif [[ -f "$HYPRLAND_CONF" ]]; then
    remove_block "$HYPRLAND_CONF" "$CONF_BEGIN" "$CONF_END"
    cat >"$KOTODAMA_CONF" <<EOF
$CONF_BEGIN
unbind = SUPER CTRL ALT, C
bind = SUPER, H, exec, "$DIR/.venv/bin/python" "$DIR/dictate.py" toggle --route active
bind = SUPER SHIFT, H, exec, "$DIR/.venv/bin/python" "$DIR/dictate.py" toggle --route new
bind = SHIFT, PRINT, exec, "$DIR/.venv/bin/python" "$DIR/agent_capture.py" active
bind = CTRL SHIFT, PRINT, exec, "$DIR/.venv/bin/python" "$DIR/agent_capture.py" new
bind = SUPER, R, exec, "$DIR/.venv/bin/python" "$DIR/session.py" toggle
bind = SUPER SHIFT, R, exec, "$DIR/.venv/bin/python" "$DIR/session.py" screenshot
bind = SUPER ALT SHIFT, R, exec, "$DIR/.venv/bin/python" "$DIR/session.py" split
bind = SUPER ALT, O, exec, "$DIR/.venv/bin/python" "$DIR/session_browser.py"
bind = SUPER SHIFT, K, exec, "$DIR/.venv/bin/python" "$DIR/t3_bridge.py" select-active
bind = SUPER CTRL SHIFT, K, exec, "$DIR/.venv/bin/python" "$DIR/t3_bridge.py" open new
$CONF_END
EOF
    if ! grep -Fq -- "$KOTODAMA_CONF" "$HYPRLAND_CONF"; then
        printf '\nsource = %s\n' "$KOTODAMA_CONF" >>"$HYPRLAND_CONF"
    fi
    echo "Installed Kotodama bindings in $KOTODAMA_CONF"
else
    echo "Hyprland config not found; installed the app but left keybindings unchanged." >&2
fi

AUTOSTART="$HYPR_DIR/autostart.lua"
if [[ -f "$AUTOSTART" ]] && command -v cliphist >/dev/null 2>&1; then
    remove_block "$AUTOSTART" "$CLIP_BEGIN" "$CLIP_END"
    if ! grep -Fq -- 'wl-paste --watch cliphist store' "$AUTOSTART"; then
        cat >>"$AUTOSTART" <<EOF

$CLIP_BEGIN
o.launch_on_start("wl-paste --watch cliphist store")
$CLIP_END
EOF
    fi
fi

if [[ -L "$HOME/.local/bin/auralis" ]]; then
    rm -f "$HOME/.local/bin/auralis"
fi

if command -v hyprctl >/dev/null 2>&1; then
    hyprctl reload
    errors="$(hyprctl configerrors)"
    if [[ -n "$errors" && "$errors" != "ok" ]]; then
        printf '%s\n' "$errors" >&2
        exit 1
    fi
fi

echo "Kotodama is set up at $DIR."
echo "Groq credentials belong in $CONFIG_DIR/.env; no T3 global defaults were changed."
