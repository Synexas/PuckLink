"""PuckLink: Vive/Tundra trackers (SteamVR, no headset) -> VRChat OSC trackers.

One program for both computers. On the laptop it reads trackers, calibrates on a T-pose and sends.
On the PC it receives over the internet and hands the messages to VRChat or to a Quest on its Wi-Fi.

  pucklink.py --demo          fake trackers, to try it without hardware
  pucklink.py --no-window     don't open the window

All maths happens in Unity/VRChat space: metres, left-handed, +Y up, +Z forward.
"""
import argparse
import gc
import json
import math
import os
import secrets
import socket
import struct
import subprocess
import sys
import threading
import time
import webbrowser
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import steam
from link import Link, clean_name, new_code, own_ips, split_frame, tidy_code
from align import Align, Pivot, Turns
from drift import Drift, heading, unity_matrix
from pcvr import PCVR
from headset import PARTS, Headset, find_vrchat, osc_messages, read_poses
from ik import Body
from vec import Mat, Vec, mean, mean_rotation, rot_y

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("PUCKLINK_DATA") or Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "PuckLink")
VERSION = "0.3.6"
WEB_PORT = 8777
PHONE_PORT = 8778  # only open while phone control is switched on
RATE = 72  # sends per second

# role -> (VRChat tracker number, joint height as a fraction of body height)
ROLES = {
    "hip": (1, 0.530), "chest": (2, 0.720),
    "left_foot": (3, 0.039), "right_foot": (4, 0.039),
    "left_knee": (5, 0.285), "right_knee": (6, 0.285),
    "left_elbow": (7, 0.818), "right_elbow": (8, 0.818),
    "head": ("head", 0.870),  # optional tracker strapped to the Quest
}
PAIRS = [("left_foot", "right_foot"), ("left_knee", "right_knee"), ("left_elbow", "right_elbow")]
# parts that can be estimated without a tracker. Knees are off until asked for.
GUESSABLE = ("hip", "chest", "left_elbow", "right_elbow", "left_knee", "right_knee")
HEAD_BONE = ROLES["head"][1]
FROM_STEAM = "/pucklink/steamvr"  # laptop-PC link only: these poses are in SteamVR's space
DEFAULTS = {
    "device": "", "setup_done": False, "pc_code": "", "relay": "here", "relay_ip": "",
    "target": "quest", "code": "", "ip": "", "port": 9000, "height": 1.70, "foot_height": 0.10, "foot_forward": 0.08,
    "countdown": 10, "snap": True, "align_head": True, "exact": True,
    "pose": "tpose", "drift": True, **{f"ik_{k}": "knee" not in k for k in GUESSABLE},
    "phone": False, "background": False, "saved": [],
    "nudge": {"x": 0.0, "y": 0.0, "z": 0.0, "yaw": 0.0}, "roles": {}, "key": "",
}
LIMITS = {"port": (1, 65535), "height": (0.8, 2.5), "foot_height": (0, 0.4),
          "foot_forward": (-0.2, 0.3), "countdown": (3, 60)}


# ---------------------------------------------------------------- maths

def to_unity(m):
    """OpenVR 3x4 pose (right-handed, -Z forward) -> Unity position and rotation."""
    flip = Mat([[1, 0, 0], [0, 1, 0], [0, 0, -1]])
    return flip @ Vec(*(row[3] for row in m)), flip @ Mat([row[:3] for row in m]) @ flip


def unity_euler(r):
    """Rotation matrix -> Unity Euler degrees (applied Z, then X, then Y)."""
    x = math.asin(max(-1.0, min(1.0, -r[1, 2])))
    if abs(r[1, 2]) < 0.99999:
        y, z = math.atan2(r[0, 2], r[2, 2]), math.atan2(r[1, 0], r[1, 1])
    else:
        y, z = math.atan2(-r[2, 0], r[0, 0]), 0.0
    return [math.degrees(v) for v in (x, y, z)]


class NotReady(Exception):
    """The pose isn't a usable T-pose yet; the text tells the person why."""


class Calibration:
    """Maps tracker poses, captured in a T-pose, onto a body standing at the origin facing +Z."""

    def __init__(self, poses, cfg, forward=None, centre=None):
        """`forward` is the direction they face in tracker space, and `centre` the (x, z) spot under them,
        where those are known. Both beat guessing from the feet. A wrong centre shows when they turn round:
        the whole body swings off to one side by twice the error."""
        h = cfg["height"]
        pencil = cfg["pose"] == "pencil"
        right = Vec(0, 0, 0)
        dirs = []
        for l, r in PAIRS:
            if l in poses and r in poses:
                d = poses[r][0] - poses[l][0]
                d[1] = 0
                right += d
                dirs.append(d)
        if not dirs and not forward:
            raise NotReady("Walk around for a few seconds first, or add a left and right pair of trackers, so "
                           "PuckLink knows which way you face.")
        if any(a.dot(b) < 0 for a in dirs for b in dirs):
            raise NotReady("Left and right look swapped on one pair. Check your assignments.")
        if not forward and right.length() < (0.03 if pencil else 0.08):
            raise NotReady("Left and right trackers are too close together to tell which way you face."
                           + ("" if pencil else " Stand with your feet apart, or pick the pencil T-pose."))
        facing = math.degrees(math.atan2(-right[2], right[0]))
        if forward is not None:
            known = math.degrees(math.atan2(forward[0], forward[2]))
            if dirs and abs((known - facing + 180) % 360 - 180) > 100:
                raise NotReady("Your left and right trackers look swapped. Check your assignments.")
            facing = known
        self.turn = rot_y(-facing)

        feet = [poses[k][0] for k in ("left_foot", "right_foot") if k in poses]
        if feet:
            base = mean(feet)
            floor = base[1] - cfg["foot_height"]
            back = cfg["foot_forward"]
        else:
            low = min((k for k in poses if k != "head"), key=lambda k: ROLES[k][1])
            pair = next((p for p in PAIRS if low in p and all(k in poses for k in p)), (low,))
            base = mean(poses[k][0] for k in pair)
            floor, back = base[1] - ROLES[low][1] * h, 0.0
        self.origin = Vec(base[0], floor, base[2]) + self.turn.T @ Vec(0, 0, -back)
        if centre:
            self.origin = Vec(centre[0], floor, centre[1])

        self.head = Vec(0, HEAD_BONE * h, 0)
        self.rest, self.offset = {}, {}
        for role, (pos, rot) in poses.items():
            p, r = self._space(pos, rot)
            target = Vec(p[0], ROLES[role][1] * h, 0)
            if role in ("hip", "chest", "head"):
                target[0] = 0.0
            nice = role.replace("_", " ")
            if role.endswith("elbow") and p[1] < target[1] - 0.25:
                raise NotReady("Arms aren't up. Hold them straight out to the sides.")
            if (target - p).length() > 0.40:
                raise NotReady(f"The {nice} tracker is far from your {nice}. "
                               "Check its assignment and your height.")
            self.rest[role] = r
            snap = cfg["snap"] or role == "head"
            self.offset[role] = r.T @ (target - p) if snap else Vec(0, 0, 0)

    def _space(self, pos, rot):
        return self.turn @ (pos - self.origin), self.turn @ rot

    def apply(self, role, pos, rot, nudge):
        p, r = self._space(pos, rot)
        p = p + r @ self.offset[role]
        r = r @ self.rest[role].T
        if role == "head":  # the reference itself: nudges move the body relative to it
            return p, r
        n = rot_y(nudge["yaw"])
        return n @ p + Vec(nudge["x"], nudge["y"], nudge["z"]), n @ r


# ---------------------------------------------------------------- tracker sources

class SteamVR:
    def __init__(self):
        self.vr = None
        self.retry = 0
        self.names = {}
        self.battery, self.battery_at = {}, 0

    def charge(self, openvr):
        """Battery levels, 0 to 100. Some trackers don't report one."""
        levels = {}
        for i, (serial, _) in self.names.items():
            try:
                level = self.vr.getFloatTrackedDeviceProperty(i, openvr.Prop_DeviceBatteryPercentage_Float)
                levels[serial] = round(100 * max(0.0, min(1.0, level)))
            except openvr.OpenVRError:
                pass
        self.battery = levels

    def poll(self):
        """-> (status text, {serial: (pos, rot) or None if not tracking}, {serial: suggested role})"""
        import openvr
        if self.vr is None:
            if time.monotonic() < self.retry:
                return "Waiting for SteamVR. Start it from Steam.", {}, {}
            try:
                self.vr = openvr.init(openvr.VRApplication_Background)
            except openvr.OpenVRError as e:
                self.retry = time.monotonic() + 3
                return f"Waiting for SteamVR. Start it from Steam. ({e})", {}, {}
        ev = openvr.VREvent_t()
        while self.vr.pollNextEvent(ev):
            if ev.eventType == openvr.VREvent_Quit:
                self.vr.acknowledgeQuit_Exiting()
                self.close()
                self.retry = time.monotonic() + 5
                return "SteamVR closed.", {}, {}
        # Raw space: gravity-aligned and fixed to the base stations, so no Room Setup is needed.
        poses = (openvr.TrackedDevicePose_t * openvr.k_unMaxTrackedDeviceCount)()
        self.vr.getDeviceToAbsoluteTrackingPose(openvr.TrackingUniverseRawAndUncalibrated, 0, poses)
        out, hints = {}, {}
        for i in range(openvr.k_unMaxTrackedDeviceCount):
            if self.vr.getTrackedDeviceClass(i) != openvr.TrackedDeviceClass_GenericTracker:
                continue
            if i not in self.names:
                try:
                    serial = self.vr.getStringTrackedDeviceProperty(i, openvr.Prop_SerialNumber_String)
                except openvr.OpenVRError:
                    continue
                try:
                    kind = self.vr.getStringTrackedDeviceProperty(i, openvr.Prop_ControllerType_String)
                except openvr.OpenVRError:
                    kind = ""
                self.names[i] = (serial, kind)
            serial, kind = self.names[i]
            p = poses[i]
            ok = (p.bDeviceIsConnected and p.bPoseIsValid
                  and p.eTrackingResult == openvr.TrackingResult_Running_OK)
            m = p.mDeviceToAbsoluteTracking
            out[serial] = to_unity([[m[r][c] for c in range(4)] for r in range(3)]) if ok else None
            role = kind.replace("vive_tracker_", "").replace("waist", "hip")
            if role in ROLES:
                hints[serial] = role
        if time.monotonic() - self.battery_at > 15:
            self.battery_at = time.monotonic()
            self.charge(openvr)
        return f"SteamVR connected, {len(out)} tracker(s) found", out, hints

    def close(self):
        if self.vr is not None:
            import openvr
            openvr.shutdown()
            self.vr = None
            self.names = {}


class Demo:
    """A 1.70 m person in a T-pose, off-centre and turned, who starts moving once calibrated."""
    BODY = {"hip": (0, .95, .10), "left_foot": (-.12, .10, .08), "right_foot": (.12, .10, .08),
            "left_elbow": (-.42, 1.39, 0), "right_elbow": (.42, 1.39, 0)}

    def __init__(self, app):
        self.app = app
        tilt = Mat([[1, 0, 0], [0, 0, -1], [0, 1, 0]])
        self.mount = {k: tilt @ rot_y(40 * i) @ tilt for i, k in enumerate(self.BODY)}

    def poll(self):
        t = time.monotonic() if self.app.cal else 0
        world, out = rot_y(130), {}
        for k, p in self.BODY.items():
            p = Vec(*p)
            if k == "left_foot":
                p[1] += max(0, math.sin(t * 2)) * .25
            if k == "right_foot":
                p[1] += max(0, -math.sin(t * 2)) * .25
            if "elbow" in k:
                p[1] += math.sin(t * 3) * .1
            out["DEMO-" + k.upper()] = (world @ p + [1.5, -1.9, 2.2], world @ self.mount[k])
        return "Demo trackers (no hardware)", out, {"DEMO-" + k.upper(): k for k in self.BODY}

    def close(self):
        pass


# ---------------------------------------------------------------- app

def osc(address, values):
    def pad(b):
        return b + b"\0" * (4 - len(b) % 4)
    return (pad(address.encode()) + pad(b"," + b"f" * len(values))
            + struct.pack(f">{len(values)}f", *map(float, values)))


def osc_chat(text):
    """VRChat chatbox message, sent straight away and without the notification sound."""
    def pad(b):
        return b + b"\0" * (4 - len(b) % 4)
    return pad(b"/chatbox/input") + pad(b",sTF") + pad(text.encode("ascii"))


TEST_MESSAGE = osc_chat("PuckLink test: it works!")


def beep(freq, ms):
    def run():
        try:
            import winsound
            winsound.Beep(freq, ms)
        except Exception:
            print("\a", end="", flush=True)
    threading.Thread(target=run, daemon=True).start()


def clean_config(new, old):
    """Merge untrusted settings into the old ones; raises ValueError with a readable message."""
    cfg = json.loads(json.dumps(old))
    for k, (lo, hi) in LIMITS.items():
        if k in new:
            v = float(new[k])
            if not lo <= v <= hi:
                raise ValueError(f"{k.replace('_', ' ')} must be between {lo} and {hi}")
            cfg[k] = int(v) if k in ("port", "countdown") else v
    for k in ("snap", "align_head", "exact", "setup_done", "drift", "phone", "background", *(f"ik_{k}" for k in GUESSABLE)):
        if k in new:
            cfg[k] = bool(new[k])
    if new.get("target") in ("quest", "pc"):
        cfg["target"] = new["target"]
    if "code" in new:
        cfg["code"] = tidy_code(new["code"])
    if new.get("device") in ("", "laptop", "pc"):
        cfg["device"] = new["device"]
    if new.get("pose") in ("tpose", "pencil"):
        cfg["pose"] = new["pose"]
    if new.get("relay") in ("here", "quest"):
        cfg["relay"] = new["relay"]
    if "pc_code" in new:
        cfg["pc_code"] = tidy_code(new["pc_code"])
    for field in ("ip", "relay_ip"):
        if field not in new:
            continue
        ip = str(new[field]).strip()
        if ip:
            try:
                socket.inet_aton(ip)
                if ip.count(".") != 3:
                    raise OSError
            except OSError:
                raise ValueError("Quest IP should look like 192.168.1.50")
        cfg[field] = ip
    for k, v in (new.get("nudge") or {}).items():
        if k in cfg["nudge"]:
            v = float(v)
            if not math.isfinite(v):
                raise ValueError("Bad nudge value")
            cfg["nudge"][k] = max(-180.0, min(180.0, v)) if k == "yaw" else max(-1.0, min(1.0, v))
    if "saved" in new:
        cfg["saved"] = [{"name": clean_name(d["name"]), "code": tidy_code(d["code"])} for d in new["saved"][:8]]
    if "roles" in new:
        roles = {str(s): r for s, r in new["roles"].items() if r in ROLES or r == "off"}
        used = [r for r in roles.values() if r != "off"]
        if len(used) != len(set(used)):
            raise ValueError("Two trackers have the same body part")
        cfg["roles"] = roles
    return cfg


class App:
    def __init__(self, demo=False, config=DATA / "config.json"):
        self.path = config
        self.lock = threading.RLock()
        self.cfg = json.loads(json.dumps(DEFAULTS))
        if config.exists():
            try:
                saved = dict(json.loads(config.read_text("utf-8")))
            except (OSError, ValueError, TypeError) as e:
                log(f"Ignoring unreadable settings: {e}")
                saved = {}
            for k, v in saved.items():  # one at a time, so a single bad value can't lose the rest
                try:
                    self.cfg = clean_config({k: v}, self.cfg)
                except (ValueError, TypeError, AttributeError, KeyError) as e:
                    log(f"Ignoring setting {k}: {e}")
            self.cfg["key"] = str(saved.get("key", ""))
        if len(self.cfg["key"]) < 20:  # also replaces the short keys of early versions
            self.cfg["key"] = secrets.token_urlsafe(16)
        self.cfg["pc_code"] = self.cfg["pc_code"] or new_code()
        self.save()
        self.cal = None
        self.phase, self.message = "idle", "Not calibrated yet"
        self.go_at = 0
        self.last_tick = 0
        self.head_sends = []
        self.relax_at = self.lined_up = 0
        self.trackers, self.moving, self.output, self.turned = {}, {}, {}, {}
        self.status, self.send_error, self.sent = "Starting", "", 0
        self.window = deque()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.batch = []
        self.received = self.received_at = 0
        self.head, self.head_at = None, 0      # newest headset pose from VRChat
        self.hands = {}                        # side -> (position, rotation, when)
        self.passed = {}
        self.headset = self.pcvr = None
        self.steam_head = False                # does the headset position come from SteamVR on the PC?
        self.drift = None                      # also holds how headset space lines up with body space
        self.body = None
        self.estimated = []
        self.align = Align()                   # learns how tracker space is turned against headset space
        self.pivot = Pivot()                   # finds their middle from turning round, without a headset
        self.record, self.recorded_at = deque(maxlen=1200), 0   # last two minutes, for a diagnosis file
        self.sending = {}
        self.turns = None                      # measured middle, from the four turn buttons
        self.marks = [None] * 4                # what was captured at 0, 90, 180 and 270 degrees
        self.marking = []                      # which of those are still to do
        self.mark_at = self.mark_tick = 0
        self.mark_seen = []
        self.turn_note = ("", False)
        self.relined = False                   # VRChat was lined up again after the turns
        self.pose = None                       # (captured pose, headset) of the last calibration
        self.still = None                      # captured pose and headset, until the direction is known
        self.calibrated_at = self.streamed_at = 0
        self.steam = {}
        self.link = self.linked_to = None
        self.connect()
        self.source = Demo(self) if demo else SteamVR()
        self.source_open = False
        self.running = True

    def save(self):
        temp = self.path.with_suffix(".tmp")  # swapped in whole, so a crash can't leave half a file
        temp.write_text(json.dumps(self.cfg, indent=2), "utf-8")
        os.replace(temp, self.path)

    def connect(self):
        """Open or close the laptop-PC link to match the settings."""
        c = self.cfg
        want = None
        if c["device"] == "pc":
            want = ("pc", c["pc_code"])
        elif c["device"] == "laptop" and c["target"] == "pc" and c["code"]:
            want = ("laptop", c["code"])
        if want != self.linked_to:
            if self.link:
                self.link.close()
            self.link, self.linked_to = (Link(*want, self.deliver) if want else None), want
        # VRChat shares the headset's position with whichever computer is next to it on the network.
        listen = c["drift"] if c["device"] == "pc" else c["device"] == "laptop" and c["target"] == "quest" and c["ip"]
        if listen and not self.headset:
            try:
                self.headset = Headset(own_ips, self.on_poses, self.trusted, log)
            except OSError as e:
                log(f"Headset listener: {e}")
        elif self.headset and not listen:
            self.headset.close()
            self.headset = None
        steam = c["device"] == "pc" and c["drift"] and c["relay"] == "here"
        if steam and not self.pcvr:
            self.pcvr = PCVR(to_unity, unity_euler, self.on_poses, log)
        elif self.pcvr and not steam:
            self.pcvr.close()
            self.pcvr = None

    def trusted(self, ip):
        """Headset data is only believed from the computer or Quest that runs VRChat."""
        c = self.cfg
        if c["device"] == "pc" and c["relay"] == "here":
            return ip == "127.0.0.1" or ip in own_ips()
        return ip == (c["relay_ip"] if c["device"] == "pc" else c["ip"])

    def guesses(self):
        """Body parts to estimate when they have no tracker."""
        return {k for k in GUESSABLE if self.cfg[f"ik_{k}"]}

    def on_poses(self, poses, steam=False):
        """Headset and hands, from VRChat directly or through the PC. `steam`: read from SteamVR on the PC,
        whose space isn't the one VRChat uses, so the two are never mixed."""
        now = time.monotonic()
        if self.cfg["device"] == "pc":
            if not steam and self.pcvr and self.pcvr.fresh():
                return
            fresh = {k: v for k, v in poses.items() if now - self.passed.get(k, 0) > 1 / 90}
            self.passed.update(dict.fromkeys(fresh, now))
            if "head" in fresh:
                self.head_at = now
            if self.link and fresh:
                self.link.send_frame([osc(PARTS[k], v) for k, v in fresh.items()] + ([osc(FROM_STEAM, [1.0])] if steam else []))
            return
        if "head" in poses and steam != self.steam_head:
            if not steam and now - self.head_at < 2:
                return  # a stray one from VRChat while SteamVR is in charge
            with self.lock:  # another space, so what was learned in the old one doesn't fit
                self.steam_head = steam
                self.align.clear()
                if self.drift:
                    self.drift = self.body = None
        for k, v in poses.items():
            pose = Vec(*v[:3]), unity_matrix(*v[3:])
            if k == "head":
                self.head, self.head_at = pose, now
            else:
                self.hands[k] = (*pose, now)

    def deliver(self, body):
        """PC side: pass tracker messages on to VRChat here, or to a Quest on this Wi-Fi.
        Laptop side: the headset's position, coming back from the PC."""
        if self.cfg["device"] != "pc":
            i, found, steam = 0, {}, False
            while i + 2 <= len(body):
                n = struct.unpack(">H", body[i:i + 2])[0]
                found.update(read_poses(body[i + 2:i + 2 + n]))
                steam = steam or any(a == FROM_STEAM for a, _ in osc_messages(body[i + 2:i + 2 + n]))
                i += 2 + n
            self.on_poses(found, steam)
            return
        host = "127.0.0.1" if self.cfg["relay"] == "here" else self.cfg["relay_ip"]
        for m in split_frame(body, TEST_MESSAGE):
            if not host:
                return
            try:
                self.sock.sendto(m, (host, 9000))
                self.received += 1
                self.received_at = time.monotonic()
                self.send_error = ""
            except OSError as e:
                self.send_error = f"Can't pass trackers on: {e}"

    def remember(self):
        """Laptop: save a PC by name the first time it connects."""
        link, c = self.link, self.cfg
        if c["device"] == "laptop" and link and link.connected and link.peer_name:
            entry = {"name": link.peer_name, "code": c["code"]}
            if entry not in c["saved"]:
                c["saved"] = [entry] + [d for d in c["saved"]
                                        if d["code"] != entry["code"] and d["name"] != entry["name"]][:7]
                self.save()

    def find_quest(self):
        ips = own_ips()
        found = find_vrchat(ips) if ips else []
        if not found:
            raise ValueError("No Quest found. Open VRChat on it, turn on OSC, use the same Wi-Fi, and allow "
                             "PuckLink (Python) in Windows Firewall.")
        self.update({"relay_ip" if self.cfg["device"] == "pc" else "ip": found[0]})
        return found

    def update(self, new):
        with self.lock:
            before, device = self.cfg["roles"], self.cfg["device"]
            self.cfg = clean_config(new, self.cfg)
            if device != self.cfg["device"]:
                self.align.clear()
                self.pivot.clear()
                self.turns, self.marking, self.marks = None, [], [None] * 4
                self.still = None
                self.cal, self.drift, self.phase, self.message = None, None, "idle", "Not calibrated yet"
                self.head_at = 0
                self.trackers, self.output = {}, {}
            if device != self.cfg["device"]:
                self.drift = self.body = None
            if self.cal and before != self.cfg["roles"]:
                self.cal = None
                self.phase, self.message = "idle", "Assignments changed. Calibrate again."
            self.save()
            self.connect()

    def remember_frame(self, now, poses):
        def flat(pose):
            return [round(float(v), 4) for v in (*pose[0], *unity_euler(pose[1]))]
        self.record.append({
            "t": round(now, 3), "phase": self.phase, "raw": {k: flat(p) for k, p in poses.items()},
            "head": flat(self.head) if self.head else None, "head_age": round(now - self.head_at, 3) if self.head else None,
            "hands": {k: flat(h) for k, h in self.hands.items() if now - h[2] < 0.3},
            "sent": {k: [round(float(v), 4) for v in s] for k, s in self.sending.items()} if self.cal else {},
            "direct": self.direct() if self.cal else None, "waiting": bool(self.still),
            "drift": [round(v, 4) for v in (self.drift.turn, self.drift.x, self.drift.z)] if self.drift else None})
        self.sending = {}

    def diagnosis(self):
        """Everything needed to see what went wrong. Movement and settings only: no addresses, names or codes."""
        private = {"key", "code", "pc_code", "ip", "relay_ip", "saved", "roles"}
        with self.lock:
            a, c, d = self.align, self.cal, self.drift
            mat = lambda m: [[round(v, 5) for v in row] for row in m.r]
            return {
                "version": VERSION, "settings": {k: v for k, v in self.cfg.items() if k not in private},
                "message": self.message, "direction": self.direction_status(), "drift": self.drift_status(), "ik": self.ik_status(),
                "align": {"turn": a.turn, "error": a.error, "shift": a.shift, "offset": list(a.off), "lag": a.lag, "samples": len(a.samples)},
                "pivot": {"middle": list(self.pivot.middle) if self.pivot.middle else None, "rough": self.pivot.rough},
                "calibration": {"turn": mat(c.turn), "origin": list(c.origin), "rest": {k: mat(m) for k, m in c.rest.items()},
                                "offset": {k: list(v) for k, v in c.offset.items()}} if c else None,
                "headset_start": {"back": mat(d.back), "start": list(d.start), "eyes": d.eyes} if d else None,
                "turns": [{"poses": {k: [*p[0], *unity_euler(p[1])] for k, p in m[0].items()},
                           "head": [*m[1][0], *unity_euler(m[1][1])] if m[1] else None} if m else None for m in self.marks],
                "turn_note": self.turn_note[0], "frames": list(self.record)}

    def drift_status(self):
        """-> (text, looks healthy)"""
        c = self.cfg
        if not c["drift"]:
            return "Off", False
        if c["device"] == "pc":
            if self.pcvr and self.pcvr.fresh():
                return "Receiving your headset's position from SteamVR", True
            say = self.headset.describe() if self.headset else "Starting"
            return say + (" Or play through SteamVR, which needs no prompt." if self.pcvr and time.monotonic() - self.head_at > 2 else ""), \
                time.monotonic() - self.head_at < 2
        if self.cal and "head" in self.cal.rest:
            return "Your headset tracker already keeps everything lined up.", True
        used = set(c["roles"].values())
        if self.trackers and not ({"hip", "chest"} & used or {"left_foot", "right_foot"} <= used):
            return "Needs a hip or chest tracker, or both feet.", False
        return self.waiting() or (self.drift.describe(), not self.drift.lost)

    def waiting(self):
        """What the headset features still need, or None when they can run."""
        if time.monotonic() - self.head_at > 2:
            if self.cfg["target"] == "pc":
                return "Waiting for your PC to get the headset's position. Start SteamVR there, and open PuckLink 0.3.6 or newer on the PC too.", False
            return (self.headset.describe() if self.headset else "Enter your Quest's address first."), False
        if not self.cal:
            return "Receiving your headset's position. Calibrate to start.", True
        if not self.drift:
            return "Receiving your headset's position. Calibrate again to start.", False
        return None

    def ik_status(self):
        """-> (text, looks healthy)"""
        wants = self.guesses()
        if not wants or self.cfg["device"] == "pc":
            return "Off", False
        wait = self.waiting()
        if wait:
            return wait
        if self.estimated:
            names = {"hip": "hips", "chest": "waist and chest"}
            text = "Filling in: " + ", ".join(names.get(k, k.replace("_", " ")) for k in GUESSABLE
                                              if k in self.estimated) + "."
            if not self.body.rest and any("elbow" in k for k in wants - set(self.cal.rest)):
                text += " For elbows, hold your controllers and calibrate again."
            return text, True
        if wants <= set(self.cal.rest):
            return "Nothing to fill in. Your trackers cover these parts.", True
        return "Needs both feet trackers, and your controllers for elbows.", False

    def find_headset(self):
        if self.headset:
            self.headset.again.set()

    def start_marking(self, which):
        """which: 0 to 3 for one button, or None for all four in a row."""
        if which not in (0, 1, 2, 3, None):
            raise ValueError("Unknown button")
        with self.lock:
            if not self.cal:
                raise ValueError("Calibrate first")
            self.marking = [0, 1, 2, 3] if which is None else [which]
            if which is None:
                self.marks = [None] * 4
            self.mark_at = time.monotonic() + (10 if which is None else 3)
            self.mark_tick, self.mark_seen = 0, []
            self.turn_note = ("", False)

    def mark_step(self, now, poses):
        left = math.ceil(self.mark_at - now)
        if left > 0:
            if left != self.mark_tick and left <= 3:
                beep(700, 120)
            self.mark_tick = left
            return
        self.mark_seen.append((poses, self.head if self.head and now - self.head_at < 0.3 else None))
        if now - self.mark_at < 0.5:
            return
        seen, n = self.mark_seen, self.marking.pop(0)
        if n == 4:
            return self.finish_turns(now, poses)
        keys = [k for k in seen[-1][0] if all(k in p for p, _ in seen)]
        average = lambda rows: (mean(r[0] for r in rows), mean_rotation([r[1] for r in rows]))
        heads = [h for _, h in seen if h]
        self.marks[n] = ({k: average([p[k] for p, _ in seen]) for k in keys},
                         average(heads) if len(heads) == len(seen) else None)
        self.mark_at, self.mark_tick, self.mark_seen = now + 6, 0, []
        beep(1000, 250)
        if not self.marking and all(self.marks) and self.use_turns(now):
            self.marking = [4]  # one more: forward again, to line VRChat up with what was just measured

    def use_turns(self, now):
        try:
            turns = Turns(self.marks)
            still, seen = self.pose
            if seen and self.align.turn is None:
                self.align.turn = turns.headset_turn()
            shift = turns.shift(self.align.turn) if seen and self.align.turn is not None else None
            before = self.cal.origin
            self.turns = turns
            if shift:
                self.align.shift = shift
            forward, centre = self.where(still, seen)
            self.cal = Calibration(still, self.cfg, forward, centre)
        except (ValueError, NotReady) as e:
            self.turn_note = (str(e), False)
            beep(300, 700)
            return False
        if self.still and (forward or not seen):
            self.still = None
        if self.drift:
            self.drift.restart()
        moved = self.cal.origin - before
        self.turn_note = (f"Measured. Your middle was {100 * math.hypot(moved[0], moved[2]):.0f} cm from where PuckLink had it. "
                          "Now face forward again and look straight ahead until the long beep.", True)
        if not shift and turns.wander > 0.06:
            self.turn_note = (self.turn_note[0] + f" You moved about {100 * turns.wander:.0f} cm off the spot while turning, "
                              "so try once more if it still isn't right.", True)
        return True

    def finish_turns(self, now, poses):
        """Facing forward again: VRChat was lined up before the middle was known, so do it once more."""
        self.mark_seen = []
        off = self.turned.get("hip", self.turned.get("chest", self.turned.get("left_foot", [0, 0, 0])))[1]
        if abs((off - self.cfg["nudge"]["yaw"] + 180) % 360 - 180) > 35:
            self.turn_note = ("Face forward, the same way as when you started. Trying again...", False)
            self.marking, self.mark_at, self.mark_tick = [4], now + 4, 0
            beep(300, 300)
            return
        self.relined = True
        self.head_sends = [now, now + 0.8]
        self.turn_note = ("Done. Now do your full-body calibration in VRChat again.", True)

    def head_spot(self, now, poses):
        """-> (neck, yaw) to line VRChat up with, in body space."""
        if self.steam_head and self.drift and now - self.head_at < 0.3:
            yaw = heading(self.drift.place(self.head)[1])
            return None if yaw is None else (self.drift.neck(self.head), yaw)
        if self.turns and self.relined:
            under = self.turns.under(poses)
            ahead = self.turns.forward(poses)
            if under:
                spot = self.cal._space(Vec(under[0], 0, under[1]), rot_y(0))[0]
                way = self.cal.turn @ ahead if ahead else Vec(0, 0, 1)
                return Vec(spot[0], self.cal.head[1], spot[2]), math.degrees(math.atan2(way[0], way[2]))
        return self.cal.head, 0.0

    def start_calibration(self):
        if self.cfg["device"] != "laptop":
            raise ValueError("Calibrate on the computer that has the trackers")
        with self.lock:
            self.phase = "countdown"
            self.go_at = time.monotonic() + self.cfg["countdown"]
            self.last_tick = 0
            self.head_sends = []
            # a strap may have slipped since last time, so the turns are measured afresh
            self.turns, self.marks, self.marking, self.turn_note = None, [None] * 4, [], ("", False)
            self.relined = False
            self.window.clear()

    def cancel(self):
        with self.lock:
            self.message = "Cancelled"
            self.phase = "streaming" if self.cal else "idle"

    def send(self, address, xyz):
        if self.cfg["target"] == "pc":
            self.batch.append(osc(address, xyz))
            return
        if not self.cfg["ip"]:
            return
        try:
            self.sock.sendto(osc(address, xyz), (self.cfg["ip"], self.cfg["port"]))
            self.sent += 1
            self.send_error = ""
        except OSError as e:
            self.send_error = f"Can't send to the Quest: {e}"

    def test(self):
        """Prove the path to VRChat on its own, with no trackers or calibration involved."""
        c = self.cfg
        if c["device"] == "pc":
            if c["relay"] == "quest" and not c["relay_ip"]:
                raise ValueError("Enter the Quest's IP address first")
            self.deliver(struct.pack(">H", len(TEST_MESSAGE)) + TEST_MESSAGE)
        elif c["target"] == "pc":
            if not (self.link and self.link.connected):
                raise ValueError("Connect to the PC first")
            self.link.send_frame([TEST_MESSAGE])
        else:
            if not c["ip"]:
                raise ValueError("Enter the Quest's IP address first")
            try:
                self.sock.sendto(TEST_MESSAGE, (c["ip"], c["port"]))
                self.send_error = ""
            except OSError as e:
                self.send_error = f"Can't send to the Quest: {e}"

    def hint(self):
        """Catch the most common mistake: the Quest is on another Wi-Fi."""
        c = self.cfg
        ip = (c["relay_ip"] if c["relay"] == "quest" else "") if c["device"] == "pc" else \
            (c["ip"] if c["target"] == "quest" else "")
        if not ip:
            return ""
        mine = lan_ip(ip)
        if mine.rsplit(".", 1)[0] != ip.rsplit(".", 1)[0]:
            return (f"This computer is {mine} but the Quest is {ip}. They look like different Wi-Fi "
                    "networks. Put both on the same one.")
        return ""

    def poses(self):
        return {self.cfg["roles"][s]: p for s, p in self.trackers.items()
                if p is not None and self.cfg["roles"].get(s, "off") != "off"}

    def step(self, now):
        if self.cfg["device"] != "laptop":
            if self.source_open:
                self.source.close()
                self.source_open = False
            return
        self.source_open = True
        status, self.trackers, hints = self.source.poll()
        with self.lock:
            self.status = status
            for s, role in hints.items():  # use SteamVR's own role the first time we see a tracker
                if s not in self.cfg["roles"] and role not in self.cfg["roles"].values():
                    self.cfg["roles"][s] = role
                    self.save()
            for s, p in self.trackers.items():
                if p is not None:
                    old, speed, t = self.moving.get(s, (p[0], 0.0, now - .014))
                    v = (p[0] - old).length() / max(now - t, .001)
                    self.moving[s] = (p[0], speed * .9 + v * .1, now)
            poses = self.poses()
            if self.head and now - self.head_at < 0.2:
                self.align.add(now, self.head, poses)
            self.pivot.add(now, poses)
            if self.still:
                self.find_direction()
            if self.marking and self.cal:
                self.mark_step(now, poses)
            if self.phase in ("countdown", "holding"):
                self.calibrate_step(now, poses)
            if self.cal:
                self.stream(now, poses)
            if now - self.recorded_at >= 0.1:
                self.recorded_at = now
                self.remember_frame(now, poses)

    def calibrate_step(self, now, poses):
        if self.phase == "countdown":
            left = math.ceil(self.go_at - now)
            if left > 0:
                if left != self.last_tick:
                    self.last_tick = left
                    beep(700, 120)
                self.message = f"Stand in a T-pose{' with your feet together' if self.cfg['pose'] == 'pencil' else ''}, facing forward: {left}"
                return
            self.phase = "holding"
            self.window.clear()
        if now - self.go_at > 25:
            self.phase = "streaming" if self.cal else "idle"
            self.message = "Gave up. Last problem: " + self.message
            beep(300, 700)
            return
        wanted = {r for r in self.cfg["roles"].values() if r != "off"}
        present = {self.cfg["roles"].get(s) for s in self.trackers} & wanted
        if not present:
            self.message = "No assigned trackers are on."
            return
        missing = present - set(poses)
        if missing:
            self.window.clear()
            self.message = "Can't see: " + ", ".join(sorted(m.replace("_", " ") for m in missing))
            return
        if self.window and set(self.window[-1][1]) != set(poses):
            self.window.clear()
        self.window.append((now, poses))
        while now - self.window[0][0] > 1.0:
            self.window.popleft()
        if now - self.window[0][0] < 0.9:
            self.message = "Hold still..."
            return
        still = {}
        for role in poses:
            pts = [w[1][role][0] for w in self.window]
            centre = mean(pts)
            if max((p - centre).length() for p in pts) > 0.02:
                self.message = "Hold still..."
                return
            still[role] = (centre, mean_rotation([w[1][role][1] for w in self.window]))
        try:
            seen = self.head if self.head and now - self.head_at < 0.5 else None
            forward, centre = self.where(still, seen)
            self.cal = Calibration(still, self.cfg, forward, centre)
        except NotReady as e:
            self.message = str(e)
            return
        self.start_drift(now)
        self.calibrated_at = now
        self.phase, self.message = "streaming", "Calibrated. Streaming to VRChat."
        self.pose = still, seen
        self.still = (still, seen) if (not forward if seen else not centre and "hip" in still) else None
        if self.still:
            self.message = "Calibrated. Now " + (
                "walk around normally for a few seconds" if seen else "turn all the way round on the spot, once or twice") \
                + ", before VRChat's own calibration, so PuckLink can find exactly where you are."
        self.cfg["nudge"] = dict(DEFAULTS["nudge"])
        self.save()
        # VRChat treats head rotation as a one-off alignment if nothing follows within 300 ms.
        # Send twice, well apart, because UDP can drop a packet.
        self.head_sends = [now, now + 0.8]

    def start_drift(self, now):
        self.drift = self.body = None
        if self.head and now - self.head_at < 0.5:
            try:
                self.drift = Drift(self.head, self.cfg["height"])
                self.body = Body(self.cfg["height"], {side: self.drift.place(pose)[1]
                                                      for side, (*pose, when) in self.hands.items() if now - when < 0.5})
            except ValueError as e:
                log(str(e))

    def where(self, still, seen):
        """-> (direction they face, spot under them) in tracker space, each None while unknown."""
        if seen and self.align.turn is not None:
            return self.align.forward(seen), self.align.under(seen)
        return self.turns and self.turns.forward(still), self.turns and self.turns.under(still) or self.pivot.under(still)

    def find_direction(self):
        """Calibrated before these were known: move the set as soon as walking or turning shows them."""
        still, seen = self.still
        forward, centre = self.where(still, seen)
        if not (forward if seen else centre):
            return
        self.still = None
        try:
            self.cal = Calibration(still, self.cfg, forward, centre)
        except NotReady as e:
            self.message = str(e)
            return
        if self.drift:
            self.drift.restart()
        self.message = "Found you. Now do your full-body calibration in VRChat."
        beep(1300, 120)
        threading.Timer(0.25, beep, (1300, 120)).start()

    def direct(self):
        """Send in the headset's own space? Then nothing depends on a one-off line-up in VRChat."""
        return bool(self.cfg["exact"] and self.drift and "head" not in self.cal.rest and not self.steam_head)

    def direction_status(self):
        """-> (text, looks healthy)"""
        if self.align.turn is not None:
            return "PuckLink knows exactly where you are and which way you face.", True
        if time.monotonic() - self.head_at > 2:
            if self.pivot.middle is not None:
                return "PuckLink knows where your middle is, so turning round works. Keep your feet level when you " \
                       "calibrate. Sharing your headset's position would make it exact: see Drift correction in Fit.", True
            return "VRChat isn't sharing your headset's position yet: see Drift correction in Fit. Until then, turn all " \
                   "the way round on the spot once or twice, so PuckLink learns where your middle is.", False
        return "Walk around normally with your headset on for a few seconds, and PuckLink learns where you are.", False

    def fill_in(self, now, real, dt):
        """Estimates the wanted parts that have no tracker. An assigned tracker that is briefly out of
        sight still counts as having one, so VRChat doesn't see it jump to a guess and back."""
        wants = self.guesses() - set(self.cal.rest)
        if not (wants and self.body and now - self.head_at < 0.3):
            return {}
        hands = {side: self.drift.place(pose) for side, (*pose, when) in self.hands.items() if now - when < 0.3}
        return self.body.solve(self.drift.neck(self.head), self.drift.place(self.head)[1], real, hands, wants, dt)

    def stream(self, now, poses):
        if "head" not in self.cal.rest and self.head_sends and now >= self.head_sends[0]:
            self.head_sends.pop(0)
            spot = self.head_spot(now, poses)
            if spot and self.cfg["align_head"] and not self.direct():
                self.send("/tracking/trackers/head/position", spot[0])
                self.send("/tracking/trackers/head/rotation", (0, spot[1], 0))
            if not self.head_sends:
                self.lined_up = now
                self.relax_at = now + 0.7  # VRChat only turns once it has heard nothing for 0.3 s
        elif self.relax_at and now >= self.relax_at:
            self.relax_at = 0
            beep(1300, 500)  # safe to relax
        elif self.steam_head and not self.head_sends and not self.relax_at and now - self.lined_up > 1 \
                and "head" not in self.cal.rest and self.cfg["align_head"]:
            # The real headset, every frame: then VRChat can't lose its place while they turn, lean or walk.
            spot = self.head_spot(now, poses) if now - self.head_at < 0.3 else None
            if spot:
                self.send("/tracking/trackers/head/position", spot[0])
                self.send("/tracking/trackers/head/rotation", (0, spot[1], 0))
        out, real = {}, {}
        drift = self.drift if self.cfg["drift"] and "head" not in self.cal.rest else None
        if drift and not self.still and now - self.head_at < 0.5:
            plain = {k: self.cal.apply(k, *poses[k], DEFAULTS["nudge"]) for k in ("hip", "chest", "left_foot", "right_foot")
                     if k in poses and k in self.cal.rest}
            drift.update(now, self.head, plain, now - self.streamed_at)
        dt, self.streamed_at = min(max(now - self.streamed_at, 0), 0.2), now
        for role, (pos, rot) in poses.items():
            if role not in self.cal.rest:
                continue
            p, r = self.cal.apply(role, pos, rot, self.cfg["nudge"])
            if drift:
                p, r = drift.apply(p, r)
            real[role] = p, r
        made, turns = self.fill_in(now, real, dt), {}
        direct = self.direct()
        for role, (p, r) in (real | made).items():
            n = ROLES[role][0]
            out[role] = [round(float(v), 3) for v in p]
            turns[role] = [round(float(v), 1) for v in unity_euler(r)]
            if direct:
                p, r = self.drift.out(p, r)
            self.send(f"/tracking/trackers/{n}/position", p)
            turned = unity_euler(r)
            self.send(f"/tracking/trackers/{n}/rotation", turned)
            self.sending[role] = [*p, *turned]
        self.output, self.estimated, self.turned = out, sorted(made), turns
        if self.batch:
            if self.link:
                self.link.send_frame(self.batch)
                self.sent += len(self.batch)
            self.batch = []

    def loop(self):
        nxt = time.perf_counter()
        while self.running:
            try:
                self.step(time.monotonic())
            except Exception as e:  # keep streaming through a bad frame, but show it
                self.status = f"Error: {type(e).__name__}: {e}"
                time.sleep(0.5)
            # Full speed only while it matters. Receiving, or waiting for SteamVR, needs far less.
            rate = RATE if self.cal or self.phase != "idle" else 30 if self.trackers else 5
            nxt = max(nxt + 1 / rate, time.perf_counter() - 0.05)
            time.sleep(max(0, nxt - time.perf_counter()))
        self.source.close()

    def state(self):
        with self.lock:
            return {
                "status": self.status, "steam": self.steam, "left": max(0, math.ceil(self.go_at - time.monotonic()))
                if self.phase == "countdown" else 0,
                "receiving": bool(self.received_at and time.monotonic() - self.received_at < 2),
                "received": self.received, "drift": self.drift_status(), "ik": self.ik_status(), "direction": self.direction_status(),
                "estimated": self.estimated, "version": VERSION,
                "turns": {"done": [bool(m) for m in self.marks], "now": self.marking[0] if self.marking else None,
                          "left": max(0, math.ceil(self.mark_at - time.monotonic())), "note": self.turn_note}, "phase": self.phase, "message": self.message,
                "calibrated": self.cal is not None, "error": self.send_error, "sent": self.sent,
                "hint": self.hint(),
                "link": self.link.describe() if self.link else "",
                "linked": bool(self.link and self.link.connected),
                "trackers": [{"serial": s, "ok": p is not None, "battery": getattr(self.source, "battery", {}).get(s),
                              "speed": round(self.moving[s][1], 3) if s in self.moving else 0}
                             for s, p in sorted(self.trackers.items())],
                "output": self.output if self.cal else {}, "turned": self.turned if self.cal else {},
                "head": [float(v) for v in self.cal.head] if self.cal else None,
                "config": {k: v for k, v in self.cfg.items() if k != "key"},
                "url": f"http://{lan_ip()}:{PHONE_PORT}/?k={self.cfg['key']}",
            }


def lan_ip(toward="192.168.1.1"):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((toward, 9))  # no packet is sent, this only picks the network card
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def make_handler(app, window=None):
    page = (HERE / "ui.html").read_bytes()
    scripts = {"/model.js", "/three.js"}  # only asked for when someone previews their own 3D model

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"  # keeps one connection open instead of a new thread per update
        timeout = 90

        def log_message(self, *a):
            pass

        def reply(self, code, body, kind="application/json"):
            if not isinstance(body, bytes):
                body = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(body)

        def view(self):
            s = {**app.state(), "here": self.here()}
            if not s["here"]:  # the phone page isn't encrypted, so pairing codes stay off it
                s["config"].update(code="hidden" if s["config"]["code"] else "", pc_code="shown on the computer", saved=[])
            return s

        def here(self):
            return self.client_address[0] == "127.0.0.1"

        def allowed(self):
            if not self.here() and not app.cfg["phone"]:  # a phone still connected from before
                self.close_connection = True
                self.reply(403, {"error": "Phone control is switched off on the computer."})
                return False
            if secrets.compare_digest(self.headers.get("X-Key", "").encode(), app.cfg["key"].encode()):
                return True
            time.sleep(0.5)
            self.reply(403, {"error": "Wrong or missing key. Use the full address shown on the laptop."})
            return False

        def goodbye(self):
            """Sent as the page closes. Browsers only let that carry a body, so the key is in there."""
            try:
                body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 1000)))
                known = secrets.compare_digest(str(body["key"]).encode(), app.cfg["key"].encode())
            except (ValueError, KeyError, TypeError):
                known = False
            if known and window and self.here():
                window.leaving(str(body.get("page", "")), False)
            self.reply(200 if known else 403, {})

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/":
                self.reply(200, page, "text/html; charset=utf-8")
            elif path in scripts:
                self.reply(200, (HERE / path[1:]).read_bytes(), "text/javascript; charset=utf-8")
            elif path == "/api/diagnosis":
                if self.allowed():
                    self.reply(200, app.diagnosis())
            elif path == "/api/state":
                if self.allowed():
                    if window and self.here():
                        window.seen(self.headers.get("X-Page", ""))
                    self.reply(200, self.view())
            else:
                self.reply(404, {"error": "Not found"})

        def do_POST(self):
            if self.path == "/api/bye":
                return self.goodbye()
            if not self.allowed():
                self.close_connection = True  # the body was never read
                return
            try:
                size = int(self.headers.get("Content-Length", 0))
                if not 0 <= size <= 20000:
                    self.close_connection = True
                    raise ValueError("Request too large")
                body = json.loads(self.rfile.read(size) or b"{}")
                if self.path == "/api/config":
                    if not self.here() and {"code", "pc_code", "phone", "saved", "background"} & set(body):
                        return self.reply(403, {"error": "Do this on the computer itself, not from a phone."})
                    app.update(body)
                elif self.path == "/api/calibrate":
                    app.start_calibration()
                elif self.path == "/api/mark":
                    app.start_marking(body.get("turn"))
                elif self.path == "/api/test":
                    app.test()
                elif self.path == "/api/find-quest":
                    return self.reply(200, {**self.view(), "found": app.find_quest()})
                elif self.path == "/api/find-headset":
                    app.find_headset()
                elif self.path == "/api/new-code":
                    app.update({"pc_code": new_code()})
                elif self.path in ("/api/steam", "/api/quit"):
                    if not self.here():
                        return self.reply(403, {"error": "Do this on the computer itself, not from a phone."})
                    if self.path == "/api/steam":
                        steam.act(str(body.get("do")))
                        app.steam = steam.status()
                    elif window:
                        window.leaving(self.headers.get("X-Page", ""), True)
                elif self.path == "/api/cancel":
                    app.cancel()
                else:
                    return self.reply(404, {"error": "Not found"})
                self.reply(200, self.view())
            except (ValueError, TypeError, AttributeError) as e:
                self.reply(400, {"error": str(e)})

    return Handler


# ---------------------------------------------------------------- window

def log(text):
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        with open(DATA / "log.txt", "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text + "\n")
    except OSError:
        pass


class Window:
    """An app-style browser window. Closing it quits PuckLink."""

    def __init__(self):
        self.quiet = -60  # seconds since the page last spoke to us, with a grace period at the start
        self.left, self.quit = None, False
        self.browser, self.opened = None, 0

    def seen(self, page):
        if page != self.left:  # a reload shows up as a new page, which cancels the goodbye
            self.quiet, self.left = 0, None

    def leaving(self, page, quit_now):
        self.left, self.quiet = page, 0
        self.quit = self.quit or quit_now

    def watch(self, stay=lambda: False):
        """Returns when the window is gone. Counts ticks, not clock time, so sleep doesn't end it.
        While stay() is true, a closed window doesn't count: PuckLink runs on without one."""
        while not self.quit:
            time.sleep(1)
            self.quiet += 1
            self.opened += 1
            if stay():
                if self.browser and self.browser.poll() is not None:
                    self.browser = None
                self.quiet = min(self.quiet, 0)
                self.left = None
                continue
            # The window's own process ending is the surest sign. One that ends at once only handed the
            # page over to a browser that was already running, so that doesn't count.
            if self.browser and self.browser.poll() is not None:
                if self.opened > 8 and self.quiet > 2:
                    return
                if self.opened <= 8:
                    self.browser = None
            # A minimised window may only check in once a minute, so wait well past that.
            if self.quiet > (4 if self.left else 180):
                return


def open_window(url):
    args = [f"--app={url}", f"--user-data-dir={DATA / 'window'}", "--window-size=1180,800",
            "--no-first-run", "--no-default-browser-check", "--disable-background-mode", "--disable-sync",
            # a window that only ever shows one local page doesn't need the rest of the browser
            "--disable-extensions", "--disable-background-networking", "--disable-component-update",
            "--disable-default-apps", "--renderer-process-limit=1", "--disk-cache-size=1048576"]
    for root in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        for exe in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
            path = Path(os.environ.get(root, "")) / exe
            if os.environ.get(root) and path.exists():
                try:
                    return subprocess.Popen([str(path), *args])
                except OSError as e:
                    log(f"Couldn't open {path}: {e}")
    webbrowser.open(url)
    return None


def alert(text):
    log(text)
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, "PuckLink", 0x10)
    except (ImportError, AttributeError):
        print(text)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = sys.platform != "win32"  # on Windows it would let two copies share the port


def already_open(key):
    """The version of another PuckLink that is answering with these settings, or None."""
    import urllib.request
    try:
        q = urllib.request.Request(f"http://127.0.0.1:{WEB_PORT}/api/state", headers={"X-Key": key})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        state = json.load(opener.open(q, timeout=3))
        return state.get("version", "older") if "pc_code" in state["config"] else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def replace_running(key):
    """Asks another version of PuckLink to quit, so opening this one really opens this one."""
    import urllib.request
    try:
        q = urllib.request.Request(f"http://127.0.0.1:{WEB_PORT}/api/quit", data=b"{}", headers={"X-Key": key})
        urllib.request.build_opener(urllib.request.ProxyHandler({})).open(q, timeout=3).close()
    except OSError:
        pass
    for _ in range(40):
        time.sleep(0.25)
        try:
            return Server(("127.0.0.1", WEB_PORT), BaseHTTPRequestHandler)
        except OSError:
            continue
    return None


def watch_phone(app, window):
    """Opens the page to other devices only while phone control is switched on."""
    server = None
    while app.running:
        if app.cfg["phone"] and not server:
            try:
                server = Server(("0.0.0.0", PHONE_PORT), make_handler(app, window))
                threading.Thread(target=server.serve_forever, daemon=True).start()
            except OSError as e:
                log(f"Phone control: {e}")
        elif server and not app.cfg["phone"]:
            server.shutdown()
            server.server_close()
            server = None
        time.sleep(0.5)


def watch_steam(app):
    while app.running:
        if app.cfg["device"]:
            try:
                app.steam = steam.status()
            except Exception as e:
                log(f"SteamVR check failed: {e}")
        with app.lock:
            app.remember()
        time.sleep(2)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--no-window", action="store_true")
    a = ap.parse_args()
    DATA.mkdir(parents=True, exist_ok=True)
    app = App(a.demo, DATA / ("config.demo.json" if a.demo else "config.json"))
    url = f"http://127.0.0.1:{WEB_PORT}/?k={app.cfg['key']}"
    window = Window()
    try:
        server = Server(("127.0.0.1", WEB_PORT), make_handler(app, window))
    except OSError:
        running = already_open(app.cfg["key"])
        server = replace_running(app.cfg["key"]) if running and running != VERSION else None
        if server:
            server.RequestHandlerClass = make_handler(app, window)
        else:
            if running == VERSION:
                open_window(url)
            else:
                alert(f"Another program is using port {WEB_PORT}, so PuckLink can't start. If it's an older PuckLink, "
                      "restart this computer and try again.")
            os._exit(0)
    gc.collect()
    gc.freeze()  # everything loaded so far stays for good, so don't keep re-checking it
    for job in (server.serve_forever, app.loop, lambda: watch_steam(app),
                lambda: watch_phone(app, window)):
        threading.Thread(target=job, daemon=True).start()
    if a.no_window:
        print(url, flush=True)
        threading.Event().wait()
    window.browser = open_window(url)
    window.watch(lambda: app.cfg["background"])
    app.running = False
    time.sleep(0.3)  # let the tracker loop let go of SteamVR
    os._exit(0)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        import traceback
        log(traceback.format_exc())
        alert(f"PuckLink couldn't start: {e}")
