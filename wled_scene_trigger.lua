--[[============================================================
  WLED Scene Trigger — Reaper 7 ReaScript (Lua)
  ================================================================

  WHAT IT DOES
    Watches Reaper's playback position and fires HTTP requests to
    your WLED device whenever playback crosses a named timeline
    marker.  Supports preset activation and LED off commands.

  SETUP
    1. Change WLED_IP below to your device's IP address.
    2. In Reaper, add timeline markers using the naming scheme below.
    3. Actions → Show Action List → find "wled_scene_trigger" → double-click.

  MARKER NAMING SCHEME
    wled:preset=1   → activate WLED preset 1
    wled:preset=2   → activate WLED preset 2
    wled:preset=N   → activate WLED preset N
    wled:off        → turn LEDs off
    (any "wled:" marker with an unrecognised suffix is logged and skipped)

  HOW TO STOP
    Run the script again from the Action list — Reaper will prompt to
    terminate the running instance.  On exit the script sends an off
    command so the LEDs don't stay stuck in the last triggered state.

  NOTES
    • Pause is intentionally NOT treated as "stop" — lights hold their
      state while paused and resume reacting when playback continues.
    • Looping back past a marker resets tracking so the marker fires
      again on each pass.
    • HTTP path used at startup is printed to Reaper's console.

  REQUIREMENTS
    • curl.exe — built-in on Windows 10+  (no install needed)
      OR js_ReaScriptAPI extension (faster native HTTP path)
    • WLED device reachable on your local network

  ============================================================--]]


-- ============================================================
--  CONFIGURATION — edit these values
-- ============================================================

local WLED_IP       = "__WLED_IP__"  -- mDNS hostname of your WLED device (injected by deploy script)
local POLL_INTERVAL = 0.1              -- seconds between timeline scans (100 ms)

-- Derived — no need to change
local WLED_URL = "http://" .. WLED_IP .. "/json/state"


-- ============================================================
--  STATE
-- ============================================================

local triggered  = {}  -- set of marker index-numbers fired this play-run
local last_pos   = nil -- play position on the previous tick
local last_state = 0   -- GetPlayState() result from the previous tick
local last_tick  = 0   -- reaper.time_precise() timestamp of the last executed tick


-- ============================================================
--  LOGGING
-- ============================================================

local function log(msg)
    reaper.ShowConsoleMsg("[WLED " .. os.date("%H:%M:%S") .. "] " .. msg .. "\n")
end


-- ============================================================
--  HTTP — tries js_ReaScriptAPI; falls back to curl
-- ============================================================

local IS_WINDOWS = reaper.GetOS():sub(1, 3) == "Win"

-- JS_HTTP_Request (js_ReaScriptAPI) is intentionally NOT used here.
-- Despite appearances it is a synchronous/blocking call: Reaper's main
-- thread stalls until the full HTTP round-trip completes, causing
-- noticeable UI freezes.  reaper.ExecProcess with timeout=0 is the
-- only truly fire-and-forget option available in Reaper Lua.

local function send_json(body)
    local cmd
    if IS_WINDOWS then
        -- curl.exe is bundled with Windows 10+; no install needed
        cmd = string.format(
            'curl.exe -s -X POST -H "Content-Type: application/json" -d "%s" "%s"',
            body, WLED_URL
        )
    else
        cmd = string.format(
            "curl -s -X POST -H 'Content-Type: application/json' -d '%s' '%s'",
            body, WLED_URL
        )
    end
    -- timeout=-2 → "no wait + minimize": Reaper spawns the process and
    -- returns immediately without waiting for curl to finish.
    -- -1 also works (no wait) but -2 additionally suppresses any console
    -- window flash on Windows when curl.exe is spawned.
    -- NOTE: 0 means "block until process exits" — do NOT use 0 here.
    reaper.ExecProcess(cmd, -2)
end

-- "lor":1 = "live override, once" -- forces WLED to honor this command even
-- if realtime UDP is currently active, so presets/off take effect without
-- waiting for the realtime timeout to expire.
local function send_preset(id)
    send_json('{"lor":1,"ps":' .. tostring(id) .. '}')
end

local function send_off()
    send_json('{"lor":1,"on":false}')
end


-- ============================================================
--  MARKER SCANNING
-- ============================================================

-- Iterates every project marker and fires the appropriate HTTP
-- request for each "wled:…" marker whose position falls in the
-- half-open window (prev_pos, play_pos] — i.e. playback just
-- crossed it this tick.
--
-- Each marker is fired at most once per play-run.  The `triggered`
-- table is keyed by markrgnindexnumber (the user-visible number
-- shown in the timeline) and cleared when playback restarts or
-- loops back past a marker.

local function scan_markers(play_pos, prev_pos)
    local idx = 0
    while true do
        -- EnumProjectMarkers3(proj, idx) → retval, isrgn, pos, rgnend, name, markridx, color
        local retval, isrgn, pos, _, name, markridx =
            reaper.EnumProjectMarkers3(0, idx)

        -- retval ≤ 0 means no marker exists at this index; end of list
        if retval <= 0 then break end
        idx = idx + 1

        -- Skip regions; only handle point markers with the "wled:" prefix
        if not isrgn and name:sub(1, 5) == "wled:" then

            -- A marker is "crossed" when the previous position was strictly
            -- before it and the current position is at or past it.
            local crossed = (prev_pos < pos) and (play_pos >= pos)

            if crossed and not triggered[markridx] then
                triggered[markridx] = true

                local suffix = name:sub(6)  -- everything after "wled:"

                if suffix == "off" then
                    log(string.format("Marker '%s' at %.2fs → off", name, pos))
                    send_off()

                else
                    -- Parse "preset=N" -> N
                    local preset_str = suffix:match("^preset=(.+)$")
                    local preset_id  = preset_str and tonumber(preset_str) or nil
                    if preset_id then
                        log(string.format(
                            "Marker '%s' at %.2fs → preset %d",
                            name, pos, preset_id
                        ))
                        send_preset(preset_id)
                    else
                        -- Unrecognised suffix — warn and continue
                        log(string.format(
                            "WARNING: marker '%s' has unrecognised suffix '%s'" ..
                            " — expected 'preset=N' or 'off', skipping",
                            name, suffix
                        ))
                    end
                end
            end
        end
    end
end


-- ============================================================
--  MAIN DEFERRED LOOP
-- ============================================================

local function main_loop()
    -- Throttle: skip execution if not enough time has passed since last tick.
    -- reaper.defer() fires as fast as Reaper idles (potentially thousands of
    -- times per second); time_precise() lets us target a real-world interval.
    local now = reaper.time_precise()
    if now - last_tick < POLL_INTERVAL then
        reaper.defer(main_loop)
        return
    end
    last_tick = now

    -- GetPlayState() flags: 0=stopped, 1=playing, 2=paused, 5=playing+recording
    local play_state = reaper.GetPlayState()
    local play_pos   = reaper.GetPlayPosition()

    local is_playing  = (play_state == 1) or (play_state == 5)
    local was_playing = (last_state  == 1) or (last_state  == 5)

    -- ── Transition: playing → stopped ────────────────────────
    --
    -- Pause (play_state == 2) is intentionally ignored here — lights
    -- hold their last state while paused and markers continue from
    -- where playback resumes.
    if was_playing and play_state == 0 then
        log("Playback stopped — sending off")
        send_off()
        triggered = {}
        last_pos  = nil

    -- ── Transition: stopped / paused → playing ───────────────
    elseif is_playing and not was_playing then
        log(string.format("Playback started at %.2fs", play_pos))
        triggered = {}
        -- Seed last_pos to the current position so that any markers
        -- already behind the playhead do not fire on the first tick.
        last_pos = play_pos

    -- ── Continuous playback ───────────────────────────────────
    elseif is_playing then
        local prev = last_pos or play_pos

        -- Detect a backward position jump (loop point, manual seek, etc.).
        -- 0.3 s threshold avoids false positives from normal timing jitter
        -- while reliably catching real jumps.  On a jump, clear the
        -- triggered set so markers can fire again on the new pass.
        if play_pos < prev - 0.3 then
            log(string.format(
                "Position jumped backward (%.2fs → %.2fs) — resetting marker tracking",
                prev, play_pos
            ))
            triggered = {}
        end

        scan_markers(play_pos, prev)
        last_pos = play_pos
    end

    last_state = play_state
    reaper.defer(main_loop)
end


-- ============================================================
--  STARTUP & CLEANUP
-- ============================================================

reaper.atexit(function()
    log("Script exiting — sending off")
    send_off()
end)

log(string.format(
    "Started — target: %s  |  HTTP: %s (async via ExecProcess)",
    WLED_URL,
    IS_WINDOWS and "curl.exe" or "curl"
))
log("Marker naming:  wled:preset=N  wled:off")

main_loop()
