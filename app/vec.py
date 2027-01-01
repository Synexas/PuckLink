"""The small bit of 3D maths PuckLink needs. It runs thousands of times a second, so it is written out
longhand: that is about twice as fast as loops."""
import math


class Vec:
    __slots__ = ("v",)

    def __init__(self, x, y, z):
        self.v = [float(x), float(y), float(z)]

    def __getitem__(self, i):
        return self.v[i]

    def __setitem__(self, i, value):
        self.v[i] = float(value)

    def __iter__(self):
        return iter(self.v)

    def __len__(self):
        return 3

    def __add__(self, o):
        a, b, c = self.v
        x, y, z = o
        return Vec(a + x, b + y, c + z)

    def __sub__(self, o):
        a, b, c = self.v
        x, y, z = o
        return Vec(a - x, b - y, c - z)

    def __repr__(self):
        return f"Vec{tuple(self.v)}"

    def dot(self, o):
        a, b, c = self.v
        x, y, z = o
        return a * x + b * y + c * z

    def length(self):
        return math.sqrt(self.dot(self))


class Mat:
    """3x3 matrix, by rows."""
    __slots__ = ("r",)

    def __init__(self, rows):
        self.r = [[float(x) for x in row] for row in rows]

    def __getitem__(self, ij):
        return self.r[ij[0]][ij[1]]

    def __matmul__(self, o):
        (a, b, c), (d, e, f), (g, h, i) = self.r
        if type(o) is Mat:
            (p, q, r), (s, t, u), (v, w, x) = o.r
            m = Mat.__new__(Mat)
            m.r = [[a * p + b * s + c * v, a * q + b * t + c * w, a * r + b * u + c * x],
                   [d * p + e * s + f * v, d * q + e * t + f * w, d * r + e * u + f * x],
                   [g * p + h * s + i * v, g * q + h * t + i * w, g * r + h * u + i * x]]
            return m
        x, y, z = o
        return Vec(a * x + b * y + c * z, d * x + e * y + f * z, g * x + h * y + i * z)

    @property
    def T(self):
        m = Mat.__new__(Mat)
        m.r = [list(c) for c in zip(*self.r)]
        return m

    def cofactor(self):
        m = self.r
        return Mat([[m[(i + 1) % 3][(j + 1) % 3] * m[(i + 2) % 3][(j + 2) % 3]
                     - m[(i + 1) % 3][(j + 2) % 3] * m[(i + 2) % 3][(j + 1) % 3]
                     for j in range(3)] for i in range(3)])


def rot_y(deg):
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    return Mat([[c, 0, s], [0, 1, 0], [-s, 0, c]])


def mean(points):
    points = list(points)
    return Vec(*(sum(p[i] for p in points) / len(points) for i in range(3)))


def mean_rotation(rs):
    """The rotation closest to the average of some nearly equal rotations."""
    rs = list(rs)
    m = Mat([[sum(r[i, j] for r in rs) / len(rs) for j in range(3)] for i in range(3)])
    for _ in range(50):
        c = m.cofactor()
        det = sum(m[0, j] * c[0, j] for j in range(3))
        if det < 1e-3:
            return rs[-1]  # wildly different inputs have no meaningful average
        new = Mat([[(m[i, j] + c[i, j] / det) / 2 for j in range(3)] for i in range(3)])
        change = max(abs(new[i, j] - m[i, j]) for i in range(3) for j in range(3))
        m = new
        if change < 1e-13:
            break
    return m
