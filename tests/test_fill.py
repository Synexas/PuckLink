"""Two foot trackers plus VRChat's headset and hands, relayed by the PC, give a full body."""
import math, os, struct, sys, tempfile, time
from pathlib import Path
os.environ["PUCKLINK_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import pucklink as P
from drift import NECK, unity_matrix
from vec import Vec, rot_y
P.beep = lambda *a: None; real = time.monotonic; clock = [1000.0]; P.time.monotonic = lambda: clock[0]
new = lambda: P.App(True, Path(tempfile.mkdtemp()) / "c.json")
lap, pc = new(), new(); lap.cfg.update(exact=False, device="laptop", target="pc", code="", countdown=3, ik_left_knee=True, ik_right_knee=True); pc.cfg["device"] = "pc"
class Wire:
    connected = True
    def __init__(self, to): self.to = to
    def send_frame(self, ms): self.to(b"".join(struct.pack(">H", len(m)) + m for m in ms))
    def describe(self): return "Connected"
got = {}
class Out:
    def sendto(self, m, to):
        k = m.split(b"\0")[0].decode(); got[k] = struct.unpack(">3f", m[-12:]); assert to == ("127.0.0.1", 9000)
pc.sock = Out(); lap.link, pc.link = Wire(pc.deliver), Wire(lap.deliver)
S = {"y": 0.0, "hands": True}; world, where = rot_y(200), Vec(1, -2, 3); quest, away = rot_y(40), Vec(9, 0, 9)
lap.source.poll = lambda: ("x", {k: (world @ Vec(x, .1, .08) + where, world) for k, x in (("left_foot", -.15), ("right_foot", .15))}, {"left_foot": "left_foot", "right_foot": "right_foot"})
def vr():
    def e(p, yaw): q = quest @ p + away; return [q[0], q[1], q[2], 0, yaw + 40, 0]
    d = {"head": e(Vec(0, 1.479 - S["y"], 0) - NECK, 0)}
    if S["hands"]: d.update(left=e(Vec(-.74, 1.39 - S["y"], 0), 0), right=e(Vec(.74, 1.39 - S["y"], 0), 0))
    return d
def run(sec):
    for _ in range(int(sec * 72)): clock[0] += 1 / 72; pc.on_poses(vr()); lap.step(clock[0])
run(1); lap.start_calibration(); got.clear(); run(7); print(lap.ik_status(), lap.estimated, lap.drift_status())
T = lambda n: got[f"/tracking/trackers/{n}/position"]
assert len([k for k in got if k.endswith("position")]) == 9, sorted(got)
def near(a, b, t): assert math.dist(a, b) < t, (a, b)
near(T(1), (0, .901, 0), .03); near(T(2), (0, 1.224, 0), .03); near(T(8), (.5, 1.39, 0), .04); near(T(3), (-.15, .066, 0), .01); near(T(5), (-.11, .48, .03), .06)
assert all(abs(x) < 6 for n in (1, 2, 7, 8) for x in got[f"/tracking/trackers/{n}/rotation"]), got
S["y"] = .5; run(2); print("squat: hip", T(1), "knee", T(6)); assert T(1)[1] < .6 and T(6)[2] > .15
S["y"] = 0; S["hands"] = False; run(1); got.clear(); run(1); assert "/tracking/trackers/7/position" not in got and "/tracking/trackers/1/position" in got
# each part has its own switch
S["hands"] = True; lap.cfg.update(ik_left_elbow=False, ik_chest=False); run(.2); got.clear(); run(1)
assert lap.estimated == ["hip", "left_knee", "right_elbow", "right_knee"], lap.estimated
# a real hip tracker takes over as soon as it is assigned and calibrated, without touching the switch
feet = lap.source.poll; lap.source.poll = lambda: (lambda s, t, h: (s, {**t, "H": (world @ Vec(.02, .95, .1) + where, world)}, h))(*feet())
lap.cfg["roles"]["H"] = "hip"; lap.start_calibration(); run(7); assert "hip" not in lap.estimated and lap.cfg["ik_hip"] and "hip" in lap.output, lap.estimated
lap.cfg["roles"]["H"] = "off"; lap.start_calibration(); run(7); assert "hip" in lap.estimated
lap.cfg.update({k: False for k in lap.cfg if k.startswith("ik_")}); run(.2); got.clear(); run(1); assert sorted(got) == [f"/tracking/trackers/{n}/{k}" for n in (3, 4, "head") for k in ("position", "rotation")], got
P.time.monotonic = real; print("FILL OK")
