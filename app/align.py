"""Finds how tracker space sits against headset space, from ordinary walking about.

The headset and a body tracker are carried by the same person, so they trace the same path. Turning one
path until it sits on the other gives the direction and the distance between the two spaces. That needs no special pose,
no careful step, and doesn't care where the person is looking.
"""
import cmath
import math
from collections import deque

from drift import NECK, fit, heading
from vec import Vec, mean, rot_y

MOVED = 0.08        # metres between samples, so standing still doesn't fill the memory
KEEP = 360          # samples, so about 30 metres of walking
SPREAD = 0.20       # metres: how far about they must have moved
SURE = 2.5          # degrees, as a typical error. It keeps improving after that


class Align:
    def __init__(self):
        self.clear()

    def clear(self):
        self.samples = deque(maxlen=KEEP)
        self.last = None
        self.trail = deque(maxlen=12)
        self.off, self.lag = Vec(0, 0, 0), 0.0   # last answers, to start the next search from
        self.shift = (0.0, 0.0)
        self.turn, self.error = None, None   # degrees from tracker space to headset space

    @staticmethod
    def _body(poses):
        """One point that travels with the body, and the rotation it turns with (None if it has none)."""
        for k in ("hip", "chest"):
            if k in poses:
                return k, poses[k][0], poses[k][1]
        if "left_foot" in poses and "right_foot" in poses:
            return "feet", mean((poses["left_foot"][0], poses["right_foot"][0])), None
        return None

    def add(self, now, head, poses):
        """head: the headset's (position, rotation). poses: role -> (position, rotation), straight from SteamVR."""
        body = self._body(poses)
        if body is None:
            return
        part, p, r = body
        q = head[0] + head[1] @ NECK
        self.trail.append((now, p))
        if self.last:
            was_part, was_p, was_q = self.last
            dp, dq = p - was_p, q - was_q
            dp[1] = dq[1] = 0
            a, b = dp.length(), dq.length()
            if part != was_part or abs(a - b) > 0.35:
                self.clear()  # a recentre or a swapped tracker: old samples no longer match
                self.trail.append((now, p))
            elif max(a, b) < MOVED:
                return
        self.last = part, p, q
        then, there = self.trail[0]
        speed = p - there if now - then > 0.02 else Vec(0, 0, 0)
        k = 1 / max(now - then, 0.02)
        self.samples.append((p, r, q, Vec(speed[0] * k, 0, speed[2] * k)))
        if len(self.samples) >= 25 and len(self.samples) % 5 == 0:
            self._solve()

    def _solve(self):
        everything = len(self.samples)
        s = list(self.samples)[::max(1, everything // 100)]  # an even spread is as good, and quick
        # The tracker isn't right under the neck: a belt sits out in front and swings round as they turn.
        # So also find where the neck is, as seen from the tracker. And the headset's position comes over
        # the network a little late, which matters while walking, so find that delay too.
        off, lag, n = self.off, self.lag, len(s)
        rise = sum(q[1] - p[1] for p, _, q, _ in s) / n
        for _ in range(25 if n < 50 else 5):  # later on it only has to follow small changes
            pts = [(p + r @ off if r else p) - Vec(v[0] * lag, 0, v[2] * lag) for p, r, _, v in s]
            pairs = [((m[0], m[2]), (q[0], q[2])) for m, (_, _, q, _) in zip(pts, s)]
            turn, x, z = fit(pairs)
            back = rot_y(-turn)
            want = [back @ (q - Vec(x, 0, z)) for _, _, q, _ in s]
            ahead = sum((m[0] - w[0]) * v[0] + (m[2] - w[2]) * v[2] for m, w, (*_, v) in zip(pts, want, s))
            lag = max(0.0, min(0.2, lag + ahead / max(1e-6, sum(v.dot(v) for *_, v in s))))
            if s[0][1] is None:
                continue
            new = mean(r.T @ (w + Vec(v[0] * lag, 0, v[2] * lag) - p - Vec(0, rise, 0))
                       for w, (p, r, _, v) in zip(want, s))
            step = (new - off).length()
            off = new
            if off.length() > 0.5:  # nobody's belt is that far out, so this isn't solvable yet
                off = Vec(0, 0, 0)
                break
            if step < 1e-4:
                break
        pts = [(p + r @ off if r else p) - Vec(v[0] * lag, 0, v[2] * lag) for p, r, _, v in s]
        self.off, self.lag = off, lag
        cx, cz = sum(m[0] for m in pts) / n, sum(m[2] for m in pts) / n
        spread = math.sqrt(sum((m[0] - cx) ** 2 + (m[2] - cz) ** 2 for m in pts) / n)

        def miss(m, q):
            a = rot_y(turn) @ m
            return math.hypot(a[0] + x - q[0], a[2] + z - q[2])
        rough = math.sqrt(sum(miss(m, q) ** 2 for m, (_, _, q, _) in zip(pts, s)) / n)
        # Neighbouring samples lean the same way, so only count one in eight (about 60 cm) as news.
        error = math.degrees(rough / max(spread, 1e-6) / math.sqrt(everything / 8))
        if spread > SPREAD and error < SURE:
            self.turn, self.error, self.shift = turn, error, (x, z)

    def forward(self, head):
        """The way this headset pose faces, as a direction in tracker space. None until it is known."""
        yaw = heading(head[1])
        if self.turn is None or yaw is None:
            return None
        return rot_y(yaw - self.turn) @ Vec(0, 0, 1)

    def under(self, head):
        """The spot under this headset pose's neck, as (x, z) in tracker space. None until it is known."""
        if self.turn is None:
            return None
        q = head[0] + head[1] @ NECK
        p = rot_y(-self.turn) @ Vec(q[0] - self.shift[0], 0, q[2] - self.shift[1])
        return p[0], p[2]


class Pivot:
    """Without a headset position: where the middle of the body is, seen from the hip tracker.

    Someone turning round on the spot swings the tracker round a circle. Its centre is them."""
    SECONDS = 12

    def __init__(self):
        self.clear()

    def clear(self):
        self.seen = deque()
        self.part = None
        self.middle, self.rough = None, 1.0
        self.next = 0

    def add(self, now, poses):
        part = next((k for k in ("hip", "chest") if k in poses), None)
        if part != self.part:
            self.clear()
            self.part = part
        if part is None or self.seen and now - self.seen[-1][0] < 0.08:
            return
        self.seen.append((now, *poses[part]))
        while now - self.seen[0][0] > self.SECONDS:
            self.seen.popleft()
        if now >= self.next and len(self.seen) > 25:
            self.next = now + 0.5
            self._solve()

    def _solve(self):
        s, first = list(self.seen), self.seen[0][2].T
        ways, n = [], len(s)
        for _, _, r in s:
            yaw = heading(r @ first)
            if yaw is None:
                return
            ways.append(cmath.exp(-1j * math.radians(yaw)))  # rot_y, acting on x + iz
        spots = [complex(p[0], p[2]) for _, p, _ in s]
        way, spot = sum(ways) / n, sum(spots) / n
        swing = sum(abs(w - way) ** 2 for w in ways)
        if swing / n < 0.5:  # they haven't turned far enough to tell
            return
        arm = -sum((w - way).conjugate() * (p - spot) for w, p in zip(ways, spots)) / swing
        rough = math.sqrt(sum(abs(p + w * arm - spot - way * arm) ** 2 for w, p in zip(ways, spots)) / n)
        if rough < 0.035 and abs(arm) < 0.35 and rough < self.rough * 1.5:
            self.rough = rough
            self.middle = s[0][2].T @ Vec(arm.real, 0, arm.imag)

    def under(self, poses):
        """The spot under the body, as (x, z) in tracker space. None until it is known."""
        if self.middle is None or self.part not in poses:
            return None
        p = poses[self.part][0] + poses[self.part][1] @ self.middle
        return p[0], p[2]


class Turns:
    """Where the middle of the body is, from standing on one spot facing forward, 90, 180 and 270 degrees."""

    def __init__(self, marks):
        """marks: four (poses, head) pairs, in that order. head is None without a headset position.
        Raises ValueError with a message for the person."""
        part = next((k for k in ("hip", "chest") if all(k in p for p, _ in marks)), None)
        if not part and not all({"left_foot", "right_foot"} <= set(p) for p, _ in marks):
            raise ValueError("A tracker was out of sight on one of the turns. Press that button again.")
        self.part = part
        self.first = [marks[0][0][k][1].T for k in self._keys()]
        at = [self._read(p) for p, _ in marks]
        turned = [-math.degrees(cmath.phase(w)) % 360 for _, w in at]
        for i, (want, got) in enumerate(zip((0, 90, 180, 270), turned)):
            # Turning left or right is equally fine, so 90 and 270 may be the other way round.
            if min(abs((got - w + 180) % 360 - 180) for w in (want, -want)) > 40:
                raise ValueError(f"The {want}° one doesn't look like a {want}° turn from facing forward. Press it again.")
        if abs((turned[1] - turned[3] + 180) % 360 - 180) < 90:
            raise ValueError("90° and 270° were the same direction. Keep turning the same way, then press one again.")
        n = len(at)
        way, spot = sum(w for _, w in at) / n, sum(p for p, _ in at) / n
        swing = sum(abs(w - way) ** 2 for _, w in at)
        self.arm = -sum((w - way).conjugate() * (p - spot) for p, w in at) / swing
        middles = [p + w * self.arm for p, w in at]
        centre = sum(middles) / n
        self.wander = max(abs(m - centre) for m in middles)   # how far they strayed from the spot
        if abs(self.arm) > 0.5:
            raise ValueError("You moved too far between turns. Stay on one spot and press all four again.")
        self.marks = marks

    def forward(self, poses):
        """The way the body faces in `poses`, as a direction in tracker space, or None without both feet.
        One look at two feet held together is easily 10 degrees out. They were put down afresh on every
        turn, so four looks are a good deal better than one."""
        keys = self._keys()
        if any(k not in poses for k in keys) or any(not {"left_foot", "right_foot"} <= set(p) for p, _ in self.marks):
            return None
        total = 0
        for p, _ in self.marks:
            d = p["right_foot"][0] - p["left_foot"][0]
            ahead = complex(-d[2], d[0])                     # square to the line between the feet
            total += ahead * self._read(p)[1].conjugate()    # turned back to how they stood at first
        if abs(total) < 0.12:
            return None
        total *= self._read(poses)[1]
        return Vec(total.real / abs(total), 0, total.imag / abs(total))

    def headset_turn(self):
        """A first answer for how headset space is turned against tracker space, before any walking."""
        total = 0
        for p, head in self.marks:
            ahead, yaw = self.forward(p), heading(head[1]) if head else None
            if ahead is None or yaw is None:
                return None
            total += cmath.exp(1j * math.radians(yaw - math.degrees(math.atan2(ahead[0], ahead[2]))))
        return math.degrees(cmath.phase(total))

    def _keys(self):
        return (self.part,) if self.part else ("left_foot", "right_foot")

    def _read(self, poses):
        """-> (position, turn since facing forward), as complex numbers on x + iz."""
        keys = self._keys()
        p = mean(poses[k][0] for k in keys)
        w = sum(cmath.exp(-1j * math.radians(heading(poses[k][1] @ r) or 0.0)) for k, r in zip(keys, self.first))
        return complex(p[0], p[2]), w / (abs(w) or 1)

    def under(self, poses):
        """The spot under the body, as (x, z) in tracker space, or None."""
        if any(k not in poses for k in self._keys()):
            return None
        p, w = self._read(poses)
        c = p + w * self.arm
        return c.real, c.imag

    def shift(self, turn):
        """With a headset position at every turn: the exact offset between the two spaces, as (x, z). Straying
        from the spot doesn't matter then, because the headset strayed too."""
        if any(h is None for _, h in self.marks):
            return None
        gap, ways = [], []
        for poses, head in self.marks:
            q = rot_y(-turn) @ (head[0] + head[1] @ NECK)
            p, w = self._read(poses)
            gap.append(complex(q[0], q[2]) - p)
            ways.append(w)
        way, mid = sum(ways) / 4, sum(gap) / 4
        arm = sum((w - way).conjugate() * (g - mid) for w, g in zip(ways, gap)) / sum(abs(w - way) ** 2 for w in ways)
        off = mid - way * arm
        s = rot_y(turn) @ Vec(off.real, 0, off.imag)
        return s[0], s[2]
