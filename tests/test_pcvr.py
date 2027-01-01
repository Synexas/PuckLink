"""Vive Trackers in SteamVR: the laptop's trackers must land where they really are around the headset."""
import json, math, os, random, struct, sys, tempfile, time
from pathlib import Path
os.environ["PUCKLINK_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import pucklink as P, pcvr, steam
from drift import unity_matrix
from vec import Mat, Vec, mean_rotation, rot_y
P.beep = lambda *a: None
rnd = random.Random(5)
def mat(q): w, x, y, z = q; return Mat([[1-2*(y*y+z*z), 2*(x*y-z*w), 2*(x*z+y*w)], [2*(x*y+z*w), 1-2*(x*x+z*z), 2*(y*z-x*w)], [2*(x*z-y*w), 2*(y*z+x*w), 1-2*(x*x+y*y)]])
same = lambda a, b, t=1e-4: all(abs(a[i, j] - b[i, j]) < t for i in range(3) for j in range(3))
for _ in range(2000):
    r = unity_matrix(*(rnd.choice([0, 90, 180, -90, rnd.uniform(-180, 180)]) for _ in range(3))); assert same(mat(pcvr.quaternion(r)), r, 1e-6)
real = time.monotonic; clock = [1000.0]; P.time.monotonic = lambda: clock[0]
new = lambda: P.App(True, Path(tempfile.mkdtemp()) / "c.json"); lap, pc = new(), new()
lap.cfg.update(device="laptop", target="pc", countdown=3, **{f"ik_{k}": False for k in P.GUESSABLE}); pc.cfg.update(device="pc", relay="steamvr")
class Wire:
    connected = True
    def __init__(self, to): self.to = to
    def send_frame(self, ms): self.to(b"".join(struct.pack(">H", len(m)) + m for m in ms))
    def describe(self): return "x"
class Quiet(pcvr.PCVR):
    def _loop(self): pass
got = []; pc.pcvr = Quiet(P.to_unity, unity_matrix, P.unity_euler, pc.on_poses); pc.pcvr._send = got.append
osc = []; pc.sock = type("S", (), {"sendto": lambda s, *a: osc.append(a)})(); lap.link, pc.link = Wire(pc.deliver), Wire(lap.deliver)
# one real person; base stations and the headset each see them from their own corner
TRUE = {"hip": Vec(0, .952, 0), "left_foot": Vec(-.14, .11, -.02), "right_foot": Vec(.15, .09, -.02)}
mount = {k: unity_matrix(*(rnd.uniform(-180, 180) for _ in range(3))) for k in TRUE}
A, a = rot_y(200), Vec(1, -2, 3); B, b = rot_y(-35), Vec(4, .5, -6)
S = {"yaw": 0, "p": Vec(0, 0, 0)}
body = lambda v: rot_y(S["yaw"]) @ v + S["p"]
lap.source.poll = lambda: ("x", {k: (A @ body(v) + a, A @ rot_y(S["yaw"]) @ mount[k]) for k, v in TRUE.items()}, {k: k for k in TRUE})
def run(sec):
    for _ in range(int(sec * 72)):
        clock[0] += 1 / 72
        r = B @ rot_y(S["yaw"]); head = (B @ body(Vec(0, 1.5912, .085)) + b, r); 
        if pc.pcvr: pc.pcvr.head, pc.pcvr.head_at = head, clock[0]
        pc.on_poses({"head": [*head[0], *P.unity_euler(r)]}); lap.step(clock[0])
run(1); assert not got; lap.start_calibration(); run(8)
parts = {1: "hip", 3: "left_foot", 4: "right_foot"}
def check(what):
    d = got[-1]; assert d[:4] == b"PLV1" and d[4] == 3 and len(d) == 5 + 3 * 30; worst = 0
    for i in range(3):
        part, ok, x, y, z, *q = struct.unpack_from("<BB7f", d, 5 + 30 * i); k = parts[part]
        want = B @ body(TRUE[k]) + b; worst = max(worst, (Vec(x, y, -z) - want).length()); F = pcvr.FLIP
        assert ok and same(F @ mat(q) @ F, B @ rot_y(S["yaw"]) @ mount[k], 2e-3), (what, k)
    print(f"{what}: trackers within {worst * 1000:.1f} mm of their real place"); assert worst < .003
check("T-pose"); S.update(yaw=130, p=Vec(.8, -.3, -1.1)); run(1); check("moved and turned")
assert not osc, "VRChat would get everything twice"; print(pc.received, pc.pcvr.describe())
pc.pcvr.head = None; pc.pcvr.placed_at = 0; pc.pcvr.calibrated(1.7); assert "wasn't tracking" in pc.pcvr.problem
n = len(got); pc.pcvr.place = None; run(.5); assert len(got) == n  # nothing until it knows where things go
pc.pcvr = None; pc.cfg["relay"] = "here"; run(.5); assert osc and all(m.startswith(b"/tracking/") for m, _ in osc); P.time.monotonic = real
# installing and removing the driver leaves everyone else's entries alone
home = Path(tempfile.mkdtemp()); paths = home / "openvrpaths.vrpath"; (home / "config").mkdir(); steam._paths_file = lambda: paths; steam.settings_file = lambda: home / "config" / "steamvr.vrsettings"
try: steam.set_driver(True, home); raise SystemExit("should fail")
except ValueError as e: print(e)
paths.write_text(json.dumps({"config": ["x"], "external_drivers": ["C:\\other\\slimevr"], "version": 1})); steam.settings_file().write_text('{"driver_pucklink":{"blocked_by_safe_mode":true},"steamvr":{"a":1}}')
steam.set_driver(True, home); steam.set_driver(True, home); j = json.loads(paths.read_text()); assert len(j["external_drivers"]) == 2 and j["external_drivers"][0].endswith("slimevr") and steam.driver_status() == {"installed": True, "current": True}
assert json.loads(steam.settings_file().read_text())["steamvr"] == {"a": 1} and "blocked" not in steam.settings_file().read_text()
(home / "driver" / "pucklink" / steam.DLL).write_bytes(b"old"); assert steam.driver_status() == {"installed": True, "current": False}
steam.set_driver(False, home); assert json.loads(paths.read_text())["external_drivers"] == ["C:\\other\\slimevr"] and not (home / "driver" / "pucklink").exists()
paths.write_text('{"external_drivers":null}'); steam.set_driver(True, home); assert steam.driver_status()["current"]
print("PCVR OK")
