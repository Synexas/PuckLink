"""Turning round in real life must not shift the body. Acts like VRChat: binds bones to the trackers in the
T-pose, then checks where those bones end up after the person turns and walks."""
import math, os, sys, tempfile, time
from pathlib import Path
os.environ["PUCKLINK_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import pucklink as P
from drift import NECK, unity_matrix
from vec import Vec, rot_y
P.beep = lambda *a: None; P.threading.Timer = lambda *a: type("T", (), {"start": lambda s: None})()
def go(before, head=True, eyes=False, snap=True, belt=.12, foot=.10, after=None, drift=True):
    app = P.App(True, Path(tempfile.mkdtemp()) / "c.json"); app.cfg.update(device="laptop", countdown=3, snap=snap, drift=drift)
    got, clock, S = {}, [1000.0], {"y": 0.0, "p": Vec(0, 0, 0), "h": None}; P.time.monotonic = lambda: clock[0]
    A, a, B, b = rot_y(200), Vec(1, -2, 3), rot_y(40), Vec(9, 0, 9)        # tracker space and headset space
    tr = {"hip": (.02, .95, belt), "left_foot": (-.14, .10, foot), "right_foot": (.14, .10, foot)}; mount = {k: unity_matrix(20 * i, 70 * i, 35) for i, k in enumerate(tr)}
    bones = {1: Vec(0, .90, 0), 3: Vec(-.13, .07, 0), 4: Vec(.13, .07, 0)}
    me = lambda v: rot_y(S["y"]) @ v + S["p"]; real = lambda v: B @ me(v) + b
    app.source.poll = lambda: ("x", {k: (A @ me(Vec(*v)) + a, A @ rot_y(S["y"]) @ mount[k]) for k, v in tr.items()}, {k: k for k in tr})
    space = [lambda p: p, rot_y(0)]
    def send(addr, v):
        v = Vec(*v); _, _, _, n, kind = addr.split("/")
        if n == "head":                                                     # VRChat's one-off line-up
            if kind == "position":
                at = real(Vec(0, 1.479, .085 if eyes else 0)); space[0] = lambda p, v=v: B @ (p - v) + at; space[1] = B
        else: got.setdefault(int(n), {})[kind] = v
    app.send = send
    def run(sec, move=None):
        for i in range(int(sec * 72)):
            clock[0] += 1 / 72; t = i / 72
            if move == "walk": S["y"] = 170 * math.sin(t * .5); S["p"] = Vec(.9 * math.sin(t * .37), 0, .8 * math.sin(t * .53))
            if move == "turn": S["y"] = 60 * t; S["p"] = Vec(.02 * math.sin(3 * t), 0, .02 * math.cos(2 * t))
            if head: r = B @ rot_y(S["y"]) @ unity_matrix(10, 0, 0); app.head, app.head_at = (real(Vec(0, 1.48, 0)) - r @ NECK, r), clock[0]
            app.step(clock[0])
    if before: run(25 if before == "walk" else 8, before)
    S.update(y=0, p=Vec(0, 0, 0)); run(1); app.start_calibration(); run(6)
    if after: run(25 if after == "walk" else 8, after); S.update(y=0, p=Vec(0, 0, 0)); run(1)
    where = lambda n: (space[0](got[n]["position"]), space[1] @ unity_matrix(*got[n]["rotation"]))
    bind = {}
    for n, v in bones.items(): p, r = where(n); bind[n] = r.T @ (real(v) - p)
    worst = 0
    for y, p in ((90, Vec(0, 0, 0)), (180, Vec(0, 0, 0)), (270, Vec(.5, 0, .4)), (0, Vec(-.6, 0, .6))):
        S.update(y=y, p=p); run(.2)
        for n, v in bones.items(): q, r = where(n); d = q + r @ bind[n] - real(v); worst = max(worst, 100 * math.hypot(d[0], d[2]))
    return worst, app
def show(what, **k): w, app = go(**k); print(f"{what}: {w:.1f} cm off at worst | {app.message}"); return w
for eyes in (False, True):
    print("-- if VRChat's 'head' means the", "eyes" if eyes else "neck")
    assert show("walked first", before="walk", eyes=eyes) < 2
    assert show("walked first, real positions (no snapping)", before="walk", eyes=eyes, snap=False) < 2
    assert show("calibrated first, walked after", before=None, after="walk", eyes=eyes) < 2
    show("no headset position, nothing else", before=None, head=False, eyes=eyes, foot=.03)
    w = show("no headset position, turned round first", before="turn", head=False, eyes=eyes, foot=.03); assert eyes or w < 3
    w = show("no headset position, turned round after", before=None, after="turn", head=False, eyes=eyes, foot=.03); assert eyes or w < 3
print("TURNING OK")
