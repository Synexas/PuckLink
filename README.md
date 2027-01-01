# PuckLink

**Use Vive Trackers in VRChat, on a standalone Quest or on PC, by plugging them into a separate computer or laptop.**

PuckLink is for players who have the trackers but not a PC or laptop strong enough to run VR. The laptop only
reads the trackers, so it doesn't have to run VRChat.

It also works over long distances: the trackers can be on one Wi-Fi and the PC running VRChat on another.

> **Early version.** It has had little testing on real hardware so far. Bug reports are welcome.

## Features

- One `PuckLink.exe`, with nothing else to install except SteamVR on the laptop
- Guided setup, including running SteamVR without a headset
- Sends your trackers as they really are: calibrating only places the hip, and the others keep their real positions
  around it
- Calibrate in a T-pose with your feet apart or together (pencil T-pose)
- Optional SteamVR driver, so a PC sees them as Vive Tracker 3.0s in any SteamVR game
- Fills in hips, waist/chest, elbows and knees when you have no tracker there
- Drift correction while you play, using your headset's position from VRChat
- Direct, encrypted laptop-to-PC connection using a pairing code, even across different Wi-Fis
- Remembers the computers you pair, so you only type a code once
- Finds your Quest on the Wi-Fi for you
- Shows tracker battery levels, where the tracker reports them
- Relay mode: a PC can pass trackers on to a standalone Quest
- Live 3D preview of your body

## What you need

- Vive or Tundra trackers, their USB dongles, and at least one SteamVR base station
- A 64-bit Windows 10 or 11 computer near your play space, with [SteamVR](https://store.steampowered.com/app/250820/SteamVR/)
- At least one left and right pair of trackers. Hip and both feet is the usual set, and both feet is enough if
  PuckLink fills in the rest.

VIVE Ultimate Trackers are not supported.

## Ways to play

| VRChat runs on | Where to open PuckLink | Wi-Fi |
|---|---|---|
| Quest by itself | Laptop | Laptop and Quest on the same Wi-Fi |
| Your PC, over OSC | Laptop and PC | Laptop can be on a different Wi-Fi |
| Your PC, as Vive Trackers in SteamVR | Laptop and PC | Laptop can be on a different Wi-Fi |
| Quest by itself, through a PC | Laptop and PC | PC and Quest on the same Wi-Fi, laptop can be elsewhere |

## Getting started

1. Download `PuckLink.exe` from [Releases](https://github.com/Synexas/PuckLink/releases) and open it on the laptop. It isn't signed, so Windows may warn you:
   choose **More info > Run anyway**.
2. Pick **It has the trackers** and follow the setup. If you play through a PC, open PuckLink there too, pick
   **It receives the trackers**, and type its code into the laptop. The laptop saves that PC by name and
   reconnects by itself from then on.
3. In VRChat, turn on **Action Menu > Options > OSC**.
4. Put your headset on and walk around normally for 10 to 20 seconds, so PuckLink learns which way you face. Then press
   **Calibrate T-pose** and hold the pose until the long high beep. It doesn't matter where you look.
5. In VRChat's Quick Menu press **Calibrate FBT**, T-pose again and pull both triggers.

## Vive Trackers in SteamVR (optional)

By default the PC passes trackers to VRChat over OSC, with nothing to install. If you would rather have them show up as
real trackers, for VRChat or any other SteamVR game:

1. Open PuckLink on the PC and pick **Vive Trackers in SteamVR**.
2. Close SteamVR and press **Install**. This copies PuckLink's driver into its own folder and adds it to SteamVR's list
   of drivers. **Remove the driver** undoes both.
3. Start SteamVR with your headset, and calibrate on the laptop with the headset on.
4. Use the game's own full-body calibration. In VRChat you can leave OSC off.

Each tracker appears as a Vive Tracker 3.0 with its body role already set. The driver only listens to PuckLink on the
same PC.

## How calibration works

PuckLink moves the whole set of trackers as one solid piece. The hip tracker goes to hip height under your head, turned
the way you face, and every other tracker follows with its real position and rotation. Set **Hip tracker above floor** in
**Fit** if you know it. Without a hip tracker, the lowest pair is
used instead.

Your direction comes from walking about. Your headset and your trackers follow the same path, so PuckLink turns one path
until it fits the other. If you calibrate before walking, it asks you to walk afterwards and then corrects itself: do that
before the full-body calibration in VRChat. This needs your headset's position, from VRChat or SteamVR. Without it,
PuckLink goes by the line between your left and right trackers, so keep your feet level.

## Filling in missing body parts

PuckLink can work out hips, waist/chest, elbows and knees from your headset, hands and feet. Choose which ones in
**Fit**, or click a body part in **Body** and pick **Fill it in**. Knees start switched off.

- A part with a real tracker always uses the tracker. Its switch turns itself off.
- Elbows follow your wrist angle: palm down flares the elbow out, palm in tucks it. Knees follow your foot angle.
- It needs both feet trackers, and VRChat sharing your headset position (see below). For elbows, hold your
  controllers and keep your palms down while you calibrate.
- These are estimates. A real hip tracker will always be better, especially for sitting, dancing and lying down.

## Drift correction

Base stations and the Quest track separately, so your legs slowly creep away from your body. PuckLink compares
your headset's position with your hip or chest tracker and eases the trackers back, at most 1 cm per second.

- VRChat sends the headset's position only to apps you allow. Accept its prompt when it finds PuckLink.
- Allow PuckLink (shown as Python) on private networks in Windows Firewall, on the computer next to VRChat: the PC
  if you use one, otherwise the laptop.
- Calibrate once VRChat is sharing the position. PuckLink then spends about 30 seconds learning how you stand.
- It fixes slow creep, not sudden moves. If you recentre the headset it pauses and asks you to calibrate again.
- Direction can only be corrected from walking around, not from standing on one spot.

## Problems

| Problem | Try |
|---|---|
| Nothing shows up in VRChat | Press **Send a test message**. If nothing pops up above your head, check OSC, the Quest's IP address and the Wi-Fi. If it does, calibrate. |
| A router is blocking the direct connection | Strict networks and phone hotspots can do this. Put the laptop on the PC's Wi-Fi. |
| The tracker can't see a base station | Check the base station is on and has a clear view. |
| You face backwards | Left and right are probably swapped. |
| Your body slides around with your head | In **Fit**, untick "Line up with my headset", recalibrate, then use VRChat's Auto-center OSC Trackers. |
| Tracking slowly drifts off | Check the drift correction status in **Fit**, recalibrate, or strap a spare tracker to the headset and assign it to "On the headset". |

## Using less memory

PuckLink itself is small; most of the memory goes to its window, which is a browser window. To get that back, turn on
**Settings > Keep running when I close this window**, then close it. Open `PuckLink.exe` again to bring the window
back, and press **Quit** in Settings to stop PuckLink.

## Privacy and security

- The laptop and PC find each other through [ntfy.sh](https://ntfy.sh) and a public STUN server (Cloudflare or
  Google). Those services see your IP address. Tracker data is encrypted and goes directly between your computers.
- Keep your pairing code private. Anyone who has it could send fake trackers.
- Phone control is off unless you turn it on. Its address contains a long random key, but the page isn't
  encrypted, so don't use it on public Wi-Fi.
- With drift correction or filled-in body parts on, PuckLink receives your headset and hand positions from VRChat. They are used on
  your own computers only and are never saved.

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
uv run --no-project --with pip python -m pip download --no-deps --only-binary=:all: --platform win_amd64 --python-version 3.12 -d wheels openvr certifi zeroconf ifaddr
uv run --no-project --python 3.12 build.py winpy/<the folder inside> wheels PuckLink.exe
```

The SteamVR driver is already built in `driver/pucklink`. To rebuild it you need MinGW-w64 and Valve's
[OpenVR SDK](https://github.com/ValveSoftware/openvr): `driver/build.sh openvr/headers`.

## Tests

```
pip install -r requirements-dev.txt
python tests/test_core.py
python tests/test_steamvr.py
python tests/test_link.py
python tests/test_drift.py
python tests/test_direction.py
python tests/test_ik.py
python tests/test_fill.py
python tests/test_pcvr.py
```

`test_core.py` needs ports 8777 and 9000 free, so close PuckLink and VRChat first.

## How it's put together

| File | Job |
|---|---|
| `app/pucklink.py` | Reads trackers, calibrates, sends OSC, serves the interface |
| `app/link.py` | Laptop-to-PC connection |
| `app/align.py` | Finds which way you face from walking about |
| `app/drift.py` | Drift correction |
| `app/headset.py` | Receives headset and hand positions from VRChat (OSCQuery) |
| `app/ik.py` | Works out body parts that have no tracker |
| `app/pcvr.py` | Feeds the SteamVR driver on the PC |
| `driver/` | The SteamVR driver |
| `app/steam.py` | Finds and configures SteamVR |
| `app/vec.py` | 3D maths |
| `app/ui.html` | The interface |
| `launcher/main.go` | The exe that unpacks and starts the app |

The exe bundles [Python](https://www.python.org/), [pyopenvr](https://github.com/cmbruns/pyopenvr) with Valve's
OpenVR library, [python-zeroconf](https://github.com/python-zeroconf/python-zeroconf),
[ifaddr](https://github.com/ifaddr/ifaddr) and [certifi](https://github.com/certifi/python-certifi), each under its own license.

PuckLink is a fan project. It is not affiliated with HTC, Valve, VRChat, Meta or SlimeVR.
