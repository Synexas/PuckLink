"""The spin calibration, against a VRChat stand-in: it applies a head direction 0.3 s late, and may hold a head position
for 10 s. The person puts their feet down unevenly, looks away right after the long beep, and walks about later."""
import math, os, random, sys, tempfile
from pathlib import Path
os.environ["PUCKLINK_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else str(Path(__file__).resolve().parent.parent / "app"))
import pucklink as P
from drift import NECK, unity_matrix
from vec import Vec, rot_y
wrap = lambda d: (d + 180) % 360 - 180
P.threading.Timer = lambda *a: type("T", (), {"start": lambda s: None})()
def go(seed, follows, steam=False, walk=False, spin=True):
    rnd, clock, beeps = random.Random(seed), [1000.0], []; P.time.monotonic = lambda: clock[0]
    P.beep = lambda f, ms: beeps.append((clock[0], f, ms))
    app = P.App(True, Path(tempfile.mkdtemp()) / "c.json"); app.cfg.update(device="laptop", target="pc", countdown=3, pose="pencil")
    V = dict(turn=64.0, shift=Vec(1, 0, 1), pos=None, pos_at=-99, rot=None, rot_at=-99); got = {}; S = dict(y=0.0, look=0.0, p=Vec(0, 0, 0)); Q, q = rot_y(-20), Vec(1.5, 0, -.8)
    H, hq = rot_y(75), Vec(-2, .1, 4)          # SteamVR's space on the PC
    A, a = rot_y(200), Vec(1, -2, 3); feet = [0.0, 0.0]; mount = {k: unity_matrix(20 * i, 70 * i, 35) for i, k in enumerate(("hip", "left_foot", "right_foot"))}
    me = lambda v: rot_y(S["y"]) @ v + S["p"]; real = lambda v: Q @ me(v) + q
    at = lambda: {"hip": Vec(.02, .95, .12), "left_foot": Vec(-.052, .1, .05 + feet[0]), "right_foot": Vec(.052, .1, .05 + feet[1])}
    app.source.poll = lambda: ("x", {k: (A @ me(v) + a, A @ rot_y(S["y"]) @ mount[k]) for k, v in at().items()}, {k: k for k in mount})
    def hear(addr, v):
        n, kind = addr.split("/")[3:]; v = [float(x) for x in v]
        if n != "head": got.setdefault(n, {})[kind] = Vec(*v)
        elif kind == "position": V.update(pos=Vec(*v), pos_at=clock[0], new=True)
        else: V["stream"] = clock[0] - V["rot_at"] < .3; V.update(rot=v[1], rot_at=clock[0], due=True)
    app.send = hear
    def run(sec, spin=0):
        for i in range(int(sec * 72)):
            clock[0] += 1 / 72; S["y"] += spin / 72
            if steam:
                r = rot_y(S["y"] + S["look"]); p = me(Vec(0, 1.46, 0)) - r @ NECK
                app.on_poses({"head": [*(H @ p + hq), *P.unity_euler(H @ r)]}, True)
            app.step(clock[0]); yaw = S["y"] - 20 + S["look"]
            if V.get("due") and clock[0] - V["rot_at"] > .3: V["turn"] = wrap(yaw - V["rot"]); V["due"] = False
            elif V.get("stream") and clock[0] - V["rot_at"] < .3: V["turn"] += wrap(yaw - V["rot"] - V["turn"]) / 72 * .5
            if V["pos"] and (V.pop("new", False) or follows and clock[0] - V["pos_at"] < 10): V["shift"] = real(Vec(0, 1.46, 0)) - rot_y(V["turn"]) @ V["pos"]
    def step(): feet[:] = [rnd.gauss(0, .012), rnd.gauss(0, .012)]; S["p"] = Vec(rnd.gauss(0, .015), 0, rnd.gauss(0, .015))
    def until(test, most=40):
        n = 0
        while not test() and n < most * 72: run(1 / 71); n += 1
        assert n < most * 72, app.turn_note
    if walk:
        for i in range(25): [S.update(p=Vec(.8 * math.sin((i + j / 40) * .5), 0, .7 * math.sin((i + j / 40) * .8)), y=70 * math.sin((i + j / 40) * .6)) or run(1 / 71) for j in range(40)]
        S.update(p=Vec(0, 0, 0), y=0)
    step(); run(1); app.start_calibration(); until(lambda: any(f == 1300 for _, f, _ in beeps)); S["look"] = 60; run(12); S["look"] = 0
    if spin:
        app.start_marking(None); beeps.clear()
        for k in range(4): S["y"] = 90 * k + rnd.uniform(-12, 12); step(); until(lambda: app.marks[k])
        S["y"] = 360 + rnd.uniform(-3, 3); step(); until(lambda: any(f == 1300 and ms == 500 for _, f, ms in beeps)); S["look"] = 60; run(12); S["look"] = 0
        assert app.turn_note[1] and "Done" in app.turn_note[0], app.turn_note
    S["p"] = Vec(0, 0, 0); S["y"] = 0; feet[:] = [0, 0]; run(3)
    see = lambda n: (lambda r: (r @ got[n]["position"] + V["shift"], r @ unity_matrix(*got[n]["rotation"])))(rot_y(V["turn"]))
    bones = {"1": Vec(0, .9, 0), "3": Vec(-.05, .07, 0), "4": Vec(.05, .07, 0)}; bind = {n: (lambda p, r: r.T @ (real(v) - p))(*see(n)) for n, v in bones.items()}
    spinoff = walkoff = 0
    def off(): return max(100 * math.hypot(d[0], d[2]) for n, v in bones.items() for p, r in [see(n)] for d in [p + r @ bind[n] - real(v)])
    for y in (90, 180, 270): S["y"] = y; run(1); spinoff = max(spinoff, off())
    S.update(y=180, p=Vec(.7, 0, .7)); run(2); walkoff = off()
    return spinoff, walkoff
if __name__ == "__main__":
    def show(name, **k):
        r = [go(s, f, **k) for s in range(8) for f in (False, True)]; a, b = [sorted(x[i] for x in r) for i in (0, 1)]
        print(f"{name}: turning round, typical {a[8]:.1f} cm, worst {a[-1]:.1f} | after walking 1 m, typical {b[8]:.1f}, worst {b[-1]:.1f}"); return a, b
    old = len(sys.argv) > 1
    a, _ = show("spin, no headset position"); 
    if not old:
        c, d = show("spin, headset from SteamVR", steam=True); e, f = show("walked first, headset from SteamVR, no spin", steam=True, walk=True, spin=False)
        print("no headset, held alignment only:", "%.1f" % max(go(s, False)[0] for s in range(8)))
        assert max(a) < 5 and max(c) < 2 and max(e + f) < 2; print("SPIN OK")
