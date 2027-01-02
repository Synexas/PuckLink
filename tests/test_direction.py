"""Direction from ordinary walking about, and the pencil T-pose, with a simulated person."""
import math, os, random, sys, tempfile, time
from pathlib import Path
os.environ["PUCKLINK_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import pucklink as P
from align import Align
from drift import NECK, heading, unity_matrix
from vec import Vec, rot_y
P.beep = lambda *a: None; P.threading.Timer = lambda *a: type("T", (), {"start": lambda s: None})()
wrap = lambda d: (d + 180) % 360 - 180
TURN = 200   # how tracker space is really turned

class Person:
    """Wanders a room, looking around and down, leaning a little. The belt tracker sits out in front."""
    def __init__(self, seed, room=1.0, feet_only=False, lag=.04):
        self.r = random.Random(seed); self.room, self.feet_only, self.lag = room, feet_only, lag
        self.p = Vec(0, 0, 0); self.yaw = self.look = self.pitch = 0.0; self.go = Vec(0, 0, 0); self.face = 0; self.t = 0; self.lean = Vec(0, 0, 0); self.past = []
        self.mount = unity_matrix(*(self.r.uniform(-180, 180) for _ in range(3)))
    def step(self, dt, stand=False, look=None):
        self.t += dt
        if stand: self.go = self.p; self.face = 0; self.lean = Vec(0, 0, 0)
        elif int(self.t / 3) != int((self.t - dt) / 3):
            self.go = Vec(self.r.uniform(-self.room, self.room), 0, self.r.uniform(-self.room, self.room)); self.face = self.r.uniform(-180, 180)
            self.look = self.r.uniform(-60, 60); self.pitch = self.r.uniform(-20, 50); self.lean = Vec(self.r.gauss(0, .04), 0, self.r.gauss(0, .04))
        d = self.go - self.p; n = d.length(); self.p = self.p + Vec(*(x * min(1, .8 * dt / n) for x in d)) if n > 1e-6 else self.p
        self.yaw += max(-120 * dt, min(120 * dt, wrap(self.face - self.yaw)))
        r = rot_y(self.yaw); look, pitch = look if look else (self.look, self.pitch)
        h = unity_matrix(pitch, self.yaw + look, 0); Q = rot_y(-35)
        self.past.append((Q @ (self.p + self.lean + Vec(0, 1.48, 0) - h @ NECK) + Vec(5, 0, 5), Q @ h))
        self.past = self.past[-20:]; head = self.past[max(0, len(self.past) - 1 - round(self.lag / dt))]  # headset data arrives a little late
        A = rot_y(TURN); at = lambda v, m=rot_y(0): (A @ (self.p + r @ v) + Vec(1, -2, 3), A @ r @ m)
        out = {"left_foot": at(Vec(-.07, .1, .08 + .03)), "right_foot": at(Vec(.07, .1, .08))}   # one foot tracker is strapped 3 cm further forward
        if not self.feet_only: out["hip"] = at(Vec(.03, .95, .12), self.mount)
        return head, out
worst = 0
for seed in range(12):
    who, a, took = Person(seed, room=.9 + .1 * (seed % 4), feet_only=seed % 4 == 3), Align(), None
    for i in range(72 * 60):
        a.add(i / 72, *who.step(1 / 72))
        if a.turn is not None and took is None: took = i / 72; early = wrap(a.turn - (-35 - TURN)); metres = len(a.samples) * .08
    e = wrap(a.turn - (-35 - TURN)); worst = max(worst, abs(e)); print(f"person {seed}{' (feet only)' if who.feet_only else ''}: known after {took:.0f} s ({metres:.0f} m), off by {early:+.1f} then {e:+.1f} deg after a minute"); assert took < 45 and abs(early) < 6
print("worst %.1f deg" % worst); assert worst < 3
# shuffling about in one square metre: may stay unsure, but must not be confidently wrong
for seed in range(8):
    who, a = Person(seed, room=.5), Align()
    for i in range(72 * 60): a.add(i / 72, *who.step(1 / 72))
    assert a.turn is None or abs(wrap(a.turn + 35 + TURN)) < 6, a.turn
# standing on the spot, even while turning and looking about, must never count as knowing
who, a = Person(3, room=0), Align()
for i in range(72 * 60): a.add(i / 72, *who.step(1 / 72))
assert a.turn is None
# a recentre throws the old answer away
who, a = Person(1), Align()
for i in range(72 * 30): a.add(i / 72, *who.step(1 / 72))
assert a.turn is not None; (p, r), o = who.step(1 / 72); a.add(i / 72, (rot_y(50) @ p + Vec(1, 0, 0), rot_y(50) @ r), o); assert a.turn is None

def play(before, after, head=True, look=(0, 0), only=None):
    """Walk for `before` seconds, calibrate in a pencil T-pose, walk for `after`. -> app, direction error at calibration, and now"""
    app = P.App(True, Path(tempfile.mkdtemp()) / "c.json"); app.cfg.update(device="laptop", pose="pencil", countdown=3)
    app.send = lambda *a: None; clock = [1000.0]; P.time.monotonic = lambda: clock[0]; who = Person(7); S = {}
    app.source.poll = lambda: ("x", S["t"], {k: k for k in S["t"]})
    def run(sec, **k):
        for _ in range(int(sec * 72)):
            clock[0] += 1 / 72; h, o = who.step(1 / 72, **k); S["t"] = {n: v for n, v in o.items() if not only or n in only}
            if head: app.head, app.head_at = h, clock[0]
            app.step(clock[0])
    err = lambda: wrap(heading(app.cal.turn @ rot_y(TURN)) + S["face"])
    run(before); run(4, stand=True, look=look); app.start_calibration(); run(7, stand=True, look=look); S["face"] = look[0]; first = err() if app.cal else None
    msg = app.message; run(after); return app, first, err() if app.cal else None, msg
a, x, y, m = play(25, 1); print("walked first: %.1f deg |" % x, m); assert abs(x) < 3 and a.still is None and "walk" not in m
a, x, y, m = play(25, 1, look=(25, 40)); print("looking down and aside while calibrating: %.1f deg" % x); assert abs(x) < 3
a, x, y, m = play(0, 40); print("calibrated first: %.1f then %.1f deg |" % (x, y), m, "|", a.message); assert abs(x) > 5 and abs(y) < 4 and "Found you" in a.message and a.drift.stance is None or a.drift.samples
a, x, y, m = play(0, 5, head=False); print("no headset data, feet only: %.1f deg |" % x, m, "|", a.direction_status()); assert a.still and "turn all the way round" in m and 5 < abs(x) < 20
a, x, y, m = play(25, 1, only={"hip"}); print("just a hip tracker: %.1f deg" % x); assert abs(x) < 3
a, x, y, m = play(0, 1, only={"hip"}); print("just a hip tracker, no walking:", a.message); assert a.cal is None
print("DIRECTION OK")
