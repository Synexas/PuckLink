"""Estimated joints on poses with known answers, then continuity and junk input."""
import math, random, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
from ik import Body, UP
from drift import unity_matrix, heading
from vec import Mat, Vec, rot_y
H = 1.7; I = Mat([[1,0,0],[0,1,0],[0,0,1]]); ALL = {"hip","chest","left_elbow","right_elbow","left_knee","right_knee"}
T = {"left": (Vec(-.74, 1.39, 0), I), "right": (Vec(.74, 1.39, 0), I)}
def stand(dx=.1): return {"left_foot": (Vec(-dx, .066, 0), I), "right_foot": (Vec(dx, .066, 0), I)}
def solve(neck, feet, wrists=T, head=I, wants=ALL, known={}):
    b = Body(H, {"left": I, "right": I}); o = None
    for _ in range(200): o = b.solve(neck, head, {**feet, **known}, wrists, wants, 1/72)
    return o
def near(p, q, tol, what):
    d = (p - Vec(*q)).length(); print(f"{what}: {d*100:.1f} cm off"); assert d < tol, (what, p, q)
def ok(o):
    for k, (p, r) in o.items():
        assert all(map(math.isfinite, p)), k
        for i in range(3):
            for j in range(3): assert abs((r @ r.T)[i, j] - (i == j)) < 1e-6, (k, r.r)
N = Vec(0, .87*H, 0)
o = solve(N, stand()); ok(o); assert set(o) == ALL
near(o["hip"][0], (0, .53*H, 0), .02, "T-pose hip"); near(o["chest"][0], (0, .72*H, 0), .02, "T-pose chest")
near(o["right_elbow"][0], (.29*H, .818*H, 0), .03, "T-pose elbow"); near(o["left_knee"][0], (-.09, .285*H, .0), .05, "T-pose knee")
for k in o: assert max(abs((o[k][1])[i, j] - (i == j)) for i in range(3) for j in range(3)) < .2, (k, o[k][1].r)
# wrist angle drives the elbow: right hand held out in front at shoulder height, 45 cm away
front = rot_y(-90)  # arm swung from the side to the front, palm still down
def roll(r, deg): return unity_matrix(0, 0, deg) @ r
hand = Vec(.18, 1.35, .42)
flare = solve(N, stand(), {**T, "right": (hand, front)})["right_elbow"][0]
tuck = solve(N, stand(), {**T, "right": (hand, roll(front, 90))})["right_elbow"][0]
if tuck[1] > hand[1]: tuck = solve(N, stand(), {**T, "right": (hand, roll(front, -90))})["right_elbow"][0]
print("palm down elbow:", flare, "\npalm in elbow:  ", tuck)
assert flare[0] > .3 and tuck[1] < flare[1] - .05 and tuck[0] < flare[0] - .08
# mirrored on the left
fl = solve(N, stand(), {**T, "left": (Vec(-hand[0], hand[1], hand[2]), rot_y(90))})["left_elbow"][0]
assert abs(fl[0] + flare[0]) < .01 and abs(fl[1] - flare[1]) < .01
# arms hanging: elbows behind the line, not in front
hang = solve(N, stand(), {**T, "right": (Vec(.22, .88, .05), unity_matrix(0, 0, -90))})["right_elbow"][0]; print("hanging elbow:", hang); assert hang[2] < .05 and 1.0 < hang[1] < 1.2
# foot angle drives the knee, in a squat
sq = Vec(0, 1.0, .12)
def knees(a): return solve(sq, {"left_foot": (Vec(-.12, .066, 0), rot_y(-a)), "right_foot": (Vec(.12, .066, 0), rot_y(a))})
a, b = knees(0), knees(45); ok(a)
print("squat hip:", a["hip"][0], "knee straight:", a["right_knee"][0], "toes out:", b["right_knee"][0])
assert a["right_knee"][0][2] > .15 and b["right_knee"][0][0] > a["right_knee"][0][0] + .08 and a["hip"][0][2] < .05
# sitting on a chair
s = solve(Vec(0, 1.0, 0), {"left_foot": (Vec(-.1, .066, .42), I), "right_foot": (Vec(.1, .066, .42), I)})
print("sitting hip:", s["hip"][0], "knee:", s["right_knee"][0]); near(s["hip"][0], (0, .43, -.05), .10, "sitting hip"); assert s["right_knee"][0][2] > .25
# bending over to touch the floor
f = solve(Vec(0, .75, .5), stand(), head=unity_matrix(80, 0, 0)); print("bent over hip:", f["hip"][0]); assert f["hip"][0][1] > .75 and f["hip"][0][2] < .15
# one leg up for a kick doesn't drag the hips along
k = solve(N, {**stand(), "right_foot": (Vec(.1, .8, .7), unity_matrix(-60, 0, 0))}); near(k["hip"][0], (0, .9, 0), .12, "kicking hip")
# real trackers are never replaced, and looking around doesn't spin the hips
o = solve(N, stand(), known={"hip": (Vec(.03, .95, 0), I), "left_elbow": (Vec(-.5, 1.39, 0), I)}); assert "hip" not in o and "left_elbow" not in o and "right_elbow" in o
o = solve(N, stand(), head=rot_y(70)); print("looking 70 deg sideways turns the hips %.0f deg" % heading(o["hip"][1])); assert abs(heading(o["hip"][1])) < 30
assert set(solve(N, stand(), {}, wants={"hip", "left_elbow"})) == {"hip"}
# nothing jumps while moving, whatever the pose
rnd = random.Random(3); b = Body(H, {"left": I, "right": I}); hz = 72; old = None; worst = {}
def wander(seed, lo, hi, sp): return lambda t: lo + (hi - lo) * (.5 + .5 * math.sin(t * sp + seed))
q = [wander(rnd.uniform(0, 6), *r) for r in [(-.3,.3,.7),(.7,1.48,.5),(-.3,.4,.6),(-40,40,.9),(-.25,-.05,.8),(.05,.25,.9),(.066,.5,1.3),(-.2,.5,1.1),(-50,20,1.2),(-.7,-.1,1.3),(.5,1.9,1.1),(-.3,.6,1.2),(-120,120,1.4),(-80,80,.9)]]
for i in range(hz * 240):
    t = i / hz; v = [f(t) for f in q]
    feet = {"left_foot": (Vec(v[4], .066, 0), rot_y(v[3] / 2)), "right_foot": (Vec(v[5], v[6], v[7]), unity_matrix(v[8], v[3] / 2, 0))}
    w = {"left": (Vec(v[9], v[10], v[11]), unity_matrix(v[13], v[12], 0)), "right": (Vec(-v[9], v[10], v[11]), unity_matrix(v[13], -v[12], v[12]))}
    o = b.solve(Vec(v[0], v[1], v[2]), unity_matrix(0, v[3], 0), feet, w, ALL, 1 / hz); ok(o)
    if old:
        for k in o: worst[k] = max(worst.get(k, 0), (o[k][0] - old[k][0]).length() * hz)
    old = o
print("fastest joint speeds, m/s:", {k: round(x, 1) for k, x in worst.items()}); assert max(worst.values()) < 7.1
for _ in range(20000):
    z = lambda: Vec(*(rnd.choice([0, rnd.uniform(-3, 3)]) for _ in range(3))); r = lambda: unity_matrix(*(rnd.choice([0, 90, -90, 180, rnd.uniform(-180, 180)]) for _ in range(3)))
    ok(b.solve(z(), r(), {"left_foot": (z(), r()), "right_foot": (z(), r())}, {"left": (z(), r()), "right": (z(), r())}, ALL, rnd.choice([0, .01, 1])))
print("IK OK")
