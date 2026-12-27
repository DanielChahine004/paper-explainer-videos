"""The carbon-beam trial scene (trial_scene.py) written with ckit: python demo.py check|render|stills T..|sheet"""
import json
import math
from pathlib import Path

import numpy as np

from ckit import *

CFG = json.loads((Path(__file__).parent / "demo_cues.json").read_text())
s = Scene(cues=CFG["cues"], duration=CFG["duration"], bg="#000000")
C = s.cues
DOSE, ORANGE, GREEN, GREY, PROTON, PHOTON = "#58c4dd", "#ff862f", "#83c167", "#9a9a9a", "#fc6255", "#ffff00"


def dose(x, R):
    before = 0.3 + 0.7 * np.exp(-((x - R) / 4) ** 2) + 0.25 * np.exp(-np.maximum(R - x, 0) / 12)
    after = 0.95 * np.exp(-((x - R) / 2) ** 2) + 0.3 * np.exp(-np.maximum(x - R, 0) / 3)
    return np.where(x <= R, before, after) / 1.25


def proton(x, R):
    before = 0.3 + 0.35 * np.exp(-((x - R) / 6) ** 2) + 0.25 * np.exp(-np.maximum(R - x, 0) / 12)
    return np.where(x <= R, before, 0.60 * np.exp(-((x - R) / 3) ** 2)) / 1.25


# ---- equation
title = Text("Why a carbon beam stops", 56).move_to((0, 3.45))
EQ = r"- (upright(d) E)/(upright(d) x) = K {{q|%s}}/beta^2"
e1 = Math(EQ % "z^2", 100)
e2, e3 = (Math(EQ % q, 100, colors={"q": ORANGE}) for q in ("6^2", "36"))
b1, b2, b3 = (Surround(e.part("q"), ORANGE, buff=0.07) for e in (e1, e2, e3))
s.at("title", fade_in(title))
s.at("eq", write(e1, 1.6))
s.at("charge", draw(b1), recolor(e1.part("q"), ORANGE, 0.8))
s.at("swap", morph(e1, e2, 0.8), morph(b1, b2, 0.8))
s.at("swap", morph(e2, e3, 0.8), morph(b2, b3, 0.8), delay=1.0)
small = Group(e3, b3)
s.at("axes", resize(small, 0.46, 1.1, to=(-5.1, 2.5)))
s.at("zoom", fade_out(title, dur=0.6), fade_out(small, dur=0.6))

# ---- plot
R, tip, zoom = Value(150), Value(0), Value(0)
BOX = dict(width=11.85, height=4.37, pos=(0.3, -0.63))


def window():
    w = 200 * (80 / 200) ** zoom()
    x0 = 100 * (200 - w) / 120
    return x0, x0 + w


def ax():
    return Axes(window(), (0, 1), **BOX)


frame = Axes((0, 200), (0, 1), y_ticks=(0, 0.5, 1), size=32, **BOX)
ylab = Text("relative dose", 40, GREY).rotate(math.pi / 2).move_to((-6.6, -0.63))
xlab = Text("depth (mm)", 40, GREY).move_to((0.3, -3.65))


def xticks():
    a, out = ax(), []
    z = zoom()
    for values, alpha in ((range(0, 201, 50), 1 - min(z / 0.35, 1)), (range(100, 181, 20), max((z - 0.65) / 0.35, 0))):
        for d in values:
            if window()[0] - 0.01 <= d <= window()[1] + 0.01 and alpha > 0:
                p = a.p(d, 0)
                out.append(Group(Line(p, p + (0, -0.09), GREY, 3), Text(str(d), 32, GREY).move_to(p + (0, -0.34))).set_opacity(alpha))
    return out


def band():
    a = ax()
    (x0, y0), (x1, y1) = a.p(140, 0), a.p(155, 1)
    return Rect(x1 - x0, y1 - y0, GREEN, fill=0.24, stroke=0, pos=((x0 + x1) / 2, (y0 + y1) / 2))


def curves():
    a, r = ax(), R()
    end = min(tip(), window()[1])
    kink = (r, r + 1e-9)
    # dashed proton curve: the two plateaus coincide
    return [a.curve(lambda x: dose(x, r), DOSE, 6, x1=end, extra=kink),
            a.curve(lambda x: proton(x, r), PROTON, 6, x1=end, extra=kink, dash=(0.13, 0.12))]


def carbon_label():
    a, r = ax(), R()
    x = np.linspace(r - 20, r, 2000)
    edge = x[np.argmax(dose(x, r) >= 0.83)]
    right = min(a.p(edge, 0)[0] - 0.16, a.p(140, 0)[0] - 0.12)
    t = Text("carbon", 40, DOSE)
    return t.move_to((right - t.width / 2, a.p(r, 0.86)[1]))


def proton_label():
    a, t = ax(), Text("proton", 40, PROTON)
    return t.move_to(a.p(R() + 5, 0.32) + (0.13 + t.width / 2, 0))


gridlines = Group(frame, ylab, xlab)
ticks, curve, carbon, pro = Live(xticks), Live(curves), Live(carbon_label), Live(proton_label)
tumour = Live(band, z=-1)
tlabel = Live(lambda: Text("tumour", 40, GREEN).next_to((ax().p(155, 0.93)), RIGHT, 0.13))
rlabel = Live(lambda: Text(f"R = {R():.0f} mm", 40).move_to((ax().p(R(), 0)[0], 1.84)))
ion = Live(lambda: Dot(ax().p(tip(), float(dose(tip(), R()))), 0.1))
s.at("axes", draw(frame), fade_in(ylab), fade_in(xlab), fade_in(ticks), delay=0.2)
s.at("trace", tip.to(200, 3.0))
s.add(curve)                                          # empty until the trace starts
s.at("trace", fade_in(ion, dur=0.1))
s.at("trace", fade_out(ion, dur=0.5), delay=3.0)
s.at("trace", fade_in(carbon), fade_in(pro), delay=2.4)
s.at("energy", R.to(110, 1.5), fade_in(rlabel, dur=0.5))
s.at("energy", R.to(150, 1.5), delay=1.5)
s.at("tumour", fade_in(tumour), fade_in(tlabel))
s.at("zoom", zoom.to(1.0, 1.5))


# ---- nuclei and photons
def zx(d):
    """Position of depth d on the axis once the zoom is complete."""
    return Axes((100, 180), (0, 1), **BOX).p(d, 0)[0]


DEPTHS = np.linspace(105, 150, 12)
NY = -2.44
nuclei = [Dot((zx(d), NY), 0.096, ORANGE) for d in DEPTHS]
s.at("nuclei", *[fade_in(n, dur=0.5) for n in nuclei], lag=0.085)


def photon(p0, direction, head):
    def make():
        h = head()
        far = min(((lim if direction[k] > 0 else -lim) - p0[k]) / direction[k] for k, lim in ((0, FW / 2), (1, FH / 2)))
        front = (far + 2.9) * h
        back = max(front - 2.4, 0)
        if front - back < 0.01:
            return []
        return [Curve(wavy(p0 + direction * back, p0 + direction * front, 0.096, 0.41), PHOTON, 5)]
    return ok(Live(make), "frame")


photons = []
for k, (i, deg) in enumerate([(2, -112), (6, -100), (9, -135)]):
    p0 = np.array([zx(DEPTHS[i]), NY])
    up = np.array([math.cos(math.radians(deg)), -math.sin(math.radians(deg))])
    head = Value(0)
    for d in (up, -up):
        photons.append(photon(p0, d, head))
        s.add(photons[-1])
    s.at("photons", head.to(1, 1.4), delay=0.8 * k)

s.at("solid", fade_out(Group(gridlines, ticks, curve, carbon, pro, tumour, tlabel, rlabel, *nuclei, *photons), dur=0.6))

# ---- 3D: three 40 x 20 x 20 mm crystals, 4 mm apart, x along the row, z up
view = View(phi=68, theta=60, zoom=11 / 135, dist=400, pos=(0, 0.22))
SIZE, STOP = np.array([40.0, 20, 20]), np.array([-4.0, 0, 0])
crystals = [view.cuboid((k * 44, 0, 0), SIZE, "#5a8ccc", fill=0.3) for k in (-1, 0, 1)]
i = np.arange(30) + 0.5
y, az = 1 - i / 15, i * math.pi * (3 - math.sqrt(5))
dirs = np.c_[np.sqrt(1 - y * y) * np.cos(az), -np.sqrt(1 - y * y) * np.sin(az), y]
ends = [STOP + d * np.min((SIZE / 2 - np.sign(d) * STOP) / np.abs(d)) for d in dirs]
rays = [view.line(STOP, e, "#00ffff", 2.5) for e in ends]
tips = view.points(ends, 0.35, "#00ffff")


def block_name():
    low = min(view.camera(c.data)[0][:, 1].min() for c in crystals)
    return Text("crystals", 48).move_to((0, low - 0.6))


name, beam = Live(block_name), Value(0)


def incoming():
    px, py = view.screen(STOP)
    u = beam()
    if u <= 0:
        return []
    pts = wavy((-7.4, py), (px, py), 0.096, 0.41, n=600)
    pts[:, 1] = py + (pts[:, 1] - py) * np.clip((px - pts[:, 0]) / 0.3, 0, 1)
    return [Curve(pts[pts[:, 0] <= -7.4 + (px + 7.4) * u], PHOTON, 5)]


stream = ok(Live(incoming, z=1), "frame")
hit = Live(lambda: Dot(view.screen(STOP), 0.08, PHOTON), z=1)
s.at("solid", fade_in(view, dur=0.8), fade_in(name, dur=0.8), delay=0.4)
s.at("turn", view.turn(theta=-60, dur=3.0))
s.add(stream)
s.at("pair", beam.to(1, 1.0))
s.at("pair", fade_in(hit, dur=0.2), delay=0.9)
s.at("pair", *[draw(r) for r in rays], fade_in(tips, dur=1.0), delay=1.0)
s.at("end", fade_out(view, dur=1.4), fade_out(name, dur=1.4), fade_out(stream, dur=1.4), fade_out(hit, dur=1.4))

if __name__ == "__main__":
    s.main()
