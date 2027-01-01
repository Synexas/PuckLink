"""The small bit of 3D maths PuckLink needs."""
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
        return Vec(*(a + b for a, b in zip(self.v, o)))

    def __sub__(self, o):
        return Vec(*(a - b for a, b in zip(self.v, o)))

    def __repr__(self):
        return f"Vec{tuple(self.v)}"

    def dot(self, o):
        return sum(a * b for a, b in zip(self.v, o))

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
        a = self.r
        if isinstance(o, Mat):
            b = o.r
            return Mat([[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)])
        return Vec(*(sum(a[i][k] * o[k] for k in range(3)) for i in range(3)))

    @property
    def T(self):
        return Mat(zip(*self.r))

    def cofactor(self):
        m = self.r
        return Mat([[m[(i + 1) % 3][(j + 1) % 3] * m[(i + 2) % 3][(j + 2) % 3]
                     - m[(i + 1) % 3][(j + 2) % 3] * m[(i + 2) % 3][(j + 1) % 3]
                     for j in range(3)] for i in range(3)])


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
