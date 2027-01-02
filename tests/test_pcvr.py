"""The PC reads the headset from SteamVR and passes it to the laptop, marked as SteamVR's. VRChat's own never mixes in."""
import os, struct, sys, tempfile, time, types
from pathlib import Path
os.environ["PUCKLINK_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
on = [True]
class Pose:
    bPoseIsValid = bDeviceIsConnected = True; eTrackingResult = 200
    def __init__(s, x): s.mDeviceToAbsoluteTracking = [[1, 0, 0, x], [0, 1, 0, 1.6], [0, 0, 1, -2]]
class VR:
    def pollNextEvent(s, e): return False
    def getTrackedDeviceIndexForControllerRole(s, r): return 1 if r == 1 else 99
    def getDeviceToAbsoluteTrackingPose(s, u, t, poses): poses[0], poses[1] = Pose(.5), Pose(-.3); poses[0].bPoseIsValid = on[0]
class Arr(type):
    def __mul__(c, n): return lambda: [None] * n
sys.modules["openvr"] = types.SimpleNamespace(init=lambda a: VR(), shutdown=lambda: None, OpenVRError=OSError, VRApplication_Background=3, VREvent_t=lambda: types.SimpleNamespace(eventType=0),
    TrackedDevicePose_t=Arr("P", (), {}), k_unMaxTrackedDeviceCount=64, TrackingUniverseRawAndUncalibrated=2, VREvent_Quit=700, k_unTrackedDeviceIndex_Hmd=0, TrackedControllerRole_LeftHand=1, TrackedControllerRole_RightHand=2, TrackingResult_Running_OK=200)
import pucklink as P
d = Path(tempfile.mkdtemp()); pc, lap = P.App(True, d / "a.json"), P.App(True, d / "b.json")
lap.cfg.update(device="laptop", target="pc"); pc.cfg.update(device="pc", relay="here")
pc.connect(); pc.link.close()
pc.link = types.SimpleNamespace(send_frame=lambda ms: lap.deliver(b"".join(struct.pack(">H", len(m)) + m for m in ms)), close=lambda: None)
time.sleep(1.5); print(pc.drift_status(), lap.steam_head, lap.head and list(lap.head[0]), list(lap.hands))
assert lap.steam_head and abs(lap.head[0][0] - .5) < 1e-5 and abs(lap.head[0][2] - 2) < 1e-5 and list(lap.hands) == ["left"] and pc.drift_status()[1]
pc.on_poses({"head": [9, 9, 9, 0, 0, 0]}); assert lap.head[0][0] < 1, "VRChat's space got mixed in"
on[0] = False; time.sleep(2.3); pc.on_poses({"head": [3, 1, 3, 0, 0, 0]}); assert lap.head[0][0] == 3 and not lap.steam_head, "should fall back to VRChat"
pc.cfg["drift"] = False; pc.connect(); assert pc.pcvr is None; print("PCVR OK")
