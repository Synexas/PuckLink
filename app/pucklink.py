"""PuckLink: Vive/Tundra trackers (SteamVR, no headset) -> VRChat OSC trackers.

One program for both computers. On the laptop it reads trackers, calibrates on a T-pose and sends.
On the PC it receives over the internet and hands the messages to VRChat or to a Quest on its Wi-Fi.

  pucklink.py --demo          fake trackers, to try it without hardware
  pucklink.py --no-window     don't open the window

All maths happens in Unity/VRChat space: metres, left-handed, +Y up, +Z forward.
"""
import argparse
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
from link import Link, new_code, split_frame, tidy_code
from vec import Mat, Vec, mean, mean_rotation

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("PUCKLINK_DATA") or Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "PuckLink")
WEB_PORT = 8777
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
HEAD_BONE = ROLES["head"][1]
DEFAULTS = {
    "device": "", "setup_done": False, "pc_code": "", "relay": "here", "relay_ip": "",
    "target": "quest", "code": "", "ip": "", "port": 9000, "height": 1.70, "foot_height": 0.10, "foot_forward": 0.08,
    "countdown": 10, "snap": True, "align_head": True,
    "nudge": {"x": 0.0, "y": 0.0, "z": 0.0, "yaw": 0.0}, "roles": {}, "key": "",
}
LIMITS = {"port": (1, 65535), "height": (0.8, 2.5), "foot_height": (0, 0.4),
          "foot_forward": (-0.2, 0.3), "countdown": (3, 60)}


# ---------------------------------------------------------------- maths

def rot_y(deg):
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    return Mat([[c, 0, s], [0, 1, 0], [-s, 0, c]])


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

    def __init__(self, poses, cfg):
        h = cfg["height"]
        right = Vec(0, 0, 0)
        dirs = []
        for l, r in PAIRS:
            if l in poses and r in poses:
                d = poses[r][0] - poses[l][0]
                d[1] = 0
                right += d
                dirs.append(d)
        if not dirs:
            raise NotReady("Need a left and right pair (feet, knees or elbows) to know which way you face.")
        if any(a.dot(b) < 0 for a in dirs for b in dirs):
            raise NotReady("Left and right look swapped on one pair. Check your assignments.")
        if right.length() < 0.08:
            raise NotReady("Left and right trackers are too close together. Stand with feet apart.")
        self.turn = rot_y(-math.degrees(math.atan2(-right[2], right[0])))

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

def osc(address, xyz):
    def pad(b):
        return b + b"\0" * (4 - len(b) % 4)
    return pad(address.encode()) + pad(b",fff") + struct.pack(">3f", *map(float, xyz))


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
    for k in ("snap", "align_head", "setup_done"):
        if k in new:
            cfg[k] = bool(new[k])
    if new.get("target") in ("quest", "pc"):
        cfg["target"] = new["target"]
    if "code" in new:
        cfg["code"] = tidy_code(new["code"])
    if new.get("device") in ("", "laptop", "pc"):
        cfg["device"] = new["device"]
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
                saved = json.loads(config.read_text("utf-8"))
                self.cfg = clean_config(saved, self.cfg)
                self.cfg["key"] = str(saved.get("key", ""))
            except (ValueError, TypeError, AttributeError) as e:
                log(f"Ignoring unreadable settings: {e}")
        self.cfg["key"] = self.cfg["key"] or f"{secrets.randbelow(10**6):06d}"
        self.cfg["pc_code"] = self.cfg["pc_code"] or new_code()
        self.save()
        self.cal = None
        self.phase, self.message = "idle", "Not calibrated yet"
        self.go_at = 0
        self.last_tick = 0
        self.head_sends = []
        self.trackers, self.moving, self.output = {}, {}, {}
        self.status, self.send_error, self.sent = "Starting", "", 0
        self.window = deque()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.batch = []
        self.received = self.received_at = 0
        self.steam = {}
        self.link = self.linked_to = None
        self.connect()
        self.source = Demo(self) if demo else SteamVR()
        self.source_open = False
        self.running = True

    def save(self):
        self.path.write_text(json.dumps(self.cfg, indent=2), "utf-8")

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

    def deliver(self, body):
        """PC side: pass tracker messages on to VRChat here, or to a Quest on this Wi-Fi."""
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

    def update(self, new):
        with self.lock:
            before, device = self.cfg["roles"], self.cfg["device"]
            self.cfg = clean_config(new, self.cfg)
            if device != self.cfg["device"]:
                self.cal, self.phase, self.message = None, "idle", "Not calibrated yet"
                self.trackers, self.output = {}, {}
            if self.cal and before != self.cfg["roles"]:
                self.cal = None
                self.phase, self.message = "idle", "Assignments changed. Calibrate again."
            self.save()
            self.connect()

    def start_calibration(self):
        if self.cfg["device"] != "laptop":
            raise ValueError("Calibrate on the computer that has the trackers")
        with self.lock:
            self.phase = "countdown"
            self.go_at = time.monotonic() + self.cfg["countdown"]
            self.last_tick = 0
            self.head_sends = []
            self.window.clear()

    def cancel(self):
        with self.lock:
            self.phase = "streaming" if self.cal else "idle"
            self.message = "Cancelled"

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
            if self.phase in ("countdown", "holding"):
                self.calibrate_step(now, poses)
            if self.cal:
                self.stream(now, poses)

    def calibrate_step(self, now, poses):
        if self.phase == "countdown":
            left = math.ceil(self.go_at - now)
            if left > 0:
                if left != self.last_tick:
                    self.last_tick = left
                    beep(700, 120)
                self.message = f"Stand in a T-pose, facing forward: {left}"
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
            self.cal = Calibration(still, self.cfg)
        except NotReady as e:
            self.message = str(e)
            return
        self.phase, self.message = "streaming", "Calibrated. Streaming to VRChat."
        self.cfg["nudge"] = dict(DEFAULTS["nudge"])
        self.save()
        # VRChat treats head rotation as a one-off alignment if nothing follows within 300 ms.
        # Send twice, well apart, because UDP can drop a packet.
        self.head_sends = [now, now + 0.8]

    def stream(self, now, poses):
        if "head" not in self.cal.rest and self.head_sends and now >= self.head_sends[0]:
            self.head_sends.pop(0)
            if self.cfg["align_head"]:
                self.send("/tracking/trackers/head/position", self.cal.head)
                self.send("/tracking/trackers/head/rotation", (0, 0, 0))
            if not self.head_sends:
                beep(1300, 500)  # safe to relax
        out = {}
        for role, (pos, rot) in poses.items():
            if role not in self.cal.rest:
                continue
            p, r = self.cal.apply(role, pos, rot, self.cfg["nudge"])
            n = ROLES[role][0]
            self.send(f"/tracking/trackers/{n}/position", p)
            self.send(f"/tracking/trackers/{n}/rotation", unity_euler(r))
            out[role] = [round(float(v), 3) for v in p]
        self.output = out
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
            nxt = max(nxt + 1 / RATE, time.perf_counter() - 0.05)
            time.sleep(max(0, nxt - time.perf_counter()))
        self.source.close()

    def state(self):
        with self.lock:
            return {
                "status": self.status, "steam": self.steam, "left": max(0, math.ceil(self.go_at - time.monotonic()))
                if self.phase == "countdown" else 0,
                "receiving": bool(self.received_at and time.monotonic() - self.received_at < 2),
                "received": self.received, "phase": self.phase, "message": self.message,
                "calibrated": self.cal is not None, "error": self.send_error, "sent": self.sent,
                "hint": self.hint(),
                "link": self.link.describe() if self.link else "",
                "linked": bool(self.link and self.link.connected),
                "trackers": [{"serial": s, "ok": p is not None,
                              "speed": round(self.moving[s][1], 3) if s in self.moving else 0}
                             for s, p in sorted(self.trackers.items())],
                "output": self.output if self.cal else {},
                "head": [float(v) for v in self.cal.head] if self.cal else None,
                "config": {k: v for k, v in self.cfg.items() if k != "key"},
                "url": f"http://{lan_ip()}:{WEB_PORT}/?k={self.cfg['key']}",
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

    class Handler(BaseHTTPRequestHandler):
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

        def here(self):
            return self.client_address[0] == "127.0.0.1"

        def allowed(self):
            if secrets.compare_digest(self.headers.get("X-Key", "").encode(), app.cfg["key"].encode()):
                return True
            time.sleep(0.5)
            self.reply(403, {"error": "Wrong or missing key. Use the full address shown on the laptop."})
            return False

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/":
                self.reply(200, page, "text/html; charset=utf-8")
            elif path == "/api/state":
                if self.allowed():
                    if window and self.here():
                        window.seen(self.headers.get("X-Page", ""))
                    self.reply(200, {**app.state(), "here": self.here()})
            else:
                self.reply(404, {"error": "Not found"})

        def do_POST(self):
            if not self.allowed():
                return
            try:
                size = int(self.headers.get("Content-Length", 0))
                if not 0 <= size <= 20000:
                    raise ValueError("Request too large")
                body = json.loads(self.rfile.read(size) or b"{}")
                if self.path == "/api/config":
                    app.update(body)
                elif self.path == "/api/calibrate":
                    app.start_calibration()
                elif self.path == "/api/test":
                    app.test()
                elif self.path == "/api/new-code":
                    app.update({"pc_code": new_code()})
                elif self.path in ("/api/steam", "/api/bye", "/api/quit"):
                    if not self.here():
                        return self.reply(403, {"error": "Do this on the computer itself, not from a phone."})
                    if self.path == "/api/steam":
                        steam.act(str(body.get("do")))
                        app.steam = steam.status()
                    elif window:
                        window.leaving(self.headers.get("X-Page", ""), self.path == "/api/quit")
                elif self.path == "/api/cancel":
                    app.cancel()
                else:
                    return self.reply(404, {"error": "Not found"})
                self.reply(200, {**app.state(), "here": self.here()})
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

    def seen(self, page):
        if page != self.left:  # a reload shows up as a new page, which cancels the goodbye
            self.quiet, self.left = 0, None

    def leaving(self, page, quit_now):
        self.left, self.quiet = page, 0
        self.quit = self.quit or quit_now

    def watch(self):
        """Returns when the window is gone. Counts ticks, not clock time, so sleep doesn't end it."""
        while not self.quit:
            time.sleep(1)
            self.quiet += 1
            # A minimised window may only check in once a minute, so wait well past that.
            if self.quiet > (4 if self.left else 180):
                return


def open_window(url):
    args = [f"--app={url}", f"--user-data-dir={DATA / 'window'}", "--window-size=1180,800",
            "--no-first-run", "--no-default-browser-check", "--disable-background-mode", "--disable-sync"]
    for root in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        for exe in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
            path = Path(os.environ.get(root, "")) / exe
            if os.environ.get(root) and path.exists():
                try:
                    subprocess.Popen([str(path), *args])
                    return
                except OSError as e:
                    log(f"Couldn't open {path}: {e}")
    webbrowser.open(url)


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
    """True if another PuckLink with these settings is answering."""
    import urllib.request
    try:
        q = urllib.request.Request(f"http://127.0.0.1:{WEB_PORT}/api/state", headers={"X-Key": key})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        return "pc_code" in json.load(opener.open(q, timeout=3))["config"]
    except (OSError, ValueError, KeyError):
        return False


def watch_steam(app):
    while app.running:
        if app.cfg["device"] == "laptop":
            try:
                app.steam = steam.status()
            except Exception as e:
                log(f"SteamVR check failed: {e}")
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
        server = Server(("0.0.0.0", WEB_PORT), make_handler(app, window))
    except OSError:
        if already_open(app.cfg["key"]):
            open_window(url)
        else:
            alert(f"Another program is using port {WEB_PORT}, so PuckLink can't start.")
        os._exit(0)
    for job in (server.serve_forever, app.loop, lambda: watch_steam(app)):
        threading.Thread(target=job, daemon=True).start()
    if a.no_window:
        print(url, flush=True)
        threading.Event().wait()
    open_window(url)
    window.watch()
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
