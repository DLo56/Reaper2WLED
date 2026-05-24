# Reaper2WLED - Claude Project Instructions

## Formatting Rules (enforced, no exceptions)

Never use arrows (->, =>), em dashes (--, or the unicode em dash), or emojis in:
- Terminal output text
- Code files
- Inline comments or docstrings

## Project Summary

Control WLED-powered LED strips from Reaper DAW. Two independent control paths:

1. Scene triggering: Lua ReaScript fires HTTP requests to WLED when playback crosses named markers
2. Realtime animation: Python ReaScript streams DRGB UDP packets at up to 30 fps, beat-synced to project BPM

## Hardware

| Item | Value |
|---|---|
| Controller | ESP32 running WLED firmware |
| Hostname | wled-5v.local |
| IP | 192.168.0.146 |
| LED count | 301 |
| JSON API | http://wled-5v.local/json/state |
| UDP realtime port | 21324 |

## File Index

| File | Purpose |
|---|---|
| wled_test_JSON_send.py | CLI connectivity tool: test, color, preset, off commands. Run from any terminal. Note: README refers to this as wled_send.py but the actual filename is wled_test_JSON_send.py |
| wled_scene_trigger.lua | Reaper Lua ReaScript: fires HTTP preset requests at wled:N markers |
| wled_scene_trigger_Rev0.lua | Earlier revision of the scene trigger script, kept for reference |
| wled_realtime_udp.py | Reaper Python ReaScript: streams DRGB UDP packets synced to BPM |
| Reaper2WLED_Guide.md | Full architecture notes and AI prompts used to generate the scripts |
| README.md | User-facing quick reference |
| WLED-Gledopto.url | Browser shortcut to the WLED web UI |

## Python Version Requirement

Python 3.11 is required for wled_realtime_udp.py in Reaper. Python 3.13 is NOT compatible.

Reaper Python config (already set on this machine):
- Options - Preferences - Plug-ins - ReaScript
- Custom path: C:\Users\dmlop\AppData\Local\Programs\Python\Python311
- DLL: python311.dll

## Common Test Commands

```
python wled_test_JSON_send.py test
python wled_test_JSON_send.py color 255 0 128
python wled_test_JSON_send.py preset 2
python wled_test_JSON_send.py off
```

## Marker Naming Conventions

Scene trigger (Lua script, standalone preset-only setups):
- wled:preset=N  activate WLED preset N via HTTP
- wled:off       turn LEDs off

Realtime UDP (Python script, handles BOTH realtime streaming and HTTP presets):
- wled:mode=beat_hue       solid colour cycling through the colour wheel
- wled:mode=beat_pulse     STATIC_COLOR flash decaying between beats
- wled:mode=rainbow_wave   moving rainbow gradient locked to the beat
- wled:mode=chase          bright dot with fading trail running along the strip
- wled:mode=sparkle        random LEDs flash and decay, new ones per beat
- wled:mode=vu_meter       fill driven by Reaper master track peak level
- wled:mode=static         all LEDs hold STATIC_COLOR
- wled:div=1               one cycle per beat
- wled:div=4               one cycle per measure
- wled:div=0.5             two cycles per beat
- wled:color=255,0,128     set STATIC_COLOR (affects static, beat_pulse, chase, sparkle, vu_meter)
- wled:bri=0.5             set brightness multiplier (0.0 to 1.0)
- wled:preset=N            activate WLED preset N (sends HTTP, pauses DRGB streaming so
                           the preset becomes visible). Next wled:mode= resumes streaming.
- wled:off                 send HTTP off command and pause DRGB streaming

Mixing realtime and presets: when the Python script crosses wled:preset=N or
wled:off it sends an HTTP command (forcing WLED out of realtime mode instantly,
no DRGB_TIMEOUT freeze) and stops sending DRGB packets. The next wled:mode=
marker resumes streaming. Regions also work: a region named wled:preset=2
activates preset 2 for its duration and auto-reverts on exit.

Regions (drag-defined ranges with a wled: name) snapshot current settings on
entry and revert on exit. Example: a region named wled:mode=vu_meter switches
to VU meter for its duration, then restores the previous mode. Use one region
at a time; nested or overlapping wled: regions are undefined.

## DRGB UDP Packet Format

Byte 0: protocol = 2 (DRGB mode)
Byte 1: timeout in seconds
Bytes 2+: R, G, B per LED in strip order

Packet size for 301 LEDs = 905 bytes (well within 1472-byte UDP limit).

## Key Config Values (top of each script)

wled_realtime_udp.py:
- WLED_IP = "wled-5v.local"
- NUM_LEDS = 301
- FRAME_RATE = 30
- DRGB_TIMEOUT = 2
- MODE = "beat_hue"
- STATIC_COLOR = (255, 200, 100)   # warm white default; used by static / beat_pulse / chase / sparkle
- BEAT_DIVISION = 1
- BRIGHTNESS = 1.0
- ZONES = [(0, NUM_LEDS)]          # subdivide strip into independent segments
- SPARKLE_DENSITY = 8               # new sparkles per zone per beat
- SPARKLE_DECAY_BEATS = 0.5         # how many beats each sparkle takes to fade

DRGB realtime streaming overrides WLED's own Segments feature, so zones must
be defined here in ZONES, not in the WLED web UI.

wled_scene_trigger.lua:
- WLED_IP = "wled-5v.local"
- POLL_INTERVAL = 0.1

## Architecture Notes

Both scripts can run simultaneously. The Lua script sets presets at section markers. The Python script layers realtime animation over them during playback. When UDP packets stop (playback stopped or DRGB timeout reached), WLED reverts to the last preset the Lua script set.

The Lua script uses reaper.ExecProcess with timeout=-2 (fire and forget) for all HTTP calls, not js_ReaScriptAPI, because js_ReaScriptAPI blocks the main thread.

The Python main_loop uses wall-clock delta against _last_frame_t to hit the FRAME_RATE target, since RPR_defer fires as fast as Reaper idles.
