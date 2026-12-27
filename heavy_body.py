"""Data-heavy scenes, exec'd by heavy_gx.py (ManimGX) and heavy_ce.py (CE check). Each builds up for 4 s.
Lengths in the cell scenes are true to one scale: 10 um cells, a 50 um and a 670 um range (round test values)."""
import numpy as np
SECS = 4.0
g = np.random.default_rng(2)

def spots(n):
    p = g.normal(size=(n, 3)) * [2.2, 1.2, 0]; return np.clip(p, [-6.8, -3.8, 0], [6.8, 3.8, 0])

def tracks(n, k=8):
    """n scattered tracks of k steps, as (n, k + 1, 3)."""
    a = np.cumsum(g.normal(0, 0.35, (n, k)), 1) + 2 * np.pi * g.random((n, 1))
    s = 0.12 * np.stack([np.cos(a), np.sin(a), 0 * a], -1)
    return np.concatenate([np.zeros((n, 1, 3)), np.cumsum(s, 1)], 1) + spots(n)[:, None] * 0.8

def joined(paths, **kw):
    """Many polylines or curves held by one object."""
    m = VMobject(**kw)
    for p in paths: m.append_points(p)
    return m

def poly(p):
    return VMobject().set_points_as_corners(p).points

class Grow(Scene):
    """Shows the first part of `n` items, more each frame."""
    n = 0
    def grow(self, show):
        clock = [0.0]; m = show(1)
        def up(mob, dt):
            clock[0] += dt; mob.become(show(max(1, int(self.n * min(1, clock[0] / SECS)))))
        m.add_updater(up); self.add(m); self.wait(SECS)

class Blank(Scene):
    def construct(self):
        d = Dot(); d.add_updater(lambda m, dt: m.shift(RIGHT * dt)); self.add(d); self.wait(SECS)

class DotsCloud1k(Grow):
    n = 1000
    def construct(self):
        P = spots(self.n)
        self.grow(lambda k: PMobject(stroke_width=4, color=ORANGE).add_points(P[:k]))
class DotsCloud10k(DotsCloud1k): n = 10000
class DotsCloud50k(DotsCloud1k): n = 50000

class DotsObjects1k(Scene):
    n = 1000
    def construct(self):
        ds = VGroup(*[Dot(p, radius=0.02, color=ORANGE) for p in spots(self.n)])
        self.play(LaggedStart(*[FadeIn(d) for d in ds], lag_ratio=0.5), run_time=SECS)
class DotsObjects10k(DotsObjects1k): n = 10000

class TracksJoined1k(Grow):
    n = 1000
    def construct(self):
        T = [poly(p) for p in tracks(self.n)]
        self.grow(lambda k: joined([np.concatenate(T[:k])], stroke_color=BLUE, stroke_width=1))
class TracksJoined10k(TracksJoined1k): n = 10000

class TracksReveal10k(Scene):
    """The joined tracks drawn once and uncovered by Create, not rebuilt every frame."""
    def construct(self):
        m = joined([np.concatenate([poly(p) for p in tracks(10000)])], stroke_color=BLUE, stroke_width=1)
        self.play(Create(m), run_time=SECS, rate_func=linear)

class TracksObjects1k(Scene):
    n = 1000
    def construct(self):
        ts = VGroup(*[VMobject(stroke_color=BLUE, stroke_width=1).set_points_as_corners(p) for p in tracks(self.n)])
        self.play(LaggedStart(*[Create(t) for t in ts], lag_ratio=0.5), run_time=SECS)
class TracksObjects10k(TracksObjects1k): n = 10000

class CellsZoom(Scene):
    """About 10,000 cells of 10 um; the view widens from 0.1 mm to 1.3 mm across while both ranges stay true."""
    def construct(self):
        um = 14.2 / 100                      # scene units per micrometre, at the start
        c = Circle(radius=4.6 * um).points
        xy = [(10 * i + 5 * (j % 2), 10 * j) for i in range(-65, 66) for j in range(-37, 38)]
        cells = joined([np.concatenate([c + [x * um, y * um, 0] for x, y in xy])], stroke_color=GREY_B, stroke_width=1)
        near = Line(ORIGIN, RIGHT * 50 * um, color=ORANGE, stroke_width=6)
        far = Line(ORIGIN, UP * 0 + LEFT * 670 * um, color=BLUE, stroke_width=6)
        self.add(cells, far, near)
        self.play(VGroup(cells, far, near).animate.scale(100 / 1350, about_point=ORIGIN), run_time=SECS)

class Drift(Scene):
    """Every one of `n` dots moves on every frame."""
    n = 10000
    def path(self):
        r = 3.6 * np.sqrt(g.random(self.n)); a = 2 * np.pi * g.random(self.n); w = 0.5 + g.random(self.n)
        return lambda t: np.column_stack([1.6 * r * np.cos(a + w * t), r * np.sin(a + w * t), 0 * a])

class MovingCloud10k(Drift):
    def construct(self):
        at, clock = self.path(), [0.0]
        def up(m, dt):
            clock[0] += dt; m.points = at(clock[0])
        c = PMobject(stroke_width=4, color=ORANGE).add_points(at(0)); c.add_updater(up); self.add(c); self.wait(SECS)
class MovingCloud50k(MovingCloud10k): n = 50000

class MovingObjects10k(Drift):
    def construct(self):
        at, clock = self.path(), [0.0]
        def up(m, dt):
            clock[0] += dt
            for d, p in zip(m, at(clock[0])): d.move_to(p)
        ds = VGroup(*[Dot(p, radius=0.02, color=ORANGE) for p in at(0)]); ds.add_updater(up); self.add(ds); self.wait(SECS)
class MovingObjects1k(MovingObjects10k): n = 1000
