"""Works out body parts that have no tracker, from the headset, the hands and the tracked feet.

Elbows swing with the angle of the wrist and knees with the angle of the foot: roll your palm down and
the elbow flares out, turn your toes out and the knee follows. Nothing here needs to know how VRChat
defines a wrist's axes, because every angle is measured against the T-pose captured at calibration.
"""
import math

from drift import heading
from vec import Mat, Vec, rot_y

NECK, CHEST, HIP, ANKLE = 0.870, 0.720, 0.530, 0.039   # heights, as fractions of body height
SHOULDER, SHOULDER_DROP = 0.105, 0.052                 # out from the spine, down from the neck pivot
UPPER_ARM = 0.186
HIP_JOINT, THIGH = 0.050, 0.245
SHIN = HIP - THIGH - ANKLE
SPINE = NECK - HIP
UP, FORWARD = Vec(0, 1, 0), Vec(0, 0, 1)
TOP_SPEED = 7.0  # metres a second
ELBOW_HINT = Vec(0, -0.45, -0.9)


def scale(v, k):
    return Vec(v[0] * k, v[1] * k, v[2] * k)


def unit(v, otherwise=UP):
    n = v.length()
    return scale(v, 1 / n) if n > 1e-6 else otherwise


def cross(a, b):
    return Vec(a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def flat(v, axis):
    """v with its part along axis removed."""
    return v - scale(axis, v.dot(axis))


def basis(up, forward):
    """Rotation whose Y is `up` and whose Z is as near `forward` as possible."""
    y = unit(up)
    z = flat(forward, y)
    if z.length() < 1e-3:
        z = flat(FORWARD if abs(y[2]) < 0.9 else UP, y)
    z = unit(z)
    x = cross(y, z)
    return Mat([[x[i], y[i], z[i]] for i in range(3)])


def between(a, b, t):
    return Vec(*(p + (q - p) * t for p, q in zip(a, b)))


def bend(root, tip, first, second, pole):
    """Middle joint of a two-bone limb, bent towards `pole`."""
    line = tip - root
    axis = unit(line, Vec(0, -1, 0))
    d = max(abs(first - second) + 1e-3, min(line.length(), first + second - 1e-4))
    along = (first * first - second * second + d * d) / (2 * d)
    out = math.sqrt(max(0.0, first * first - along * along))
    # Near full stretch a centimetre of error would throw the joint out by eight, so ease it straight.
    out *= min(1.0, (1 - d / (first + second)) / 0.05)
    return root + scale(axis, along) + scale(pole, out)


def arm_frame(x, pole):
    z = unit(flat(scale(pole, -1), x), FORWARD)
    y = cross(z, x)
    return Mat([[x[i], y[i], z[i]] for i in range(3)])


class Smooth:
    """Eases towards new values over about `seconds`."""

    def __init__(self, seconds):
        self.seconds, self.v = seconds, None

    def __call__(self, new, dt):
        k = 1.0 if self.v is None else 1 - math.exp(-max(dt, 0) / self.seconds)
        self.v = Vec(*new) if self.v is None else between(self.v, new, k)
        return self.v


class Body:
    """`rest_wrists`: side -> wrist rotation at the T-pose, palms down."""

    def __init__(self, height, rest_wrists):
        self.h = height
        self.rest = dict(rest_wrists)
        self.facing = Smooth(0.12)
        self.hips = Smooth(0.05)
        self.poles = {}
        self.joints = {}

    def steady(self, name, joint, dt):
        """Elbows and knees top out around a fast punch or kick, even if a hand brushes the shoulder."""
        old = self.joints.get(name)
        if old is not None and dt < 0.2:
            move = joint - old
            most = TOP_SPEED * max(dt, 0)
            if move.length() > most:
                joint = old + scale(unit(move), most)
        self.joints[name] = joint
        return joint

    def pole(self, name, hint, usual, axis, dt):
        """Bend direction: mostly `hint`, a little `usual`, square to the limb and free of flips."""
        want = flat(scale(unit(hint), 0.8) + scale(unit(usual), 0.2), axis)
        size = want.length()
        old = self.poles.get(name)
        if size < 0.05:
            want = old or flat(usual, axis)
        want = unit(want, FORWARD)
        if old is not None:
            # A hint nearly in line with the limb says little, so let it move the joint less.
            k = (1 - math.exp(-max(dt, 0) / 0.06)) * min(1.0, max(size, 0.05) / 0.4)
            want = unit(flat(between(old, want, k), axis), want)
        self.poles[name] = want
        return want

    def solve(self, neck, head, known, wrists, wants, dt):
        """neck: position of the neck's pivot. head: its rotation. known: role -> (position, rotation)
        from real trackers. wrists: side -> (position, rotation). wants: roles to estimate.
        -> role -> (position, rotation), for wanted roles without a tracker."""
        out = {}
        feet = [known[k] for k in ("left_foot", "right_foot") if k in known]
        facing = self._facing(head, known, feet, wrists, neck, dt)
        ahead = Vec(facing[0], 0, facing[2])
        hip = known.get("hip")
        if not hip and feet:
            hip = self._hip(neck, ahead, feet, dt)
            if "hip" in wants:
                out["hip"] = hip
        if hip:
            spine = unit(neck - hip[0])
            torso = basis(spine, ahead)
        else:
            torso = basis(UP, ahead)
        chest = known.get("chest")
        if not chest and hip:
            chest = (between(hip[0], neck, (CHEST - HIP) / SPINE), torso)
            if "chest" in wants:
                out["chest"] = chest
        if chest:
            torso = chest[1]
        for side, s in (("left", -1), ("right", 1)):
            name = side + "_elbow"
            if name in wants and name not in known and side in wrists and side in self.rest:
                out[name] = self._elbow(name, s, neck, torso, *wrists[side], self.rest[side], dt)
            name = side + "_knee"
            if name in wants and name not in known and hip and side + "_foot" in known:
                out[name] = self._knee(name, s, hip, *known[side + "_foot"], dt)
        return out

    def _facing(self, head, known, feet, wrists, neck, dt):
        """Which way the body faces, as a level direction."""
        real = [known[k][1] for k in ("hip", "chest") if k in known]
        votes = Vec(0, 0, 0)

        def vote(yaw, weight):
            nonlocal votes
            if yaw is not None:
                votes += rot_y(yaw) @ Vec(0, 0, weight)
        for r in real:
            vote(heading(r), 1.0)
        if not real:
            for _, r in feet:
                vote(heading(r), 0.35)
            vote(heading(head), 0.3)
            if len(wrists) == 2:  # hands apart give a shoulder line; hands together say nothing
                line = wrists["right"][0] - wrists["left"][0]
                line[1] = 0
                if line.length() > 0.25 * self.h:
                    vote(math.degrees(math.atan2(-line[2], line[0])), 0.25)
        if votes.length() < 0.05:
            return self.facing.v or FORWARD
        return unit(self.facing(unit(votes), dt), FORWARD)

    def _hip(self, neck, ahead, feet, dt):
        h = self.h
        # A lifted foot doesn't hold you up, so the lower one counts for more.
        low = min(p[1] for p, _ in feet)
        weights = [math.exp(-(p[1] - low) / (0.05 * h)) for p, _ in feet]
        total = sum(weights)
        base = Vec(*(sum(w * p[i] for w, (p, _) in zip(weights, feet)) / total for i in range(3)))
        reach = base - neck
        reach[1] = 0
        crouch = max(0.0, min(1.0, (NECK * h - (neck[1] - base[1] + ANKLE * h)) / (0.30 * h)))
        front = reach.dot(ahead)
        # Neck ahead of the feet: bending over, so the hips stay above the feet. Feet ahead of the
        # neck and low: sitting, so the hips are under the neck.
        follow = 0.6 if front < 0 else 0.6 - 0.5 * crouch
        side = scale(reach, follow) + scale(ahead, -0.06 * h * crouch)
        limit, length = 0.97 * SPINE * h, side.length()
        if length > limit:
            side = scale(side, limit / length)
        drop = math.sqrt(max(0.0, (SPINE * h) ** 2 - side.dot(side)))
        pos = neck + side - Vec(0, drop, 0)
        # Leaning well past the toes is bending over, not squatting: straight legs, hips pushed back.
        lean = max(0.0, min(1.0, (-front / h - 0.14) / 0.12)) * crouch
        if lean:
            over = bend(base, neck, (THIGH + SHIN) * h, SPINE * h,
                        unit(flat(scale(ahead, -1), unit(neck - base)), UP))
            pos = between(pos, over, lean * lean * (3 - 2 * lean))
        # Legs only stretch so far, and hips don't go through the floor.
        leg = pos - base
        most = (THIGH + SHIN) * h * 1.02
        if leg.length() > most:
            pos = base + scale(leg, most / leg.length())
        pos[1] = max(pos[1], low - ANKLE * h + 0.07 * h)
        pos = self.hips(pos, dt)
        # The pelvis tips about half as much as the spine does.
        return pos, basis(unit(neck - pos) + UP, ahead)

    def _elbow(self, name, s, neck, torso, wrist, turn, rest, dt):
        h = self.h
        shoulder = neck + torso @ Vec(s * SHOULDER * h, -SHOULDER_DROP * h, 0)
        # The forearm's length comes from the real hand position, which depends on grip and arm length.
        line = wrist - shoulder
        fore = max(0.14 * h, min(0.20 * h, line.length() - UPPER_ARM * h))
        axis = unit(line, Vec(s, 0, 0))
        # In a T-pose with palms down, elbows point back and a little down. That arrow rides on the hand.
        hint = turn @ rest.T @ ELBOW_HINT
        usual = torso @ Vec(0.35 * s, -0.8, -0.5)
        joint = self.steady(name, bend(shoulder, wrist, UPPER_ARM * h, fore,
                                       self.pole(name, hint, usual, axis, dt)), dt)
        arm = unit(joint - shoulder, axis)
        # Measured from the T-pose, so the rotation there is zero, like a real tracker's.
        now = arm_frame(scale(arm, s), self.poles[name])
        then = arm_frame(Vec(1, 0, 0), flat(scale(unit(ELBOW_HINT), 0.8)
                                            + scale(unit(Vec(0.35 * s, -0.8, -0.5)), 0.2), Vec(1, 0, 0)))
        return joint, now @ then.T

    def _knee(self, name, s, hip, ankle, foot, dt):
        h = self.h
        root = hip[0] + hip[1] @ Vec(s * HIP_JOINT * h, -0.01 * h, 0)
        axis = unit(ankle - root, Vec(0, -1, 0))
        # Toes lead the knee. With the toes pointing down, as in kneeling, the top of the foot does.
        hint = foot @ Vec(0, 0.7, 1)
        usual = hip[1] @ FORWARD
        joint = self.steady(name, bend(root, ankle, THIGH * h, SHIN * h,
                                       self.pole(name, hint, usual, axis, dt)), dt)
        return joint, basis(root - ankle, self.poles[name])


