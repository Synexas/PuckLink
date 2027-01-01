"""PC side of "Vive Trackers in SteamVR": hands the laptop's trackers to PuckLink's SteamVR driver.

Trackers arrive in the laptop's body space: metres, standing at the origin, facing +Z. When the laptop
calibrates, the headset is right above that spot and looking the same way, so that moment ties the two
spaces together. From then on the whole set moves as one piece.
"""
import math
import socket
import struct
import threading
import time

from drift import NECK, heading
from headset import osc_messages
from vec import Mat, Vec, rot_y

DRIVER = ("127.0.0.1", 8779)
EYES = 0.936   # eye height, as a fraction of body height
FLIP = Mat([[1, 0, 0], [0, 1, 0], [0, 0, -1]])


def quaternion(r):
    """Rotation matrix -> (w, x, y, z)."""
    t = r[0, 0] + r[1, 1] + r[2, 2]
    if t > 0:
        s = 2 * math.sqrt(t + 1)
        q = s / 4, (r[2, 1] - r[1, 2]) / s, (r[0, 2] - r[2, 0]) / s, (r[1, 0] - r[0, 1]) / s
    else:
        i = max(range(3), key=lambda k: r[k, k])
        j, k = (i + 1) % 3, (i + 2) % 3
        s = 2 * math.sqrt(max(1e-12, 1 + r[i, i] - r[j, j] - r[k, k]))
        v = [0, 0, 0]
        v[i], v[j], v[k] = s / 4, (r[j, i] + r[i, j]) / s, (r[k, i] + r[i, k]) / s
        q = (r[k, j] - r[j, k]) / s, *v
    n = math.sqrt(sum(x * x for x in q))
    return tuple(x / n for x in q)


class Place:
    """Body space -> headset space, fixed at the moment of calibration."""

    def __init__(self, head, height):
        yaw = heading(head[1])
        if yaw is None:
            raise ValueError("look straight ahead while you calibrate")
        neck = head[0] + head[1] @ NECK
        self.turn = rot_y(yaw)
        self.spot = Vec(neck[0], head[0][1] - EYES * height, neck[2])

    def __call__(self, p, r):
        return self.turn @ p + self.spot, self.turn @ r


def packet(entries):
    """[(part, tracking, position, rotation)] in Unity axes -> bytes for the driver, in SteamVR's axes."""
    out = [b"PLV1", bytes([len(entries)])]
    for part, ok, p, r in entries:
        out.append(struct.pack("<BB7f", part, ok, *(FLIP @ p), *quaternion(FLIP @ r @ FLIP)))
    return b"".join(out)


class PCVR:
    """Runs on the PC next to SteamVR. on_poses gets the headset and controllers, for the laptop."""

    def __init__(self, to_unity, unity_matrix, unity_euler, on_poses, log=lambda text: None):
        self.to_unity, self.unity_matrix, self.unity_euler = to_unity, unity_matrix, unity_euler
        self.on_poses, self.log = on_poses, log
        self.vr = None
        self.retry = 0
        self.head, self.head_at = None, 0
        self.place, self.placed_at = None, 0
        self.driver_at = self.sent_at = 0
        self.problem = ""
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.setblocking(False)
        self.running = True
        threading.Thread(target=self._loop, daemon=True).start()

    # -- from the laptop
    def calibrated(self, height):
        now = time.monotonic()
        if now - self.placed_at < 3:
            return  # the laptop says it twice, in case one is lost
        if not self.head or now - self.head_at > 0.5:
            self.problem = "The headset wasn't tracking when you calibrated. Calibrate again."
            return
        try:
            self.place, self.placed_at, self.problem = Place(self.head, height), now, ""
        except ValueError as e:
            self.problem = f"Calibrate again, and {e}."

    def trackers(self, messages):
        """One frame of /tracking/trackers/N/position and rotation messages."""
        found = {}
        for m in messages:
            for address, v in osc_messages(m):
                part = address.split("/")
                if len(part) == 5 and part[3] in "12345678" and len(part[3]) == 1 and len(v) == 3 \
                        and all(map(math.isfinite, v)):
                    found.setdefault(int(part[3]), {})[part[4]] = v
        if not self.place:
            return 0
        entries = [(n, True, *self.place(Vec(*d["position"]), self.unity_matrix(*d["rotation"])))
                   for n, d in sorted(found.items()) if "position" in d and "rotation" in d]
        if entries:
            self._send(packet(entries))
            self.sent_at = time.monotonic()
        return len(entries)

    def _send(self, data):
        try:
            self.sock.sendto(data, DRIVER)
        except OSError:
            pass
        try:
            while True:
                if self.sock.recv(16) == b"PLOK":
                    self.driver_at = time.monotonic()
        except OSError:  # nothing waiting, or Windows saying nobody listens there
            pass

    # -- from SteamVR
    def _loop(self):
        ticks = 0
        while self.running:
            try:
                self._poll()
            except Exception as e:
                self.log(f"SteamVR on this PC: {type(e).__name__}: {e}")
                self._drop(5)
            ticks += 1
            if ticks % 72 == 0:
                self._send(packet([]))  # asks the driver whether it is there
            time.sleep(1 / 72 if self.vr else 0.5)
        self._drop(0)
        self.sock.close()

    def _drop(self, wait):
        if self.vr is not None:
            import openvr
            self.vr = None
            openvr.shutdown()
        self.head = None
        self.retry = time.monotonic() + wait

    def _poll(self):
        import openvr
        if self.vr is None:
            if time.monotonic() < self.retry:
                return
            try:
                self.vr = openvr.init(openvr.VRApplication_Background)  # never starts SteamVR by itself
            except openvr.OpenVRError:
                self.retry = time.monotonic() + 3
                return
            self.place = None  # SteamVR restarted, so its space may have moved
        ev = openvr.VREvent_t()
        while self.vr.pollNextEvent(ev):
            if ev.eventType == openvr.VREvent_Quit:
                self.vr.acknowledgeQuit_Exiting()
                self._drop(5)
                return
        poses = (openvr.TrackedDevicePose_t * openvr.k_unMaxTrackedDeviceCount)()
        self.vr.getDeviceToAbsoluteTrackingPose(openvr.TrackingUniverseRawAndUncalibrated, 0, poses)
        which = {"head": openvr.k_unTrackedDeviceIndex_Hmd,
                 "left": self.vr.getTrackedDeviceIndexForControllerRole(openvr.TrackedControllerRole_LeftHand),
                 "right": self.vr.getTrackedDeviceIndexForControllerRole(openvr.TrackedControllerRole_RightHand)}
        out = {}
        for name, i in which.items():
            if i >= openvr.k_unMaxTrackedDeviceCount:
                continue
            p = poses[i]
            if p.bPoseIsValid and p.bDeviceIsConnected and p.eTrackingResult == openvr.TrackingResult_Running_OK:
                m = p.mDeviceToAbsoluteTracking
                pos, rot = self.to_unity([[m[r][c] for c in range(4)] for r in range(3)])
                out[name] = [*pos, *self.unity_euler(rot)]
                if name == "head":
                    self.head, self.head_at = (pos, rot), time.monotonic()
        if out:
            self.on_poses(out)

    def describe(self):
        """-> (text, looks healthy)"""
        now = time.monotonic()
        if self.vr is None:
            return "Waiting for SteamVR. Start it with your headset connected.", False
        if now - self.driver_at > 3:
            return ("SteamVR is running, but PuckLink's driver isn't answering. Check it is installed, and "
                    "that SteamVR's Settings > Startup/Shutdown > Manage Add-ons doesn't show it blocked."), False
        if now - self.head_at > 2:
            return "Waiting for your headset to start tracking in SteamVR.", False
        if self.problem:
            return self.problem, False
        if not self.place:
            return "Ready. Calibrate on the laptop, with the headset on.", True
        if now - self.sent_at > 1:
            return "Calibrated. Waiting for trackers from the laptop.", False
        return "Your trackers are in SteamVR as Vive Tracker 3.0s.", True

    def close(self):
        self.running = False
