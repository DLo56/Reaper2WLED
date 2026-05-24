"""
WLED Realtime UDP -- Reaper 7 Python ReaScript
==============================================

Streams DRGB UDP packets to a WLED LED strip in sync with Reaper playback.
Colours animate based on the project BPM and playback position.

SETUP
-----
1. In WLED web UI: Config -- Sync Interfaces -- Realtime
     Enable  "Receive UDP realtime"
     Set     "Realtime timeout" to match DRGB_TIMEOUT below (default 2 s)
     Port should remain 21324
     Save

2. In Reaper: Options -- Preferences -- Plug-ins -- ReaScript
     Enable Python and set the path to your Python DLL/dylib
     Click Apply -- status should read "Python: Loaded successfully"
     Restart Reaper

3. Edit the CONFIGURATION block below (IP, LED count, mode, etc.)

4. Actions -- New Action -- New ReaScript -- Python
   Paste or load this file, then double-click the action to run.
   Check Reaper's console for startup confirmation and any errors.

MODES
-----
  beat_hue      Solid colour cycling through the wheel once per BEAT_DIVISION
  beat_pulse    STATIC_COLOR flashing on each BEAT_DIVISION and decaying between
  rainbow_wave  Moving rainbow gradient across the strip, scrolling with the beat
  chase         Bright LED with a fading trail running along the strip on beat
  sparkle       Random LEDs flash and decay; new sparkles spawn on each beat
  vu_meter      LEDs fill from one end driven by the Reaper master track peak level
  static        All LEDs hold STATIC_COLOR

MARKER CONTROL (point markers fire on cross; regions are scoped)
----------------------------------------------------------------
Point markers apply the change at the moment playback crosses them.
REGIONS (drag-defined ranges) with a wled: name snapshot current state on entry
and revert on exit -- great for "this section uses vu_meter, then go back".
Use ONE region at a time; nested/overlapping wled: regions are undefined.

  wled:mode=beat_hue      switch to beat_hue mode (also resumes streaming)
  wled:mode=beat_pulse    switch to beat_pulse mode
  wled:mode=rainbow_wave  switch to rainbow_wave mode
  wled:mode=chase         switch to chase mode
  wled:mode=sparkle       switch to sparkle mode
  wled:mode=vu_meter      switch to vu_meter mode
  wled:mode=static        switch to static mode
  wled:div=1              cycle once per beat (default)
  wled:div=4              cycle once per measure (4/4 time)
  wled:div=0.5            cycle twice per beat
  wled:color=255,0,128    set STATIC_COLOR (R,G,B integers 0-255)
                          affects static, beat_pulse, chase, sparkle, vu_meter
  wled:bri=0.5            set brightness multiplier (0.0 to 1.0)
  wled:offset=0.040       shift animation timing forward by 40 ms to compensate
                          for pipeline latency (default ~36 ms). Use positive
                          values to make visuals lead the audio, negative to lag.
  wled:preset=N           activate WLED preset N via HTTP and pause streaming
                          so the preset becomes visible. The next wled:mode=X
                          marker (or region exit) resumes streaming.
  wled:off                send HTTP off command and pause streaming

ZONES
-----
ZONES at the top of the script splits the strip into independent segments.
Every zone runs the same mode independently -- vu_meter on three zones
gives three distinct VU meters. WLED's own Segments UI is bypassed by DRGB
streaming, so configure zone ranges here, not in WLED.

STOPPING
--------
  Run the script again -- Reaper will prompt to terminate the running instance.
  On exit a black (all off) packet is sent and the UDP socket is closed.

  Pause holds the last frame. Only a full stop blacks out the LEDs.
"""

import socket
import time
import math
import random
import json
import threading
import urllib.request
import urllib.error

from ctypes import CFUNCTYPE, c_int, c_uint64, c_double, c_byte, c_char_p, c_void_p, byref
from reaper_python import _ft

# REAPER's shipped RPR_EnumProjectMarkers3 binding is broken: it returns the
# input string instead of dereferencing the char** that REAPER fills in. The
# binary's actual signature uses char** (REAPER hands you a pointer to its
# own internal name string), not char* + name_sz as the public docs claim.
# We call the raw C function directly and dereference the returned pointer.
_ENUM_MARKER = CFUNCTYPE(
    c_int,
    c_uint64,   # ReaProject* (0 = current project)
    c_int,      # idx
    c_void_p,   # bool*   isrgn
    c_void_p,   # double* pos
    c_void_p,   # double* rgnend
    c_void_p,   # char**  name (REAPER writes its internal pointer here)
    c_void_p,   # int*    markridx
    c_void_p,   # int*    color
)(_ft['EnumProjectMarkers3'])


def _enum_marker(idx):
    """Return (retval, isrgn, pos, rgnend, name) for the marker at the given idx."""
    isrgn    = c_byte(0)
    pos      = c_double(0)
    rgnend   = c_double(0)
    name_ptr = c_char_p()
    markridx = c_int(0)
    color    = c_int(0)
    r = _ENUM_MARKER(
        c_uint64(0), c_int(idx),
        byref(isrgn), byref(pos), byref(rgnend),
        byref(name_ptr),
        byref(markridx), byref(color),
    )
    name = name_ptr.value.decode("utf-8", errors="replace") if name_ptr.value else ""
    return r, bool(isrgn.value), pos.value, rgnend.value, name

# ---- CONFIGURATION ----------------------------------------------------------

WLED_IP       = "__WLED_IP__"   # hostname or IP of your WLED device (injected by deploy script)
WLED_PORT     = 21324             # WLED realtime UDP port -- leave at default
NUM_LEDS      = 301               # physical LED count; change if your strip differs
FRAME_RATE    = 30                # target frames per second (reduce to 20 if stuttering)
DRGB_TIMEOUT  = 2                 # seconds WLED holds the last frame before reverting
                                  # to normal operation -- keep in sync with WLED's
                                  # Config -- Sync Interfaces -- Realtime timeout setting
MODE          = "beat_hue"        # beat_hue | beat_pulse | rainbow_wave | chase
                                  # sparkle | vu_meter | static
STATIC_COLOR  = (255, 200, 100)   # base colour for static, beat_pulse, chase, sparkle
                                  # can be changed live with wled:color= markers
BEAT_DIVISION = 1                 # beats per animation cycle
                                  #   1   = once per beat (default)
                                  #   4   = once per measure (4/4 time)
                                  #   0.5 = twice per beat
                                  # can also be changed live with wled:div=N markers
BRIGHTNESS    = 1.0               # global brightness multiplier, 0.0 to 1.0
                                  # can be changed live with wled:bri=N markers

# Shift the play position used for animation math forward by this many seconds.
# Compensates for the pipeline latency between Reaper saying "we're at beat N"
# and the LEDs actually showing the corresponding colour:
#   ~16 ms average frame quantisation (at 30 fps)
#   ~5  ms Python compute + packet build
#   ~2  ms UDP transit
#   ~10 ms WLED applying the frame
# Default ~36 ms anticipates the audio so beat hits feel synchronised. Tune
# per-room by ear, or live with wled:offset=N markers.
TIMING_OFFSET = (1.0 / FRAME_RATE) / 2.0 + 0.020

# Strip zones: each (start, end) tuple is a half-open LED range that runs
# the current mode independently. Default is one zone covering the whole
# strip. Example for three independent VU meters:
#   ZONES = [(0, 100), (100, 200), (200, 301)]
ZONES = [(0, 100), (100, 200), (200, 301)]

SPARKLE_DENSITY     = 8           # new sparkles per zone per beat (sparkle mode)
SPARKLE_DECAY_BEATS = 0.5         # how many beats a sparkle takes to fade out

# VU meter reads the Reaper master track by default.
# To monitor a specific track instead, change get_vu_level() to use
# RPR_GetTrack(0, index) where index 0 is the first track.

# ---- STATE (do not edit) ----------------------------------------------------

_sock            = None   # single UDP socket, opened at startup
_last_frame_t    = 0.0    # wall-clock time of the last executed frame
_last_error_t    = 0.0    # wall-clock time of the last logged UDP error
_last_play_state = 0      # GetPlayState() from the previous tick
_last_pos        = None   # play position from the previous tick (for marker crossing)
_vu_level        = 0.0    # smoothed VU peak level, 0.0 to 1.0
_sparkles        = []     # list of [led_idx, age_in_beats] for sparkle mode
_last_beat_phase = 0.0    # previous frame beat_phase, for detecting beat boundaries
_active_region   = None   # currently-active wled: region (pos, rgnend, name) or None
_saved_state     = None   # snapshot of settings taken when a region was entered
_streaming       = True   # when False, DRGB packets are suppressed (preset is active)
_wled_addr       = None   # WLED_IP resolved to an IP at startup; see hostname note below

# Marker caching: walking the project marker list via ctypes every frame is
# expensive (~540 C calls/sec at 30 fps with 18 markers). Markers don't change
# frame-to-frame, so we cache them and only refresh periodically.
_marker_cache      = []   # cached list of (pos, name) for wled: point markers
_region_cache      = []   # cached list of (pos, rgnend, name) for wled: regions
_last_marker_scan  = 0.0  # wall-clock time of the last full marker rescan
MARKER_RESCAN_PERIOD = 10.0  # seconds between marker list refreshes

# ---- COLOUR HELPERS ---------------------------------------------------------

def hsv_to_rgb(h, s, v):
    """Convert HSV to (r, g, b) each 0-255. h: 0-360, s and v: 0.0-1.0."""
    h = h % 360.0
    c = v * s
    x = c * (1.0 - abs((h / 60.0) % 2.0 - 1.0))
    m = v - c
    if   h < 60:  r, g, b = c,   x,   0.0
    elif h < 120: r, g, b = x,   c,   0.0
    elif h < 180: r, g, b = 0.0, c,   x
    elif h < 240: r, g, b = 0.0, x,   c
    elif h < 300: r, g, b = x,   0.0, c
    else:         r, g, b = c,   0.0, x
    return (int((r + m) * 255), int((g + m) * 255), int((b + m) * 255))


# 360-entry hue lookup table for fully-saturated, full-brightness colours.
# Replaces hsv_to_rgb(h, 1.0, 1.0) at runtime -- a single list index is ~50x
# faster than the trig-free hsv math, which adds up across 301+ LEDs/frame.
_HUE_LUT = [hsv_to_rgb(h, 1.0, 1.0) for h in range(360)]


def _hue(h_360):
    """Fast lookup for a fully-saturated, full-brightness hue (h in degrees)."""
    return _HUE_LUT[int(h_360) % 360]


# Pre-computed static rainbow gradient per zone length. The pattern itself
# only depends on the zone length (each LED's relative hue position is i/len).
# We compute it once on first use and rotate it by beat_phase each frame, which
# replaces 301 hsv_to_rgb calls per frame with a couple of list slices.
_RAINBOW_PATTERNS = {}  # zone_len -> list of RGB tuples


def _rainbow_pattern(zone_len):
    pattern = _RAINBOW_PATTERNS.get(zone_len)
    if pattern is None:
        pattern = [_HUE_LUT[int((i / zone_len) * 360) % 360] for i in range(zone_len)]
        _RAINBOW_PATTERNS[zone_len] = pattern
    return pattern


def _apply_brightness(colors):
    """Scale all (r, g, b) tuples in a list by the global BRIGHTNESS multiplier."""
    if BRIGHTNESS >= 1.0:
        return colors
    b = max(0.0, min(1.0, BRIGHTNESS))
    return [(int(r * b), int(g * b), int(bl * b)) for r, g, bl in colors]


# ---- PACKET BUILDING --------------------------------------------------------

def build_packet(colors):
    """
    Assemble a DRGB UDP packet from a list of (r, g, b) tuples.

    DRGB packet layout:
      Byte 0   : Protocol = 0x02 (DRGB mode)
      Byte 1   : Timeout in seconds
      Bytes 2+ : R, G, B per LED in strip order

    Packet size for 301 LEDs = 905 bytes, well within the 1472-byte UDP limit.
    """
    pkt = bytearray([2, DRGB_TIMEOUT])
    for r, g, b in colors:
        # & 0xFF guards against out-of-range values from animation math.
        # extend() appends in place without allocating a temporary -- much
        # faster than pkt += bytearray([...]) which allocates twice per LED.
        pkt.extend((r & 0xFF, g & 0xFF, b & 0xFF))
    return pkt


# ---- VU METER ---------------------------------------------------------------

def get_vu_level():
    """
    Read the Reaper master track peak and return a smoothed 0.0-1.0 amplitude.
    Fast attack, slow decay -- classic VU meter feel.
    """
    global _vu_level
    try:
        track = RPR_GetMasterTrack(0)
        # Use the louder of left (channel 0) and right (channel 1)
        raw = max(RPR_Track_GetPeakInfo(track, 0),
                  RPR_Track_GetPeakInfo(track, 1))
        raw = min(max(raw, 0.0), 1.0)
    except Exception:
        raw = 0.0

    if raw > _vu_level:
        _vu_level = raw * 0.7 + _vu_level * 0.3    # fast attack
    else:
        _vu_level = raw * 0.05 + _vu_level * 0.95  # slow decay
    return _vu_level


# ---- ANIMATION MODES --------------------------------------------------------

def _zone_colors(mode, pos, bpm, zone_len):
    """
    Render one zone of length zone_len for the given mode.
    Returns a list of (r, g, b) tuples of length zone_len.

    Per-zone rendering means every zone in ZONES draws the mode independently,
    so e.g. vu_meter across three zones gives three distinct VU meters.
    """
    if mode == "beat_hue":
        # beat_phase cycles 0.0 to 1.0 over BEAT_DIVISION beats.
        # Mapped to hue this gives one full colour-wheel rotation per cycle.
        beat_phase = (pos * bpm / 60.0 / BEAT_DIVISION) % 1.0
        return [_hue(beat_phase * 360.0)] * zone_len

    if mode == "beat_pulse":
        # STATIC_COLOR at full brightness on each cycle, decaying to 20%.
        beat_phase = (pos * bpm / 60.0 / BEAT_DIVISION) % 1.0
        bri = 1.0 - 0.8 * beat_phase
        r, g, b = STATIC_COLOR
        return [(int(r * bri), int(g * bri), int(b * bri))] * zone_len

    if mode == "rainbow_wave":
        # Use the pre-computed pattern and just rotate it by beat_phase.
        # This replaces zone_len hsv_to_rgb calls per zone per frame with
        # two list slices -- the main hot-path optimisation for this script.
        beat_phase = (pos * bpm / 60.0 / BEAT_DIVISION) % 1.0
        pattern    = _rainbow_pattern(zone_len)
        shift      = int(beat_phase * zone_len) % zone_len
        return pattern[shift:] + pattern[:shift]

    if mode == "chase":
        # Bright dot at head position with a short fading trail behind it.
        beat_phase = (pos * bpm / 60.0 / BEAT_DIVISION) % 1.0
        head = int(beat_phase * zone_len) % zone_len
        trail_len = max(2, zone_len // 20)
        colors = [(0, 0, 0)] * zone_len
        r, g, b = STATIC_COLOR
        for i in range(trail_len):
            led_idx = (head - i) % zone_len
            bri = 1.0 - (i / trail_len)
            colors[led_idx] = (int(r * bri), int(g * bri), int(b * bri))
        return colors

    if mode == "vu_meter":
        level = get_vu_level()
        lit   = int(zone_len * level)
        return [STATIC_COLOR] * lit + [(0, 0, 0)] * (zone_len - lit)

    if mode == "static":
        return [STATIC_COLOR] * zone_len

    return [(0, 0, 0)] * zone_len


def _compute_sparkle(pos, bpm):
    """
    Sparkle mode owns persistent state (active sparkles + last beat phase) and
    spans the whole strip rather than rendering per-zone, so it's handled here
    instead of in _zone_colors. New sparkles are spawned per-zone on each beat
    boundary, which keeps each zone visually independent.
    """
    global _sparkles, _last_beat_phase

    beat_phase = (pos * bpm / 60.0 / BEAT_DIVISION) % 1.0
    dt_beats   = (beat_phase - _last_beat_phase) % 1.0

    # Detect beat boundary (phase wrapped backward)
    if beat_phase < _last_beat_phase:
        zones = ZONES if ZONES else [(0, NUM_LEDS)]
        for start, end in zones:
            for _ in range(SPARKLE_DENSITY):
                led_idx = random.randint(start, max(start, end - 1))
                _sparkles.append([led_idx, 0.0])

    # Advance ages and drop dead sparkles
    _sparkles = [
        [idx, age + dt_beats]
        for idx, age in _sparkles
        if age + dt_beats < SPARKLE_DECAY_BEATS
    ]
    _last_beat_phase = beat_phase

    colors = [(0, 0, 0)] * NUM_LEDS
    r, g, b = STATIC_COLOR
    for idx, age in _sparkles:
        if 0 <= idx < NUM_LEDS:
            bri = max(0.0, 1.0 - age / SPARKLE_DECAY_BEATS)
            colors[idx] = (int(r * bri), int(g * bri), int(b * bri))
    return colors


def compute_colors(mode, pos, bpm):
    """
    Top-level renderer. Sparkle owns the whole strip (state-based); every
    other mode renders per-zone and is spliced into the full color list.
    """
    if mode == "sparkle":
        return _apply_brightness(_compute_sparkle(pos, bpm))

    colors = [(0, 0, 0)] * NUM_LEDS
    zones = ZONES if ZONES else [(0, NUM_LEDS)]
    for start, end in zones:
        end_clipped = min(end, NUM_LEDS)
        zone_len = end_clipped - start
        if zone_len <= 0:
            continue
        zone_colors = _zone_colors(mode, pos, bpm, zone_len)
        colors[start:end_clipped] = zone_colors[:zone_len]

    if mode not in ("beat_hue", "beat_pulse", "rainbow_wave", "chase",
                    "vu_meter", "static"):
        RPR_ShowConsoleMsg("[WLED] WARNING: unknown MODE '{}'\n".format(mode))

    return _apply_brightness(colors)


# ---- SENDING ----------------------------------------------------------------

def _send(colors):
    """Send a frame; rate-limit UDP error messages to at most one per second."""
    global _last_error_t
    try:
        _sock.sendto(build_packet(colors), (_wled_addr or WLED_IP, WLED_PORT))
    except Exception as exc:
        now = time.time()
        if now - _last_error_t >= 1.0:
            RPR_ShowConsoleMsg("[WLED] UDP send error: {}\n".format(exc))
            _last_error_t = now


def _send_black():
    _send([(0, 0, 0)] * NUM_LEDS)


def _http_post_state(payload):
    """
    Fire-and-forget POST to WLED's /json/state on a daemon thread so the
    30 fps main loop never blocks on a network round-trip. Used to activate
    presets and to turn LEDs off -- both of which force WLED out of realtime
    mode instantly, avoiding the DRGB_TIMEOUT freeze that "just stop sending"
    would produce.
    """
    def worker():
        try:
            data = json.dumps(payload).encode()
            req  = urllib.request.Request(
                "http://{}/json/state".format(_wled_addr or WLED_IP),
                data=data,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            urllib.request.urlopen(req, timeout=2).read()
        except Exception as exc:
            RPR_ShowConsoleMsg("[WLED] HTTP error: {}\n".format(exc))
    threading.Thread(target=worker, daemon=True).start()


# ---- MARKER-BASED LIVE CONTROL ----------------------------------------------

def _list_wled_markers():
    """
    Called once at startup. Logs every wled: marker found in the project so
    you can verify both that the API is reachable and that marker names match
    the expected format. Any API error is printed instead of silently ignored.
    """
    found_markers = 0
    found_regions = 0
    try:
        idx = 0
        while True:
            retval, isrgn, pos, rgnend, name = _enum_marker(idx)
            if retval <= 0:
                break
            idx += 1
            if not name.startswith("wled:"):
                continue
            if isrgn:
                found_regions += 1
                RPR_ShowConsoleMsg("[WLED] Region '{}' {:.3f}s -> {:.3f}s\n".format(
                    name, pos, rgnend))
            else:
                found_markers += 1
                RPR_ShowConsoleMsg("[WLED] Marker '{}' at {:.3f}s\n".format(name, pos))
    except Exception as exc:
        RPR_ShowConsoleMsg("[WLED] Marker scan error: {}\n".format(exc))
        return
    RPR_ShowConsoleMsg(
        "[WLED] {} wled: marker(s), {} wled: region(s) found\n"
        .format(found_markers, found_regions)
    )


_VALID_MODES = ("beat_hue", "beat_pulse", "rainbow_wave", "chase",
                "sparkle", "vu_meter", "static")


def _apply_wled_command(suffix):
    """Parse a wled: marker suffix (the part after 'wled:') and apply it."""
    global MODE, BEAT_DIVISION, STATIC_COLOR, BRIGHTNESS, TIMING_OFFSET, _streaming

    if suffix.startswith("mode="):
        new_mode = suffix[5:]
        if new_mode in _VALID_MODES:
            was_paused = not _streaming
            MODE = new_mode
            _streaming = True
            if was_paused:
                # Coming out of preset mode. The lor=1 we sent on preset entry
                # can be sticky in some WLED versions ("until reboot") and
                # would block our next UDP packet from entering realtime. Reset
                # it explicitly so WLED honors the resumed DRGB stream.
                _http_post_state({"lor": 0})
            RPR_ShowConsoleMsg("[WLED] mode: {}\n".format(new_mode))
        else:
            RPR_ShowConsoleMsg("[WLED] Unknown mode: {}\n".format(new_mode))

    elif suffix.startswith("div="):
        try:
            BEAT_DIVISION = float(suffix[4:])
            RPR_ShowConsoleMsg("[WLED] div: {}\n".format(BEAT_DIVISION))
        except ValueError:
            RPR_ShowConsoleMsg("[WLED] Invalid div: {}\n".format(suffix[4:]))

    elif suffix.startswith("color="):
        try:
            parts = suffix[6:].split(",")
            raw   = (int(parts[0]), int(parts[1]), int(parts[2]))
            STATIC_COLOR = tuple(max(0, min(255, v)) for v in raw)
            if raw != STATIC_COLOR:
                RPR_ShowConsoleMsg(
                    "[WLED] color: {} (clamped from {} -- RGB must be 0-255)\n"
                    .format(STATIC_COLOR, raw))
            else:
                RPR_ShowConsoleMsg("[WLED] color: {}\n".format(STATIC_COLOR))
        except (ValueError, IndexError):
            RPR_ShowConsoleMsg("[WLED] Invalid color: {}\n".format(suffix[6:]))

    elif suffix.startswith("bri="):
        try:
            BRIGHTNESS = min(1.0, max(0.0, float(suffix[4:])))
            RPR_ShowConsoleMsg("[WLED] brightness: {}\n".format(BRIGHTNESS))
        except ValueError:
            RPR_ShowConsoleMsg("[WLED] Invalid bri: {}\n".format(suffix[4:]))

    elif suffix.startswith("offset="):
        try:
            TIMING_OFFSET = float(suffix[7:])
            RPR_ShowConsoleMsg(
                "[WLED] timing offset: {:.3f}s ({:+.0f} ms)\n"
                .format(TIMING_OFFSET, TIMING_OFFSET * 1000))
        except ValueError:
            RPR_ShowConsoleMsg("[WLED] Invalid offset: {}\n".format(suffix[7:]))

    elif suffix.startswith("preset="):
        try:
            preset_id = int(suffix[7:])
            # lor=1 ("live override, once") tells WLED to honor this preset
            # immediately even though realtime mode was just active. Without
            # this, WLED waits for the DRGB timeout to expire before applying
            # the preset, producing a ~2 second freeze on the last DRGB frame.
            _http_post_state({"lor": 1, "ps": preset_id})
            _streaming = False
            RPR_ShowConsoleMsg("[WLED] preset: {} (streaming paused)\n".format(preset_id))
        except ValueError:
            RPR_ShowConsoleMsg("[WLED] Invalid preset: {}\n".format(suffix[7:]))

    elif suffix == "off":
        _http_post_state({"lor": 1, "on": False})
        _streaming = False
        RPR_ShowConsoleMsg("[WLED] off (streaming paused)\n")

    else:
        RPR_ShowConsoleMsg("[WLED] Unknown wled: command: {}\n".format(suffix))


def _snapshot_state():
    return {
        "MODE": MODE,
        "STATIC_COLOR": STATIC_COLOR,
        "BEAT_DIVISION": BEAT_DIVISION,
        "BRIGHTNESS": BRIGHTNESS,
        "_streaming": _streaming,
    }


def _restore_state(snap):
    global MODE, STATIC_COLOR, BEAT_DIVISION, BRIGHTNESS, _streaming
    MODE          = snap["MODE"]
    STATIC_COLOR  = snap["STATIC_COLOR"]
    BEAT_DIVISION = snap["BEAT_DIVISION"]
    BRIGHTNESS    = snap["BRIGHTNESS"]
    _streaming    = snap["_streaming"]


def _refresh_marker_cache():
    """
    Re-scan the project marker list and update the module-level caches. Called
    periodically rather than every frame because ctypes calls into Reaper are
    relatively expensive and the marker list rarely changes during playback.
    """
    global _marker_cache, _region_cache, _last_marker_scan

    point_markers = []
    wled_regions  = []
    idx = 0
    while True:
        try:
            retval, isrgn, pos, rgnend, name = _enum_marker(idx)
        except Exception as exc:
            if idx == 0:
                RPR_ShowConsoleMsg("[WLED] Marker scan error: {}\n".format(exc))
            break
        if retval <= 0:
            break
        idx += 1
        if not name.startswith("wled:"):
            continue
        if isrgn:
            wled_regions.append((pos, rgnend, name))
        else:
            point_markers.append((pos, name))

    _marker_cache     = point_markers
    _region_cache     = wled_regions
    _last_marker_scan = time.time()


def scan_wled_markers(play_pos, prev_pos):
    """
    Per-frame marker/region scan.

    Point markers fire on crossing (prev_pos < marker_pos <= play_pos).
    Regions use state-based semantics: at any frame, if play_pos is inside a
    wled: region and we are not already in that region, we enter it (snapshot
    current state, apply region's command). When we are no longer inside the
    active region, we restore the snapshot. This handles seeks and starts
    inside a region without special-casing.

    Marker lists are cached and only refreshed every MARKER_RESCAN_PERIOD
    seconds. Position math is done against the cache every frame -- only the
    full enum-via-ctypes walk is throttled.
    """
    global _active_region, _saved_state

    # Refresh cache if it's stale
    if time.time() - _last_marker_scan > MARKER_RESCAN_PERIOD:
        _refresh_marker_cache()

    # Point markers: fire on crossing
    for pos, name in _marker_cache:
        if prev_pos < pos <= play_pos:
            _apply_wled_command(name[5:])

    # Regions: state-based. Find the region (if any) containing play_pos.
    current_region = None
    for pos, rgnend, name in _region_cache:
        if pos <= play_pos < rgnend:
            current_region = (pos, rgnend, name)
            break

    if current_region != _active_region:
        # Exit previously-active region first (restore state)
        if _active_region is not None and _saved_state is not None:
            was_streaming = _streaming
            RPR_ShowConsoleMsg("[WLED] region exit: {}\n".format(_active_region[2]))
            _restore_state(_saved_state)
            # If exiting brings streaming back, clear any sticky lor flag.
            if _streaming and not was_streaming:
                _http_post_state({"lor": 0})
            _saved_state   = None
            _active_region = None

        # Enter new region (snapshot + apply)
        if current_region is not None:
            RPR_ShowConsoleMsg("[WLED] region enter: {}\n".format(current_region[2]))
            _saved_state   = _snapshot_state()
            _active_region = current_region
            _apply_wled_command(current_region[2][5:])


# ---- MAIN DEFERRED LOOP -----------------------------------------------------

def main_loop():
    """
    Core loop, scheduled via RPR_defer().

    RPR_defer() fires as fast as Reaper idles -- potentially thousands of
    times per second. Wall-clock comparison against _last_frame_t converts
    that to a stable FRAME_RATE target without busy-spin waste.

    Note: RPR_defer() takes a string in Python ReaScript, not a function
    reference. The string "main_loop()" is evaluated in this module's global
    namespace, so the function must remain at module level.
    """
    global _last_frame_t, _last_play_state, _last_pos
    global _active_region, _saved_state

    now = time.time()
    if now - _last_frame_t < 1.0 / FRAME_RATE:
        RPR_defer("main_loop()")
        return
    _last_frame_t = now

    # GetPlayState() flags: 0=stopped  1=playing  2=paused  5=playing+recording
    play_state  = RPR_GetPlayState()
    is_playing  = (play_state == 1) or (play_state == 5)
    was_playing = (_last_play_state == 1) or (_last_play_state == 5)

    # Transition: playing to stopped.
    # Pause (state 2) intentionally does NOT black out -- LEDs hold the last
    # frame while paused and resume animating when playback continues.
    if was_playing and not is_playing and play_state == 0:
        # Only send black if we were actually streaming -- otherwise we'd
        # flash a black frame over the active preset.
        if _streaming:
            _send_black()
        _last_pos = None
        # Restore any region-modified state and clear region tracking.
        if _active_region is not None and _saved_state is not None:
            _restore_state(_saved_state)
        _active_region = None
        _saved_state   = None
        RPR_ShowConsoleMsg("[WLED] Playback stopped\n")

    if is_playing:
        pos = RPR_GetPlayPosition()
        bpm = RPR_TimeMap_GetDividedBpmAtTime(pos)
        if not bpm or bpm <= 0:
            bpm = 120.0

        prev = _last_pos if _last_pos is not None else pos
        # Backward jump (loop or seek): reset prev so markers don't fire spuriously
        if pos < prev - 0.3:
            prev = pos
        # Marker crossings use the unshifted position so markers fire at the
        # actual wall-clock moment the cursor crosses them.
        scan_wled_markers(pos, prev)
        _last_pos = pos

        # Only stream DRGB when _streaming is True. During preset sections it
        # is False, so we yield to whatever preset WLED is currently showing.
        if _streaming:
            # Animation math uses pos + TIMING_OFFSET so the visual peak of
            # beat-synced effects lines up with the audible beat. The offset
            # compensates for pipeline latency (frame quantisation + Python +
            # UDP + WLED). Tuneable live via wled:offset=N markers.
            _send(compute_colors(MODE, pos + TIMING_OFFSET, bpm))

    _last_play_state = play_state
    RPR_defer("main_loop()")


# ---- STARTUP AND CLEANUP ----------------------------------------------------

def cleanup():
    """
    Registered via RPR_atexit -- runs when the script is terminated.

    Only send a black DRGB packet if we were actually streaming. If we were
    in preset mode (_streaming=False), the black packet would briefly force
    WLED back into realtime mode showing black, then revert after the
    DRGB_TIMEOUT -- a visible flash. Leaving WLED alone in preset mode is
    much cleaner.
    """
    if _streaming:
        _send_black()
    if _sock:
        _sock.close()
    RPR_ShowConsoleMsg("[WLED] Stopped, socket closed.\n")


# Resolve WLED_IP to an actual IP once at startup. If WLED_IP is a .local
# mDNS hostname (the default), the first per-request DNS lookup on Windows
# can take 1-2 seconds, which would show up as a freeze on the first
# realtime->preset transition. Resolving once and caching the IP eliminates
# that. Falls back to using the original string if resolution fails.
try:
    _wled_addr = socket.gethostbyname(WLED_IP)
    RPR_ShowConsoleMsg("[WLED] Resolved {} -> {}\n".format(WLED_IP, _wled_addr))
except Exception as exc:
    _wled_addr = WLED_IP
    RPR_ShowConsoleMsg("[WLED] DNS resolution failed for {}: {}\n".format(WLED_IP, exc))

# Open the UDP socket once; reused for every frame to avoid socket
# creation overhead at 30 fps.
_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

# Reset live override at startup. Clears any sticky lor=1 left over from a
# previous run so realtime UDP works correctly on the very first frame.
_http_post_state({"lor": 0})

RPR_ShowConsoleMsg(
    "[WLED] Started | {} | {} LEDs | {} fps | mode={}\n"
    .format(_wled_addr, NUM_LEDS, FRAME_RATE, MODE)
)

RPR_atexit("cleanup()")
_list_wled_markers()
main_loop()
