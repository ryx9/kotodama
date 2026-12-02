-- Kotodama bindings for Omarchy's Hyprland Lua config.
-- Prefer running ./install.sh; it writes this managed block to bindings.lua.
local dir = os.getenv("HOME") .. "/dev/personal/kotodama"
local py = dir .. "/.venv/bin/python"
local function command(script, args)
  return py .. " " .. dir .. "/" .. script .. " " .. (args or "")
end

o.window("^org\\.omarchy\\.kotodama-picker$", {
  float = true,
  center = true,
  size = { 900, 560 },
  ["hyprbars:no_bar"] = true,
})

o.rebind("SUPER + H", "Kotodama dictation (paste if T3 focused, else pick chat)", command("dictate.py", "toggle --route active"))
o.bind("SUPER + SHIFT + H", "Kotodama dictation to new T3 chat", command("dictate.py", "toggle --route new"))
hl.unbind("SUPER + CTRL + ALT + C")
o.bind("SHIFT + PRINT", "Kotodama screenshot to active T3 chat", command("agent_capture.py", "active"))
o.bind("CTRL + SHIFT + PRINT", "Kotodama screenshot to new T3 chat", command("agent_capture.py", "new"))
o.bind("SUPER + R", "Kotodama session record and screenshot", command("session.py", "toggle"))
o.bind("SUPER + SHIFT + R", "Kotodama session screenshot", command("session.py", "screenshot"))
o.bind("SUPER + ALT + SHIFT + R", "Kotodama split transcript segment", command("session.py", "split"))
o.bind("SUPER + ALT + O", "Kotodama browse sessions", command("session_browser.py"))
o.rebind("SUPER + SHIFT + K", "Choose T3 project/chat", command("t3_bridge.py", "select-project"))
o.bind("SUPER + CTRL + SHIFT + K", "Route next capture to a new T3 chat", command("t3_bridge.py", "open new"))
