"""Pencil T-pose and drift, through the whole app with a simulated person and a stand-in for VRChat."""
import math, os, sys, tempfile, time
from pathlib import Path
os.environ["PUCKLINK_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import pucklink as P
from drift import NECK, unity_matrix, heading
from vec import Mat, Vec, rot_y
P.beep = lambda *a: None

def go(elbows=False, step=(0, .5), head=False, skew=.03, step_late=3, minutes=0, creep=0):
    """skew: one foot tracker sits this much further forward, which fools the line between the feet."""
    app = P.App(True, Path(tempfile.mkdtemp()) / "c.json"); app.cfg.update(device="laptop", pose="pencil", countdown=3, drift=head)
    sent = []; app.send = lambda a, v: sent.append((a, [float(x) for x in v]))
    world, where = rot_y(200), Vec(1, -2, 3); S = {"p": Vec(0, 0, 0), "t": 0}
    body = {"hip": (0, .95, .1), "left_foot": (-.06, .1, .08 + skew), "right_foot": (.06, .1, .08)}
    if elbows: body.update(left_elbow=(-.42, 1.39, 0), right_elbow=(.42, 1.39, 0))
    def poll():
        c = Vec(creep * S["t"], 0, 0)
        return "x", {k: (world @ (Vec(*p) + S["p"] + c) + where, world) for k, p in body.items()}, {k: k for k in body}
    app.source.poll = poll; clock = [1000.0]; P.time.monotonic = lambda: clock[0]
    app.start_calibration(); start = clock[0]; t = 0; phases = []
    while t < 30 + minutes * 60:
        t += 1 / 20; clock[0] = start + t
        f = min(1, max(0, (t - 4 - step_late) / .8)); S["p"] = Vec(step[0] * f, 0, step[1] * f)
        if t > 30: S["p"] = Vec(.6 * math.sin(t / 9), 0, .6 * math.cos(t / 7)); S["t"] = t - 30
        if head:
            r = unity_matrix(5, 40, 0); app.head, app.head_at = (rot_y(40) @ (S["p"] + Vec(0, 1.48, 0)) + Vec(9, 0, 9) - r @ NECK, r), clock[0]
        app.step(clock[0])
        if not phases or phases[-1] != app.phase: phases.append(app.phase)
    off = (heading(app.cal.turn @ world) + 180) % 360 - 180
    return app, off, phases, sent
real = time.monotonic
a, off, ph, sent = go(elbows=True); print("elbows:", ph, "%.1f deg" % off); assert "step" not in ph and abs(off) < 3
a, off, ph, sent = go(); print("feet only, straight step:", ph, "%.1f deg" % off); assert ph == ["countdown", "holding", "step", "streaming"] and abs(off) < .5
assert sum(x[0].endswith("head/position") for x in sent) == 2
a, off, ph, _ = go(step=(.2, .5), head=True); print("crooked step, headset knows: %.1f deg" % off, a.drift_status()); assert abs(off) < .5 and a.drift
a, off, ph, _ = go(step=(0, 0)); print("no step: %.1f deg," % off, a.message); assert 5 < abs(off) < 20 and "without the step" in a.message
a, off, ph, _ = go(step=(0, -.5)); print("step back:", a.message); assert "ignored" in a.message
a, off, ph, sent = go(head=True, minutes=20, creep=.1 / 1200)
last = [v for k, v in sent if k == "/tracking/trackers/1/position"][-1]; true = a.source.poll()[1]["hip"][0]
print("20 min, 10 cm creep:", a.drift_status()); assert abs(math.hypot(a.drift.x, a.drift.z) - .1) < .03
P.time.monotonic = real
print("PENCIL OK")
