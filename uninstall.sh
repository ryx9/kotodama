#!/usr/bin/env bash
set -euo pipefail

CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"
LUA_BINDINGS="$CONFIG_HOME/hypr/bindings.lua"
HYPRLAND_CONF="$CONFIG_HOME/hypr/hyprland.conf"
KOTODAMA_CONF="$CONFIG_HOME/hypr/kotodama.conf"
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

remove_block "$LUA_BINDINGS" "$LUA_BEGIN" "$LUA_END"
remove_block "$CONFIG_HOME/hypr/autostart.lua" "$CLIP_BEGIN" "$CLIP_END"
remove_block "$HYPRLAND_CONF" "$CONF_BEGIN" "$CONF_END"
if [[ -f "$HYPRLAND_CONF" ]]; then
    tmp="$(mktemp)"
    awk -v source="source = $KOTODAMA_CONF" '$0 != source {print}' "$HYPRLAND_CONF" >"$tmp"
    cat "$tmp" >"$HYPRLAND_CONF"
    rm -f "$tmp"
fi
rm -f "$KOTODAMA_CONF"

if command -v hyprctl >/dev/null 2>&1; then
    hyprctl reload
    hyprctl configerrors
fi

if [[ -d "$(dirname "${BASH_SOURCE[0]}")/.venv" ]]; then
    rm -rf "$(dirname "${BASH_SOURCE[0]}")/.venv"
fi

echo "Removed Kotodama bindings and its virtual environment."
echo "Kept your Groq key, T3 project, captures, sessions, and project files."
