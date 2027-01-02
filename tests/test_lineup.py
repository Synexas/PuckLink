"""VRChat forgets where the head is after 10 seconds. This stand-in does too, as its docs describe: position applied
every frame, one rotation message turns at once, a stream turns slowly, and both time out."""
import math, os, sys, tempfile, time
from pathlib import Path
os.environ["PUCKLINK_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else str(Path(__file__).resolve().parent.parent / "app"))
import pucklink as P
from drift import unity_matrix
from vec import Vec, rot_y
P.beep = lambda *a: None; P.threading.Timer = lambda *a: type("T", (), {"start": lambda s: None})(); wrap = lambda d: (d + 180) % 360 - 180

class VRChat:
    def __init__(self, turn): self.raw = turn; self.pos = None; self.pos_at = -99; self.rot_at = -99; self.single = None; self.turn = turn; self.got = {}; self.target = None
    def hear(self, t, addr, v):
        n, kind = addr.split("/")[3:]
        if n != "head": self.got.setdefault(n, {})[kind] = Vec(*v)
        elif kind == "position": self.pos, self.pos_at = Vec(*v), t
        else: self.single = (t, v[1]) if t - self.rot_at > .3 else None; self.rot_at, self.target = t, v[1]
    def frame(self, t, head, yaw, dt):
        if self.single and t - self.single[0] > .3: self.turn = wrap(yaw - self.single[1]); self.single = None
        elif t - self.rot_at < .3 and not self.single: self.turn += wrap(yaw - self.target - self.turn) * min(1, dt * .2)
        elif t - self.rot_at > 10: self.turn = self.raw      # forgotten
        r = rot_y(self.turn); self.shift = head - r @ self.pos if self.pos and t - self.pos_at < 10 else Vec(0, 0, 0)
    def see(self, n): r = rot_y(self.turn); return r @ self.got[n]["position"] + self.shift, r @ unity_matrix(*self.got[n]["rotation"])

def go(snap=True, hip=True, drop=False):
    app = P.App(True, Path(tempfile.mkdtemp()) / "c.json"); app.cfg.update(device="laptop", target="quest", countdown=3, snap=snap)
    clock, S = [1000.0], dict(y=0.0, look=0.0, p=Vec(0, 0, 0), bend=0.0); P.time.monotonic = lambda: clock[0]; vr = VRChat(raw := 64)
    app.send = lambda a, v: vr.hear(clock[0], a, [float(x) for x in v])
    A, a, Q, q = rot_y(200), Vec(1, -2, 3), rot_y(-20), Vec(1.5, 0, -.8)
    tr = {"left_foot": (-.14, .10, .08), "right_foot": (.14, .10, .08), **({"hip": (.02, .95, .05)} if hip else {})}; mount = {k: unity_matrix(20 * i, 70 * i, 35) for i, k in enumerate(tr)}
    bones = {"3": Vec(-.13, .07, 0), "4": Vec(.13, .07, 0), **({"1": Vec(0, .90, 0)} if hip else {})}
    me = lambda v: rot_y(S["y"]) @ v + S["p"]; real = lambda v: Q @ me(v) + q
    app.source.poll = lambda: ("x", {k: (A @ me(Vec(*v)) + a, A @ rot_y(S["y"]) @ mount[k]) for k, v in tr.items() if not (S.get("hide") and k == "hip")}, {k: k for k in tr})
    def run(sec, spin=0, look=None):
        for i in range(int(sec * 72)):
            clock[0] += 1 / 72; S["y"] += spin / 72
            if look: S["look"] = look * math.sin(i / 72 * 1.3)
            app.step(clock[0]); vr.frame(clock[0], real(Vec(0, 1.462, 0)), S["y"] - 20 + S["look"], 1 / 72)
    run(1); app.start_calibration(); run(6)
    bind = {n: (lambda p, r: r.T @ (real(v) - p))(*vr.see(n)) for n, v in bones.items()}; face = wrap(vr.turn + 20)
    def off(): return max(100 * math.hypot(*(lambda d: (d[0], d[2]))(p + r @ bind[n] - real(v))) for n, v in bones.items() for p, r in [vr.see(n)])
    out = [off()]; run(20, look=50); S["look"] = 0; run(1); out.append(off())
    for _ in range(4): run(1.5, spin=60); run(1); out.append(off())
    S["p"] = Vec(.8, 0, .5); run(2); out.append(off())
    if drop: S["hide"] = True; run(3, spin=30); S["hide"] = False; run(1); out.append(off())
    return [round(x, 1) for x in out], round(wrap(vr.turn + 20), 1)
if __name__ == "__main__":
    bad = False
    for name, k in (("hip and feet", {}), ("hip and feet, real positions", dict(snap=False)), ("feet only", dict(hip=False)), ("hip hidden for 3 s", dict(drop=True))):
        o, turn = go(**k); print(f"{name}: cm off after calibrating {o[0]}, 20 s later {o[1]}, turned 90/180/270/360 {o[2:6]}, walked {o[6:]} | facing {turn} deg off"); bad |= max(o) > 6 or abs(turn) > 4
    assert not bad; print("LINEUP OK")
