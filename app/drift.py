"""Slow drift correction.

The trackers live in the base stations' space and the headset in its own. The two are lined up at
calibration, then creep apart. VRChat can tell us where the headset is, so this compares the neck
(from the headset) with where the trackers say the neck should be, over the last couple of minutes,
and eases the trackers back. All positions here are in the calibrated body space: metres, facing +Z.
"""
import math
from collections import deque

from vec import Mat, Vec, rot_y

LEARN = 60          # samples used to learn how this person normally stands (about 30 s)
KEEP = 300          # samples remembered (about 2.5 minutes of standing and walking)
EVERY = 0.5         # seconds between samples
MAX_SHIFT, MAX_TURN = 0.40, 20.0   # bigger than this isn't slow drift
SPEED, TURN_SPEED = 0.01, 0.5      # how fast a correction may move: 1 cm/s, half a degree/s
SUDDEN = 0.18                      # a sample this far from the current answer is a jump or a lean
EYES = 0.936                       # eye height, as a fraction of body height
NECK_HEIGHT = 0.870                # of body height
NECK = Vec(0, -0.075, -0.085)      # from between the eyes to the pivot of the neck


def unity_matrix(x, y, z):
    """Unity Euler degrees (applied Z, then X, then Y) -> rotation matrix."""
    a, b = math.radians(x), math.radians(z)
    cx, sx, cz, sz = math.cos(a), math.sin(a), math.cos(b), math.sin(b)
    return rot_y(y) @ Mat([[1, 0, 0], [0, cx, -sx], [0, sx, cx]]) @ Mat([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]])


def heading(r):
    """Which way a rotation faces, in degrees, or None if it points nearly straight up or down."""
    f = r @ Vec(0, 0, 1)
    return math.degrees(math.atan2(f[0], f[2])) if math.hypot(f[0], f[2]) > 0.5 else None


def fit(pairs, turn=None):
    """Best turn (degrees) and shift that carry each tracker point onto its headset point.
    Pass `turn` to keep a known turn and only solve for the shift."""
    n = len(pairs)
    mx, mz = sum(m[0] for m, _ in pairs) / n, sum(m[1] for m, _ in pairs) / n
    qx, qz = sum(q[0] for _, q in pairs) / n, sum(q[1] for _, q in pairs) / n
    if turn is None:
        s = c = 0.0
        for m, q in pairs:
            ax, az, bx, bz = m[0] - mx, m[1] - mz, q[0] - qx, q[1] - qz
            c += ax * bx + az * bz
            s += az * bx - ax * bz
        turn = math.degrees(math.atan2(s, c))
    p = rot_y(turn) @ Vec(mx, 0, mz)
    return turn, qx - p[0], qz - p[2]


class Drift:
    def __init__(self, head, height):
        """`head` is the headset's (position, rotation) at the moment of calibration."""
        self.height = height
        yaw = heading(head[1])
        if yaw is None:
            raise ValueError("Look straight ahead while you calibrate.")
        self.back = rot_y(-yaw)
        self.start = self._neck(head)
        self.eyes = head[0][1]
        self.samples = deque(maxlen=KEEP)
        self.learned = []
        self.stance = None
        self.turn, self.x, self.z = 0.0, 0.0, 0.0
        self.goal = (0.0, 0.0, 0.0)
        self.next = 0
        self.last = None
        self.lost = False
        self.strange = 0

    def restart(self):
        """Forget what was measured, after the trackers themselves have been turned to a better direction."""
        self.samples.clear()
        self.learned, self.stance, self.last = [], None, None
        self.turn = self.x = self.z = 0.0
        self.goal = (0.0, 0.0, 0.0)
        self.strange = 0

    @staticmethod
    def _neck(head):
        return head[0] + head[1] @ NECK

    def local(self, head):
        """Headset's neck in calibrated body space."""
        return self.back @ (self._neck(head) - self.start)

    def body(self, out):
        """Where the trackers put the neck, and which way the body faces. None unless upright."""
        part = next((k for k in ("chest", "hip") if k in out), None)
        if part is None:
            return self._feet(out)
        pos, rot = out[part]
        up, yaw = rot @ Vec(0, 1, 0), heading(rot)
        if yaw is None or up[1] < 0.966:  # leaning more than 15 degrees
            return None
        return pos[0], pos[2], yaw

    @staticmethod
    def _feet(out):
        """With only feet to go on, trust them while both are planted side by side."""
        if "left_foot" not in out or "right_foot" not in out:
            return None
        (a, ra), (b, rb) = out["left_foot"], out["right_foot"]
        ya, yb = heading(ra), heading(rb)
        if ya is None or yb is None or abs(a[1] - b[1]) > 0.06 or math.hypot(a[0] - b[0], a[2] - b[2]) > 0.45:
            return None
        return (a[0] + b[0]) / 2, (a[2] + b[2]) / 2, ya + ((yb - ya + 180) % 360 - 180) / 2

    def place(self, pose):
        """A (position, rotation) from VRChat, moved into calibrated body space."""
        p = self.back @ (pose[0] - self.start)
        return p + Vec(0, NECK_HEIGHT * self.height, 0), self.back @ pose[1]

    def out(self, p, r):
        """Calibrated body space -> the headset's own space, which VRChat shares with its trackers."""
        q = self.back.T @ p
        return Vec(q[0] + self.start[0], p[1] + self.eyes - EYES * self.height, q[2] + self.start[2]), self.back.T @ r

    def neck(self, head):
        return self.local(head) + Vec(0, NECK_HEIGHT * self.height, 0)

    def update(self, now, head, out, dt):
        """out: role -> (position, rotation) before drift correction. Call every frame."""
        self._ease(dt)
        if self.lost or now < self.next:
            return
        self.next = now + EVERY
        body, neck = self.body(out), self.local(head)
        standing = head[0][1] > self.eyes - 0.06 * self.height
        if body is None or not standing:
            self.last = None
            return
        m = (body[0], body[1])
        gap = (neck[0] - m[0], neck[2] - m[1])
        last, self.last = self.last, gap
        if last is None or math.dist(gap, last) > 0.08:
            return  # mid-lean, mid-step, or the headset jumped
        if math.hypot(*gap) > 1.0:
            self.lost = True  # recentred, or moved without the trackers: not something to creep towards
            return
        back = rot_y(-body[2]) @ Vec(gap[0], 0, gap[1])
        if self.stance is None:
            # Nothing has drifted yet, so this is just how they stand, relative to their own body.
            self.learned.append((back[0], back[2]))
            if len(self.learned) >= LEARN:
                xs, zs = sorted(a for a, _ in self.learned), sorted(b for _, b in self.learned)
                self.stance = (xs[len(xs) // 2], zs[len(zs) // 2])
            return
        s = rot_y(body[2]) @ Vec(self.stance[0], 0, self.stance[1])
        m = (m[0] + s[0], m[1] + s[2])
        p = rot_y(self.goal[0]) @ Vec(m[0], 0, m[1])
        if math.hypot(p[0] + self.goal[1] - neck[0], p[2] + self.goal[2] - neck[2]) > SUDDEN:
            self.strange += 1
            self.lost = self.strange >= 30  # it stayed away for 15 s: a jump, not slow drift
            return
        self.strange = 0
        self.samples.append((m, (neck[0], neck[2])))
        if len(self.samples) >= 20:
            self._solve()

    def _solve(self):
        pairs = list(self.samples)
        # Turning can only be measured from walking about. Standing on one spot says nothing about it.
        n = len(pairs)
        cx, cz = sum(m[0] for m, _ in pairs) / n, sum(m[1] for m, _ in pairs) / n
        spread = math.sqrt(sum((m[0] - cx) ** 2 + (m[1] - cz) ** 2 for m, _ in pairs) / n)
        keep_turn = None if spread > 0.25 and n >= 60 else self.goal[0]
        turn, x, z = fit(pairs, keep_turn)

        def miss(pair):
            p = rot_y(turn) @ Vec(pair[0][0], 0, pair[0][1])
            return math.hypot(p[0] + x - pair[1][0], p[2] + z - pair[1][1])
        typical = sorted(map(miss, pairs))[n // 2]
        good = [p for p in pairs if miss(p) <= max(0.03, 2.5 * typical)]
        turn, x, z = fit(good, keep_turn)
        if abs(turn) > MAX_TURN or math.hypot(x, z) > MAX_SHIFT + abs(math.radians(turn)) * math.hypot(cx, cz):
            self.lost = True
        else:
            self.goal = (turn, x, z)

    def _ease(self, dt):
        dt = min(dt, 0.1)
        step = TURN_SPEED * dt
        # The turn swings things around the calibration spot, so move both by the same share.
        d = (self.goal[0] - self.turn, self.goal[1] - self.x, self.goal[2] - self.z)
        need = max(abs(d[0]) / step if step else 0, math.hypot(d[1], d[2]) / (SPEED * dt) if dt else 0)
        share = 1.0 if need <= 1 else 1 / need
        self.turn += d[0] * share
        self.x += d[1] * share
        self.z += d[2] * share

    def apply(self, pos, rot):
        r = rot_y(self.turn)
        return r @ pos + Vec(self.x, 0, self.z), r @ rot

    def describe(self):
        if self.lost:
            return "Paused: the headset moved on its own, maybe a recentre. Calibrate again."
        if self.stance is None:
            return f"Learning how you stand: {100 * len(self.learned) // LEARN}%. Just play normally."
        return f"On. Correcting {math.hypot(self.x, self.z) * 100:.0f} cm and {abs(self.turn):.1f}°."
