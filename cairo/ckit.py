"""ckit: a small Cairo kit for narrated explainer scenes. Read KIT.md.

Units are Manim's: the frame is 14.22 x 8, origin in the middle, y up, 1920x1080 at 60 fps. Every object keeps its
state as timed tracks, so any frame is computed from its time alone. One list of screen primitives per frame
(Scene.prims) feeds both the renderer and the checks.
"""
import json
import math
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path as FsPath
from typing import Callable, Literal

import cairocffi as cairo
import numpy as np
import typst

FW, FH, PXW, PXH, FPS = 14.222222, 8.0, 1920, 1080, 60
PPU = PXH / FH
MIN_SIZE = 24.0      # font_size floor (DESIGN.md): capitals about 23 px tall
MIN_PHONE_PX = 11.0  # with CKIT_PHONE_WIDTH (loop.sh sets it): least font size, in px, at that display width
UP, DOWN, LEFT, RIGHT, ORIGIN = (np.array(v, float) for v in ((0, 1), (0, -1), (-1, 0), (1, 0), (0, 0)))
WHITE, BLACK, GREY, YELLOW, RED, ORANGE, GREEN, BLUE, TEAL, PURPLE, CYAN = (
    "#ffffff", "#000000", "#9a9a9a", "#ffd84d", "#ff5c5c", "#f08a4b", "#3fb27f", "#4c8fe0", "#2ec4b6", "#b18cf0", "#00ffff")
Rule = Literal["frame", "overlap", "crossing", "size", "overrun", "cue", "cover", "gap", "runon", "sum", "unused"]
MIN_GAP = 0.08       # between a label and a box or another label
LIGHT = np.array([-0.3, 0.7, 0.65]) / np.linalg.norm([-0.3, 0.7, 0.65])     # towards the light, in camera axes
NOW: list = [None]   # the time of the frame being built; None at build time (= after everything registered)


def smooth(u):
    """Ease in and out (the default): Manim's smooth, a sigmoid rescaled to run from 0 to 1."""
    edge = 1 / (1 + math.exp(5))
    return min(max((1 / (1 + math.exp(-10 * (u - 0.5))) - edge) / (1 - 2 * edge), 0.0), 1.0)


def linear(u):
    """Constant speed."""
    return u


def there_and_back(u):
    """Out and back again."""
    return smooth(1 - abs(2 * u - 1))


def rgb(c):
    """'#rrggbb' or a triple -> array of 0..1."""
    if isinstance(c, str):
        return np.array([int(c[i:i + 2], 16) / 255 for i in (1, 3, 5)])
    return np.asarray(c, float)


def xy(p):
    """A point, or an object's centre, as an (x, y) array."""
    if isinstance(p, Obj):
        return p.center()
    return np.array(p[:2], float)


def bbox_of(contours):
    a = np.vstack(contours)
    return np.r_[a.min(0), a.max(0)]


def union(boxes):
    b = np.array(boxes)
    return np.r_[b[:, :2].min(0), b[:, 2:].max(0)]


# ---------------------------------------------------------------- tracks
@dataclass
class Seg:
    t0: float
    t1: float
    end: object
    rate: Callable
    start: object = None


class State:
    """Named values, each a base plus timed segments. val(name, t) needs no earlier frame."""
    def __init__(self, **base):
        self.base = base
        self.tracks: dict = {}

    def val(self, name, t=None):
        if t is None:
            t = NOW[0] if NOW[0] is not None else math.inf
        v = self.base[name]
        for s in self.tracks.get(name, ()):
            if t < s.t0:
                break
            u = 1.0 if t >= s.t1 else (t - s.t0) / (s.t1 - s.t0)
            a = v if s.start is None else s.start
            v = a + (s.end - a) * s.rate(u)
        return v

    def seg(self, name, t0, t1, end, rate=smooth, start=None):
        tr = self.tracks.setdefault(name, [])
        tr.append(Seg(t0, max(t1, t0), end, rate, start))
        tr.sort(key=lambda s: s.t0)


class Value(State):
    """A number that others are functions of: v() inside Live gives its value at the frame's time."""
    def __init__(self, x):
        super().__init__(v=float(x))
        self.name, self.silenced, self.host = "value", set(), None

    def leaves(self):
        return [self]

    def __call__(self, t=None):
        return self.val("v", t)

    def to(self, x, dur=1.0, rate=smooth):
        return Anim(dur, lambda t0, t1, s: self.seg("v", t0, t1, float(x), rate), [self])


@dataclass
class Anim:
    dur: float
    apply: Callable            # (t0, t1, scene): register the segments
    objs: list
    enters: bool = False       # the object is hidden before t0
    source: tuple = ()         # a morph's starting leaves: on screen before it


# ---------------------------------------------------------------- screen primitives
@dataclass
class Prim:
    kind: str                  # fill | stroke | disc | image
    contours: list             # (N, 2) arrays in frame units
    color: np.ndarray
    alpha: float
    width: float = 0.0
    owner: "Obj" = None        # what a finding names
    text: "Obj" = None         # the text object a glyph belongs to
    size: float = 0.0          # effective font size of a glyph
    ink: np.ndarray = None     # a glyph's whole box, also while half written
    dash: tuple = ()
    clip: tuple = None
    image: object = None
    morph: bool = False


@dataclass
class Finding:
    rule: str
    name: str
    t: float
    message: str

    def __str__(self):
        return f"FAIL {self.rule:8s} t={self.t:6.2f}s  {self.name}: {self.message}"


def ok(obj, *which: Rule):
    """Silence a rule on purpose for this object (and its parts)."""
    for o in [obj, *obj.leaves()]:
        o.silenced |= set(which)
    return obj


# ---------------------------------------------------------------- objects
class Obj(State):
    count = 0

    def __init__(self, pos=(0, 0), color=WHITE, opacity=1.0, name=None, z=0, clip=None):
        super().__init__(pos=np.array(pos, float), scale=1.0, angle=0.0, color=rgb(color), opacity=float(opacity),
                         on=1.0, draw=1.0)
        Obj.count += 1
        self.name = name or f"{type(self).__name__}#{Obj.count}"
        self.z, self.clip, self.silenced = z, clip, set()
        self.host = None          # the View an item belongs to
        self.follow = None        # () -> position, overrides pos

    # geometry: subclasses give local contours about their own position
    def local(self):
        return []

    def world(self, contours, t=None):
        p = self.follow() + self.val("pos", t) if self.follow else self.val("pos", t)
        k, a = self.val("scale", t), self.val("angle", t)
        R = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]]) * k
        return [c @ R.T + p for c in contours]

    def leaves(self):
        return [self]

    def box(self, t=None):
        boxes = [bbox_of(o.world(o.local(), t)) for o in self.leaves() if o.local()]
        if not boxes:
            p = self.val("pos", t)
            return np.r_[p, p]
        return union(boxes)

    def center(self):
        b = self.box()
        return (b[:2] + b[2:]) / 2

    @property
    def width(self):
        return self.box()[2] - self.box()[0]

    @property
    def height(self):
        return self.box()[3] - self.box()[1]

    def side(self, d):
        """The point of the box on side d (UP, DOWN, LEFT, RIGHT or a sum); centred on the other axis."""
        return self.center() + np.array([self.width, self.height]) / 2 * np.sign(d)

    # placement: sets the state before any animation
    def shift(self, d):
        for o in self.leaves():
            o.base["pos"] = o.base["pos"] + xy(d)
        return self

    def move_to(self, p):
        return self.shift(xy(p) - self.center())

    def scale(self, k, about=None):
        c = self.center() if about is None else xy(about)
        for o in self.leaves():
            o.base["pos"] = c + (o.base["pos"] - c) * k
            o.base["scale"] *= k
        return self

    def rotate(self, angle):
        """Turn by angle (radians) about the centre."""
        c = self.center()
        R = np.array([[math.cos(angle), -math.sin(angle)], [math.sin(angle), math.cos(angle)]])
        for o in self.leaves():
            o.base["pos"] = c + R @ (o.base["pos"] - c)
            o.base["angle"] += angle
        return self

    def next_to(self, other, d=RIGHT, buff=0.25):
        target = other.side(d) if isinstance(other, Obj) else xy(other)
        return self.shift(target + np.asarray(d) * buff - self.side(-np.asarray(d)))

    def align_to(self, other, d):
        a = np.abs(np.sign(d))
        return self.shift((other.side(d) - self.side(d)) * a)

    def to_edge(self, d, buff=0.4):
        half = np.array([FW, FH]) / 2
        delta = (np.sign(d) * (half - buff) - self.side(d)) * np.abs(np.sign(d))
        return self.shift(delta)

    def set_color(self, c):
        for o in self.leaves():
            o.base["color"] = rgb(c)
        return self

    def set_opacity(self, a):
        for o in self.leaves():
            o.base["opacity"] = float(a)
        return self

    # drawing
    def alpha(self, t):
        return self.val("opacity", t) * self.val("on", t)

    def prims(self, t):
        return []


class Shape(Obj):
    """Lines, curves, polygons, boxes, dots and glyphs: contours in local coordinates."""
    def __init__(self, contours, stroke=4.0, fill=0.0, fill_color=None, closed=False, dash=(), pos=(0, 0), **kw):
        super().__init__(pos=pos, **kw)
        self.contours = [np.asarray(c, float) for c in contours]
        self.closed, self.dash = closed, tuple(dash)
        self.glyph, self.text, self.fontsize, self.is_head = False, None, 0.0, False
        self.base.update(width=float(stroke), fill=float(fill))
        self.fill_color = None if fill_color is None else rgb(fill_color)

    def local(self):
        return self.contours

    def prims(self, t):
        al, d = self.alpha(t), self.val("draw", t)
        if al <= 0.001 or d <= 0 or not self.contours:
            return []
        full = self.world(self.contours, t)
        col, k = self.val("color", t), self.val("scale", t)
        common = dict(owner=self, text=self.text, size=self.fontsize * k, clip=self.clip, ink=bbox_of(full))
        out = []
        fill, width = self.val("fill", t), self.val("width", t) * 0.01
        if self.glyph:
            line, ink = min(d / 0.6, 1), smooth(float(np.clip((d - 0.4) / 0.6, 0, 1)))
            if ink < 1:
                out.append(Prim("stroke", [trim(c, line) for c in full], col, al * (1 - ink), 0.022 * k, **common))
            if ink > 0:
                out.append(Prim("fill", full, col, al * ink, **common))
            return out
        if fill > 0:
            fc = col if self.fill_color is None else self.fill_color
            out.append(Prim("fill", full, fc, al * fill * (d if self.closed else 1), **common))
        if width > 0:
            pts = [np.vstack([c, c[:1]]) if self.closed else c for c in full]
            out.append(Prim("stroke", [trim(c, d) for c in pts], col, al, width * (k if self.text else 1),
                            dash=self.dash, **common))
        return out


def trim(pts, frac):
    """The first `frac` of a polyline by arc length."""
    if frac >= 1 or len(pts) < 2:
        return pts
    d = np.r_[0, np.cumsum(np.hypot(*np.diff(pts, axis=0).T))]
    s = frac * d[-1]
    i = max(int(np.searchsorted(d, s)), 1)
    w = (s - d[i - 1]) / max(d[i] - d[i - 1], 1e-12)
    return np.vstack([pts[:i], pts[i - 1] + (pts[i] - pts[i - 1]) * w])


def _dashed(pts, n, closed=False):
    """(dash, gap) for n dashes along pts, half dash half gap; an open line starts and ends on a dash."""
    if n < 2:
        raise ValueError(f"dashes={n}: at least 2")
    q = np.vstack([pts, pts[:1]]) if closed else pts
    length = float(np.hypot(*np.diff(q, axis=0).T).sum())
    return (0.5 * length / n, 0.5 * length / (n if closed else n - 1))


class Group(Obj):
    def __init__(self, *objs, name=None):
        super().__init__(name=name)
        self.objs = list(objs)

    def add(self, *objs):
        self.objs += objs
        return self

    def __getitem__(self, i):
        return self.objs[i]

    def __len__(self):
        return len(self.objs)

    def __iter__(self):
        return iter(self.objs)

    def leaves(self):
        return [leaf for o in self.objs for leaf in o.leaves()]

    def arrange(self, d=RIGHT, buff=0.25, align=None):
        """Objects one after another in direction d, centred as a whole where the first one was."""
        c = self.objs[0].center()
        for a, b in zip(self.objs, self.objs[1:]):
            b.next_to(a, d, buff)
            if align is not None:
                b.align_to(a, align)
        return self.move_to(c)


def Line(p, q, color=WHITE, stroke=4, dash=(), dashes=None, **kw):
    """A straight line from p to q. dash=(on, off) lengths, or dashes=n for exactly n dashes."""
    p, q = xy(p), xy(q)
    if dashes is not None:
        dash = _dashed(np.array([p, q]), dashes)
    return Shape([np.array([p, q]) - (p + q) / 2], stroke, pos=(p + q) / 2, color=color, dash=dash, **kw)


def Curve(pts, color=WHITE, stroke=4, closed=False, fill=0.0, dashes=None, **kw):
    """A polyline through pts (N, 2). Pass hundreds of points for a smooth curve."""
    pts = np.asarray(pts, float)[:, :2]
    if dashes is not None:
        kw["dash"] = _dashed(pts, dashes, closed)
    if len(pts) < 2:
        return Shape([], stroke, **kw)
    b = bbox_of([pts])
    c = (b[:2] + b[2:]) / 2
    return Shape([pts - c], stroke, fill, closed=closed, pos=c, color=color, **kw)


def Polygon(pts, color=WHITE, fill=0.0, stroke=4, **kw):
    """A closed outline through pts."""
    return Curve(pts, color, stroke, closed=True, fill=fill, **kw)


def Rect(w, h, color=WHITE, fill=0.0, stroke=4, radius=0.0, fill_color=None, **kw):
    """A box; radius rounds its corners."""
    r = min(radius, w / 2, h / 2)
    if r <= 0:
        pts = [(-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2)]
    else:
        pts = [(cx + r * math.cos(a), cy + r * math.sin(a))
               for i, (cx, cy) in enumerate(((w / 2 - r, h / 2 - r), (-w / 2 + r, h / 2 - r),
                                             (-w / 2 + r, -h / 2 + r), (w / 2 - r, -h / 2 + r)))
               for a in np.linspace(i * math.pi / 2, (i + 1) * math.pi / 2, 8)]
    return Shape([np.array(pts)], stroke, fill, fill_color, closed=True, color=color, **kw)


def Surround(obj, color=YELLOW, buff=0.08, stroke=3, radius=0.0):
    """A frame round an object or a part, placed where it ends up."""
    b = obj.box()
    r = Rect(b[2] - b[0] + 2 * buff, b[3] - b[1] + 2 * buff, color, stroke=stroke, radius=radius,
             pos=(b[:2] + b[2:]) / 2)
    r.highlight = True      # the gap rule does not count it as a box
    return r


def Dot(p=(0, 0), r=0.08, color=WHITE, **kw):
    """A filled disc."""
    a = np.linspace(0, 2 * math.pi, 33)[:-1]
    return Shape([r * np.c_[np.cos(a), np.sin(a)]], 0, 1.0, closed=True, pos=xy(p), color=color, **kw)


def Circle(r, color=WHITE, fill=0.0, stroke=4, p=(0, 0), **kw):
    """A circle of radius r."""
    a = np.linspace(math.pi / 2, math.pi / 2 + 2 * math.pi, 97)[:-1]
    return Shape([r * np.c_[np.cos(a), np.sin(a)]], stroke, fill, closed=True, pos=xy(p), color=color, **kw)


def Arrow(p, q, color=WHITE, stroke=4, tip=0.2, double=False, **kw):
    """A line with a head at q (and at p if double)."""
    p, q = xy(p), xy(q)
    u = (q - p) / np.linalg.norm(q - p)
    n = np.array([-u[1], u[0]])
    k = min(tip, 0.4 * np.linalg.norm(q - p))
    heads = [(q, u)] + ([(p, -u)] if double else [])
    parts = [Polygon([e, e - w * k + n * k / 2, e - w * k - n * k / 2], color, fill=1, stroke=0, **kw) for e, w in heads]
    for head in parts:
        head.is_head = True                                   # checked like a line
    g = Group(Line(p + u * k * double, q - u * k, color, stroke, **kw), *parts)
    g.from_tail = not double          # grow() starts such an arrow at its tail
    return g


def Cross(at, size=0.4, color=RED, stroke=5, **kw):
    """A cross of side `size` at a point, or spanning an object."""
    if isinstance(at, Obj):
        x0, y0, x1, y1 = at.box()
    else:
        (x0, y0), (x1, y1) = xy(at) - size / 2, xy(at) + size / 2
    return Group(Line((x0, y0), (x1, y1), color, stroke, **kw), Line((x0, y1), (x1, y0), color, stroke, **kw))


def Tick(at, size=0.5, color=GREEN, stroke=8, **kw):
    """A tick (check mark) `size` wide, centred at a point."""
    pts = np.array([(-0.5, 0.05), (-0.18, -0.3), (0.5, 0.42)]) * size
    pts -= (pts.min(0) + pts.max(0)) / 2
    return Curve(pts + xy(at), color, stroke, **kw)


def Dimension(p, q, label=None, color=WHITE, stroke=2.5, tick=0.1, size=28, buff=0.12):
    """A line from p to q with a bar across each end; `label` (text or object) beside its middle, above a level line
    and left of an upright one. buff < 0 puts it on the other side."""
    p, q = xy(p), xy(q)
    u = (q - p) / np.linalg.norm(q - p)
    n = np.array([-u[1], u[0]])
    if n[1] < -1e-9 or (abs(n[1]) <= 1e-9 and n[0] > 0):
        n = -n
    parts = [Line(p, q, color, stroke)] + [Line(e - n * tick, e + n * tick, color, stroke) for e in (p, q)]
    if label is not None:
        text = label if isinstance(label, Obj) else Text(label, size, color)
        reach = abs(n[0]) * text.width / 2 + abs(n[1]) * text.height / 2     # of the label's box towards the line
        text.move_to((p + q) / 2 + n * math.copysign(reach + abs(buff), buff))
        parts.append(text)
    return Group(*parts, name="dimension")


def wavy(p, q, amp=0.1, wl=0.4, n=None):
    """Points of a wave from p to q, for a photon: Curve(wavy(p, q), YELLOW)."""
    p, q = xy(p), xy(q)
    L = np.linalg.norm(q - p)
    if L < 1e-6:
        return np.array([p, q])
    u = (q - p) / L
    s = np.linspace(0, L, n or max(int(L / wl * 24), 4))
    return p + s[:, None] * u + (amp * np.sin(2 * math.pi * s / wl))[:, None] * np.array([-u[1], u[0]])


class Image(Obj):
    """A png, `height` units tall."""
    def __init__(self, path, height, pos=(0, 0), **kw):
        super().__init__(pos=pos, name=kw.pop("name", f"image {FsPath(path).name}"), **kw)
        self.surface = cairo.ImageSurface.create_from_png(str(path))
        w = height * self.surface.get_width() / self.surface.get_height()
        self.corners = np.array([(-w, -height), (w, -height), (w, height), (-w, height)]) / 2

    def local(self):
        return [self.corners]

    def prims(self, t):
        al = self.alpha(t)
        if al <= 0.001:
            return []
        return [Prim("image", self.world([self.corners], t), self.val("color", t), al, owner=self, image=self.surface)]




# ---------------------------------------------------------------- typst: text and maths as glyph outlines
def _bez(pts, n=8):
    t = np.linspace(0, 1, n + 1)[1:, None]
    p = [np.array(q, float) for q in pts]
    if len(p) == 3:
        return (1 - t) ** 2 * p[0] + 2 * (1 - t) * t * p[1] + t ** 2 * p[2]
    return (1 - t) ** 3 * p[0] + 3 * (1 - t) ** 2 * t * p[1] + 3 * (1 - t) * t ** 2 * p[2] + t ** 3 * p[3]


def parse_path(d):
    """SVG path data -> list of contours. An unknown command raises."""
    toks = re.findall(r"[A-Za-z]|-?\d*\.?\d+(?:e-?\d+)?", d)
    out, cur, pos, start, i, cmd = [], [], (0.0, 0.0), (0.0, 0.0), 0, None

    def flush():
        if len(cur) > 1:
            out.append(np.array(cur, float))

    while i < len(toks):
        if toks[i].isalpha():
            cmd = toks[i]
            i += 1
        if cmd in "Zz":
            cur.append(start)
            flush()
            cur, pos = [], start
            continue
        k, rel = cmd.upper(), cmd.islower()
        n = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "Q": 4}[k]
        v = [float(x) for x in toks[i:i + n]]
        i += n
        if k == "H":
            pts = [(v[0] + (pos[0] if rel else 0), pos[1])]
        elif k == "V":
            pts = [(pos[0], v[0] + (pos[1] if rel else 0))]
        else:
            pts = [(v[j] + (pos[0] if rel else 0), v[j + 1] + (pos[1] if rel else 0)) for j in range(0, n, 2)]
        if k == "M":
            flush()
            cur, pos, start = [pts[0]], pts[0], pts[0]
            cmd = "l" if rel else "L"
            continue
        cur = cur or [pos]
        cur.extend(map(tuple, _bez([pos, *pts])) if k in "CQ" else [pts[0]])
        pos = pts[-1]
    flush()
    return out


def _matrix(s):
    M = np.eye(3)
    for name, args in re.findall(r"(\w+)\(([^)]*)\)", s or ""):
        v = [float(x) for x in re.split(r"[ ,]+", args.strip())]
        N = np.eye(3)
        if name == "matrix":
            N[:2] = np.array(v).reshape(3, 2).T
        elif name == "translate":
            N[:2, 2] = v[0], v[1] if len(v) > 1 else 0
        elif name == "scale":
            N[0, 0], N[1, 1] = v[0], v[-1]
        else:
            raise ValueError(f"SVG transform {name}")
        M = M @ N
    return M


@lru_cache(maxsize=4000)
def compile_glyphs(src):
    """typst source -> [(contours in pt with y up, fill '#rrggbb', stroke width or None)] about the middle."""
    root = ET.fromstring(typst.compile(src.encode(), format="svg"))
    ns, href = "{http://www.w3.org/2000/svg}", "{http://www.w3.org/1999/xlink}href"
    symbols = {s.get("id"): s.find(ns + "path").get("d") for s in root.iter(ns + "symbol")}
    out = []

    def walk(el, M):
        tag = el.tag.removeprefix(ns)
        M = M @ _matrix(el.get("transform"))
        if tag == "g":
            for child in el:
                walk(child, M)
        elif tag == "use":
            N = M @ _matrix(f"translate({el.get('x', 0)} {el.get('y', 0)})")
            cs = [c @ N[:2, :2].T + N[:2, 2] for c in parse_path(symbols[el.get(href)[1:]])]
            if cs:
                out.append((cs, el.get("fill"), None))
        elif tag == "path":
            cs = [c @ M[:2, :2].T + M[:2, 2] for c in parse_path(el.get("d"))]
            if el.get("stroke"):
                out.append((cs, el.get("stroke"), float(el.get("stroke-width")) * math.sqrt(abs(np.linalg.det(M[:2, :2])))))
            elif el.get("fill") not in (None, "none"):
                out.append((cs, el.get("fill"), None))
        elif tag != "defs":
            raise ValueError(f"unexpected SVG element {tag}")

    for child in root:
        walk(child, np.eye(3))
    if not out:
        return []
    b = bbox_of([c for cs, _, _ in out for c in cs])
    mid, flip = (b[:2] + b[2:]) / 2, np.array([1.0, -1.0])
    return [([(c - mid) * flip for c in cs], f, w) for cs, f, w in out]


_PART = re.compile(r"\{\{(\w+)\|(.*?)\}\}", re.S)


class Typeset(Group):
    """Glyphs of one typst compile. `size` is Manim's font_size. part(name) picks {{name|...}} of the source."""
    def __init__(self, source, size, color, pos, colors, font, weight, maths, label, align="center"):
        names, body = [], []
        pieces = _PART.split(source)                       # plain, name, inner, plain, ...

        def lit_(s):
            return s if maths else (f"#{json.dumps(s, ensure_ascii=False)}" if s else "")
        for i in range(0, len(pieces), 3):
            body.append(lit_(pieces[i]))
            if i + 2 < len(pieces):
                name, inner = pieces[i + 1], pieces[i + 2]
                names.append(name)
                mark = f'#text(fill: rgb("#fd{len(names):04x}"))'
                body.append(mark + (f"[${inner}$]" if maths else f"[{lit_(inner)}]"))
        body = "".join(body)
        if maths:
            body = f"$ {body} $"
        src = ('#set page(width: auto, height: auto, margin: 0pt, fill: none)\n'
               f'#set text(size: 100pt, fill: rgb("#ffffff"), font: "{font}", weight: "{weight}")\n'
               f'#set align({align})\n{body}\n')
        k = size / 96 / 100                                # units per pt: font_size 96 is an em of 1 unit
        label = f'{label} "{_PART.sub(lambda m: m.group(2), source)[:30]}"'
        self.size = size
        self.words = _PART.sub(lambda m: m.group(2), source)
        self.parts: dict = {}
        glyphs = []
        for cs, fill, width in compile_glyphs(src):
            cs = [c * k for c in cs]
            b = bbox_of(cs)
            c = (b[:2] + b[2:]) / 2
            marked = fill.startswith("#fd")
            name = names[int(fill[3:], 16) - 1] if marked else None
            col = (colors or {}).get(name, color)
            g = Shape([q - c for q in cs], 0 if width is None else width * k * 100, color=col, pos=c,
                     name=label, closed=False)
            g.glyph, g.text, g.fontsize, g.part_name = width is None, self, size, name
            glyphs.append(g)
            if name:
                self.parts.setdefault(name, []).append(g)
        super().__init__(*glyphs, name=label)
        for n in names:
            if n not in self.parts:
                raise ValueError(f"part {n!r} of {source!r} drew nothing")
        self.shift(pos)

    def part(self, name):
        if name not in self.parts:
            raise KeyError(f"{self.name} has no part {name!r}; it has {sorted(self.parts)}")
        return Group(*self.parts[name], name=f"{self.name} part {name}")


def Text(s, size=36, color=WHITE, pos=(0, 0), colors=None, font="New Computer Modern", bold=False,
         align: Literal["left", "center", "right"] = "center"):
    """Plain text, drawn as written ('\\n' breaks the line; lines are centred). {{name|words}} makes a part."""
    return Typeset(s, size, color, pos, colors, font, "bold" if bold else "regular", False, "text", align)


def Math(s, size=48, color=WHITE, pos=(0, 0), colors=None):
    """Typst maths, e.g. 'E = {{m|m}} c^2', 'sqrt(x)/(2 pi)'."""
    return Typeset(s, size, color, pos, colors, "New Computer Modern Math", "regular", True, "maths")


# ---------------------------------------------------------------- animations
def _anim(obj, dur, fn, enters=False):
    """fn(leaf, t0, t1) registers one leaf's segments."""
    return Anim(dur, lambda t0, t1, s: [fn(o, t0, t1) for o in obj.leaves()], obj.leaves(), enters)


def fade_in(obj, shift=None, dur=0.7):
    """Appear, optionally sliding in by `shift`."""
    def fn(o, t0, t1):
        o.seg("opacity", t0, t1, o.val("opacity", t0) or o.base["opacity"], start=0.0)
        if shift is not None:
            name, d = _step(o, shift)
            p = o.val(name, math.inf)
            o.seg(name, t0, t1, p, start=p - d)
    return _anim(obj, dur, fn, True)


def fade_out(obj, shift=None, dur=0.7):
    """Disappear, optionally sliding by `shift`."""
    def fn(o, t0, t1):
        o.seg("opacity", t0, t1, 0.0)
        if shift is not None:
            name, d = _step(o, shift)
            o.seg(name, t0, t1, o.val(name, math.inf) + d)
    return _anim(obj, dur, fn)


def draw(obj, dur=1.0, rate=smooth):
    """Traces lines and outlines; fills follow."""
    return _anim(obj, dur, lambda o, t0, t1: o.seg("draw", t0, t1, 1.0, rate, start=0.0), True)


def grow(obj, dur=0.8, about=None):
    """Scale up from nothing: from `about`, else an arrow's tail, else the centre (3-D items: each about its own)."""
    if about is None and not isinstance(obj, Item):
        about = obj[0].world(obj[0].local(), math.inf)[0][0] if getattr(obj, "from_tail", False) else obj.center()

    def fn(o, t0, t1):
        if isinstance(o, Item):
            o.seg("size", t0, t1, o.val("size", math.inf), start=0.0)
        else:
            o.seg("pos", t0, t1, o.val("pos", math.inf), start=_within(o, about))
            o.seg("scale", t0, t1, o.val("scale", math.inf), start=0.0)
    return _anim(obj, dur, fn, True)


def _within(o, point):
    """A screen point in the frame of leaf o's pos track: a tied label's pos is an offset from what it follows."""
    return xy(point) - o.follow() if o.follow else xy(point)


def _step(o, d):
    """(track, vector) that moves leaf o by d: a 3-D item takes (x, y, z) in its view's space."""
    return ("at", o.vec3(d)) if isinstance(o, Item) else ("pos", xy(d))


def write(obj, dur=1.2):
    """Glyph after glyph, left to right."""
    leaves = sorted(obj.leaves(), key=lambda o: o.box()[0])
    rank = {id(o): i / max(len(leaves) - 1, 1) for i, o in enumerate(leaves)}

    def fn(o, t0, t1):
        a = t0 + 0.6 * (t1 - t0) * rank[id(o)]
        if a > t0:
            o.seg("draw", t0, t0, 0.0)      # hidden until its turn
        o.seg("draw", a, a + 0.4 * (t1 - t0), 1.0, linear, start=0.0)
    return _anim(obj, dur, fn, True)


def move(obj, to, dur=1.0, rate=smooth):
    """Carry the centre to `to` (a 3-D item: to a 3-D point)."""
    d = obj.vec3(to) - obj.anchor() if isinstance(obj, Item) else xy(to) - obj.center()
    return shift(obj, d, dur, rate)


def shift(obj, d, dur=1.0, rate=smooth):
    """Move by d."""
    def fn(o, t0, t1):
        name, step = _step(o, d)
        o.seg(name, t0, t1, o.val(name, math.inf) + step, rate)
    return _anim(obj, dur, fn)


def resize(obj, k, dur=1.0, to=None, rate=smooth):
    """Scale by k about the object's centre, and move that centre to `to` if given (3-D items: each about its own
    centre, `to` a 3-D point)."""
    if isinstance(obj, Item):
        step = None if to is None else obj.vec3(to) - obj.anchor()

        def grown(o, t0, t1):
            o.seg("size", t0, t1, o.val("size", math.inf) * k, rate)
            if step is not None:
                o.seg("at", t0, t1, o.val("at", math.inf) + step, rate)
        return _anim(obj, dur, grown)
    c = obj.center()
    new = c if to is None else xy(to)

    def fn(o, t0, t1):
        if isinstance(o, Item):
            raise TypeError("resize a 3-D item by itself, not inside a group")
        o.seg("pos", t0, t1, _within(o, new) + (o.val("pos", math.inf) - _within(o, c)) * k, rate)
        o.seg("scale", t0, t1, o.val("scale", math.inf) * k, rate)
    return _anim(obj, dur, fn)


def recolor(obj, color, dur=0.6):
    """Change colour."""
    return _anim(obj, dur, lambda o, t0, t1: o.seg("color", t0, t1, rgb(color)))


def fade_to(obj, a, dur=0.6):
    """Change opacity (dim, undim)."""
    return _anim(obj, dur, lambda o, t0, t1: o.seg("opacity", t0, t1, float(a)))


def pulse(obj, k=1.2, color=YELLOW, dur=0.9):
    """Swell and colour, then back: draws the eye to a thing already on screen. A Live is redrawn each frame, so it cannot swell: pulse a fixed object."""
    if any(isinstance(o, Live) for o in [obj, *obj.leaves()]):
        raise TypeError(f"pulse({obj.name}): a Live cannot swell, it would only drift; drive its size with a Value")
    c = obj.center()

    def fn(o, t0, t1):
        if isinstance(o, Item):
            o.seg("size", t0, t1, o.val("size", math.inf) * k, there_and_back)
        else:
            p, mid = o.val("pos", math.inf), _within(o, c)
            o.seg("pos", t0, t1, mid + (p - mid) * k, there_and_back)
            o.seg("scale", t0, t1, o.val("scale", math.inf) * k, there_and_back)
        o.seg("color", t0, t1, rgb(color), there_and_back)
    return _anim(obj, dur, fn)


# ---------------------------------------------------------------- morph
def _resample(p, n, closed):
    q = np.vstack([p, p[:1]]) if closed else p
    d = np.r_[0, np.cumsum(np.hypot(*np.diff(q, axis=0).T))]
    s = np.linspace(0, d[-1], n, endpoint=not closed)
    return np.c_[np.interp(s, d, q[:, 0]), np.interp(s, d, q[:, 1])]


def _area(p):
    return 0.5 * np.sum(p[:, 0] * np.roll(p[:, 1], -1) - np.roll(p[:, 0], -1) * p[:, 1])


def _segments_cross(a, b, c, d):
    def side(p, q, r):
        return (q[..., 0] - p[..., 0]) * (r[..., 1] - p[..., 1]) - (q[..., 1] - p[..., 1]) * (r[..., 0] - p[..., 0])
    return (side(a, b, c) * side(a, b, d) < -1e-14) & (side(c, d, a) * side(c, d, b) < -1e-14)


def _tangled(contours, closed):
    """Does any outline cross itself or another?"""
    a = np.vstack([c if closed else c[:-1] for c in contours])
    b = np.vstack([np.roll(c, -1, 0) if closed else c[1:] for c in contours])
    return bool(_segments_cross(a[:, None], b[:, None], a[None], b[None]).any())


def _unit(cs):
    b = bbox_of(cs)
    return [(c - (b[:2] + b[2:]) / 2) / max(np.hypot(*(b[2:] - b[:2])), 1e-9) for c in cs]


def _align(a, b, closed, n=96):
    """Resampled contours of a and b in correspondence: biggest area first, same direction, nearest start."""
    order = lambda cs: sorted(cs, key=lambda p: -abs(_area(p)))
    pa, pb = [], []
    for p, q in zip(order(a), order(b)):
        p, q = _resample(p, n, closed), _resample(q, n, closed)
        if closed:
            if _area(p) * _area(q) < 0:
                q = q[::-1]
            pc, qc = p - p.mean(0), q - q.mean(0)
            q = np.roll(q, min(range(n), key=lambda k: np.sum((pc - np.roll(qc, k, 0)) ** 2)), 0)
        pa.append(p)
        pb.append(q)
    return pa, pb


def _same(a, b):
    if len(a) != len(b):
        return False
    a, b = _unit(a), _unit(b)
    ba, bb = bbox_of(a), bbox_of(b)
    if np.abs(ba - bb).max() > 0.04:
        return False
    for p in a:                        # every outline of a lies on an outline of b
        q = np.vstack([_resample(c, 200, True) for c in b])
        if np.min(np.linalg.norm(_resample(p, 40, True)[:, None] - q[None], axis=2), axis=1).max() > 0.04:
            return False
    return True


@dataclass
class Pair:
    kind: str                 # slide | morph | fade
    a: list                   # source leaves (0 or 1)
    b: list
    pa: list = None
    pb: list = None


def _is_closed(o):
    return o.glyph or o.closed


def _morphable(a, b):
    """A blob-free in-between exists: same number of outlines, similar shape, nothing crosses on the way."""
    ca, cb = a.world(a.local()), b.world(b.local())
    closed = _is_closed(a)
    if _is_closed(b) != closed or len(ca) != len(cb):
        return None
    pa, pb = _align(ca, cb, closed)
    ua, ub = _align(_unit(ca), _unit(cb), closed)
    if a.glyph and np.mean([np.linalg.norm(p - q, axis=1).mean() for p, q in zip(ua, ub)]) > 0.07:
        return None
    for u in (0.25, 0.5, 0.75):
        if _tangled([p + (q - p) * u for p, q in zip(ua, ub)], closed):
            return None
    return pa, pb


def plan_morph(a, b):
    """Which leaf of a becomes which of b: identical shapes slide (same part name first), similar ones morph,
    the rest cross-fade."""
    left, right = [o for o in a.leaves() if o.local()], [o for o in b.leaves() if o.local()]
    out = []
    mid = lambda o: (o.box()[:2] + o.box()[2:]) / 2

    def take(test, kind):
        cands = sorted(((np.linalg.norm(mid(p) - mid(q)), i, j) for i, p in enumerate(left)
                        for j, q in enumerate(right) if test(p, q)), key=lambda c: c[0])
        used_i, used_j = set(), set()
        for _, i, j in cands:
            if i not in used_i and j not in used_j:
                out.append(Pair(kind, [left[i]], [right[j]]))
                used_i.add(i)
                used_j.add(j)
        left[:] = [o for i, o in enumerate(left) if i not in used_i]
        right[:] = [o for j, o in enumerate(right) if j not in used_j]

    bar = lambda o: getattr(o, "text", None) is not None and not o.glyph
    identical = lambda p, q: (bar(p) and bar(q)) or (not bar(p) and not bar(q) and _is_closed(p) == _is_closed(q)
                                                     and _same(p.world(p.local()), q.world(q.local())))
    name = lambda o: getattr(o, "part_name", None)
    take(lambda p, q: name(p) is not None and name(p) == name(q) and identical(p, q), "slide")
    take(identical, "slide")
    key = lambda o: (name(o) or "", mid(o)[0])
    rest_a, rest_b = sorted(left, key=key), sorted(right, key=key)
    for p, q in zip(rest_a, rest_b):
        got = _morphable(p, q)
        out.append(Pair("morph", [p], [q], *got) if got else Pair("fade", [p], [q]))
    n = min(len(rest_a), len(rest_b))
    out += [Pair("fade", [p], []) for p in rest_a[n:]] + [Pair("fade", [], [q]) for q in rest_b[n:]]
    return out


class Morph(Obj):
    """The in-between of morph(a, b): on screen only during [t0, t1]."""
    def __init__(self, a, b, t0, t1):
        super().__init__(name=f"morph {a.name}")
        self.pairs, self.t0, self.t1 = plan_morph(a, b), t0, t1
        self.z = max((o.z for o in a.leaves()), default=0)
        self.fades = any(p.kind == "fade" for p in self.pairs)
        self.moves = any(p.kind == "morph" or (p.kind == "slide" and np.abs(
            p.a[0].box(t0 - 1e-6) - p.b[0].box(t1)).max() > 0.02) for p in self.pairs)

    def phases(self, u):
        """(old opacity, travel 0..1, new opacity) at fraction u. Nothing new shows while anything old or moving
        could be where it goes."""
        def ramp(a, b):
            return float(np.clip((u - a) / (b - a), 0, 1))
        if not self.fades:
            return 1.0, smooth(u), 0.0
        if not self.moves:
            return 1 - smooth(ramp(0, 0.5)), smooth(u), smooth(ramp(0.5, 1))
        return 1 - smooth(ramp(0, 0.3)), smooth(ramp(0.3, 0.7)), smooth(ramp(0.7, 1))

    def prims(self, t):
        if not self.t0 <= t < self.t1:
            return []
        gone, u, come = self.phases((t - self.t0) / (self.t1 - self.t0))
        before = self.t0 - 1e-6                       # the source's last moment on screen
        out = []
        for pair in self.pairs:
            a, b = (pair.a or [None])[0], (pair.b or [None])[0]
            ba = None if a is None else a.box(before)
            bb = None if b is None else b.box(self.t1)
            col = lambda: (a.val("color", before) * (1 - u) + b.val("color", self.t1) * u)
            if pair.kind == "fade":                   # each stays where it is
                for o, when, al in ((a, before, gone), (b, self.t1, come)):
                    if o is None or al <= 0.001:
                        continue
                    for pr in o.prims(when):
                        pr.alpha, pr.morph = pr.alpha * al, True
                        out.append(pr)
                continue
            al = a.alpha(before) * (1 - u) + b.alpha(self.t1) * u
            if pair.kind == "slide":                   # a's outline, box carried to b's
                size_a, size_b = ba[2:] - ba[:2], bb[2:] - bb[:2]
                size = size_a + (size_b - size_a) * u
                c = (ba[:2] + ba[2:]) / 2 * (1 - u) + (bb[:2] + bb[2:]) / 2 * u
                way = ((bb[:2] + bb[2:]) - (ba[:2] + ba[2:])) / 2
                if np.hypot(*way) > 0.4:          # arc, so that glyphs changing places pass each other
                    c = c + math.sin(math.pi * u) * 0.3 * np.array([-way[1], way[0]])
                grown = np.where(size_a > 1e-3, size / np.maximum(size_a, 1e-3), 1.0)
                cs = [(p - (ba[:2] + ba[2:]) / 2) * grown + c for p in a.world(a.local(), before)]
            else:
                cs = [p + (q - p) * u for p, q in zip(pair.pa, pair.pb)]
            common = dict(owner=a, text=a.text, size=a.fontsize, morph=True, ink=bbox_of(cs))
            if a.glyph:
                out.append(Prim("fill", cs, col(), al, **common))
            else:
                wa, wb = a.val("width", before), b.val("width", self.t1)
                if a.val("fill", before) > 0:
                    out.append(Prim("fill", cs, col(), al * a.val("fill", before), **common))
                if wa + wb > 0:
                    pts = [np.vstack([c, c[:1]]) if a.closed else c for c in cs]
                    out.append(Prim("stroke", pts, col(), al, (wa * (1 - u) + wb * u) * 0.01, **common))
        return out


def morph(a, b, dur=1.0):
    """a turns into b (place b first). Afterwards a is gone and b is on screen: go on with b."""
    def apply(t0, t1, scene):
        m = Morph(a, b, t0, t1)
        for o in a.leaves():
            o.seg("on", t0, t0, 0.0)
        for o in b.leaves():
            _appear(o, t1)
        scene.put(m, 0)
    return Anim(dur, apply, a.leaves() + b.leaves(), source=tuple(a.leaves()))


# ---------------------------------------------------------------- live objects, plots, 3D
LIVES: list = []          # (Live, the file that made it), since the last Scene: check() finds the ones never shown


class Live(Obj):
    """fn() -> an object (or a list), built anew each frame: curves and labels that follow Values."""
    def __init__(self, fn, name=None, **kw):
        super().__init__(name=name, **kw)
        self.fn = fn
        at = sys._getframe(1)
        LIVES.append((self, at.f_code.co_filename, at.f_lineno))

    def made(self):
        o = self.fn()
        return o if isinstance(o, Obj) else Group(*o)

    def local(self):
        return []

    def box(self, t=None):
        return self.made().box()

    def prims(self, t):
        al, d = self.alpha(t), self.val("draw", t)
        if al <= 0.001 or d <= 0:
            return []
        obj = self.made()
        out = []
        offset = self.val("pos", t)
        for leaf in sorted(obj.leaves(), key=lambda o: o.z):
            leaf.silenced |= self.silenced
            own = leaf.base["draw"]
            leaf.base["draw"] = own * d
            for p in leaf.prims(t):
                p.alpha *= al
                if p.text is None:
                    p.owner = self                    # the leaf is new each frame; name and silence the Live
                p.clip = p.clip or self.clip
                if offset.any():
                    p.contours = [c + offset for c in p.contours]
                    p.ink = p.ink + np.r_[offset, offset]
                out.append(p)
            leaf.base["draw"] = own
        return out


class Axes(Group):
    """Axes of a plot. p(x, y) maps data to the frame; curve(f) draws y = f(x) clipped to the plot."""
    def __init__(self, x_range, y_range, width=10.0, height=4.0, pos=(0, 0), xlabel="", ylabel="", x_ticks=(),
                 y_ticks=(), color=GREY, size=24, x_signed_log=None, y_signed_log=None):
        """x_ticks, y_ticks: values, or {value: label}. y_signed_log=w0: the axis is sign(y) log10(1 + |y|/w0)."""
        self.xr, self.yr = x_range, y_range
        self.log0 = (x_signed_log, y_signed_log)
        self.origin = xy(pos) - np.array([width, height]) / 2
        self.w, self.h = width, height
        o = self.origin
        parts = [Line(o, o + (width, 0), color, 3), Line(o, o + (0, height), color, 3)]
        def labelled(ticks):
            return ticks.items() if isinstance(ticks, dict) else [(v, f"{v:g}".replace("-", "\u2212")) for v in ticks]
        for x, name in labelled(x_ticks):
            p = self.p(x, y_range[0])
            parts += [Line(p, p + (0, -0.09), color, 3), Text(name, size, color).next_to(p + (0, -0.09), DOWN, 0.1)]
        for y, name in labelled(y_ticks):
            p = self.p(x_range[0], y)
            parts += [Line(p, p + (-0.09, 0), color, 3), Text(name, size, color).next_to(p + (-0.09, 0), LEFT, 0.1)]
        low = o[1] - (0.62 if x_ticks else 0.2)
        if xlabel:
            parts.append(Text(xlabel, size + 6, color).next_to((o[0] + width / 2, low), DOWN, 0.05))
        if ylabel:
            left = min([q.box()[0] for q in parts]) - 0.2
            t = Text(ylabel, size + 6, color).rotate(math.pi / 2)
            parts.append(t.next_to((left, o[1] + height / 2), LEFT, 0))
        super().__init__(*parts, name="axes")

    def p(self, x, y):
        def along(v, r, w0):
            t = (lambda q: q) if w0 is None else (lambda q: np.sign(q) * np.log10(1 + np.abs(q) / w0))
            return (t(v) - t(r[0])) / (t(r[1]) - t(r[0]))
        f = np.array([along(x, self.xr, self.log0[0]), along(y, self.yr, self.log0[1])])
        return self.origin + f * (self.w, self.h)

    def rect(self):
        return (*(self.origin - 0.05), *(self.origin + (self.w, self.h) + 0.05))

    def curve(self, f, color=WHITE, stroke=5, x0=None, x1=None, n=1500, extra=(), **kw):
        """`extra`: x values to sample exactly (a kink, a step)."""
        a, b = self.xr if x0 is None else (x0, self.xr[1])
        b = b if x1 is None else x1
        x = np.sort(np.r_[np.linspace(a, b, n), [e for e in extra if a <= e <= b]]) if b > a else np.array([])
        if len(x) < 2:
            return Shape([], stroke)
        y = np.asarray(f(x), float)
        return Curve(np.array([self.p(i, j) for i, j in zip(x, y)]), color, stroke, clip=self.rect(), **kw)

    def stem(self, xs, ys, color=YELLOW, r=0.085, stroke=3, grown=1.0):
        """A line from y = 0 to each (x, y) with a dot on it. grown 0..1 raises them one after another."""
        out = []
        for i, (x, y) in enumerate(zip(xs, ys)):
            k = smooth(float(np.clip(grown * len(xs) - i, 0, 1)))
            foot = self.p(x, 0)
            top = foot + (self.p(x, y) - foot) * k
            out += [Line(foot, top, color, stroke, opacity=0.6), Dot(top, r, color)]
        return Group(*out, name="stem plot")


class Item(Obj):
    """One thing in a View. data may be a function returning it, asked anew each frame."""
    def __init__(self, view, kind, data, color, stroke, fill, floor=False, dash=(), **kw):
        super().__init__(color=color, **kw)
        self.kind, self.data, self.host = kind, data, view
        self.floor, self.dash = floor, tuple(dash)
        self.base.update(width=float(stroke), fill=float(fill), at=np.zeros(3), size=1.0)

    def local(self):
        return []

    def vec3(self, d):
        v = np.asarray(d, float)
        if v.shape != (3,):
            raise TypeError(f"{self.name} is a 3-D item: give (x, y, z), not {d!r}")
        return v

    def points3(self, t=None):
        """(data now, centre of it before size and at)."""
        d = self.data() if callable(self.data) and self.kind != "surface" else self.data
        if self.kind == "surface":
            g = self.grid(t)
            return g, (g.reshape(-1, 3).min(0) + g.reshape(-1, 3).max(0)) / 2
        if self.kind == "sphere":
            return d, np.asarray(d[0], float)
        a = np.asarray(d[0] if self.kind == "points" else d, float).reshape(-1, 3)
        return d, (a.min(0) + a.max(0)) / 2

    def grid(self, t=None):
        u, v = self.uv
        xyz = np.broadcast_arrays(*self.data(u, v))
        return np.stack(xyz, axis=-1).astype(float)

    def fade(self, g):
        """Opacity 0..1 of each grid point of a surface, from its rim."""
        ni, nj = g.shape[:2]
        if callable(self.rim):
            return np.clip(np.broadcast_to(self.rim(g[..., 0], g[..., 1], g[..., 2]), (ni, nj)), 0, 1)
        if self.rim <= 0:
            return np.ones((ni, nj))
        x, y = np.linspace(0, 1, ni)[:, None], np.linspace(0, 1, nj)[None, :]
        return np.clip(np.minimum(x, 1 - x) / self.rim, 0, 1) * np.clip(np.minimum(y, 1 - y) / self.rim, 0, 1)

    def place(self, pts, mid, t=None):
        return mid + (np.asarray(pts, float) - mid) * self.val("size", t) + self.val("at", t)

    def anchor(self):
        """The item's centre in 3-D, after every move so far."""
        return self.points3()[1] + self.val("at", math.inf)

    def shift(self, d):
        self.base["at"] = self.base["at"] + self.vec3(d)
        return self

    def scale(self, k, about=None):
        if about is not None:
            raise TypeError(f"{self.name}: a 3-D item scales about its own centre")
        self.base["size"] *= k
        return self

    def rotate(self, angle):
        raise TypeError(f"{self.name}: a 3-D item is turned by its points, or by turning the view")

    def outline(self, t=None):
        """Screen points along the item's edges, closer than 0.05: what a label has to stay clear of."""
        view = self.host
        d, mid = self.points3(t)
        lines = []
        if self.kind == "surface":
            g, seen = self.place(d, mid, t), self.fade(d) >= 0.2        # what fades out is nothing to avoid
            lines = [line[keep] for gg, mm in ((g, seen), (g.swapaxes(0, 1), seen.T)) for line, keep in zip(gg, mm)
                     if keep.any()]
        elif self.kind == "mesh":
            v = self.place(d, mid, t)
            lines = [v[[f[j], f[(j + 1) % len(f)]]] for f in self.faces for j in range(len(f))]
        elif self.kind in ("line", "polygon"):
            v = self.place(d, mid, t)
            lines = [np.vstack([v, v[:1]]) if self.kind == "polygon" else v]
        elif self.kind == "lines":
            lines = [self.place(seg, mid, t) for seg in d]
        else:
            pts, r = d
            a = np.linspace(0, 2 * math.pi, 48)
            P, z = view.camera(self.place(np.atleast_2d(pts), mid, t), t)
            k = r * self.val("size", t) * view.val("zoom", t)
            return np.vstack([p + k * np.c_[np.cos(a), np.sin(a)] for p in P])
        out = []
        for line in lines:
            P = view.camera(line, t)[0]
            out.append(P)
            for p, q in zip(P, P[1:]):
                n = int(np.linalg.norm(q - p) / 0.05)
                if n > 1:
                    out.append(p + (q - p) * np.linspace(0, 1, n)[1:-1, None])
        return np.vstack(out) if out else np.zeros((0, 2))

    def box(self, t=None):
        P = self.outline(t)
        if not len(P):
            raise ValueError(f"{self.name} has nothing visible to put a box round")
        return np.r_[P.min(0), P.max(0)]


def _lit(cos):
    """Brightness of a face from the cosine between its normal and the light: 1 (the colour asked for) for a face
    seen head on or turned to the light, down to 0.6 edge on."""
    return np.minimum(0.6 + 0.4 * np.maximum(cos, 0) / LIGHT[2], 1.0)


class View(Obj):
    """A 3-D window with Manim's camera angles (degrees): phi from the z axis, theta round it. phi=0, theta=-90
    looks down z. `zoom` scales, `pos` is where the 3-D origin lands, `dist` sets the perspective (0: none)."""
    def __init__(self, phi=65, theta=-45, zoom=1.0, pos=(0, 0), dist=0.0, name="view", **kw):
        super().__init__(pos=pos, name=name, **kw)
        self.base.update(phi=float(phi), theta=float(theta), zoom=float(zoom))
        self.dist, self.items = dist, []

    def box(self, t=None):
        return np.r_[self.val("pos", t), self.val("pos", t)]

    def rotation(self, t=None):
        a, b = math.radians(self.val("phi", t)), math.radians(self.val("theta", t) + 90)
        rz = np.array([[math.cos(b), math.sin(b), 0], [-math.sin(b), math.cos(b), 0], [0, 0, 1]])
        rx = np.array([[1, 0, 0], [0, math.cos(a), math.sin(a)], [0, -math.sin(a), math.cos(a)]])
        return rx @ rz

    def camera(self, pts, t=None):
        q = np.atleast_2d(np.asarray(pts, float)) @ self.rotation(t).T
        f = self.val("zoom", t) * (self.dist / (self.dist - q[:, 2]) if self.dist else np.ones(len(q)))
        return q[:, :2] * f[:, None] + self.val("pos", t), q[:, 2]

    def screen(self, p3, t=None):
        return self.camera(p3, t)[0][0]

    def pin(self, obj, p3, offset=(0, 0)):
        """Keep obj (a label: it stays facing the viewer) at the screen position of the 3-D point."""
        c = obj.center()
        for o in obj.leaves():
            rel = o.base["pos"] - c
            o.base["pos"] = rel
            o.follow = lambda: self.screen(p3) + xy(offset)
        return obj

    def label(self, obj, p3, side=UP, clear=None, gap=0.15):
        """Tie a label to a 3-D point (or a function giving one). It sits from the point towards `side` (screen
        direction), pushed out until it is `gap` clear of the items in `clear` (all of this view's by default), as
        the camera turns and they move."""
        d = np.asarray(side, float) / np.linalg.norm(side)
        c = obj.center()
        half = np.array([obj.width, obj.height]) / 2 + gap
        seen: dict = {}

        def place():
            t = NOW[0] if NOW[0] is not None else math.inf
            a = self.screen(p3() if callable(p3) else p3, t)
            items = self.items if clear is None else [x for o in clear for x in o.leaves()]
            key = (t, tuple(a))
            if key not in seen or t == math.inf:
                q = np.vstack([a[None], *[i.outline(t) for i in items]]) - a
                # the stretch of s for which point q is inside the box centred at s*d
                with np.errstate(divide="ignore", invalid="ignore"):
                    one, two = (q - half) / d, (q + half) / d
                lo, hi = np.minimum(one, two), np.maximum(one, two)
                for k in (0, 1):
                    if d[k] == 0:
                        inside = np.abs(q[:, k]) < half[k]
                        lo[:, k], hi[:, k] = np.where(inside, -np.inf, np.inf), np.where(inside, np.inf, -np.inf)
                enter, leave = lo.max(1), hi.min(1)
                seen.clear()
                seen[key] = max(0.0, float(leave[(enter < leave) & (leave > 0)].max()))
            return a + d * seen[key]
        for o in obj.leaves():
            o.base["pos"] = o.base["pos"] - c
            o.follow = place
        return obj

    def turn(self, theta=None, phi=None, zoom=None, dur=2.0, rate=smooth):
        def apply(t0, t1, s):
            for n, v in (("theta", theta), ("phi", phi), ("zoom", zoom)):
                if v is not None:
                    self.seg(n, t0, t1, float(v), rate)
        return Anim(dur, apply, [self])

    def _item(self, kind, data, color, stroke, fill=0.0, **kw):
        it = Item(self, kind, data, color, stroke, fill, **kw)
        self.items.append(it)
        return it

    def mesh(self, verts, faces, color=BLUE, fill=0.3, edges=WHITE, stroke=2.5, **kw):
        """A convex solid: vertices (N, 3) and faces as lists of vertex numbers. stroke=0: no edges."""
        it = self._item("mesh", np.asarray(verts, float), color, stroke, fill, **kw)
        it.faces, it.edge_color = faces, rgb(edges)
        return it

    def cuboid(self, center, size, color=BLUE, fill=0.3, edges=WHITE, stroke=2.5, angle=0.0, **kw):
        """A box of `size` (x, y, z), turned `angle` degrees about its own z axis."""
        v = np.array([[x, y, z] for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]) * np.array(size) / 2
        faces = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
        a = math.radians(angle)
        v = v @ np.array([[math.cos(a), math.sin(a), 0], [-math.sin(a), math.cos(a), 0], [0, 0, 1]])
        return self.mesh(v + np.array(center, float), faces, color, fill, edges, stroke, **kw)

    def cylinder(self, center, radius, height, color=BLUE, fill=0.25, sides=32, **kw):
        """Upright along z, shaded faces and no edges."""
        a = np.linspace(0, 2 * math.pi, sides, endpoint=False)
        ring = np.c_[radius * np.cos(a), radius * np.sin(a)]
        v = np.vstack([np.c_[ring, np.full(sides, z)] for z in (-height / 2, height / 2)]) + np.array(center, float)
        faces = [(i, (i + 1) % sides, (i + 1) % sides + sides, i + sides) for i in range(sides)]
        faces += [tuple(range(sides)), tuple(range(sides, 2 * sides))]
        return self.mesh(v, faces, color, fill, stroke=0, **kw)

    def line(self, p, q, color=WHITE, stroke=3, **kw):
        """A line; dash=(on, off) for a dashed one."""
        return self._item("line", np.array([p, q], float), color, stroke, **kw)

    def curve(self, pts, color=WHITE, stroke=3, **kw):
        return self._item("line", pts if callable(pts) else np.asarray(pts, float), color, stroke, **kw)

    def lines(self, segments, color=WHITE, stroke=2, **kw):
        """Many separate segments (K, 2, 3) as one item: a mesh. draw() reveals them in order."""
        return self._item("lines", segments if callable(segments) else np.asarray(segments, float), color, stroke, **kw)

    def polygon(self, pts, color=BLUE, fill=0.3, stroke=3, **kw):
        """A flat filled outline in space: a disc, a floor. floor=True keeps it under everything else."""
        return self._item("polygon", pts if callable(pts) else np.asarray(pts, float), color, stroke, fill, **kw)

    def surface(self, fn, u, v, n=(40, 40), color=BLUE, fill=0.3, grid=0, grid_color=None, stroke=1.6, rim=0.0, **kw):
        """fn(U, V) -> (x, y, z) arrays over u=(a, b), v=(c, d), smoothly shaded; fn may read Values. grid=k draws
        every k-th parameter line. rim: the outer fraction of the u, v range that fades out, or a function
        (x, y, z) -> opacity 0..1."""
        it = self._item("surface", fn, color, stroke, fill, **kw)
        it.uv = np.meshgrid(np.linspace(*u, n[0] + 1), np.linspace(*v, n[1] + 1), indexing="ij")
        it.every, it.rim = int(grid), rim
        it.grid_color = None if grid_color is None else rgb(grid_color)
        return it

    def heightfield(self, f, x, y, n=(40, 40), **kw):
        """The surface z = f(x, y)."""
        return self.surface(lambda u, v: (u, v, f(u, v)), x, y, n, **kw)

    def sphere(self, center, r=0.15, color=WHITE, **kw):
        return self._item("sphere", (np.array(center, float), r), color, 0, **kw)

    def points(self, pts, r=0.04, color=WHITE, **kw):
        return self._item("points", (np.asarray(pts, float), r), color, 0, **kw)

    def prims(self, t):
        va = self.alpha(t)
        if va <= 0.001:
            return []
        todo = []                                            # (depth, Prim)
        rot, zoom = self.rotation(t), self.val("zoom", t)
        for it in self.items:
            al, d = va * it.alpha(t), it.val("draw", t)
            if al <= 0.001 or d <= 0 or it.val("size", t) <= 0:
                continue
            made = self._surface(it, t, rot, al * d) if it.kind == "surface" else self._solid(it, t, rot, zoom, al, d)
            todo += [(-math.inf, p) for _, p in made] if it.floor else made
        return [p for _, p in sorted(todo, key=lambda x: x[0])]

    def _solid(self, it, t, rot, zoom, al, d):
        col, width = it.val("color", t), it.val("width", t) * 0.01
        common = dict(owner=it, clip=self.clip)
        data, mid = it.points3(t)
        todo = []
        if it.kind == "mesh":
            V = it.place(data, mid, t)
            P, _ = self.camera(V, t)
            Q = V @ rot.T
            inside, eye = Q.mean(0), np.array([0, 0, self.dist])
            front, depth = [], []
            edges: dict = {}
            for k, f in enumerate(it.faces):
                c = Q[list(f)].mean(0)
                n = np.cross(Q[f[1]] - Q[f[0]], Q[f[2]] - Q[f[0]])
                n = n / np.linalg.norm(n) * (1 if n @ (c - inside) > 0 else -1)
                front.append(float(n @ (eye - c if self.dist else np.array([0, 0, 1.0]))) > 1e-9)
                depth.append(c[2])
                a = al * it.val("fill", t) * d * (1.0 if front[k] else 0.6)
                todo.append((c[2], Prim("fill", [P[list(f)]], col * _lit(n @ LIGHT), a, **common)))
                for j in range(len(f)):
                    edges.setdefault(tuple(sorted((f[j], f[(j + 1) % len(f)]))), []).append(k)
            if width > 0:
                for (i, j), ks in edges.items():
                    seen = [k for k in ks if front[k]]
                    key = max(depth[k] for k in seen) if seen else min(depth[k] for k in ks)
                    todo.append((key + 1e-6, Prim("stroke", [trim(P[[i, j]], d)], it.edge_color,
                                                  al * (0.95 if seen else 0.28), width * (1 if seen else 0.7), **common)))
        elif it.kind == "line":
            P, z = self.camera(it.place(data, mid, t), t)
            todo.append((float(z.mean()), Prim("stroke", [trim(P, d)], col, al, width, dash=it.dash, **common)))
        elif it.kind == "lines":
            for seg in data[:int(round(d * len(data)))]:
                P, z = self.camera(it.place(seg, mid, t), t)
                todo.append((float(z.mean()), Prim("stroke", [P], col, al, width, dash=it.dash, **common)))
        elif it.kind == "polygon":
            P, z = self.camera(it.place(data, mid, t), t)
            depth = float(z.mean())
            if it.val("fill", t) > 0:
                todo.append((depth, Prim("fill", [P], col, al * it.val("fill", t) * d, **common)))
            if width > 0:
                todo.append((depth + 1e-6, Prim("stroke", [trim(np.vstack([P, P[:1]]), d)], col, al, width,
                                                dash=it.dash, **common)))
        else:
            pts, r = data
            P, z = self.camera(it.place(np.atleast_2d(pts), mid, t), t)
            for p, depth in zip(P, z):
                rr = r * it.val("size", t) * zoom * d * (self.dist / (self.dist - depth) if self.dist else 1)
                a = np.linspace(0, 2 * math.pi, 25)
                todo.append((float(depth) + (r if it.kind == "sphere" else 0), Prim(
                    "disc" if it.kind == "sphere" else "fill", [p + rr * np.c_[np.cos(a), np.sin(a)]], col, al,
                    **common)))
        return todo

    def _surface(self, it, t, rot, al):
        g, mid = it.points3(t)
        V = it.place(g, mid, t)
        ni, nj = V.shape[:2]
        P, depth = self.camera(V.reshape(-1, 3), t)
        P, depth = P.reshape(ni, nj, 2), depth.reshape(ni, nj)
        Q = V @ rot.T
        normal = np.cross(np.gradient(Q, axis=0), np.gradient(Q, axis=1))
        normal /= np.maximum(np.linalg.norm(normal, axis=2, keepdims=True), 1e-12)
        eye = (np.array([0, 0, self.dist]) - Q) if self.dist else np.array([0, 0, 1.0])
        normal *= np.where((normal * eye).sum(-1, keepdims=True) < 0, -1.0, 1.0)     # the side we see
        fade = it.fade(g)

        def quads(a):
            return (a[:-1, :-1] + a[1:, :-1] + a[1:, 1:] + a[:-1, 1:]) / 4
        col, fill = it.val("color", t), it.val("fill", t)
        shade, soft, far = _lit(quads(normal) @ LIGHT), quads(fade), quads(depth)
        corners = np.stack([P[:-1, :-1], P[1:, :-1], P[1:, 1:], P[:-1, 1:]], axis=2)
        todo = [(float(far[i, j]), Prim("facet", [corners[i, j]], col * shade[i, j], al * fill * soft[i, j],
                                        owner=it, clip=self.clip))
                for i in range(ni - 1) for j in range(nj - 1) if al * fill * soft[i, j] > 0.004]
        if it.every > 0:
            gc = np.minimum(col * 0.6 + 0.4, 1) if it.grid_color is None else it.grid_color
            width = it.val("width", t) * 0.01
            for axis, (pp, dd, ff) in enumerate(((P, depth, fade), (P.swapaxes(0, 1), depth.T, fade.T))):
                for k in range(it.every, pp.shape[0] - 1, it.every):
                    for m in range(pp.shape[1] - 1):
                        a = al * 0.75 * (ff[k, m] + ff[k, m + 1]) / 2
                        if a > 0.01:
                            todo.append((float(dd[k, m:m + 2].mean()) + 0.01,
                                         Prim("stroke", [pp[k, m:m + 2]], gc, a, width, owner=it, clip=self.clip)))
        return todo


# ---------------------------------------------------------------- scene, narration, checks, render
_MARK = re.compile(r"<bookmark\s+mark\s*=\s*['\"](\w*)['\"]\s*/>")


@dataclass
class Block:
    t0: float
    dur: float
    marks: dict
    audio: str


def _appear(obj, t):
    """Hidden before t."""
    obj.tracks.pop("on", None)
    obj.base["on"] = 0.0 if t > 0 else 1.0
    if t > 0:
        obj.seg("on", t, t, 1.0)


class Scene:
    """voice: a voiceovers folder (or a name under voice/ beside this file) for narrated scenes; cues={name: s}
    for a silent one. duration: total length (default: end of the last block or animation).
    height, width: frame in px; the scale stays 135 px a unit, so y reaches +-height / 270 and x +-width / 270.
    An upright phone video: width=1080, height=1920 (x +-4, y +-7.11)."""
    def __init__(self, voice=None, cues=None, duration=None, bg="#0f1117", height=1080, width=1920):
        global FH, PXH, FW, PXW
        self.file = sys._getframe(1).f_code.co_filename
        LIVES.clear()
        if height % 2 or width % 2:
            raise ValueError(f"frame {width} x {height} px: both must be even (H.264)")
        FW, PXW = (width / PPU, width) if width != 1920 else (14.222222, 1920)
        FH, PXH = height / PPU, height        # the scale PPU stays: only the frame grows
        self.cues, self.bg, self.fixed = dict(cues or {}), rgb(bg), duration
        self.objs: list = []
        self.blocks: list = []
        self.now, self.last_end, self.block = 0.0, 0.0, None
        self.log: list = []          # (t0, t1, objects, block index)
        self.missing: list = []
        self.voice = None
        if voice is not None:
            v, root = FsPath(voice), FsPath(os.environ.get("RENDER_ROOT") or FsPath.home() / "slab_render")
            tried = [v, FsPath(sys.argv[0]).resolve().parent / "voice" / v]
            if len(v.parts) == 2:
                tried.append(root / v.parts[0] / f"m_{v.parts[1]}" / "voiceovers")
            self.voice = next((d for d in tried if (d / "cache.json").exists()), None)
            if self.voice is None:
                raise FileNotFoundError(f"no cache.json for voice {voice!r} in {[str(d) for d in tried]}")
            self.cache = {e["input_data"]["input_text"]: e for e in json.loads((self.voice / "cache.json").read_text())}

    @contextmanager
    def say(self, text):
        """One narration block: cues are its <bookmark mark='x'/>, timed by the cached word timings."""
        spoken = " ".join(_MARK.sub("", text).split())
        if spoken not in self.cache:
            raise KeyError(f"narration not in {self.voice}/cache.json: {spoken[:80]!r}")
        e = self.cache[spoken]
        words = e["word_boundaries"]
        parts, marks, before = _MARK.split(text), {}, ""
        for k in range(1, len(parts), 2):
            before += parts[k - 1]
            off = len(" ".join(before.split()))
            w = next((w for w in words if w["text_offset"] >= off), words[-1])
            marks[parts[k]] = w["audio_offset"] / 1e7
        self.block = Block(self.now, words[-1]["audio_offset"] / 1e7, marks, str(self.voice / e["original_audio"]))
        self.blocks.append(self.block)
        yield self.block
        self.now = self.block.t0 + self.block.dur
        self.block = None

    def wait(self, d):
        self.now += d

    def cue(self, c):
        """Absolute time of a cue name (this block's bookmark, or a key of cues=) or of a number."""
        if not isinstance(c, str):
            return float(c)
        if self.block and c in self.block.marks:
            return self.block.t0 + self.block.marks[c]
        if c in self.cues:
            return float(self.cues[c])
        known = sorted({*self.cues, *(self.block.marks if self.block else ())})
        self.missing.append(Finding("cue", f"cue {c!r}", self.now, f"cue {c!r} does not exist; there are {known}"))
        return self.now

    def put(self, obj, t=None):
        """Register an object (a View for its items); it shows from time t (from now when not given)."""
        obj = obj.host or obj
        if obj not in self.objs:
            self.objs.append(obj)
            _appear(obj, self.now if t is None else t)

    def add(self, *objs):
        """Put objects on screen from now, with no animation."""
        for o in objs:
            for leaf in (o.leaves() or [o]):
                self.put(leaf)
        return objs[0]

    def at(self, cue, *anims, delay=0.0, lag=0.0, dur=None):
        """Start anims on a cue (+delay), each `lag` seconds after the one before. dur overrides theirs."""
        start = self.cue(cue) + delay
        self.last_end = start
        for i, a in enumerate(anims):
            t0 = start + i * lag
            t1 = t0 + (a.dur if dur is None else dur)
            for o in a.objs:
                if isinstance(o, Value):                       # not drawn
                    continue
                if o.host:                                     # a View's item
                    self.put(o, t0)
                    if a.enters:
                        _appear(o, t0)
                elif o not in self.objs:
                    self.put(o, 0 if o in a.source else t0)
                elif a.enters and not o.tracks.get("opacity") and not o.tracks.get("draw"):
                    _appear(o, t0)
            a.apply(t0, t1, self)
            self.log.append((t0, t1, a.objs, len(self.blocks) - 1 if self.block else None))
            self.last_end = max(self.last_end, t1)
        return self.last_end

    def then(self, *anims, **kw):
        """Start when the previous at() or then() has finished."""
        return self.at(self.last_end, *anims, **kw)

    @property
    def duration(self):
        if self.fixed is not None:
            return self.fixed
        if self.blocks:
            return self.now
        return max([self.now, *(t1 for _, t1, _, _ in self.log)])

    def prims(self, t):
        NOW[0] = t
        try:
            return [p for o in sorted(self.objs, key=lambda o: o.z) for p in o.prims(t)]
        finally:
            NOW[0] = None

    def sample_times(self):
        ts = [*np.arange(0, self.duration, 0.5), *self.cues.values()]
        ts += [b.t0 + m for b in self.blocks for m in b.marks.values()]
        for t0, t1, _, _ in self.log:
            ts += [(t0 + t1) / 2, t1]
        end = self.duration - 1 / FPS
        return sorted({round(min(max(float(t), 0), end), 4) for t in ts})

    def check(self):
        found: dict = {}

        def add(rule, obj, t, message, other=""):
            if rule not in obj.silenced:
                found.setdefault((rule, obj.name, other), Finding(rule, obj.name, t, message))
        for live, file, line in LIVES:            # a shared file may hold some that only another scene shows
            if file == self.file and not (live.host or live) in self.objs:
                add("unused", live, 0.0, f"the Live made on line {line} is never shown: s.add() it or animate it", str(line))
        for k, (t0, t1, objs, block) in enumerate(self.log):
            if not objs:
                continue
            if block is None:
                limit, what = self.duration, "the end of the scene"
            else:
                b = self.blocks[block]
                limit, what = (self.blocks[block + 1].t0 if block + 1 < len(self.blocks) else self.duration), "the next narration block"
            if t1 > limit + 0.5 / FPS and not any("overrun" in o.silenced for o in objs):
                add("overrun", objs[0], t0, f"animation ends at {t1:.2f}s, after {what} at {limit:.2f}s")
        for t in self.sample_times():
            self._check_frame(t, add)
        return [*self.missing, *sorted(found.values(), key=lambda f: f.t)]

    def _check_frame(self, t, add):
        glyphs, lines, fills, outlines, at = [], [], [], [], []
        half = np.array([FW, FH]) / 2
        for order, p in enumerate(self.prims(t)):
            if p.alpha < 0.12 or not p.contours:
                continue
            b = p.ink if p.text is not None else bbox_of(p.contours)
            if p.clip:
                b = np.r_[np.maximum(b[:2], p.clip[:2]), np.minimum(b[2:], p.clip[2:])]
                if (b[2:] < b[:2]).any():
                    continue
            o = p.owner
            if (b[:2] < -half - 0.01).any() or (b[2:] > half + 0.01).any():
                add("frame", o, t, f"reaches x {b[0]:.2f}..{b[2]:.2f}, y {b[1]:.2f}..{b[3]:.2f}; the frame is "
                                   f"+-{half[0]:.2f}, +-{half[1]:.0f}")
            if p.text is None and not p.morph:
                if p.kind in ("fill", "disc", "facet", "image") and not getattr(o, "is_head", False):
                    fills.append((order, p, b))
                if p.kind == "stroke" and getattr(o, "closed", False):
                    outlines.append(p)
            if p.text is not None and p.kind == "fill" and not p.morph:
                glyphs.append((p, b))
                at.append(order)
                phone = float(os.environ.get("CKIT_PHONE_WIDTH", 0))
                if p.size < MIN_SIZE - 0.01 or phone and p.size * phone / PXW < MIN_PHONE_PX:
                    add("size", p.text, t, f"size {p.size:.0f} is below {MIN_SIZE:.0f}" if p.size < MIN_SIZE - 0.01 else
                        f"size {p.size:.0f} is {p.size * phone / PXW:.1f} px at {phone:.0f} px wide, under "
                        f"{MIN_PHONE_PX:.0f} px: use {math.ceil(MIN_PHONE_PX * PXW / phone)} or more")
                    if "size" in o.silenced:
                        continue
            elif p.text is None and not p.morph and (p.kind == "stroke" or getattr(p.owner, "is_head", False)):
                lines.append(p)
        if not glyphs:
            return
        G = np.array([b for _, b in glyphs])
        texts = [p.text for p, _ in glyphs]
        ids = np.array([id(x) for x in texts])
        m = 0.02
        hit = ((G[:, None, 0] < G[None, :, 2] - m) & (G[None, :, 0] < G[:, None, 2] - m) &
               (G[:, None, 1] < G[None, :, 3] - m) & (G[None, :, 1] < G[:, None, 3] - m) & (ids[:, None] != ids[None]))
        for i, j in zip(*np.nonzero(np.triu(hit))):
            a, b = glyphs[i][0], glyphs[j][0]
            if "overlap" not in a.owner.silenced | b.owner.silenced:
                add("overlap", texts[i], t, f"over {texts[j].name}", other=texts[j].name)
        inner = G + np.array([1, 1, -1, -1]) * np.minimum(0.03, (G[:, 2:] - G[:, :2]).min(1) * 0.2)[:, None]

        self._check_words(glyphs, t, add)

        # a filled thing over a label: drawn on top of it, or under only part of it (a panel holding it is fine)
        for order, p, b in fills:
            if "cover" in p.owner.silenced:
                continue
            near = np.nonzero((inner[:, 0] < b[2]) & (inner[:, 2] > b[0]) & (inner[:, 1] < b[3]) & (inner[:, 3] > b[1]))[0]
            for i in near:
                q = glyphs[i][0]
                if "cover" in q.owner.silenced:
                    continue
                corners = inner[i][[[0, 1], [2, 1], [2, 3], [0, 3]]]
                for poly in p.contours:
                    closed = np.vstack([poly, poly[:1]])
                    inside = _inside(corners, poly)
                    if not (inside.any() or _hits_box(closed[:-1], closed[1:], inner[i])):
                        continue
                    if order > at[i] or not inside.all():
                        add("cover", p.owner, t, f"covers {texts[i].name}", other=texts[i].name)

        # labels too close: to each other, or to the outline of a box
        dx = np.maximum(0, np.maximum(G[:, None, 0] - G[None, :, 2], G[None, :, 0] - G[:, None, 2]))
        dy = np.maximum(0, np.maximum(G[:, None, 1] - G[None, :, 3], G[None, :, 1] - G[:, None, 3]))
        close = (np.hypot(dx, dy) < MIN_GAP - 1e-6) & (ids[:, None] != ids[None]) & ~hit
        over = {frozenset((ids[i], ids[j])) for i, j in zip(*np.nonzero(hit))}      # the overlap rule's already
        for i, j in zip(*np.nonzero(np.triu(close))):
            a, b = glyphs[i][0], glyphs[j][0]
            if frozenset((ids[i], ids[j])) in over:
                continue
            if "gap" not in a.owner.silenced | b.owner.silenced:
                add("gap", texts[i], t, f"{np.hypot(dx[i, j], dy[i, j]):.2f} from {texts[j].name}", other=texts[j].name)
        for p in outlines:
            if "gap" in p.owner.silenced or getattr(p.owner, "highlight", False):
                continue                            # a Surround is meant to hug what it frames
            for pts in p.contours:
                if len(pts) < 2:
                    continue
                lo, hi = pts.min(0) - MIN_GAP - p.width, pts.max(0) + MIN_GAP + p.width
                near = np.nonzero((G[:, 0] < hi[0]) & (G[:, 2] > lo[0]) & (G[:, 1] < hi[1]) & (G[:, 3] > lo[1]))[0]
                for i in near:
                    q = glyphs[i][0]
                    if "gap" in q.owner.silenced or _hits_box(pts[:-1], pts[1:], G[i]):
                        continue                    # an outline through a label is the crossing rule's
                    gap = _clearance(pts, G[i]) - p.width / 2
                    if gap < MIN_GAP - 1e-6:
                        add("gap", texts[i], t, f"{max(gap, 0):.2f} from the edge of {p.owner.name}", other=p.owner.name)
        if not lines:
            return
        for p in lines:
            if "crossing" in p.owner.silenced:
                continue
            cs = [c if p.kind == "stroke" else np.vstack([c, c[:1]]) for c in p.contours if len(c) > 1]
            a = np.vstack([c[:-1] for c in cs] or [np.zeros((0, 2))])
            b = np.vstack([c[1:] for c in cs] or [np.zeros((0, 2))])
            if p.clip:
                keep = ((a >= p.clip[:2]) & (a <= p.clip[2:])).all(1)
                a, b = a[keep], b[keep]
            if not len(a):
                continue
            lo, hi = np.minimum(a, b).min(0), np.maximum(a, b).max(0)
            near = np.nonzero((inner[:, 0] < hi[0]) & (inner[:, 2] > lo[0]) & (inner[:, 1] < hi[1]) & (inner[:, 3] > lo[1]))[0]
            for i in near:
                if "crossing" not in glyphs[i][0].owner.silenced and _hits_box(a, b, inner[i]):
                    x, y = (inner[i][:2] + inner[i][2:]) / 2
                    add("crossing", p.owner, t, f"crosses {texts[i].name} at ({x:.1f}, {y:.1f})", other=texts[i].name)

    def _check_words(self, glyphs, t, add):
        """Two labels that read as one line (runon), and sums on screen that are false (sum)."""
        lines: dict = {}
        for p, b in glyphs:
            _, box, col, a = lines.get(id(p.text), (p.text, b, p.color, 1.0))
            lines[id(p.text)] = (p.text, np.r_[np.minimum(box[:2], b[:2]), np.maximum(box[2:], b[2:])], col, min(a, p.alpha))
        rows = [r for r in lines.values() if r[3] >= 0.5 and "\n" not in r[0].words]
        after = {}                                                           # the label that follows each on its line
        for i, (x, a, ca, _) in enumerate(rows):
            for j, (y, b, cb, _) in enumerate(rows):
                gap, shared = b[0] - a[2], min(a[3], b[3]) - max(a[1], b[1])
                if i == j or gap < 0 or gap > 0.5 or shared < 0.35 * min(a[3] - a[1], b[3] - b[1]):
                    continue
                if gap < after.get(i, (0.5, 0))[0]:
                    after[i] = (gap, j)
                em = min(x.size, y.size) / 96
                if (MIN_GAP <= gap < 1.5 * em and np.abs(ca - cb).max() < 0.25 and _WORD.search(x.words) and _WORD.search(y.words)
                        and "runon" not in x.silenced | y.silenced):
                    add("runon", x, t, f"reads on into {y.name}, {gap:.2f} to its right", other=y.name)
        starts = set(range(len(rows))) - {j for _, j in after.values()}
        for i in starts:
            x, said, seen = rows[i][0], rows[i][0].words, {i}
            while i in after and after[i][1] not in seen:
                i = after[i][1]
                seen.add(i)
                said += " " + rows[i][0].words
            for false in _false_sums(said):
                if not any("sum" in rows[k][0].silenced for k in seen):
                    add("sum", x, t, false, other=false)

    # ---------------- drawing
    def paint(self, c, t):
        c.identity_matrix()
        c.set_source_rgb(*self.bg)
        c.paint()
        c.translate(PXW / 2, PXH / 2)
        c.scale(PPU, -PPU)
        c.set_line_cap(cairo.LINE_CAP_ROUND)
        c.set_line_join(cairo.LINE_JOIN_ROUND)
        for p in self.prims(t):
            if p.alpha <= 0.001:
                continue
            c.save()
            if p.clip:
                c.rectangle(p.clip[0], p.clip[1], p.clip[2] - p.clip[0], p.clip[3] - p.clip[1])
                c.clip()
            c.new_path()
            if p.kind == "image":
                (x0, y0), (x1, y1), (x2, y2), _ = p.contours[0]
                w, h = p.image.get_width(), p.image.get_height()
                # image pixel (0, 0) goes to the top left corner
                c.transform(cairo.Matrix((x1 - x0) / w, (y1 - y0) / w, (x1 - x2) / h, (y1 - y2) / h,
                                         x0 + x2 - x1, y0 + y2 - y1))
                c.set_source_surface(p.image, 0, 0)
                c.paint_with_alpha(p.alpha)
                c.restore()
                continue
            for pts in p.contours:
                if len(pts) < 2:
                    continue
                c.move_to(*pts[0])
                for q in pts[1:]:
                    c.line_to(*q)
                if p.kind != "stroke":
                    c.close_path()
            if p.kind == "facet":
                # neighbours must not overlap or leave seams: opaque ones are widened a hair, see-through ones are
                # filled without anti-aliasing (every pixel then belongs to exactly one of them)
                c.set_source_rgba(*np.clip(p.color, 0, 1), p.alpha)
                if p.alpha >= 0.99:
                    c.fill_preserve()
                    c.set_line_width(0.008)
                    c.stroke()
                else:
                    c.set_antialias(cairo.ANTIALIAS_NONE)
                    c.fill()
                c.restore()
                continue
            if p.kind == "disc":
                b = bbox_of(p.contours)
                r = (b[2] - b[0]) / 2
                g = cairo.RadialGradient(b[0] + 0.7 * r, b[1] + 1.3 * r, 0.05 * r, b[0] + r, b[1] + r, r)
                g.add_color_stop_rgba(0, *np.minimum(p.color + 0.6, 1), p.alpha)
                g.add_color_stop_rgba(1, *(p.color * 0.65), p.alpha)
                c.set_source(g)
                c.fill()
            else:
                c.set_source_rgba(*np.clip(p.color, 0, 1), p.alpha)
                if p.kind == "fill":
                    c.fill()
                else:
                    c.set_line_width(p.width)
                    c.set_dash(list(p.dash))
                    c.stroke()
            c.restore()

    def surface(self):
        s = cairo.ImageSurface(cairo.FORMAT_ARGB32, PXW, PXH)
        return s, cairo.Context(s)

    def frame(self, t):
        """The frame at time t as an (H, W, 4) BGRA array."""
        s, c = self.surface()
        self.paint(c, t)
        s.flush()
        return np.frombuffer(bytes(s.get_data()), np.uint8).reshape(PXH, PXW, 4)

    def still(self, t, path=None):
        path = path or f"out/s_{t:g}.png"
        FsPath(path).parent.mkdir(parents=True, exist_ok=True)
        s, c = self.surface()
        self.paint(c, t)
        s.write_to_png(str(path))
        return path

    def sheet(self, times=None, path="out/sheet.png", cols=4):
        times = times or [float(x) for x in (np.arange(16) + 0.5) * self.duration / 16]
        w, h = PXW // cols, PXH // cols
        out = cairo.ImageSurface(cairo.FORMAT_ARGB32, cols * w, -(-len(times) // cols) * h)
        o = cairo.Context(out)
        s, c = self.surface()
        for i, t in enumerate(times):
            self.paint(c, t)
            o.save()
            o.translate(i % cols * w, i // cols * h)
            o.scale(1 / cols, 1 / cols)
            o.set_source_surface(s, 0, 0)
            o.paint()
            o.set_source_rgb(1, 1, 0)
            o.set_font_size(44)
            o.move_to(12, 1064)
            o.show_text(f"{t:.2f}")
            o.set_source_rgb(0.5, 0, 0)
            o.set_line_width(4)
            o.rectangle(0, 0, PXW, PXH)
            o.stroke()
            o.restore()
        FsPath(path).parent.mkdir(parents=True, exist_ok=True)
        out.write_to_png(path)
        return path

    def _encode(self, first, last, path):
        cmd = [_ffmpeg(), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgra", "-s", f"{PXW}x{PXH}",
               "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-crf", "16", "-preset", "medium", "-threads", "1",
               # HD players read an untagged file as BT.709: convert to it and tag it, or every colour shifts
               "-vf", "scale=out_color_matrix=bt709:out_range=tv:flags=accurate_rnd+full_chroma_int", "-colorspace", "bt709",
               "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv", "-pix_fmt", "yuv420p", str(path)]
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
        s, c = self.surface()
        for i in range(first, last):
            self.paint(c, i / FPS)
            s.flush()
            p.stdin.write(bytes(s.get_data()))
        p.stdin.close()
        if p.wait():
            raise RuntimeError(f"ffmpeg exited {p.returncode} on {path}")

    def render(self, out="out/final.mp4", jobs=None):
        """Frames split over processes, joined, narration laid under."""
        import multiprocessing as mp
        out = FsPath(out)
        parts = out.parent / f"{out.stem}_parts"
        parts.mkdir(parents=True, exist_ok=True)
        n = round(self.duration * FPS)
        jobs = jobs or int(os.environ.get("JOB_THREADS", 0)) or os.process_cpu_count()
        chunk = max(-(-n // (jobs * 3)), 30)
        work = [(i, min(i + chunk, n), parts / f"p{i:06d}.mp4") for i in range(0, n, chunk)]
        global _RENDERING
        _RENDERING = self
        if "fork" in mp.get_all_start_methods():
            with mp.get_context("fork").Pool(jobs) as pool:
                pool.map(_encode_part, work, chunksize=1)
        else:
            print("this system cannot fork: rendering in one process", flush=True)
            for w in work:
                _encode_part(w)
        listing = parts / "list.txt"
        listing.write_text("".join(f"file '{p.name}'\n" for _, _, p in work))
        cmd = [_ffmpeg(), "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(listing)]
        for b in self.blocks:
            cmd += ["-i", b.audio]
        if self.blocks:
            delays = "".join(f"[{i + 1}:a]adelay={round(b.t0 * 1000)}:all=1[a{i}];" for i, b in enumerate(self.blocks))
            mix = "".join(f"[a{i}]" for i in range(len(self.blocks)))
            cmd += ["-filter_complex", f"{delays}{mix}amix=inputs={len(self.blocks)}:normalize=0,apad[a]", "-map", "0:v",
                    "-map", "[a]", "-c:a", "aac", "-b:a", "160k", "-shortest"]
        cmd += ["-c:v", "copy", "-t", f"{n / FPS}", str(out)]
        subprocess.run(cmd, check=True)
        for _, _, p in work:
            p.unlink()
        listing.unlink()
        parts.rmdir()
        print(f"{n} frames, {len(self.blocks)} narration clips -> {out}")
        return out

    def main(self, argv=None):
        """check | stills T.. | sheet [T..] | render [out.mp4]. Every mode but stills and sheet exits 1 on a finding."""
        mode, *args = argv or sys.argv[1:] or ["check"]
        if mode == "stills":
            for t in args:
                print(self.still(float(t)))
        elif mode == "sheet":
            print(self.sheet([float(a) for a in args] or None))
        elif mode in ("check", "render"):
            found = self.check()
            for f in found:
                print(f)
            print(f"checks: {len(found)} finding(s), {len(self.sample_times())} frames sampled")
            if found:
                sys.exit(1)
            if mode == "render":
                self.render(*args)
        else:
            sys.exit(f"unknown mode {mode!r}: check, stills, sheet, render")


_RENDERING = None


def _ffmpeg():
    exe = os.environ.get("FFMPEG") or shutil.which("ffmpeg")
    if not exe:
        raise FileNotFoundError("no ffmpeg: set FFMPEG or put it on PATH")
    return exe


def _encode_part(work):
    _RENDERING._encode(*work)


_WORD = re.compile(r"[^\W\d_]{3}")
_NUM = r"[-\u2212]?\d+(?:\.\d+)?"
_SUM = re.compile(rf"(?<![\w.^)/*\u00d7\u00f7+\u2212-])(?<![/*\u00d7\u00f7+\u2212-] )({_NUM}(?:\s*[-+/*\u2212\u00d7\u00f7]\s*{_NUM})+)\s*=\s*({_NUM})(?![\w.]*[\w(^])(?!\s*[-+/*\u2212\u00d7\u00f7])")


def _false_sums(words: str) -> list[str]:
    """The sums of plain numbers in a line of text whose right side is wrong at the precision it is written to:
    '12 / 3 = 3.999' is, '11.998 / 3 = 3.999' is not."""
    out = []
    for left, right in _SUM.findall(words):
        value = 0.0
        for sign, term in re.findall(r"(^|(?<=[\d\s])[-+\u2212](?=\s*\d))\s*([^+\u2212-]+|[-\u2212][^+\u2212-]+)", left):
            first, *rest = re.split(r"([/*\u00d7\u00f7])", term.replace("\u2212", "-"))
            v = float(first)
            for op, n in zip(rest[::2], rest[1::2]):
                v = v * float(n) if op in "*\u00d7" else v / float(n)
            value += -v if sign in ("-", "\u2212") else v
        digits = len(right.partition(".")[2])
        if abs(value - float(right.replace("\u2212", "-"))) > 0.5000001 * 10 ** -digits:
            out.append(f"{left} = {right} is false: it is {value:.6g}")
    return out


def _inside(points, poly):
    """Which points lie inside the polygon (even-odd)."""
    a, b = poly, np.roll(poly, -1, 0)
    x, y = points[:, 0:1], points[:, 1:2]
    with np.errstate(divide="ignore", invalid="ignore"):
        cut = ((a[:, 1] > y) != (b[:, 1] > y)) & (x < a[:, 0] + (y - a[:, 1]) * (b[:, 0] - a[:, 0]) / (b[:, 1] - a[:, 1]))
    return cut.sum(1) % 2 == 1


def _clearance(pts, box):
    """Distance from a box to a polyline that does not enter it."""
    corners = box[[[0, 1], [2, 1], [2, 3], [0, 3]]]
    a, d = pts[:-1], np.diff(pts, axis=0)
    u = np.clip(((corners[:, None] - a) * d).sum(-1) / np.maximum((d * d).sum(-1), 1e-12), 0, 1)
    to_segments = np.linalg.norm(corners[:, None] - a - u[..., None] * d, axis=-1).min()
    to_box = np.hypot(*np.maximum(0, np.maximum(box[:2] - pts, pts - box[2:])).T).min()
    return float(min(to_segments, to_box))


def _hits_box(a, b, box):
    """Does any segment a[i]-b[i] enter the box? (slab clipping)"""
    d = b - a
    d = np.where(np.abs(d) < 1e-12, 1e-12, d)
    t0, t1 = (box[:2] - a) / d, (box[2:] - a) / d
    enter, leave = np.minimum(t0, t1).max(1), np.maximum(t0, t1).min(1)
    return bool(((enter <= leave) & (leave >= 0) & (enter <= 1)).any())
