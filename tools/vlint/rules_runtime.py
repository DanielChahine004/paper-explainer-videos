"""Runtime rules: called by the Monitor inside a rendering scene. Each gets (monitor, event, payload) and yields
(key, message); a key is reported once per scene. Events: "pre_play" (before each play, payload anims), "play" (after
each play, payload anims), "vo_open"
(text), "cue" (mark), "vo_close", "end". They read the real mobjects, so they catch what the script can't show:
where things ended up and whether they can be seen."""
import re
import sys

from .core import opt, rule
from .runtime import walk
from .script import MARK


class _M:
    """manim, imported on first use, so the rule list loads (vlint rules, selftest) where manim is not installed."""
    def __getattr__(self, k):
        import manim
        if k == "AbstractImageMobject":
            from manim.mobject.types.image_mobject import AbstractImageMobject
            return AbstractImageMobject
        return getattr(manim, k)


M = _M()


def TEXTS():
    return (M.Text, M.MarkupText, M.SingleStringMathTex, M.MathTex, M.Paragraph)


def visibility(m):
    """Highest opacity anywhere in m's family (images: their alpha channel)."""
    best = 0.0
    for sm in m.get_family():
        if isinstance(sm, M.AbstractImageMobject):
            pa = getattr(sm, "pixel_array", None)
            if pa is not None and pa.ndim == 3 and pa.shape[2] == 4:
                best = max(best, pa[..., 3].max() / 255.0)
            else:
                best = max(best, 1.0)
        elif isinstance(sm, M.VMobject) and sm.has_points():
            best = max(best, float(max(sm.get_fill_opacities(), default=0)))
            if sm.get_stroke_width() > 0:
                best = max(best, float(max(sm.get_stroke_opacities(), default=0)))
    return best


def label(m):
    t = getattr(m, "tex_string", None) or getattr(m, "original_text", None) or getattr(m, "text", None)
    return repr(str(t)[:30]) if t else type(m).__name__


def leaves(scene, rule_id):
    """Visible text blocks and images on screen, not descending into a text block, skipping exempt ones."""
    out = []
    stack = [(m, frozenset(getattr(m, "_vlint_ok", ()))) for m in scene.mobjects]
    while stack:
        m, ok = stack.pop()
        if rule_id in ok or "*" in ok:
            continue
        if isinstance(m, TEXTS()) or isinstance(m, M.AbstractImageMobject):
            if m.family_members_with_points() if isinstance(m, M.VMobject) else True:
                out.append(m)
            continue
        stack += [(c, ok | frozenset(getattr(c, "_vlint_ok", ()))) for c in m.submobjects]
    return out


def bbox(m):
    import numpy as np
    pts = np.asarray(m.get_all_points(), dtype=float).reshape(-1, 3)    # one pass over the points, not four critical-point searches
    if len(pts) == 0:
        c = m.get_center()
        return c[0], c[1], c[0], c[1]
    lo, hi = pts.min(0), pts.max(0)
    return lo[0], lo[1], hi[0], hi[1]


def frame_box(scene):
    fr = getattr(scene.camera, "frame", None)
    if fr is not None:
        return bbox(fr)
    cam = scene.camera
    w, h = cam.frame_width, cam.frame_height
    c = getattr(cam, "frame_center", (0.0, 0.0, 0.0))
    return c[0] - w / 2, c[1] - h / 2, c[0] + w / 2, c[1] + h / 2


@rule("frame-clip", "runtime", "error", "A label or image ends a play partly outside the frame, so it is cut off.",
      "Part II, Layout (fit_frame)", "fit_frame(panel) after building it, or move the label in")
def frame_clip(mon, ev, p):
    if ev != "play" or isinstance(mon.scene, M.ThreeDScene):
        return
    tol = float(opt(mon, "clip_tolerance", 0.03))
    X0, Y0, X1, Y1 = frame_box(mon.scene)
    for m in leaves(mon.scene, "frame-clip"):
        if visibility(m) < 0.05:
            continue
        x0, y0, x1, y1 = bbox(m)
        inside = x1 > X0 and x0 < X1 and y1 > Y0 and y0 < Y1
        out = x0 < X0 - tol or x1 > X1 + tol or y0 < Y0 - tol or y1 > Y1 + tol
        if inside and out:
            yield id(m), f"{label(m)} is cut off by the frame edge (box x {x0:.2f}..{x1:.2f}, y {y0:.2f}..{y1:.2f})"


@rule("frame-margin", "runtime", "warn", "An equation or large label ends a play within a hair of the bottom or side "
      "edge. It fits here, but ManimGX's Typst sets maths a little larger than CE's LaTeX, so in the real render it "
      "can be cut off (liquid_tc Solver).", "Part II, Layout (fit_frame)",
      "keep ~0.3 from the edge: tighten the stack's buff, shrink it, or move it up")
def frame_margin(mon, ev, p):
    if ev != "play" or isinstance(mon.scene, M.ThreeDScene):
        return
    margin = float(opt(mon, "edge_margin", 0.2))
    tall = float(opt(mon, "edge_min_height", 0.35))          # footnotes and credits may sit near the edge
    X0, Y0, X1, Y1 = frame_box(mon.scene)
    for m in leaves(mon.scene, "frame-margin"):
        if not isinstance(m, TEXTS()) or visibility(m) < 0.05:
            continue
        x0, y0, x1, y1 = bbox(m)
        if y1 - y0 < tall or x1 < X0 or x0 > X1 or y1 < Y0 or y0 > Y1:
            continue
        gaps = {"bottom": y0 - Y0, "left": x0 - X0, "right": X1 - x1}
        side, g = min(gaps.items(), key=lambda kv: kv[1])
        if -0.03 <= g < margin:
            yield id(m), f"{label(m)} is {g:.2f} from the {side} edge (< {margin})"


@rule("text-overlap", "runtime", "warn", "Two visible labels overlap at the end of a play.",
      "Part II, Layout; Part IV (two labels on one edge)", "move one, align them to opposite ends, or remove the old one")
def text_overlap(mon, ev, p):
    if ev != "play" or isinstance(mon.scene, M.ThreeDScene):
        return
    frac = float(opt(mon, "overlap_fraction", 0.15))
    ts = [m for m in leaves(mon.scene, "text-overlap") if isinstance(m, TEXTS()) and visibility(m) >= 0.05]
    boxes = [bbox(m) for m in ts]
    for i in range(len(ts)):
        a = boxes[i]
        aa = (a[2] - a[0]) * (a[3] - a[1])
        for j in range(i + 1, len(ts)):
            b = boxes[j]
            iw, ih = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
            if iw <= 0 or ih <= 0:
                continue
            small = min(aa, (b[2] - b[0]) * (b[3] - b[1]))
            big = max(aa, (b[2] - b[0]) * (b[3] - b[1]))
            if label(ts[i]) == label(ts[j]) and iw * ih > 0.9 * big:
                continue                     # an exact duplicate stacked on itself reads as one label
            if small > 1e-4 and iw * ih > frac * small:
                key = tuple(sorted((id(ts[i]), id(ts[j]))))
                yield key, f"{label(ts[i])} overlaps {label(ts[j])} ({100 * iw * ih / small:.0f}% of the smaller)"


@rule("text-on-figure", "runtime", "warn", "A label lies on a reused figure. The figure is somebody else's "
      "picture on white paper, so a word laid over it is unreadable and looks like part of the paper (user, "
      "lnp_comet: 'there seems to be text overlaying images or nearby in the video'). A label merely close to "
      "a figure is not this: a number under the picture it measures is how this project captions things.",
      "Reusing a figure",
      "move the label off the card (a caption goes under it, a name goes out to the side), or, when it really "
      "belongs on the picture, mark it vlint_ok(t, \"text-on-figure\")")
def text_on_figure(mon, ev, p):
    if ev != "play":
        return
    # Nearness is not a finding: a number under the figure it measures is the house style (DESIGN 1, "a
    # number sits on what it measures"), and asking for air around every card put this rule in the way of
    # a directive. 352 of its 569 findings across the corpus were that, and not one of the 569 was ever
    # suppressed -- a warning nobody argues with is a warning nobody reads. Overlap only now; the ink that
    # actually collides is label-on-ink's question, which it answers in pixels rather than boxes.
    pad = float(opt(mon, "figure_card_pad", 0.08))        # card() backs an image with a white rectangle
    imgs = [m for m, ok in walk(mon.scene.mobjects) if isinstance(m, M.AbstractImageMobject)
            and "text-on-figure" not in ok and "*" not in ok and visibility(m) >= 0.5]
    if not imgs:
        return
    boxes = [(b[0] - pad, b[1] - pad, b[2] + pad, b[3] + pad) for b in (bbox(m) for m in imgs)]
    for t in leaves(mon.scene, "text-on-figure"):
        if not isinstance(t, TEXTS()) or visibility(t) < 0.05:
            continue
        x0, y0, x1, y1 = bbox(t)
        for m, (bx0, by0, bx1, by1) in zip(imgs, boxes):
            if min(x1, bx1) - max(x0, bx0) <= 0 or min(y1, by1) - max(y0, by0) <= 0:
                continue
            yield (id(t), id(m)), f"{label(t)} lies on a figure "                                   f"(label x {x0:.2f}..{x1:.2f}, y {y0:.2f}..{y1:.2f}; "                                   f"figure x {bx0:.2f}..{bx1:.2f}, y {by0:.2f}..{by1:.2f})"
            break


def _label_ink(mon, box, own, tol):
    """(background, own ink, foreign ink) pixel counts in a frame rectangle.

    Foreign ink is everything that is neither the background nor the label's own colour, so it does not matter
    what is underneath: a reused figure, a plate of wells, a ring, a curve, another label. This is the one
    question a bounding box cannot answer and a pixel can.
    """
    import numpy as np
    import manim as M
    f = mon.frame()
    if f is None:
        return None
    h, w = f.shape[0], f.shape[1]
    x0, y0 = mon.to_px(box[0], box[3])                   # top-left: y is flipped
    x1, y1 = mon.to_px(box[2], box[1])
    x0, x1 = max(0, int(x0)), min(w, int(np.ceil(x1)))
    y0, y1 = max(0, int(y0)), min(h, int(np.ceil(y1)))
    if x1 - x0 < 2 or y1 - y0 < 2:
        return None
    crop = f[y0:y1, x0:x1, :3].astype(int)
    bg = np.asarray(M.ManimColor(getattr(mon.scene.camera, "background_color", None)
                                 or M.config.background_color).to_rgb()) * 255
    # An antialiased glyph edge is a blend of the label's colour and the background, so "expected" is the whole
    # segment between the two, not its two endpoints. Judging by the endpoints alone counts every edge pixel as
    # foreign, which at 480p is a quarter of a small label's box.
    o = np.asarray(own) * 255.0
    d = o - bg
    dd = float(d @ d) or 1.0
    a = np.clip(((crop - bg) @ d) / dd, 0.0, 1.0)[..., None]
    resid = np.abs(crop - (bg + a * d)).max(axis=2)
    expected = resid <= tol
    own_ink = expected & (a[..., 0] > 0.5)
    return int((expected & ~own_ink).sum()), int(own_ink.sum()), int((~expected).sum()), (~expected), (x0, y0), own_ink


@rule("label-on-ink", "runtime", "warn", "A label is sitting on something. Counted in the rendered pixels: the "
      "share of its box that is neither the background nor the label's own colour. A label on clear background "
      "is background plus its own strokes; one laid over a figure, a plate of wells, a curve or another drawing "
      "has that drawing showing through between its letters (user, lnp_comet: 'text overlaying images or "
      "nearby', 'the text overlapping the well plate').", "Part II, Layout",
      "move the label clear, or put it where the picture really is empty; if it belongs on the picture, give it "
      "a backing or mark it vlint_ok(t, \"label-on-ink\")")
def label_on_ink(mon, ev, p):
    if ev != "play" or isinstance(mon.scene, M.ThreeDScene) or mon.frame() is None:
        return
    most = float(opt(mon, "label_foreign", 0.5))
    tol = int(opt(mon, "label_tol", 42))
    for t in leaves(mon.scene, "label-on-ink"):
        if not isinstance(t, TEXTS()) or visibility(t) < 0.5:
            continue
        col = t.get_color()
        if col is None:
            continue                       # a text with no colour of its own: nothing to tell its ink apart by
        got = _label_ink(mon, bbox(t), M.ManimColor(col).to_rgb(), tol)
        if not got:
            continue
        b, o, fgn = got[:3]
        n = b + o + fgn
        if n and fgn / n > most:
            yield id(t), f"{label(t)} is drawn on top of something: {100 * fgn / n:.0f}% of its box is "                          f"neither the background nor its own ink (over {100 * most:.0f}%)"


@rule("ink-through-label", "runtime", "error", "A line, curve, edge or other label runs through a label's letters. "
      "Counted in the rendered pixels: foreign ink touching the glyph strokes themselves, not merely inside the "
      "label's box. label-on-ink asks whether a label sits on a drawing (over half its box foreign), so a thin "
      "dimension line through one word passed it (user, pet_photon_ml: 'the text LYSO is hidden behind the "
      "dimension line').", "Part II, Layout",
      "move the label clear of the stroke (to the stroke's other side, or past its end); if it is meant to sit on "
      "the drawing, give it a backing, or mark it vlint_ok(t, \"ink-through-label\")")
def ink_through_label(mon, ev, p):
    if ev != "play" or isinstance(mon.scene, M.ThreeDScene) or mon.frame() is None:
        return
    import numpy as np
    tol = int(opt(mon, "label_tol", 42))
    least = int(opt(mon, "ink_touch_px", 6))
    # a strike-through is meant: a straight line spanning the word's width through its middle (Cross, or a Line
    # from its left to its right) crosses a term out on purpose
    lines = [bbox(m) for m, ok in walk(mon.scene.mobjects) if isinstance(m, M.Line) and visibility(m) >= 0.3]
    for t in leaves(mon.scene, "ink-through-label"):
        if not isinstance(t, TEXTS()) or visibility(t) < 0.5 or t.get_color() is None:
            continue
        x0, y0, x1, y1 = bbox(t)
        if any(lx0 <= x0 + 0.15 * (x1 - x0) and lx1 >= x1 - 0.15 * (x1 - x0) and y0 <= (ly0 + ly1) / 2 <= y1
               for lx0, ly0, lx1, ly1 in lines):
            continue
        box = (x0 - 0.04, y0 - 0.04, x1 + 0.04, y1 + 0.04)
        # every colour the label is drawn in is its own ink (an equation with one term coloured is one label)
        try:
            cols = {M.ManimColor(c).to_hex() for c in [t.get_color()] + [m.get_color() for m in t.get_family()
                    if isinstance(m, M.VMobject) and len(m.points) and m.get_fill_opacity() > 0.3]}
        except (RecursionError, ValueError, TypeError):
            cols = {M.ManimColor(t.get_color()).to_hex()}
        own = fgn = None
        for c in cols:
            got = _label_ink(mon, box, M.ManimColor(c).to_rgb(), tol)
            if not got or len(got) < 6:
                break
            own = got[5] if own is None else own | got[5]
            fgn = got[3] if fgn is None else fgn & got[3]
        if own is None or fgn is None or own.shape != fgn.shape:
            continue
        # a sign or letter on a marker (+ on a charge, N on a magnet) and a label on a filled backing sit on
        # their drawing on purpose; whether that reads is label-on-ink's question, not this one
        if own.sum() < 10 or len(label(t).strip("'\\$ ")) <= 1 or fgn.mean() > 0.4:
            continue
        near = own.copy()                    # the glyphs grown by one pixel: ink there is touching the letters
        near[1:] |= own[:-1]; near[:-1] |= own[1:]; near[:, 1:] |= own[:, :-1]; near[:, :-1] |= own[:, 1:]
        touch = int((fgn & near).sum())
        # a stroke crossing the word: within the glyphs' own span, one column foreign over most of the letter
        # height, or one row over most of the word's width. At check resolution a thin line through the gap
        # between two letters touches almost none of their pixels (LYSO: 4), but it still crosses the word.
        rows, cols = np.where(own)
        r0, r1, c0, c1 = rows.min(), rows.max() + 1, cols.min(), cols.max() + 1
        span = fgn[r0:r1, c0:c1]
        cross = (span.shape[1] > 2 and span[:, 1:-1].mean(axis=0).max() >= 0.7) or \
                (span.shape[0] > 2 and span[1:-1].mean(axis=1).max() >= 0.6)
        if cross or touch >= max(least, 0.04 * own.sum()):
            why = "a stroke crosses it" if cross else f"{touch} px touching its strokes"
            yield id(t), f"{label(t)} has foreign ink running through its letters ({why})"


def _flatten(anims):
    for a in anims:
        # TransformMatchingShapes/Tex fade their unmatched pieces in, then swap in the target: one animation, not intros
        if type(a).__name__.startswith("TransformMatching"):
            yield a
        elif isinstance(a, M.AnimationGroup):
            yield from _flatten(a.animations)
        else:
            yield a


@rule("vanished-after-intro", "runtime", "error", "An animation that introduces a mobject (FadeIn, Create, Write...) "
      "finished and the mobject is invisible: usually another animation in the same play reset it.",
      "Part IV, Manim 0.19", "split the intro and the pulse into separate plays")
def vanished_after_intro(mon, ev, p):
    if ev != "play":
        return
    for a in _flatten(p.get("anims", ())):
        m = getattr(a, "mobject", None)
        intro = getattr(a, "is_introducer", lambda: False)()
        if m is None or not intro or getattr(a, "remover", False):
            continue
        if any("vanished-after-intro" in ok or "*" in ok for mm, ok in walk([m]) if mm is m):
            continue
        if m.get_family() and visibility(m) < 0.02:
            yield id(m), f"{type(a).__name__}({label(m)}) ended with the object invisible"


@rule("indicate-image", "runtime", "warn", "Indicate pulses an image: it recolours the whole picture (a flat yellow or "
      "white wash) instead of drawing the eye to it.", "Part IV, Manim 0.19",
      "pulse the image's frame (framed(...)[1]) or use Circumscribe")
def indicate_image(mon, ev, p):
    if ev != "play":
        return
    for a in _flatten(p.get("anims", ())):
        m = getattr(a, "mobject", None)
        if m is None or not isinstance(a, M.Indicate):
            continue
        if any(isinstance(sm, M.AbstractImageMobject) and not ("indicate-image" in ok or "*" in ok) for sm, ok in walk([m])):
            yield id(m), f"Indicate({label(m)}) pulses an image"


@rule("arrow-over-label", "runtime", "warn", "An arrow's shaft runs through a label or an image it doesn't point at, "
      "so the label is struck through.", "Part II, Layout", "end the arrow at the label's side, or route it around")
def arrow_over_label(mon, ev, p):
    if ev != "play" or isinstance(mon.scene, M.ThreeDScene):
        return
    import numpy as np
    skip = float(opt(mon, "arrow_end_clearance", 0.2))
    arrows = [m for m, ok in walk(mon.scene.mobjects) if isinstance(m, (M.Arrow, M.CurvedArrow, M.CurvedDoubleArrow))
              and not ("arrow-over-label" in ok or "*" in ok) and visibility(m) >= 0.05]
    if not arrows:
        return
    targets = [m for m in leaves(mon.scene, "arrow-over-label") if visibility(m) >= 0.05]
    for a in arrows:
        if len(a.get_points()) < 2:
            continue
        s, e = a.get_start(), a.get_end()
        shaft = [a.point_from_proportion(u) for u in np.linspace(0, 1, 60)]      # the tip is a submobject, not sampled
        samp = [q for q in shaft if np.linalg.norm(q - s) > skip and np.linalg.norm(q - e) > skip]
        for m in targets:
            x0, y0, x1, y1 = bbox(m)
            x0, y0, x1, y1 = x0 + 0.03, y0 + 0.03, x1 - 0.03, y1 - 0.03
            if isinstance(m, M.AbstractImageMobject) and any(x0 < q[0] < x1 and y0 < q[1] < y1 for q in (s, e)):
                continue                     # it points into this one (an arrow landing on an image)
            if any(x0 < q[0] < x1 and y0 < q[1] < y1 for q in (s, e)):
                yield (id(a), id(m)), f"an arrow ends inside {label(m)}"
                continue
            if any(x0 < q[0] < x1 and y0 < q[1] < y1 for q in samp):
                yield (id(a), id(m)), f"an arrow runs through {label(m)}"


def _strokes(scene, rule_id):
    """Visible drawn strokes (curves, lines, outlines) outside text and arrows, as leaf VMobjects."""
    out, stack = [], [(m, frozenset(getattr(m, "_vlint_ok", ()))) for m in scene.mobjects]
    while stack:
        m, ok = stack.pop()
        if rule_id in ok or "*" in ok or isinstance(m, TEXTS()) or isinstance(m, (M.Arrow, M.CurvedArrow, M.CurvedDoubleArrow, M.ArrowTip)):
            continue
        if isinstance(m, M.VMobject) and len(m.points) >= 4 and m.get_stroke_width() > 0 and max(m.get_stroke_opacities(), default=0) >= 0.05:
            out.append(m)
        stack += [(c, ok | frozenset(getattr(c, "_vlint_ok", ()))) for c in m.submobjects]
    return out


def _sample_curve(points, step=0.03):
    """Points along a VMobject's cubic pieces, about `step` apart (a long straight edge gets as many as it needs)."""
    import numpy as np
    pts = points[: len(points) // 4 * 4].reshape(-1, 4, 3)
    out = []
    for q in pts:
        n = max(4, int(np.ceil(np.linalg.norm(q[3] - q[0]) / step)) + 1)
        t = np.linspace(0, 1, n)[:, None]
        out.append(((1 - t) ** 3) * q[0] + 3 * ((1 - t) ** 2) * t * q[1] + 3 * (1 - t) * (t ** 2) * q[2] + (t ** 3) * q[3])
    return np.vstack(out) if out else np.zeros((0, 3))


def _inside(poly, P):
    """Even-odd point-in-polygon for many points P (k, 2) against a closed outline poly (n, 2)."""
    import numpy as np
    x, y = P[:, 0][:, None], P[:, 1][:, None]
    x0, y0 = poly[:, 0][None, :], poly[:, 1][None, :]
    x1, y1 = np.roll(poly[:, 0], -1)[None, :], np.roll(poly[:, 1], -1)[None, :]
    cross = ((y0 > y) != (y1 > y)) & (x < (x1 - x0) * (y - y0) / np.where(y1 == y0, 1e-12, y1 - y0) + x0)
    return cross.sum(axis=1) % 2 == 1


@rule("arrow-skew", "runtime", "warn", "A straight arrow is a few degrees off horizontal or vertical: it reads as a "
      "mistake, not a direction. Usually its ends sit on centres of groups whose labels shift them.",
      "Part II, Layout (align)", "line the ends up on the icons' centres (icon[0], not the labelled group)")
def arrow_skew(mon, ev, p):
    if ev != "play" or isinstance(mon.scene, M.ThreeDScene):
        return
    import math
    lo, hi = float(opt(mon, "skew_min_deg", 0.6)), float(opt(mon, "skew_max_deg", 12))
    for m, ok in walk(mon.scene.mobjects):
        if not isinstance(m, M.Arrow) or "arrow-skew" in ok or "*" in ok or visibility(m) < 0.05:
            continue
        if len(m.get_points()) < 2:
            continue                                             # an arrow built empty, waiting for its cue
        s, e = m.get_start(), m.get_end()
        dx, dy = e[0] - s[0], e[1] - s[1]
        if math.hypot(dx, dy) < 0.3:
            continue
        a = math.degrees(math.atan2(abs(dy), abs(dx)))           # 0 = horizontal, 90 = vertical
        dev = min(a, 90 - a)
        if lo < dev < hi:
            yield id(m), f"arrow from ({s[0]:+.1f}, {s[1]:+.1f}) to ({e[0]:+.1f}, {e[1]:+.1f}) is {dev:.1f}° off " + ("horizontal" if a < 45 else "vertical")


@rule("title-margin", "runtime", "warn", "A title sits too close to the top edge: it crowds the nav chips and looks "
      "pushed off the screen.", "Part II, Layout (title)", "to_edge(UP, buff=0.8) or more")
def title_margin(mon, ev, p):
    if ev != "play" or isinstance(mon.scene, M.ThreeDScene):
        return
    gap = float(opt(mon, "title_gap", 0.75))
    Y1 = frame_box(mon.scene)[3]
    for m in mon.scene.mobjects:
        if not isinstance(m, TEXTS()) or "title-margin" in getattr(m, "_vlint_ok", ()) or visibility(m) < 0.05:
            continue
        b = bbox(m)
        if b[3] - b[1] >= 0.2 and b[2] - b[0] >= 2.0 and Y1 - b[3] < gap - 0.01:
            yield id(m), f"title {label(m)!r} top is {Y1 - b[3]:.2f} below the frame edge (< {gap})"


@rule("redraw-jitter", "runtime", "info", "A curve redrawn from a ValueTracker wobbles up and down while the tracker "
      "moves steadily: it flickers. Usually the function is sampled on a grid that moves with the parameter (a peak "
      "crossing grid points, a renormalisation by a sampled maximum).", "Part II, Motion",
      "make the function smooth in the parameter: integrate singular parts over grid cells, sample on a fixed grid")
def redraw_jitter(mon, ev, p):
    if ev != "play" or not p.get("trackers"):
        return
    import numpy as np
    n, frac = int(opt(mon, "jitter_steps", 40)), float(opt(mon, "jitter_share", 0.25))
    curves = [m for m, ok in walk(mon.scene.mobjects) if m.updaters and isinstance(m, M.VMobject) and len(m.points) >= 16
              and not ("redraw-jitter" in ok or "*" in ok) and visibility(m) >= 0.05]
    if not curves:
        return
    for vt, v0 in p["trackers"]:
        v1 = vt.get_value()
        if abs(v1 - v0) < 1e-9:
            continue
        P = {id(c): [] for c in curves}
        try:
            for t in np.linspace(0, 1, n):
                vt.set_value(v0 + (v1 - v0) * t)
                for c in curves:
                    c.update(0)
                    P[id(c)].append(c.points[:, :2].copy())
        finally:
            vt.set_value(v1)
            for c in curves:
                c.update(0)
        for c in curves:
            fr = P[id(c)]
            if any(len(f) < 16 or np.any(np.diff(f[:, 0]) < -1e-9) for f in fr):
                continue                     # only curves that are functions of x
            lo, hi = max(f[0, 0] for f in fr), min(f[-1, 0] for f in fr)
            if hi - lo < 0.5:
                continue
            xs = np.linspace(lo, hi, 60)
            Y = np.array([np.interp(xs, f[:, 0], f[:, 1]) for f in fr])          # (steps, 60): height at fixed x over time
            d = np.diff(Y, axis=0)
            span = max(np.ptp(Y), 1e-6)
            sig = np.where(np.abs(d) > 2e-3 * span, np.sign(d), 0)
            rev = []
            for k in range(sig.shape[1]):
                s_ = sig[:, k][sig[:, k] != 0]
                rev.append(int(np.sum(s_[1:] != s_[:-1])))
            share = np.mean(np.array(rev) >= 4)
            if share > frac:
                yield id(c), (f"a redrawn curve wobbles while a ValueTracker goes {v0:.3g} -> {v1:.3g}: at {share:.0%} of x "
                              f"positions its height reverses direction 4+ times")


@rule("title-gap", "runtime", "info", "A shape, image or diagram comes up to the title's baseline: the title has "
      "no air below it (often after the title was lowered and the content was not).", "Part II, Layout (title)",
      "move the content down, or start it lower; keep ~0.2 below the title")
def title_gap(mon, ev, p):
    if ev != "play" or isinstance(mon.scene, M.ThreeDScene):
        return
    gap_min = float(opt(mon, "title_gap_below", 0.18))
    Y1 = frame_box(mon.scene)[3]
    tops = [m for m in mon.scene.mobjects if isinstance(m, TEXTS()) and visibility(m) >= 0.05]
    titles = [(m, bbox(m)) for m in tops if bbox(m)[2] - bbox(m)[0] >= 2.0 and bbox(m)[3] - bbox(m)[1] >= 0.2 and Y1 - bbox(m)[3] < 1.3]
    if not titles:
        return
    for t, tb in titles:
        tcy = (tb[1] + tb[3]) / 2
        for m in mon.scene.mobjects:
            if m is t or isinstance(m, TEXTS()) or "title-gap" in getattr(m, "_vlint_ok", ()) or visibility(m) < 0.05:
                continue
            fam = m.family_members_with_points() if isinstance(m, M.VMobject) else [m]
            inside = {id(y) for x in m.get_family() if isinstance(x, TEXTS()) for y in x.get_family()}
            shapes = [x for x in fam if id(x) not in inside]
            if not shapes:
                continue                     # a text-only group (a subtitle) may sit close
            for x in shapes:
                b = bbox(x)
                if (b[1] + b[3]) / 2 >= tcy or b[2] < tb[0] - 0.3 or b[0] > tb[2] + 0.3:
                    continue                 # above the title's middle (the nav), or beside it
                if tb[1] - b[3] < gap_min:
                    yield (id(t), id(m)), f"{type(x).__name__} top at {b[3]:+.2f} is {tb[1] - b[3]:.2f} below the title {label(t)} (< {gap_min})"
                    break


def _holds(outer, inner, tol=0.15):
    """Whether bbox outer contains the centre of bbox inner, with most of it inside (tol: slack at the edges)."""
    cx, cy = (inner[0] + inner[2]) / 2, (inner[1] + inner[3]) / 2
    return outer[0] - tol <= cx <= outer[2] + tol and outer[1] - tol <= cy <= outer[3] + tol and outer != inner


def _content(mon, rule_id):
    """Visible top-level items below the title band, as (mobject, bbox); arrows, lines and tiny labels left out."""
    top = float(opt(mon, "title_band", 2.75))
    out = []
    for m in mon.scene.mobjects:
        if rule_id in getattr(m, "_vlint_ok", ()) or not m.get_family() or visibility(m) < 0.05:
            continue
        if isinstance(m, (M.Line, M.Arrow, M.CurvedArrow, M.DashedLine, M.DashedVMobject)) and not isinstance(m, M.NumberLine):
            continue                         # a number line is a chart axis, it is content
        fam = m.family_members_with_points()
        if all(isinstance(x, (M.Line, M.ArrowTip)) for x in fam) and any(isinstance(x, (M.Arrow, M.ArrowTip)) for x in fam):
            continue                         # an arrow routed as several segments
        b = bbox(m)
        if b[2] - b[0] < 1e-3 and b[3] - b[1] < 1e-3:
            continue
        if (b[1] + b[3]) / 2 > top:
            continue
        if isinstance(m, TEXTS()) and b[3] - b[1] < 0.22:
            continue                         # footnotes and captions in a corner don't make a layout
        out.append((m, b))
    return out


def _usable(mon):
    X0, Y0, X1, Y1 = frame_box(mon.scene)
    return X0, Y0, X1, min(Y1, float(opt(mon, "title_band", 2.75)))


@rule("layout-crowded", "runtime", "warn", "Two panels (images, plots, diagrams) sit almost touching while a large "
      "part of the screen stays empty: the content is cramped instead of spread out.", "Part II, Layout (use the space)",
      "spread the panels over the free space; keep at least ~0.3 units between panels")
def layout_crowded(mon, ev, p):
    if ev != "vo_close" or isinstance(mon.scene, M.ThreeDScene):
        return
    gap_min, area_min = float(opt(mon, "panel_gap", 0.25)), float(opt(mon, "panel_area", 0.6))
    items = _content(mon, "layout-crowded")
    if not items:
        return
    X0, Y0, X1, Y1 = _usable(mon)
    u = [min(b[0] for _, b in items), min(b[1] for _, b in items), max(b[2] for _, b in items), max(b[3] for _, b in items)]
    free_w, free_h = 1 - (u[2] - u[0]) / (X1 - X0), 1 - (u[3] - u[1]) / (Y1 - Y0)
    if max(free_w, free_h) < float(opt(mon, "free_fraction", 0.2)):
        return
    def wordy(m):                            # a text, or a group of nothing but texts (captions under a row of panels)
        fam = m.family_members_with_points()
        if isinstance(m, TEXTS()) or getattr(m, "_text", False):
            return True
        # _text: glyphs lifted out of a Text into a VGroup (kit's mono and code lines) are words all the same
        inside = {id(y) for t in m.get_family() if isinstance(t, TEXTS()) or getattr(t, "_text", False)
                  for y in t.get_family()}
        return bool(fam) and all(id(x) in inside for x in fam)
    big = [(m, b) for m, b in items if (b[2] - b[0]) * (b[3] - b[1]) >= area_min and not wordy(m)]
    for i in range(len(big)):
        for j in range(i + 1, len(big)):
            a, b = big[i][1], big[j][1]
            dx = max(a[0] - b[2], b[0] - a[2])
            dy = max(a[1] - b[3], b[1] - a[3])
            if dx < 0 and dy < 0:
                continue                     # overlapping or nested: a layer on purpose, or text-overlap's business
            if any(c is not big[i][0] and c is not big[j][0] and _holds(cb, a) and _holds(cb, b) for c, cb in items):
                continue                     # two marks inside one chart or frame: parts of it, not panels
            gap = max(dx, dy)
            if gap < gap_min:
                where = lambda b_: f"({(b_[0] + b_[2]) / 2:+.1f}, {(b_[1] + b_[3]) / 2:+.1f})"
                yield (id(big[i][0]), id(big[j][0])), (f"{label(big[i][0])} at {where(a)} and {label(big[j][0])} at {where(b)} are {gap:.2f} apart while "
                                                       f"{100 * max(free_w, free_h):.0f}% of the {'width' if free_w >= free_h else 'height'} is empty")


@rule("layout-balance", "runtime", "info", "At the end of a narration block the content sits well off the centre of "
      "the screen, leaving one side empty.", "Part II, Layout (use the space)", "re-centre the layout or fill the empty side")
def layout_balance(mon, ev, p):
    if ev != "vo_close" or isinstance(mon.scene, M.ThreeDScene):
        return
    items = _content(mon, "layout-balance")
    if not items:
        return
    X0, Y0, X1, Y1 = _usable(mon)
    u = [min(b[0] for _, b in items), min(b[1] for _, b in items), max(b[2] for _, b in items), max(b[3] for _, b in items)]
    cx, cy = (u[0] + u[2]) / 2 - (X0 + X1) / 2, (u[1] + u[3]) / 2 - (Y0 + Y1) / 2
    tx, ty = float(opt(mon, "balance_x", 1.6)), float(opt(mon, "balance_y", 1.3))
    if abs(cx) > tx or abs(cy) > ty:
        side = ("left" if cx > 0 else "right") if abs(cx) > tx else ("bottom" if cy > 0 else "top")
        yield ("balance", mon.time()), f"content centre is off by ({cx:+.1f}, {cy:+.1f}); the {side} is empty"


def _chain_nodes(scene):
    """Visible arrows, and the boxes/labels at their ends: (arrows, nodes) where a node is (bbox, text_only)."""
    arrows, texts, rects, other = [], [], [], []
    text_ids = set()
    for m, ok in walk(scene.mobjects):
        if "text-chain" in ok or "*" in ok:
            continue
        if isinstance(m, TEXTS()):
            text_ids |= {id(x) for x in m.get_family()}
            raw = str(getattr(m, "tex_string", None) or getattr(m, "original_text", None) or getattr(m, "text", "") or "")
            word = re.sub(r"\\[a-zA-Z]+|[^a-zA-Z0-9]", "", raw)
            if m.family_members_with_points() and visibility(m) >= 0.05 and len(word) >= 2:
                texts.append(m)              # a lone symbol (+, -, E) is part of a drawing, not a word
        elif isinstance(m, (M.Arrow, M.CurvedArrow, M.CurvedDoubleArrow)):
            if visibility(m) >= 0.05:
                arrows.append(m)
    arrow_ids = {id(x) for a in arrows for x in a.get_family()}
    for m, ok in walk(scene.mobjects):
        if id(m) in text_ids or id(m) in arrow_ids or "text-chain" in ok or "*" in ok:
            continue
        if isinstance(m, M.AbstractImageMobject):
            other.append(m)
        elif isinstance(m, M.VMobject) and m.has_points() and visibility(m) >= 0.05:
            (rects if isinstance(m, M.Rectangle) else other).append(m)
    return arrows, texts, rects, other


@rule("text-chain", "runtime", "warn", "Three or more text-only boxes joined by arrows: words pointing at words. "
      "Each node should carry a picture of the thing (an image, a network, a detector), with the word as its label.",
      "Part I §1, draw, don't write", "replace each box with an icon or image plus a one-word label")
def text_chain(mon, ev, p):
    if ev != "play" or isinstance(mon.scene, M.ThreeDScene):
        return
    need = int(opt(mon, "min_text_chain", 3))
    arrows, texts, rects, other = _chain_nodes(mon.scene)
    if len(arrows) < need - 1:
        return
    tol = 0.25

    def near(b, q):
        return b[0] - tol <= q[0] <= b[2] + tol and b[1] - tol <= q[1] <= b[3] + tol

    def inside(b, m):
        c = m.get_center()
        return b[0] <= c[0] <= b[2] and b[1] <= c[1] <= b[3]

    def node(q):
        """The smallest box (or bare label) at point q, and whether it holds only words."""
        cands = [bbox(r) for r in rects if near(bbox(r), q)]
        cands = [b for b in cands if (b[2] - b[0]) * (b[3] - b[1]) < 6]
        if cands:
            b = min(cands, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))
        else:
            ts = [bbox(t) for t in texts if near(bbox(t), q)]
            if not ts:
                return None
            b = ts[0]
        has_text = any(inside(b, t) for t in texts)
        drawn = any(inside(b, o) for o in other) or sum(inside(b, r) and bbox(r) != b for r in rects) > 0
        return (tuple(round(x, 2) for x in b), has_text and not drawn)

    parent = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            x = parent[x]
        return x
    for a in arrows:
        if len(a.get_points()) < 2:
            continue                                             # an arrow built empty, waiting for its cue
        n0, n1 = node(a.get_start()), node(a.get_end())
        if n0 and n1 and n0[1] and n1[1] and n0[0] != n1[0]:
            parent[find(n0[0])] = find(n1[0])
    groups = {}
    for x in list(parent):
        groups.setdefault(find(x), set()).add(x)
    big = max((len(g) for g in groups.values()), default=0)
    if big >= need:
        yield "chain", f"{big} text-only boxes joined by arrows (words pointing at words)"


@rule("bookmark-unfired", "runtime", "error", "A bookmark was never waited for, or a cue named a bookmark the "
      "narration lacks; the picture and the words drift apart.", "Part II, Sync",
      "cue every bookmark once with self.at, in narration order")
def bookmark_unfired(mon, ev, p):
    st = mon.state
    if ev == "vo_open":
        st["marks"], st["hit"] = MARK.findall(p.get("text") or ""), []
    elif ev == "cue" and "marks" in st:
        if p["mark"] not in st["marks"]:
            yield ("unknown", p["mark"], mon.time()), f"cue '{p['mark']}' is not a bookmark of the current narration"
        st["hit"].append(p["mark"])
    elif ev == "vo_close" and "marks" in st:
        missed = [m for m in st["marks"] if m not in st["hit"]]
        if missed:
            yield ("missed", tuple(missed), mon.time()), f"bookmark(s) never waited for: {', '.join(missed)}"
        st.pop("marks")


def _lum(rgb):
    c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in rgb]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def _contrast(a, b):
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _in_hole(b, cx, cy):
    """True when (cx, cy) falls in a ring's hole. A backdrop is chosen by its bounding box, which for an annulus
    or an annular sector covers the hole as well, so a dot inside a composition ring was being judged against the
    ring's own colour instead of the background behind it (lnp_comet Reads: the shell's lipid heads inside the
    percentage ring)."""
    r = float(getattr(b, "inner_radius", 0) or 0)
    if not r:
        return False
    try:                                        # arc_center is the construction centre: it does not follow a shift
        c = b.get_arc_center()
    except Exception:
        c = getattr(b, "arc_center", None)
    if c is None:
        return False
    import numpy as np
    return bool(float(np.hypot(cx - c[0], cy - c[1])) < r)


@rule("faint-mark", "runtime", "warn", "A small filled mark (a dot, a marker) with no outline is so close to the "
      "background once its opacity is applied that it can hardly be seen (guitar's faint scale dots).",
      "Part II, Colour", "raise its fill_opacity, brighten its colour, or give it an outline")
def faint_mark(mon, ev, p):
    if ev != "play":
        return
    import numpy as np
    size = float(opt(mon, "mark_size", 0.5))
    need = float(opt(mon, "mark_contrast", 1.5))
    bg = np.asarray(M.ManimColor(getattr(mon.scene.camera, "background_color", None) or M.config.background_color).to_rgb())
    def rgb(m):
        return np.asarray(M.ManimColor(m.get_fill_color()).to_rgb())

    T, VM = TEXTS(), M.VMobject
    seen = mon.state.setdefault("faint-mark", {})     # id -> (colour, opacity) last judged: unchanged marks are skipped
    drawn = []                                  # (mobject, exempt) in drawing order, text left out
    def collect(ms, ok):
        for m in ms:
            here = ok | frozenset(getattr(m, "_vlint_ok", ()))
            if isinstance(m, T):
                continue
            if isinstance(m, VM) and m.has_points():
                drawn.append((m, here))
            collect(m.submobjects, here)
    collect(mon.scene.mobjects, frozenset())
    # possible backdrops, boxed once per play (a box per mark per shape cost calib's FanScan 14 min)
    backs = []
    for i, (b, _) in enumerate(drawn):
        ba = float(b.get_fill_opacity())
        if ba >= 0.3 and not isinstance(b, M.ArrowTip):          # a dot on an arrow's own tip is not hidden
            bx = bbox(b)
            backs.append((i, bx, (bx[2] - bx[0]) * (bx[3] - bx[1]), ba, b))
    for i, (m, ok) in enumerate(drawn):
        # round marks only: colour-bar and heatmap cells fade into the background on purpose
        if "faint-mark" in ok or "*" in ok or not isinstance(m, M.Circle):
            continue
        fr = getattr(m, "fill_rgbas", None)
        state = fr.tobytes() if fr is not None else None
        if state is not None and seen.get(id(m)) == state:
            continue
        seen[id(m)] = state
        a = float(m.get_fill_opacity())
        # below half opacity a mark is a ghost, dimmed so it recedes
        if a < 0.5 or (m.get_stroke_width() > 0 and float(m.get_stroke_opacity()) >= 0.05):
            continue
        x0, y0, x1, y1 = bbox(m)
        if max(x1 - x0, y1 - y0) > size:
            continue
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        under, what = bg, "the background"
        for j, (bx0, by0, bx1, by1), area, ba, b in reversed(backs):   # the topmost filled shape drawn under the mark
            if j >= i:
                continue
            if bx0 <= cx <= bx1 and by0 <= cy <= by1 and area > 4 * (x1 - x0) * (y1 - y0) and not _in_hole(b, cx, cy):
                under, what = ba * rgb(b) + (1 - ba) * bg, f"the {type(b).__name__} under it"
                break
        r = _contrast(a * rgb(m) + (1 - a) * under, under)
        if r < need:
            yield id(m), f"{type(m).__name__} at ({cx:.2f}, {cy:.2f}) has contrast {r:.2f} against {what}"


def _drawing(m):
    """m's non-text leaves with points: the picture, without its labels and its connecting lines and arrows.
    None when m holds an image (real data, not an icon)."""
    T = TEXTS()
    out, stack = [], [m]
    while stack:
        x = stack.pop()
        if isinstance(x, M.AbstractImageMobject):
            return None
        if isinstance(x, T) or isinstance(x, (M.Line, M.ArrowTip)):
            continue
        if isinstance(x, M.VMobject) and len(x.points.reshape(-1, 3)):
            out.append(x)
        stack += x.submobjects
    return out


@rule("icon-idle", "runtime", "warn", "A small drawing with a word beside it (an icon standing for an idea) is shown "
      "and then only faded out: nothing points at a part of it, changes it or measures on it, so it illustrates a "
      "word rather than showing anything the word does not.", "Part I §1, every visual does work",
      "draw the thing whose property the voice is about and act on it on that word (pulse the part, change it, put "
      "the number on it), or drop the icon and let the label stand")
def icon_idle(mon, ev, p):
    import numpy as np
    st = mon.state.setdefault("icon-idle", {"cand": {}, "acted": set()})
    if ev == "play":
        T = TEXTS()
        for a in _flatten(p.get("anims", ())):
            m = getattr(a, "mobject", None)
            if m is None:
                continue
            if getattr(a, "is_introducer", lambda: False)() and not getattr(a, "remover", False):
                if any("icon-idle" in ok or "*" in ok for mm, ok in walk([m]) if mm is m):
                    continue
                d = _drawing(m)
                if not d or len(d) < 2 or any(x.get_updaters() for x in d):
                    continue
                pts = np.concatenate([np.asarray(x.points).reshape(-1, 3)[:, :2] for x in d])
                lo, hi = pts.min(0), pts.max(0)
                size = float((hi - lo).max())
                if not float(opt(mon, "icon_min", 0.4)) <= size <= float(opt(mon, "icon_max", 1.8)):
                    continue
                words = [t for t in m.get_family() if isinstance(t, T)]
                near = words or [t for t in mon.scene.mobjects if isinstance(t, T)
                                 and (lambda b: b[0] < hi[0] + 0.6 and b[2] > lo[0] - 0.6
                                      and b[1] < hi[1] + 0.6 and b[3] > lo[1] - 0.6)(bbox(t))]
                said = [str(getattr(t, "tex_string", "") or getattr(t, "text", "")).strip() for t in near]
                if said and all(len(s.split()) <= 3 for s in said):
                    # keep the word: "the icon beside 'scatter'" is a thing the author can find, and
                    # "VGroup at (+0.9, +0.3)" is not, which is why 115 of these sat unanswered
                    st["cand"].setdefault(id(m), (m, {id(x) for x in d}, getattr(a, "run_time", 0),
                                                  next((s for s in said if s), "")))
            elif not getattr(a, "remover", False):
                st["acted"] |= {id(x) for x in m.get_family()}
    elif ev == "end":
        for k, (m, ids, _, word) in st["cand"].items():
            if not ids & st["acted"]:
                where = f"beside {word!r}" if word else \
                    f"at ({m.get_center()[0]:+.1f}, {m.get_center()[1]:+.1f})"
                yield k, f"the icon {where} is shown and never pointed at, changed or measured"


@rule("intro-of-visible", "runtime", "error", "An introducing animation (FadeIn, Create, Write, GrowArrow...) starts on "
      "a mobject that is already on screen, usually because it was self.add()ed earlier to fix the draw order. It shows "
      "at once, then blinks out as the intro restarts it from nothing, then draws in: a visible flicker.",
      "Part IV, Manim 0.19", "don't add it before its cue: add it hidden (set_opacity(0), then FadeIn / animate the "
      "opacity) or add it in order at the cue, or use Indicate if it should stay")
def intro_of_visible(mon, ev, p):
    # Only a flicker if a frame showed it first: compare with what was on screen at the last rendered frame (the end of
    # the previous play, or the start of a wait). add() then play() with no frame between is fine.
    shown = mon.state.setdefault("iov_shown", set())
    if ev == "play":
        mon.state["iov_shown"] = {id(x) for m in mon.scene.mobjects for x in m.get_family() if visibility(x) > 0.3}
        return
    if ev != "pre_play":
        return
    anims = list(_flatten(p.get("anims", ())))
    if anims and all(type(a).__name__ == "Wait" for a in anims):
        mon.state["iov_shown"] = {id(x) for m in mon.scene.mobjects for x in m.get_family() if visibility(x) > 0.3}
        return
    for a in anims:
        m = getattr(a, "mobject", None)
        if m is None or not getattr(a, "is_introducer", lambda: False)() or getattr(a, "remover", False):
            continue
        if id(m) not in shown or any("intro-of-visible" in ok or "*" in ok for mm, ok in walk([m]) if mm is m):
            continue
        if visibility(m) > 0.3:
            yield id(m), f"{type(a).__name__}({label(m)}) starts on something already on screen: it flickers"


_ONES = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen "
                                    "fourteen fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {w: 10 * i for i, w in enumerate("_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()) if i > 1}
_UNITS = r"(?:centi|milli|kilo|nano|pico)?(?:metres?|meters?|seconds?)|degrees?|percent|minutes?|hours?|" \
         r"(?:mega |kilo |giga )?becquerels?|(?:kilo |mega )?electron volts?|(?:milli|micro)?sieverts?|kilograms?|" \
         r"picoseconds?|nanoseconds?|millimetres?|centimetres?"


def spoken_numbers(text):
    """Numbers said with a unit in a narration ("seventy eight point six centimetres" -> 78.6): the ones that should be
    drawn on the thing they measure."""
    words = re.sub(r"<[^>]+>", " ", text.lower()).replace("-", " ")
    toks = re.findall(r"[a-z]+|\d+(?:\.\d+)?|[,;.:]", words)
    out, i, pend = [], 0, None                      # pend: a unitless number just before "and"/"to" (a range's start)
    while i < len(toks):
        j, total, cur, seen, dec = i, 0, 0, False, ""
        while j < len(toks):
            t = toks[j]
            if re.fullmatch(r"\d+(?:\.\d+)?", t) and not seen:
                cur, seen = float(t), True
            elif t == "a" and not seen and toks[j + 1:j + 2] in (["hundred"], ["thousand"]):    # "a hundred and eighty"
                cur, seen = 1, True
            elif t in _ONES and not (seen and cur % 10):          # "twenty two" joins; "one, three" does not
                cur += _ONES[t]; seen = True
            elif t in _TENS:
                cur += _TENS[t]; seen = True
            elif t == "hundred" and seen:
                cur *= 100
            elif t == "thousand" and seen:
                total += cur * 1000; cur = 0
            elif t == "and" and toks[j - 1] in ("hundred", "thousand") and j + 1 < len(toks) \
                    and (toks[j + 1] in _ONES or toks[j + 1] in _TENS):
                pass
            elif t == "and" and seen and toks[j + 1:j + 3] == ["a", "half"]:
                cur += 0.5; j += 2
            elif t == "point" and seen and j + 1 < len(toks) and toks[j + 1] in _ONES:
                k = j + 1
                while k < len(toks) and toks[k] in _ONES and _ONES[toks[k]] < 10:
                    dec += str(_ONES[toks[k]]); k += 1
                j = k
                break
            else:
                break
            j += 1
        if seen:
            val = total + cur + (float("0." + dec) if dec else 0)
            rest = " ".join(toks[j:j + 3])
            m = re.match(_UNITS, rest)
            if m:
                if pend and pend[2] == i - 1:
                    out.append((pend[0], pend[1] + " " + m.group(0)))
                out.append((val, " ".join(toks[i:j]) + " " + m.group(0)))
                pend = None
            else:
                pend = (val, " ".join(toks[i:j]), j) if j < len(toks) and toks[j] in ("and", "to") else None
            i = max(j, i + 1)
        else:
            i += 1
    return out


def _redrawn(m):
    """What an always_redraw mobject shows now. Its become() swaps the drawing but keeps the old DecimalNumber's value,
    so call the redraw function it closes over for a fresh copy."""
    for u in getattr(m, "updaters", ()):
        for c in getattr(u, "__closure__", None) or ():
            f = c.cell_contents
            if callable(f) and not isinstance(f, type):
                try:
                    out = f()
                except Exception:
                    continue
                if isinstance(out, M.Mobject):
                    yield out


def _shown_numbers(scene):
    vals = set()
    for m in scene.mobjects:
        fams = [x for r in _redrawn(m) for x in r.get_family()] if m.updaters else []
        for x in fams or m.get_family():
            if isinstance(x, M.DecimalNumber):
                v = float(x.get_value())                    # as drawn: 26.98 shown to 0 places reads 27
                vals |= {round(v, 3), round(round(v, int(getattr(x, "num_decimal_places", 2) or 0)), 3)}
            elif isinstance(x, TEXTS()) and visibility(x) > 0.2:
                s = str(getattr(x, "tex_string", "") or getattr(x, "original_text", "") or getattr(x, "text", ""))
                vals |= {round(float(v), 3) for v in re.findall(r"\d+(?:\.\d+)?", s)}
            if getattr(x, "_shows", None) and visibility(x) > 0.2:
                # a highlight on a page of the paper, marking a number printed there (`pet_hetero_nanocomposites`)
                vals |= {round(float(v), 3) for v in x._shows}
    return vals


@rule("number-undrawn", "runtime", "warn", "The narration says a number with a unit (twenty two centimetres, fifty "
      "seven degrees) and it never appears on screen while that block plays, so the viewer hears a spec they cannot "
      "find on the picture.", "Part I §1, a number sits on what it measures",
      "draw it on the thing it measures: a dimension arrow with the number, a tick on the axis, an angle arc")
def number_undrawn(mon, ev, p):
    st = mon.state.setdefault("number-undrawn", {})
    if ev == "vo_open":
        st["said"], st["shown"] = spoken_numbers(p.get("text") or ""), set()
    elif ev == "play" and "said" in st:
        st["shown"] |= _shown_numbers(mon.scene)
    elif ev == "vo_close" and "said" in st:
        shown = st["shown"] | _shown_numbers(mon.scene)
        for val, phrase in st.pop("said"):
            if round(val, 3) not in shown:
                yield (phrase, mon.time()), f"said \"{phrase}\" but {val:g} is not on screen during that sentence"


def _ink(m):
    """An image's luminance (alpha composited on white), or None."""
    import numpy as np
    pa = getattr(m, "pixel_array", None)
    if pa is None or pa.ndim != 3:
        return None
    rgb = pa[..., :3].astype(float)
    if pa.shape[2] == 4:
        al = pa[..., 3:4] / 255.0
        rgb = rgb * al + 255 * (1 - al)
    return rgb.mean(2)


@rule("image-edge-cut", "runtime", "warn", "A reused figure on a white page has ink running into one of its edges: the "
      "crop cut through tick numbers, an axis title or a panel, so the viewer sees half a word or half a picture.",
      "Part II, reusing a figure: crop on white space",
      "widen the crop in src/crop.py until every edge is white; paint out a panel letter that falls inside the crop")
def image_edge_cut(mon, ev, p):
    if ev != "play":
        return
    seen = mon.state.setdefault("image-edge-cut", set())
    for m in leaves(mon.scene, "image-edge-cut"):
        if not isinstance(m, M.AbstractImageMobject) or id(m) in seen or visibility(m) < 0.5:
            continue
        seen.add(id(m))
        lum = _ink(m)
        if lum is None or min(lum.shape) < 20 or (lum > 225).mean() < 0.5:     # photos and dark panels end anywhere
            continue
        ink = lum < 150
        h, w = ink.shape
        for side, edge in (("top", ink[:3]), ("bottom", ink[-3:]), ("left", ink[:, :3]), ("right", ink[:, -3:])):
            if 0.02 < edge.mean() < 0.7:                   # a full-length line along the edge is the figure's frame
                yield (id(m), side), f"a {w}x{h} figure has ink running off its {side} edge ({edge.mean():.0%} of it)"


@rule("front-box-cut", "runtime", "warn", "A frame drawn on the paper's front page (around the title or the author "
      "list) runs through the text: its edge crosses letters, so part of a word sits outside the box.",
      "Part II, open on the paper's front page",
      "make the frame with ink_box(page, y0, y1, color), which fits it to the ink of whole lines")
def front_box_cut(mon, ev, p):
    if ev != "play":
        return
    for m, ok in walk(mon.scene.mobjects):
        fr = getattr(m, "_px_frame", None)
        if fr is None or "front-box-cut" in ok or "*" in ok or visibility(m) < 0.3:
            continue
        im, (x0, y0, x1, y1), (W, H) = fr
        lum = _ink(im) if getattr(im, "_front_page", False) else None
        if lum is None:
            continue
        ink = lum < 128
        h, w = ink.shape
        X0, X1 = min(int(x0 * w / W), w - 1), min(int(x1 * w / W), w - 1)
        Y0, Y1 = min(int(y0 * h / H), h - 1), min(int(y1 * h / H), h - 1)
        for side, line in (("left", ink[Y0:Y1, X0]), ("right", ink[Y0:Y1, X1]), ("top", ink[Y0, X0:X1]),
                           ("bottom", ink[Y1, X0:X1])):
            if line.size and line.mean() > 0.03:
                yield (id(m), side), f"a frame on the front page crosses text along its {side} edge"


@rule("fig-box-cut", "runtime", "error", "A frame on a reused figure (kit fig_box) is placed off what it marks: its top "
      "or bottom edge runs along the plotted data or a line of text instead of the white around it, or a side runs "
      "down through it. Placed by eye from page fractions, a box floats beside its curve or slices a row of points "
      "(user, pet_photon_ml: 'the bounding box here might be misplaced slightly').", "Reusing a figure",
      "read the fractions off tools/figgrid.py's grid and move the edge into the white between curves; a box that "
      "cannot avoid touching points (two series overlap) should frame a narrower stretch where they part")
def fig_box_cut(mon, ev, p):
    if ev != "play":
        return
    flat, side_max = float(opt(mon, "figbox_flat", 0.1)), float(opt(mon, "figbox_side", 0.5))
    for m, ok in walk(mon.scene.mobjects):
        fr = getattr(m, "_fig_frame", None)
        if fr is None or "fig-box-cut" in ok or "*" in ok or visibility(m) < 0.3:
            continue
        im, (x0, y0, x1, y1) = fr
        lum = _ink(im)
        if lum is None:
            continue
        ink = lum < 128
        h, w = ink.shape
        X0, X1 = min(int(x0 * w), w - 1), min(int(x1 * w), w - 1)
        Y0, Y1 = min(int(y0 * h), h - 1), min(int(y1 * h), h - 1)
        if Y1 - Y0 < 2 or X1 - X0 < 2 or ink[Y0:Y1, X0:X1].mean() > 0.4:
            continue                         # a box on a photo or a heatmap: there is no white to put its edges in
        def thin(horiz, k):                  # the edge rides one thin ruled line (a panel's border), white either side
            g = lambda j: (ink[min(max(j, 0), h - 1), X0:X1] if horiz else ink[Y0:Y1, min(max(j, 0), w - 1)]).mean()
            return g(k - 3) < 0.3 and g(k + 3) < 0.3
        for side, line, most, horiz, k in (("top", ink[Y0, X0:X1], flat, True, Y0), ("bottom", ink[Y1, X0:X1], flat, True, Y1),
                                           ("left", ink[Y0:Y1, X0], side_max, False, X0),
                                           ("right", ink[Y0:Y1, X1], side_max, False, X1)):
            if line.size and line.mean() > most and not (line.mean() > 0.85 and thin(horiz, k)):
                yield (id(m), side), (f"a fig_box's {side} edge runs through the figure's ink for "
                                      f"{100 * line.mean():.0f}% of its length (box {x0}, {y0}, {x1}, {y1})")


_REPLACERS = {"Transform", "ReplacementTransform", "TransformMatchingTex", "TransformMatchingShapes", "FadeTransform",
              "FadeTransformPieces", "ClockwiseTransform", "CounterclockwiseTransform", "TransformFromCopy"}


@rule("number-flash", "runtime", "warn", "A number is shown and then replaced or removed so soon that it cannot be "
      "read: a value that morphs into the next one the moment it lands (a bar's 1.02 growing into 1.5 at once, "
      "pet_nanocomposites).", "Part I §1, numbers on things",
      "give it its own cue: say the old value on one bookmark and the change on the next, or keep the old value on "
      "screen beside the new one")
def number_flash(mon, ev, p):
    shown = mon.state.setdefault("number-flash", {})
    if ev == "play":
        T, now = TEXTS(), mon.time()
        for a in _flatten(p.get("anims", ())):
            m = getattr(a, "mobject", None)
            if m is None or not getattr(a, "is_introducer", lambda: False)() or getattr(a, "remover", False):
                continue
            for t, ok in walk([m]):
                if isinstance(t, T) and "number-flash" not in ok and "*" not in ok and re.search(r"\d", label(t)):
                    shown.setdefault(id(t), now)
        return
    if ev != "pre_play":
        return
    now, least = mon.time(), float(opt(mon, "number_min_s", 1.5))
    for a in _flatten(p.get("anims", ())):
        m = getattr(a, "mobject", None)
        if m is None or not (getattr(a, "remover", False) or type(a).__name__ in _REPLACERS):
            continue
        for t in m.get_family():
            t0 = shown.pop(id(t), None)
            if t0 is not None and now - t0 < least:
                yield id(t), f"{label(t)} was on screen {now - t0:.1f} s before {type(a).__name__} took it away"


@rule("label-overhang", "runtime", "warn", "A number or label centred on a shape narrower than itself, so the "
      "shape's own two edges run through the text. label-on-ink asks what fraction of a label's box is foreign "
      "ink and a 2 px outline is a few percent of it, so it cannot see this: capstone's 53% sat across both "
      "sides of a 0.42-wide score bar and passed every check. A number belongs on the thing it measures, which "
      "means beside it when the thing is thinner than the number.",
      "Part I, a number goes on the thing it measures",
      "move the text clear of the shape (next_to), or widen the shape so the text fits inside it")
def label_overhang(mon, ev, p):
    if ev != "play":
        return
    # drawn leaves only: a group's box says nothing about where its ink is. A text's own glyphs are leaf
    # VMobjects too, and every one of them is narrower than the word it belongs to, so the whole family of
    # every text on screen is excluded first -- without that the rule reports each label against its neighbour's
    # letters (52 findings on the fixture alone).
    glyphs = {id(s) for m, _ in walk(mon.scene.mobjects) if isinstance(m, TEXTS()) for s in m.get_family()}
    shapes = [m for m, ok in walk(mon.scene.mobjects)
              if "label-overhang" not in ok and "*" not in ok and id(m) not in glyphs
              and not isinstance(m, M.AbstractImageMobject)
              and len(getattr(m, "points", ())) > 1 and visibility(m) >= 0.5]
    for t in leaves(mon.scene, "label-overhang"):
        if not isinstance(t, TEXTS()) or visibility(t) < 0.5:
            continue
        x0, y0, x1, y1 = bbox(t)
        for m in shapes:
            bx0, by0, bx1, by1 = bbox(m)
            # the shape has to be narrower than the text AND inside it on both sides: a box drawn around a
            # label is wider, and a label beside a shape overlaps on one side at most
            if bx0 <= x0 or bx1 >= x1 or min(y1, by1) - max(y0, by0) <= 0:
                continue
            # a hairline is not a thing a number can sit on top of in the sense this rule means: a vertical
            # rule, an axis, a leader all cross a label by a pixel or two and reading them as "the text is
            # centred on this" found 60 of these across the corpus, none of them the defect
            if bx1 - bx0 < float(opt(mon, "overhang_min_width", 0.05)):
                continue
            # and it has to be MUCH narrower, or this is a sign drawn inside its own badge: a + in a circle
            # overhangs by a few percent on purpose, and 43 of those came from one video
            if bx1 - bx0 > float(opt(mon, "overhang_frac", 0.7)) * (x1 - x0):
                continue
            # and taller than the text by a good margin, which is what makes it a bar, a column or a gauge --
            # the thing a reading gets laid across. Without this the rule is the bounding-box question that
            # shape-overlap and line-over-label were cut for: a box around one term of an equation, an arrow
            # tip inside a label's box and a dot beside a symbol were 31 findings and none of them the defect.
            if (by1 - by0) < float(opt(mon, "overhang_tall", 2.0)) * (y1 - y0):
                continue
            yield (id(t), id(m)), (f"{label(t)} is centred on a {type(m).__name__} narrower than itself "
                                   f"(text {x1 - x0:.2f} wide, {type(m).__name__} {bx1 - bx0:.2f}), so its "
                                   f"edges run through the text")
            break


# ---- colour rules (visual-rules checklist, 8 Dec 2026) ------------------------------------------------------------
_BG = (0x0F / 255, 0x11 / 255, 0x17 / 255)          # common.py's background #0f1117


def _drawn_colours(mon, rule_id):
    """{hex: (r, g, b)} of what is on screen, each blended over the background by its opacity: fills and strokes of
    every visible VMobject (a text's glyphs included). Dim fills enter as the dark colour the viewer sees."""
    out = {}
    for m, ok in walk(mon.scene.mobjects):
        if rule_id in ok or "*" in ok or not isinstance(m, M.VMobject) or not m.has_points():
            continue
        cands = []
        try:
            if m.get_fill_opacity() >= 0.15:
                cands.append((m.get_fill_color(), m.get_fill_opacity()))
            if m.get_stroke_width() > 0 and m.get_stroke_opacity() >= 0.15:
                cands.append((m.get_stroke_color(), m.get_stroke_opacity()))
        except Exception:
            continue
        for c, a in cands:
            try:
                r, g, b = M.ManimColor(c).to_rgb()
            except (ValueError, TypeError):
                continue
            rgb = tuple(float(a) * v + (1 - float(a)) * bg for v, bg in zip((r, g, b), _BG))
            out["#%02x%02x%02x" % tuple(round(255 * v) for v in rgb)] = rgb
    return out


def _lin(v):
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def _lab(rgb):
    r, g, b = (_lin(v) for v in rgb)
    x, y, z = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047, 0.2126 * r + 0.7152 * g + 0.0722 * b, \
              (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883
    f = lambda t: t ** (1 / 3) if t > 216 / 24389 else (24389 / 27 * t + 16) / 116
    fx, fy, fz = f(x), f(y), f(z)
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)


def _de(a, b):
    return sum((p - q) ** 2 for p, q in zip(a, b)) ** 0.5


# Machado, Oliveira and Fernandes 2009, severity 1.0, applied to linear RGB
_CVD = {"deuteranopia": ((0.367322, 0.860646, -0.227968), (0.280085, 0.672501, 0.047413), (-0.011820, 0.042940, 0.968881)),
        "protanopia": ((0.152286, 1.052583, -0.204868), (0.114503, 0.786281, 0.099216), (-0.003882, -0.048116, 1.051998))}


def _simulate(rgb, kind):
    lin = [_lin(v) for v in rgb]
    out = [max(0.0, min(1.0, sum(w * v for w, v in zip(row, lin)))) for row in _CVD[kind]]
    return tuple(12.92 * v if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055 for v in out)


def _chroma(rgb):
    _, a, b = _lab(rgb)
    return (a * a + b * b) ** 0.5


@rule("colour-blind-pair", "runtime", "warn", "Two colours on screen that differ for normal vision come close under "
      "deuteranopia or protanopia and differ little in lightness, so a colour-blind viewer cannot tell the two "
      "things apart.", "Part IV, Colours survive colour-blindness",
      "change one colour's lightness (or take both from the Okabe-Ito palette), or add a dash, shape or label")
def colour_blind_pair(mon, ev, p):
    if ev != "play" or isinstance(mon.scene, M.ThreeDScene):
        return
    near = float(opt(mon, "cb_distance", 3))           # CIE76 distance below which two simulated colours merge
    dl = float(opt(mon, "cb_lightness", 15))            # lightness (L*) difference above which they stay apart
    normal = float(opt(mon, "cb_normal", 60))           # the two colours must differ at least this much to the eye
    grey = float(opt(mon, "cb_grey", 15))               # chroma below this is a grey: exempt
    bg = _lab(_BG)
    cols = {h: (rgb, _lab(rgb)) for h, rgb in _drawn_colours(mon, "colour-blind-pair").items()}
    cols = {h: v for h, v in cols.items() if _chroma(v[0]) >= grey and _de(v[1], bg) >= 25}
    hs = sorted(cols)
    worst = None                                         # one finding per scene: the pair that merges most
    for i in range(len(hs)):
        for j in range(i + 1, len(hs)):
            (ra, la), (rb, lb) = cols[hs[i]], cols[hs[j]]
            if _de(la, lb) < normal or abs(la[0] - lb[0]) >= dl:
                continue
            for kind in _CVD:
                d = _de(_lab(_simulate(ra, kind)), _lab(_simulate(rb, kind)))
                if d < near and (worst is None or d < worst[0]):
                    worst = (d, f"{hs[i]} and {hs[j]} differ (distance {_de(la, lb):.0f}) but under {kind} "
                                f"are {d:.0f} apart with lightness {abs(la[0] - lb[0]):.0f} apart")
    if worst:
        yield "scene", worst[1]


@rule("hue-count", "runtime", "warn", "More than seven distinct hues (30 degree bins) are on screen at one settled frame, so "
      "colour stops stating a kind (DESIGN.md asks for two or three, and seven categories at most).", "Part IV, Colour states a kind",
      "give the extra things one hue in different lightness, or dim what is not under discussion")
def hue_count(mon, ev, p):
    if ev != "play" or isinstance(mon.scene, M.ThreeDScene):
        return
    import colorsys
    most = int(opt(mon, "hue_max", 7))             # DESIGN.md: past seven categories, group them
    grey = float(opt(mon, "hue_grey", 15))
    bg = _lab(_BG)
    bins = {}
    for h, rgb in _drawn_colours(mon, "hue-count").items():
        lab = _lab(rgb)
        if _chroma(rgb) < grey or _de(lab, bg) < 25:
            continue
        bins.setdefault(int(colorsys.rgb_to_hsv(*rgb)[0] * 360 // 30), []).append(h)
    if len(bins) > most:
        yield "scene", f"{len(bins)} hues on screen (limit {most}): " + ", ".join(v[0] for _, v in sorted(bins.items()))


@rule("text-small", "runtime", "warn", "A visible Text or Tex is rendered under 12 pt as scaled on screen; DESIGN.md "
      "asks for 24 pt at 1080p, a target the videos meet in 69 of 599 scenes.", "Part IV, Readable at 1080p",
      "raise its font_size (or its scale) to 24 or more, or cut the label")
def text_small(mon, ev, p):
    if ev != "play" or isinstance(mon.scene, M.ThreeDScene):
        return
    least = float(opt(mon, "min_font", 12))        # DESIGN.md asks 24; the videos use 16-22 throughout (599 scenes), so only the unreadable is flagged
    small = []
    for t in leaves(mon.scene, "text-small"):
        if not isinstance(t, TEXTS()) or visibility(t) < 0.3:
            continue
        try:
            fs = float(t.font_size)           # manim's: initial font size times how far the text was scaled since
        except (AttributeError, TypeError, ZeroDivisionError):
            continue
        if fs < least - 0.5:
            small.append((fs, t))
    if small:
        fs, t = min(small, key=lambda x: x[0])
        yield "scene", f"{label(t)} is rendered at {fs:.0f} pt (floor {least:.0f}; {len(small)} such texts on screen)"


@rule("line-through-box", "runtime", "warn", "A line or arrow crosses the inside of a rectangle that neither of its "
      "ends touches.", "Part IV, Nearness states membership (a line passes around a box it does not connect to)",
      "route the line around the box, or end it on the box")
def line_through_box(mon, ev, p):
    if ev != "play" or isinstance(mon.scene, M.ThreeDScene):
        return
    pad = float(opt(mon, "line_touch", 0.15))            # an end this close to a box connects to it
    cross = float(opt(mon, "line_cross", 0.15))          # shortest stretch inside a box that counts as crossing
    X0, Y0, X1, Y1 = frame_box(mon.scene)
    big = float(opt(mon, "box_max_frac", 0.5)) * (X1 - X0) * (Y1 - Y0)
    items = list(walk(mon.scene.mobjects))
    glyphs = {id(s) for m, _ in items if isinstance(m, TEXTS()) for s in m.get_family()}
    rects = [(m, bbox(m)) for m, ok in items if isinstance(m, M.Rectangle) and id(m) not in glyphs
             and "line-through-box" not in ok and "*" not in ok and visibility(m) >= 0.3]
    rects = [(m, b) for m, b in rects if 0 < (b[2] - b[0]) * (b[3] - b[1]) < big]
    lines = [m for m, ok in items if isinstance(m, M.Line) and not isinstance(m, M.NumberLine) and id(m) not in glyphs
             and "line-through-box" not in ok and "*" not in ok and visibility(m) >= 0.3]
    least = float(opt(mon, "box_min_side", 0.5))         # ticks, bars and dots are not boxes a line can pass around
    found = []
    inside = lambda pt, b, e: b[0] - e <= pt[0] <= b[2] + e and b[1] - e <= pt[1] <= b[3] + e
    for ln in lines:
        a, c = ln.get_start(), ln.get_end()
        for m, b in rects:
            if inside(a, b, pad) or inside(c, b, pad):
                continue                                 # an end touches it: connected (and contains-both is exempt)
            # nested frames: a rectangle holding other rectangles is a frame around a drawing, not a box
            if any(o is not m and b[0] <= ob[0] and b[1] <= ob[1] and b[2] >= ob[2] and b[3] >= ob[3] for o, ob in rects):
                continue
            if min(b[2] - b[0], b[3] - b[1]) < least:
                continue
            t0, t1 = 0.0, 1.0                            # Liang-Barsky: the part of the segment inside the box
            for lo, hi, p0, dp in ((b[0], b[2], a[0], c[0] - a[0]), (b[1], b[3], a[1], c[1] - a[1])):
                if abs(dp) < 1e-9:
                    if not lo < p0 < hi:
                        t0, t1 = 1.0, 0.0
                    continue
                u, v = (lo - p0) / dp, (hi - p0) / dp
                t0, t1 = max(t0, min(u, v)), min(t1, max(u, v))
            seg = ((c[0] - a[0]) ** 2 + (c[1] - a[1]) ** 2) ** 0.5
            if t1 > t0 and (t1 - t0) * seg >= cross:
                found.append(f"a {type(ln).__name__} from ({a[0]:.1f}, {a[1]:.1f}) to ({c[0]:.1f}, {c[1]:.1f}) "
                                        f"crosses a {type(m).__name__} (box x {b[0]:.1f}..{b[2]:.1f}, y {b[1]:.1f}..{b[3]:.1f}) it does not touch")
    if found:
        yield "scene", found[0] + (f" (and {len(found) - 1} more)" if len(found) > 1 else "")
