# Reaper2WLED

Control WLED-powered LED strips from Reaper DAW. Project contains two Reaper scripts: scene triggers on timeline markers and real-time beat-synced animation.

!!!Note The scripts are 100% AI generated.

---

[toc]

---

## Hardware

| Item | Detail |
|---|---|
| Controller | ESP32 running WLED firmware |
| Device hostname | `wled.local` (WLED's default mDNS name; change in WLED Config → WiFi Setup) |
| Device IP | Assigned by your router (use the hostname above to avoid hard-coding) |
| JSON API | `http://<your-wled-host>/json/state` |
| UDP realtime | `<your-wled-host>:21324` |
| LED count | 301 (set to match your strip) |

## Files

| File | Purpose |
|---|---|
| `wled_test_JSON_send.py` | Standalone CLI tool — test connectivity, send colors, trigger presets |
| `wled_scene_trigger.lua` | Reaper script — triggers WLED presets when playback crosses named markers |
| `wled_realtime_udp.py` | Reaper script — streams real-time beat-synced colors over UDP |
| `deploy_to_reaper.ps1` | PowerShell helper that copies the Reaper scripts into your REAPER Scripts folder |

## wled_test_JSON_send.py — CLI Test Tool

No install needed (stdlib only). Run from any terminal. Use to confirm connectivity, send color commands, or trigger presets without opening Reaper.

```bash
python wled_test_JSON_send.py test              # check connectivity, print device state
python wled_test_JSON_send.py color 255 0 128   # set all LEDs to a solid color (R G B)
python wled_test_JSON_send.py preset 2          # activate WLED preset by ID
python wled_test_JSON_send.py off               # turn LEDs off
```

> **Note:** The `color` command disables AudioReactive and sets the effect to Solid. Re-enable AudioReactive in the WLED web UI or by activating a preset.

---

## Scene Trigger (`wled_scene_trigger.lua`)

Monitors playback and fires HTTP requests to WLED whenever playback crosses a named timeline marker.

### WLED Setup

1. Create presets in WLED web UI for each scene you want to trigger (verse, chorus, etc.). Note their preset numbers.
2. Ensure WLED is reachable at the IP/hostname configured in the script.

### Reaper Setup

1. Load the script: **Actions → New Action → Load ReaScript** → select `wled_scene_trigger.lua`
2. Double-click the action to run. Check the console for confirmation.
3. To stop: run the action again (Reaper prompts to terminate). LEDs are blacked out on exit.

#### Marker naming

1. Click timeline in Reaper where you wish to add markers.
2. Press `M` to add a marker, and name it according to the preset you want to trigger in WLED.
3. Add markers to the Reaper timeline using these names:

| Marker name | Effect |
|---|---|
| `wled:preset=1` | Activate preset 1 |
| `wled:preset=2` | Activate preset 2 |
| `wled:preset=N` | Activate preset N |
| `wled:off` | Turn LEDs off |

### Behavior notes

- **Pause** → LEDs hold last state
- **Full stop** → sends off command
- **Loop / seek backward** → marker tracking resets, markers re-fire on next pass

### Configuration (top of file)

```lua
local WLED_IP       = "wled.local"     -- replace with your device's hostname or IP
local POLL_INTERVAL = 0.1              -- seconds between scans
```

---

## Realtime Beat-Synced Effects (`wled_realtime_udp.py`)

Streams DRGB UDP packets to the LED strip at up to 30 fps, synchronized to Reaper's playback position and project BPM.

### Requirements

!!! warning Python 3.11 is required for Reaper's embedded Python environment. Python 3.13 is not compatible. Other versions have not been tested.

- Python 3.11 installed and configured in Reaper:
  - **Options → Preferences → Plug-ins → ReaScript**
  - Custom path to Python dll directory: `C:\Users\<username>\AppData\Local\Programs\Python\Python311`
  - Force ReaScript to use specific Python dll: `python311.dll`
- WLED: **Config → Sync Interfaces → Realtime** — enable "Receive UDP realtime", set timeout to 2 s

### Reaper (Realtime UDP) Setup

1. Load the script: **Actions → New Action → Load ReaScript** → select `wled_realtime_udp.py`
2. Double-click to run. Check the console for confirmation.
3. Press Play in Reaper — LEDs animate in sync with the beat.
4. To stop: run the action again (Reaper prompts to terminate).

#### Set Animation modes

Set `MODE` in the config block, or switch during live playback with `wled:mode=X` point markers or regions on the timeline.

| Mode | Description |
|---|---|
| `beat_hue` | Solid color cycling through the full color wheel once per `BEAT_DIVISION` beats |
| `beat_pulse` | `STATIC_COLOR` flashes on each cycle and decays between beats |
| `rainbow_wave` | Moving rainbow gradient that scrolls across the strip, locked to the beat |
| `chase` | A bright dot with a fading trail runs along the strip, speed locked to BPM |
| `sparkle` | Random LEDs flash and decay; new sparkles spawn on each beat |
| `vu_meter` | LEDs fill from one end driven by the Reaper master track peak level (real audio) |
| `static` | All LEDs hold `STATIC_COLOR` |

!!! Tip All modes except `beat_hue` and `rainbow_wave` (which are intrinsically multi-color) draw their color from `STATIC_COLOR`, so a single `wled:color=R,G,B` marker recolors them all.

#### Script Configuration (top of file)

In Reaper, Set defaults by editing the values in the `wled_realtime_udp.py` config block to match your setup and preferences. The script falls back to defaults if values are missing or invalid.

```python
WLED_IP             = "wled.local"     # replace with your device's hostname or IP
NUM_LEDS            = 301              # must match physical strip
FRAME_RATE          = 30               # fps; reduce to 20 if stuttering (see Performance)
DRGB_TIMEOUT        = 2                # seconds WLED holds last frame before reverting
MODE                = "beat_hue"
STATIC_COLOR        = (255, 200, 100)  # warm white default
BEAT_DIVISION       = 1                # 1=per beat, 4=per measure, 0.5=twice per beat
BRIGHTNESS          = 1.0              # global brightness multiplier, 0.0-1.0
TIMING_OFFSET       = 0.036            # forward shift to anticipate audio (see Timing)
ZONES               = [(0, NUM_LEDS)]  # see Zones section below
SPARKLE_DENSITY     = 8                # new sparkles per zone per beat
SPARKLE_DECAY_BEATS = 0.5              # how many beats each sparkle takes to fade
```

#### LED Zones (Segments)

`ZONES` at the top of the script subdivides the strip into independent segments. Every zone renders the current mode independently — so `vu_meter` across three zones gives three distinct VU meters, `chase` gives three running dots, and so on.

```python
ZONES = [(0, NUM_LEDS)]                       # single zone (default)
ZONES = [(0, 100), (100, 200), (200, 301)]    # three independent segments
```

Each tuple is `(start, end)` half-open. Markers and regions still apply globally — there is no per-zone targeting.

!!!Note DRGB realtime streaming overrides WLED's own Segments feature, so segment ranges must be defined here in `ZONES`, not in the WLED web UI.

### Real-time BPM and position tracking

The script continuously queries Reaper for the current play position and project tempo to synchronize animations to the beat. Use Reaper's markers and regions to change modes, colors, or beat division on the fly without stopping playback.

#### Markers (immediate changes)

Place point markers on the Reaper timeline to change settings the moment playback crosses them. No script editing or reload required.

| Marker name | Effect |
|---|---|
| `wled:mode=beat_hue` | Switch to hue cycle |
| `wled:mode=beat_pulse` | Switch to pulse |
| `wled:mode=rainbow_wave` | Switch to scrolling rainbow |
| `wled:mode=chase` | Switch to running dot |
| `wled:mode=sparkle` | Switch to random flashes |
| `wled:mode=vu_meter` | Switch to VU meter |
| `wled:mode=static` | Switch to static color |
| `wled:div=1` | One cycle per beat |
| `wled:div=4` | One cycle per measure |
| `wled:div=0.5` | Two cycles per beat |
| `wled:color=255,0,128` | Set `STATIC_COLOR` (affects static, beat_pulse, chase, sparkle, vu_meter) |
| `wled:bri=0.5` | Set global brightness multiplier (0.0-1.0) |
| `wled:offset=0.040` | Shift animation timing forward by 40 ms (see Timing) |
| `wled:preset=N` | Activate WLED preset N via HTTP and pause DRGB streaming so the preset becomes visible |
| `wled:off` | Send HTTP off command and pause streaming |

#### Reaper Regions (scoped overrides)

A drag-defined **region** (not a point marker) named with a `wled:` command temporarily overrides settings for its duration. On region entry the script snapshots the current `MODE`, `STATIC_COLOR`, `BEAT_DIVISION`, `BRIGHTNESS`, and streaming state; on exit it restores them all.

!!!Example A region named `wled:mode=vu_meter` covering the chorus switches to VU meter for that section, then reverts to whatever mode you were using before. A region named `wled:preset=2` activates preset 2 for its duration and auto-resumes realtime streaming on exit.

#### Mixing presets and realtime

Realtime DRGB streaming and WLED presets fundamentally compete: as long as DRGB packets arrive, WLED stays in realtime mode and presets are invisible. The Python script handles the handoff for you — when a `wled:preset=N` (or `wled:off`) marker is crossed it sends an HTTP command (which forces WLED out of realtime mode instantly, with no `DRGB_TIMEOUT` freeze) and pauses streaming. The next `wled:mode=X` marker resumes streaming.

Example timeline:

| Section | Marker at start | Behavior |
|---|---|---|
| Intro | `wled:mode=beat_hue` | Realtime hue cycle |
| Verse | `wled:preset=1` | Preset 1 (HTTP), streaming paused |
| Chorus | `wled:mode=sparkle` | Realtime sparkles, streaming resumed |
| Verse 2 | `wled:preset=1` | Preset 1 again |
| Outro | `wled:off` | LEDs off via HTTP |

Or use regions for sections that should auto-revert. A `wled:preset=2` region on the verse activates preset 2 for the duration; on exit, the realtime mode/color from before the verse resumes automatically — no marker needed at the end.

#### Timing offset (anticipating the audio)

There is unavoidable latency between Reaper reporting "we're at beat N" and the LEDs actually showing that beat's color: frame quantization (~16 ms at 30 fps), Python compute, UDP transit, and WLED applying the frame add up to roughly 30–50 ms. Without compensation, the visual peak of a beat-synced effect lands slightly *after* the audible kick.

`TIMING_OFFSET` at the top of the script shifts the play position used for animation math forward by that many seconds. Default is `~0.036` s (one half-frame + ~20 ms), which works for most setups. Positive values make visuals **lead** the audio; negative makes them **lag**.

| Marker name | Effect |
|---|---|
| `wled:offset=0.040` | Set timing offset to 40 ms forward |
| `wled:offset=0.060` | Try a larger offset if visuals still feel late |
| `wled:offset=0.0` | Disable offset (sync to Reaper's reported play position exactly) |
| `wled:offset=-0.020` | Negative — make visuals lag the audio |

Tune by ear with a strong, percussive track playing. The console logs each new offset value so you can see what's active.

#### Performance

The script is built to keep up at 30 fps on a modestly-loaded Reaper project:

- A 360-entry hue lookup table replaces ~900 trig-style HSV conversions per frame in `rainbow_wave` and `beat_hue`.
- The rainbow gradient is pre-computed per zone length and rotated by index each frame — no per-LED color math during playback.
- The project marker list is cached and only refreshed once per second instead of being re-walked via ctypes on every frame.
- The DRGB packet is built with in-place `bytearray.extend` rather than per-LED allocations.

If you still see stutter — typically on a CPU-heavy project with many plugins running in parallel — **reduce `FRAME_RATE` in the config block from 30 to 20 (or even 15)**. Lower frame rate means more headroom per frame, at the cost of visibly less-smooth motion in modes that move (rainbow_wave, chase, sparkle). Solid-color modes look identical at any frame rate.

> **Tip:** For live shows, render the full mix to a single audio track. Reaper streams audio to your interface with negligible CPU instead of running the full plugin chain in realtime — this leaves plenty of headroom for the script to run at 30 fps with no stutter.

### Behavior notes

- **Pause** → LEDs hold last frame (or current preset)
- **Full stop** → restores any region-modified state; sends all-black packet only if currently streaming (no flash if a preset is active)
- **Seek / loop** → marker crossings reset; regions re-evaluate based on current play position
- **Preset transitions** are instant — no `DRGB_TIMEOUT` gap, because the HTTP preset command forces WLED out of realtime before the next UDP packet arrives
- The Python script alone handles both realtime streaming and HTTP preset activation. The Lua script is now optional, useful only for preset-only setups that don't need realtime animation.

---

## Which script to run

For most setups, **just run `wled_realtime_udp.py`** — it now handles both realtime DRGB streaming and HTTP preset activation. Use `wled:preset=N` markers to fire presets and `wled:mode=X` markers (or any other realtime marker) to resume streaming. Transitions are instant in both directions.

`wled_scene_trigger.lua` is still included for preset-only setups that don't need realtime animation. It handles the same `wled:preset=N` and `wled:off` markers via HTTP but doesn't stream DRGB.

If you load both scripts simultaneously they will both fire HTTP for `wled:preset=N` markers (harmless duplication) but only the Python script will stream realtime — there is no longer a conflict between them.

---

## Troubleshooting

| Problem | Check |
|---|---|
| No response from device | `python wled_test_JSON_send.py test` — confirms basic connectivity |
| Colors not updating | AudioReactive may be overriding — `wled_test_JSON_send.py color` disables it automatically |
| Markers not firing | Reload the script; on startup it logs every `wled:` marker and region found. If nothing is listed, check spelling and that the names start with lowercase `wled:` |
| Lua script hangs Reaper | Should not happen — uses `reaper.ExecProcess(cmd, -2)` (fire and forget) |
| Python script not loading | Confirm Python dll status shows "installed" in Reaper preferences; Python 3.13 is not compatible — use 3.11 |
| UDP has no effect | Confirm "Receive UDP realtime" is enabled in WLED Config → Sync Interfaces |
| Beat modes look wrong | Check project BPM is set; script falls back to 120 BPM if tempo map returns zero |
| LEDs revert mid-song | Increase `DRGB_TIMEOUT` in script and matching timeout in WLED Sync settings |
| Visuals feel late vs. the audio | Raise `TIMING_OFFSET` (try `wled:offset=0.060`) — the default 36 ms doesn't compensate for every setup |
| Visuals feel early vs. the audio | Lower or negate `TIMING_OFFSET` (try `wled:offset=0.0` or `wled:offset=-0.020`) |
| Stutter on heavy projects | Reduce `FRAME_RATE` to 20 or 15; or render the mix to a single audio track for live shows |
