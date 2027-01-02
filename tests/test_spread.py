"""Pencil T-pose: VRChat sees the feet apart until 3 s after the long beep, then where they really are."""
import os, sys, tempfile
from pathlib import Path
os.environ["PUCKLINK_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import pucklink as P
from drift import unity_matrix
from vec import Vec, rot_y
clock, beeps = [1000.0], []
P.time.monotonic = lambda: clock[0]; P.beep = lambda f, ms: beeps.append((clock[0], f))
def go(pose, turned=0, snap=True):
    beeps.clear()
    app = P.App(True, Path(tempfile.mkdtemp()) / "c.json"); app.cfg.update(device="laptop", countdown=3, pose=pose, snap=snap)
    w = .052 if pose == "pencil" else .14
    tr = {"hip": (0, .95, .1), "left_foot": (-w, .1, .08), "right_foot": (w, .1, .08), "left_knee": (-w, .5, .06), "right_knee": (w, .5, .06)}
    A, a, S = rot_y(200), Vec(1, -2, 3), {"y": 0}
    app.source.poll = lambda: ("x", {k: (A @ rot_y(S["y"]) @ Vec(*v) + a, A @ rot_y(S["y"]) @ unity_matrix(20, 50, 30)) for k, v in tr.items()}, {k: k for k in tr})
    got, log = {}, []
    app.send = lambda ad, v: got.__setitem__(ad, Vec(*v))
    app.start_calibration()
    while clock[0] < 1e9:
        clock[0] += 1 / 72; app.step(clock[0])
        if app.calibrated_at:
            at = clock[0] - app.calibrated_at; S["y"] = turned
            gap = lambda l, r: (got[f"/tracking/trackers/{r}/position"] - got[f"/tracking/trackers/{l}/position"]).length()
            log.append((at, gap(3, 4), gap(5, 6), got["/tracking/trackers/1/position"]))
            if at > 8: break
    long = next(t for t, f in beeps if f == 1300) - app.calibrated_at; low = [t - app.calibrated_at - long for t, f in beeps if f == 500]
    return log, long, low, app
for turned, snap in ((0, True), (40, True), (0, False)):
    log, long, low, app = go("pencil", turned, snap); h = app.cfg["height"]
    held = [x for x in log if .1 < x[0] < long + 3]; after = [x for x in log if x[0] > long + 3.4]
    print(f"turned {turned}, snap {snap}: feet {100*held[0][1]:.1f} cm apart until {max(x[0] for x in held)-long:.1f} s after the long beep, then {100*after[0][1]:.1f} | low beep at {low}")
    assert all(abs(x[i] - .12 * h) < .002 for x in held for i in (1, 2)) and all(abs(x[i] - .104) < .002 for x in after for i in (1, 2)) and len(low) == 1
    assert max((x[3] - log[-1][3]).length() for x in log[9:]) < .001, "hip moved"
log, _, low, _ = go("tpose"); assert all(abs(x[1] - .28) < .002 for x in log) and not low
print("SPREAD OK")
