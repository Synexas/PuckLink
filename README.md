# PuckLink

**Use Vive Trackers in VRChat, on a standalone Quest or on PC, by plugging them into a separate computer or laptop.**

PuckLink is for players who have the trackers but not a PC or laptop strong enough to run VR. The laptop only
reads the trackers, so it doesn't have to run VRChat.

It also works over long distances: the trackers can be on one Wi-Fi and the PC running VRChat on another.

> **Early version.** It has had little testing on real hardware so far. Bug reports are welcome.

## Features

- One `PuckLink.exe`, with nothing else to install except SteamVR on the laptop
- Guided setup, including running SteamVR without a headset
- T-pose calibration that lines the trackers up with your body in VRChat
- Direct, encrypted laptop-to-PC connection using a pairing code, even across different Wi-Fis
- Relay mode: a PC can pass trackers on to a standalone Quest
- Live 3D preview of your body

## What you need

- Vive or Tundra trackers, their USB dongles, and at least one SteamVR base station
- A 64-bit Windows 10 or 11 computer near your play space, with [SteamVR](https://store.steampowered.com/app/250820/SteamVR/)
- At least one left and right pair of trackers. Hip and both feet is the usual set.

VIVE Ultimate Trackers are not supported.

## Ways to play

| VRChat runs on | Where to open PuckLink | Wi-Fi |
|---|---|---|
| Quest by itself | Laptop | Laptop and Quest on the same Wi-Fi |
| Your PC | Laptop and PC | Laptop can be on a different Wi-Fi |
| Quest by itself, through a PC | Laptop and PC | PC and Quest on the same Wi-Fi, laptop can be elsewhere |

## Getting started

1. Download `PuckLink.exe` from Releases and open it on the laptop. It isn't signed, so Windows may warn you:
   choose **More info > Run anyway**.
2. Pick **It has the trackers** and follow the setup. If you play through a PC, open PuckLink there too, pick
   **It receives the trackers**, and type its code into the laptop.
3. In VRChat, turn on **Action Menu > Options > OSC**.
4. Press **Calibrate T-pose**, put your headset on and hold the pose until the long high beep.
5. In VRChat's Quick Menu press **Calibrate FBT**, T-pose again and pull both triggers.

## Problems

| Problem | Try |
|---|---|
| Nothing shows up in VRChat | Press **Send a test message**. If nothing pops up above your head, check OSC, the Quest's IP address and the Wi-Fi. If it does, calibrate. |
| A router is blocking the direct connection | Strict networks and phone hotspots can do this. Put the laptop on the PC's Wi-Fi. |
| The tracker can't see a base station | Check the base station is on and has a clear view. |
| You face backwards | Left and right are probably swapped. |
| Your body slides around with your head | In **Fit**, untick "Line up with my headset", recalibrate, then use VRChat's Auto-center OSC Trackers. |
| Tracking slowly drifts off | Recalibrate, or strap a spare tracker to the headset and assign it to "On the headset". |

## Privacy and security

- The laptop and PC find each other through [ntfy.sh](https://ntfy.sh) and a public STUN server (Cloudflare or
  Google). Those services see your IP address. Tracker data is encrypted and goes directly between your computers.
- Keep your pairing code private. Anyone who has it could send fake trackers.
- **Known issue:** the control page can be opened from other devices on your Wi-Fi. It is protected only by a
  6-digit key over unencrypted HTTP. Don't use PuckLink on public Wi-Fi or forward port 8777. To block it, deny
  PuckLink (shown as Python) in Windows Firewall.

## Run from source

Python 3.12 or newer, on Windows:

```
pip install -r requirements.txt
python app/pucklink.py
```

Add `--demo` to try it with fake trackers and no hardware.

## Build the exe

Needs [uv](https://docs.astral.sh/uv/) and [Go](https://go.dev/) 1.22 or newer.

```
uv python install 3.12
uv python install --no-bin --install-dir winpy cpython-3.12-windows-x86_64-none
uv run --no-project --with pip python -m pip download --no-deps -d wheels openvr certifi
uv run --no-project --python 3.12 build.py winpy/<the folder inside> wheels PuckLink.exe
```

## Tests

```
pip install -r requirements-dev.txt
python tests/test_core.py
python tests/test_steamvr.py
python tests/test_link.py
```

`test_core.py` needs ports 8777 and 9000 free, so close PuckLink and VRChat first.

## How it's put together

| File | Job |
|---|---|
| `app/pucklink.py` | Reads trackers, calibrates, sends OSC, serves the interface |
| `app/link.py` | Laptop-to-PC connection |
| `app/steam.py` | Finds and configures SteamVR |
| `app/vec.py` | 3D maths |
| `app/ui.html` | The interface |
| `launcher/main.go` | The exe that unpacks and starts the app |

The exe bundles [Python](https://www.python.org/), [pyopenvr](https://github.com/cmbruns/pyopenvr) with Valve's
OpenVR library, and [certifi](https://github.com/certifi/python-certifi), each under its own license.

PuckLink is a fan project. It is not affiliated with HTC, Valve, VRChat, Meta or SlimeVR.
