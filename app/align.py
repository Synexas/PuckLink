"""Finds which way tracker space is turned compared with headset space, from ordinary walking about.

The headset and a body tracker are carried by the same person, so they trace the same path. Turning one
path until it sits on the other gives the direction between the two spaces. That needs no special pose,
no careful step, and doesn't care where the person is looking.
"""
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
            self.turn, self.error = turn, error

    def forward(self, head):
        """The way this headset pose faces, as a direction in tracker space. None until it is known."""
        yaw = heading(head[1])
        if self.turn is None or yaw is None:
            return None
        return rot_y(yaw - self.turn) @ Vec(0, 0, 1)
