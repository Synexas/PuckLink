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
def go(before, head=True, eyes=False, snap=True, belt=.12, foot=.10, after=None, drift=True, buttons=None):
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
    if buttons: buttons(run, S, app); S.update(y=0, p=Vec(0, 0, 0)); run(1)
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
# the four buttons: 0, 90, 180, 270, pressed by someone who shuffles about and doesn't turn exactly
import random
def buttons(seed, head, walk=None, order=(0, 1, 2, 3), way=1, angles=None):
    rnd = random.Random(seed); app = {}
    def turning(run, S, a):
        a.start_marking(None) if order is None else None
        for i in (order if order is not None else (0, 1, 2, 3)):
            S["y"] = way * (angles or (0, 90, 180, 270))[i] + rnd.uniform(-15, 15); S["p"] = Vec(rnd.gauss(0, .015), 0, rnd.gauss(0, .015))
            if order is not None: a.start_marking(i); run(4)
            else: run(10.7 if i == 0 else 6.55)
    return go(before=walk, head=head, foot=.03, buttons=turning)
for kw in (dict(head=False), dict(head=False, way=-1), dict(head=False, order=(3, 1, 0, 2)), dict(head=False, order=None), dict(head=True), dict(head=True, walk="walk")):
    worst = 0
    for seed in range(5): w, a = buttons(seed, **kw); worst = max(worst, w); assert all(a.marks) and a.turn_note[1], a.turn_note
    print("four buttons", kw, "-> %.1f cm off at worst |" % worst, a.turn_note[0]); assert worst < (1 if kw.get("walk") else 5)
for angles, say in (((0, 90, 90, 270), "180° one"), ((0, 90, 180, 90), "same direction")):
    w, a = buttons(1, False, angles=angles); print(a.turn_note[0]); assert say in a.turn_note[0] and not a.turn_note[1]
# the diagnosis file: complete enough to replay, and nothing private in it
import json
w, app = go(before="walk"); app.cfg.update(ip="192.168.7.7", code="7KQ2-M9XD-4TRA", saved=[{"name": "MyPC", "code": "AAAA-BBBB-CCCC"}]); text = json.dumps(app.diagnosis())
for secret in ("192.168.7.7", "7KQ2", "MyPC", "AAAA", app.cfg["pc_code"], app.cfg["key"]): assert secret not in text
d = json.loads(text); f = d["frames"][-1]; assert f["direct"] and set(f["raw"]) == {"hip", "left_foot", "right_foot"} and "hip" in f["sent"] and f["head"] and d["calibration"] and len(d["frames"]) > 200, f
print("diagnosis file:", len(text) // 1024, "KB"); print("TURNING OK")
