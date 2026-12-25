"""Less work per frame for computers without a graphics card, such as a cloud machine.

A software renderer pays for every triangle, however small. Two things make a frame several times faster and look the
same: from far away the countries have simpler outlines, and triangles that the camera cannot see are left out.
With a graphics card none of this is used.
"""
import functools
import math

import numpy as np

from .gl import Mesh

OUTSIDE = 1.02             # how far beyond the edge of the picture a point still counts as visible
# file and precision of its outlines in Earth radii; a file is used when that is less than half a pixel
FILES = (("world3d_wide", 13 / 6371), ("world3d_far", 3.9 / 6371), ("world3d", 0))
PIXEL = 0.5


class Level:
    """The countries with outlines of one precision, and the choice of what the camera can see."""

    def __init__(self, c):
        self.c = c
        self.tops = Mesh([c.dir, c.flat, c.uv, c.owner], c.tri)
        a, b, m = c.wall_a, c.wall_b, len(c.wall_a)
        corner = np.stack([a, b, b, a], 1).ravel()
        level = np.tile([0.0, 0.0, 1.0, 1.0], m)[:, None]
        self.quads = (4 * np.arange(m)[:, None] + [[0, 1, 2, 0, 2, 3]]).astype(np.uint32)
        self.walls = Mesh([np.c_[c.dir[corner], level], np.c_[np.repeat(c.wall_n, 4, 0), c.owner[corner]],
                           c.flat[corner]], self.quads)
        p, q = np.repeat(c.line_a, 4), np.repeat(c.line_b, 4)
        self.strips = (4 * np.arange(len(c.line_a))[:, None] + [[0, 1, 2, 2, 1, 3]]).astype(np.uint32)
        self.lines = Mesh([c.dir[p], c.dir[q], c.flat[p], c.flat[q], c.owner[p]], self.strips)
        # the direction of every wall on the flat map, for the test whether it faces the camera
        d, e = c.dir[a], c.flat[b] - c.flat[a]
        east = np.stack([-d[:, 1], d[:, 0], np.zeros(m)], 1)
        side = np.stack([(c.wall_n * east).sum(1), (c.wall_n * np.cross(d, east)).sum(1)], 1)
        self.flat_n = np.stack([e[:, 1], -e[:, 0]], 1)
        self.flat_n *= np.where((self.flat_n * side).sum(1) < 0, -1.0, 1.0)[:, None]

    def codes(self, VP, height, globe, eye):
        """Per point: on which sides it lies outside the picture (bits), and 32 for what is behind the globe."""
        q = np.c_[self.c.dir * (1 + height[:, None]) if globe else np.c_[self.c.flat, height], np.ones(len(height))] @ VP.T
        w = q[:, 3] * OUTSIDE
        out = (q[:, 0] < -w) * 1 + (q[:, 0] > w) * 2 + (q[:, 1] < -w) * 4 + (q[:, 1] > w) * 8 + (q[:, 2] > w) * 16
        if globe:
            far = np.linalg.norm(eye)
            limit = math.acos(min(1 / far, 1.0)) + np.arccos(1 / (1 + height)) + 0.01
            out = out + (self.c.dir @ (eye / far) < np.cos(np.minimum(limit, math.pi))) * 32
        return out

    def select(self, VP, world, low, globe, eye, light=None):
        """Keep the triangles that can be seen from eye (or from the light, for the shadows)."""
        c = self.c
        h = np.where(c.owner % 1 > 0.1, np.minimum(world.height, low)[c.country], world.height[c.country])
        gone = np.where(world.alpha < 0.01, 64, 0)[c.country]
        top, ground = self.codes(VP, h, globe, eye) | gone, self.codes(VP, np.zeros(len(h)), globe, eye) | gone
        t, a, b = c.tri, c.wall_a, c.wall_b
        self.tops.reindex(t[(top[t[:, 0]] & top[t[:, 1]] & top[t[:, 2]]) == 0])
        if light is not None:
            facing = self.flat_n @ light[:2]
        elif globe:
            facing = c.wall_n @ eye
        else:
            facing = ((eye[:2] - c.flat[a]) * self.flat_n).sum(1)
        self.walls.reindex(self.quads[(facing > 0) & ((top[a] & top[b] & ground[a] & ground[b]) == 0)])
        if light is None:
            self.lines.reindex(self.strips[(top[c.line_a] & top[c.line_b]) == 0])


@functools.lru_cache(maxsize=None)
def level(file):
    from .world3d import Countries
    return Level(Countries(file))


def pick(view, h):
    """The level of detail for a view that is h pixels high: outlines less than half a pixel off at the nearest place."""
    near = np.linalg.norm(view.eye) - 1 if view.globe else view.eye[2]
    pixel = near * 2 * view.tan / h
    return level(next(file for file, off in FILES if off <= PIXEL * pixel))
