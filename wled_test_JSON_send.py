"""
wled_send.py — Send JSON configs to WLED hardware.

Usage:
    python wled_send.py test          # check connectivity, print current state
    python wled_send.py color R G B   # set all LEDs to solid color (0-255 each)
    python wled_send.py preset N      # activate preset by ID number
    python wled_send.py off           # turn LEDs off

Examples:
    python wled_send.py test
    python wled_send.py color 255 0 0
    python wled_send.py preset 2
    python wled_send.py off
"""

import sys
import json
import urllib.request
import urllib.error

WLED_IP = "wled-5v.local"
BASE_URL = f"http://{WLED_IP}/json"


def get_state():
    """GET /json/state — returns parsed JSON or raises."""
    with urllib.request.urlopen(f"{BASE_URL}/state", timeout=5) as resp:
        return json.loads(resp.read())


def post_state(payload: dict):
    """POST /json/state with payload dict — returns parsed response JSON."""
    data = json.dumps(payload).encode()
    req = urllib.request.Request(
        f"{BASE_URL}/state",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=5) as resp:
        return json.loads(resp.read())


def cmd_test():
    print(f"Connecting to WLED at {WLED_IP} ...")
    state = get_state()
    on = state.get("on")
    bri = state.get("bri")
    ps = state.get("ps", "none")
    print(f"  on={on}  brightness={bri}  active_preset={ps}")
    print("Connection OK.")


def cmd_color(r: int, g: int, b: int):
    print(f"Setting color R={r} G={g} B={b}")
    payload = {
        "on": True,
        "AudioReactive": {"on": False},  # stop AudioReactive overriding color
        "seg": [{"id": 0, "col": [[r, g, b]], "fx": 0}],  # fx=0 = Solid effect
    }
    resp = post_state(payload)
    print(f"  Response: {resp}")


def cmd_preset(preset_id: int):
    print(f"Activating preset {preset_id}")
    resp = post_state({"ps": preset_id})
    print(f"  Response: {resp}")


def cmd_off():
    print("Turning LEDs off")
    resp = post_state({"on": False})
    print(f"  Response: {resp}")


def main():
    args = sys.argv[1:]

    if not args:
        print(__doc__)
        sys.exit(0)

    cmd = args[0].lower()

    try:
        if cmd == "test":
            cmd_test()

        elif cmd == "color":
            if len(args) < 4:
                print("Usage: python wled_send.py color R G B")
                sys.exit(1)
            r, g, b = int(args[1]), int(args[2]), int(args[3])
            if not all(0 <= v <= 255 for v in (r, g, b)):
                print("R, G, B must each be 0–255")
                sys.exit(1)
            cmd_color(r, g, b)

        elif cmd == "preset":
            if len(args) < 2:
                print("Usage: python wled_send.py preset N")
                sys.exit(1)
            cmd_preset(int(args[1]))

        elif cmd == "off":
            cmd_off()

        else:
            print(f"Unknown command: {cmd}")
            print(__doc__)
            sys.exit(1)

    except urllib.error.URLError as e:
        print(f"Network error: {e.reason}")
        print(f"  Is WLED reachable at {WLED_IP}? Try: ping {WLED_IP}")
        sys.exit(1)


if __name__ == "__main__":
    main()
