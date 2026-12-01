-- Kotodama bindings for Omarchy's Hyprland Lua config.
-- Prefer running ./install.sh; it writes this managed block to bindings.lua.
local dir = os.getenv("HOME") .. "/dev/personal/kotodama"
local py = dir .. "/.venv/bin/python"
local function command(script, args)
  return py .. " " .. dir .. "/" .. script .. " " .. (args or "")
end

o.rebind("SUPER + H", "Kotodama dictation to active T3 chat", command("dictate.py", "toggle --route active"))
o.bind("SUPER + SHIFT + H", "Kotodama dictation to new T3 chat", command("dictate.py", "toggle --route new"))
o.rebind("SUPER + SHIFT + S", "Kotodama screenshot to active T3 chat", command("agent_capture.py", "active"))
o.bind("SUPER + ALT + SHIFT + S", "Kotodama screenshot to new T3 chat", command("agent_capture.py", "new"))
o.bind("SUPER + CTRL + ALT + R", "Kotodama session record and screenshot", command("session.py", "toggle"))
o.bind("SUPER + CTRL + ALT + I", "Kotodama session screenshot", command("session.py", "screenshot"))
o.bind("SUPER + CTRL + ALT + SHIFT + I", "Kotodama split transcript segment", command("session.py", "split"))
o.bind("SUPER + CTRL + ALT + O", "Kotodama browse sessions", command("session_browser.py"))
o.bind("SUPER + ALT + SHIFT + T", "Open Kotodama T3 project", command("t3_bridge.py", "open active"))
o.bind("SUPER + CTRL + ALT + SHIFT + T", "Route next capture to a new T3 chat", command("t3_bridge.py", "open new"))
