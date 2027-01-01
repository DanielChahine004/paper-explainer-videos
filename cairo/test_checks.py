"""python test_checks.py : one planted fault per check rule, a clean scene, and a few analytic facts of the kit."""
import json, os, subprocess, sys, tempfile, unittest
from unittest import mock
from pathlib import Path
import numpy as np
from ckit import *
from ckit import _false_sums

HERE = Path(__file__).resolve().parent


def fixture_voice():
    """Two narration lines with word timings chosen by hand: line 1 has cue 'a' at 0 s and 'b' at 1.0 s and lasts 3 s;
    line 2 has cue 'c' at 0.5 s of its own block and lasts 2 s."""
    d = Path(tempfile.mkdtemp())

    def entry(text, words):
        return {"input_text": text, "input_data": {"input_text": text}, "original_audio": "x.mp3",
                "word_boundaries": [{"audio_offset": int(t * 1e7), "text_offset": o} for t, o in words]}
    (d / "cache.json").write_text(json.dumps([
        entry("one two three", [(0, 0), (1.0, 4), (3.0, 13)]),
        entry("four five", [(0, 0), (0.5, 5), (2.0, 9)])]))
    return d


ONE = "<bookmark mark='a'/>one <bookmark mark='b'/>two three"
TWO = "four <bookmark mark='c'/>five"


def rules(s):
    return {f.rule for f in s.check()}


class Faults(unittest.TestCase):
    def test_clean_scene_passes(self):
        s = Scene(voice=fixture_voice())
        t, u = Text("title").to_edge(UP), Text("label").move_to((0, -2))
        line = Line((-3, 0), (3, 0))
        with s.say(ONE):
            s.at("a", fade_in(t), draw(line))
            s.at("b", write(u))
        with s.say(TWO):
            s.at("c", fade_out(u))
        self.assertEqual(s.check(), [])

    def plant(self, rule, build):
        s = Scene(duration=4)
        obj = build(s)
        found = s.check()
        self.assertEqual({f.rule for f in found}, {rule}, found)
        if obj is not None:
            ok(obj, rule)
            self.assertEqual(s.check(), [], "ok() did not silence it")
        return found

    def test_frame(self):
        def build(s):
            t = Text("outside").move_to((7, 0))
            s.at(1.0, fade_in(t))
            return t
        f = self.plant("frame", build)
        self.assertIn("outside", f[0].name)
        self.assertGreaterEqual(f[0].t, 1.0)

    def test_overlap(self):
        def build(s):
            a, b = Text("first label"), Text("second label").move_to((0.3, 0.05))
            s.add(a, b)
            return b
        self.plant("overlap", build)

    def test_crossing(self):
        def build(s):
            t, l = Text("label"), Line((-2, -1), (2, 1))
            s.add(t, l)
            return l
        self.plant("crossing", build)

    def test_crossing_by_an_arrow_head(self):
        def build(s):
            t, a = Text("label"), Arrow((-3, 0), (0.1, 0), tip=1.0)    # the line stops short; only the head covers it
            s.add(t, a)
            return a
        self.plant("crossing", build)

    def test_size(self):
        def build(s):
            t = Text("tiny", size=10)
            s.add(t)
            return t
        self.plant("size", build)

    def test_size_floor_is_24(self):
        s = Scene(duration=1)
        s.add(Text("source note", 22), Text("as small as it goes", 24).move_to((0, -2)))
        self.assertEqual([(f.rule, "source note" in f.name) for f in s.check()], [("size", True)])

    def test_two_labels_that_read_as_one_line(self):
        def build(s):
            a = Text("subtraction computed here", 24, GREY).move_to((-3, -3.6))
            b = Text("depth in water (mm)", 26, GREY).next_to(a, RIGHT, 0.2).shift((0, 0.12))    # Tail of mixed_beam, 28 Dec 2026
            s.add(a, b)
            return b
        self.plant("runon", build)

    def test_neighbours_that_do_not_read_as_one_line(self):
        s = Scene(duration=1)
        a = Text("carbon", 28, ORANGE).move_to((-3, 1))
        s.add(a, Text("helium", 28, BLUE).next_to(a, RIGHT, 0.2),                    # another colour
              Text("network", 28).move_to((-3, -1)), Text("nothing moved", 28).move_to((1, -1)),     # far apart
              Text("0", 28).move_to((-3, -3)), Text("20", 28).move_to((-2.6, -3)))    # tick labels
        self.assertEqual(s.check(), [])

    def test_false_sum_built_from_pieces(self):
        def build(s):
            eq = Text("=", 42)
            s.add(eq, Text("12 / 3", 42).next_to(eq, LEFT, 0.22), Text("3.999", 44).next_to(eq, RIGHT, 0.22))  # Ring, 28 Dec 2026
            return eq
        self.plant("sum", build)

    def test_which_sums_are_false(self):
        for bad in ("12 / 3 = 3.999", "4 / 1 = 4.002", "2 + 2 = 5", "318 \u2212 104 = 215", "2 \u00d7 3 + 1 = 8", "10 - 2 \u00d7 3 = 24"):
            self.assertEqual(len(_false_sums(bad)), 1, bad)
        for good in ("12 / 3 = 4", "11.998 / 3 = 3.999", "318 \u2212 104 = 214", "3.11 \u2212 1 = 2.11", "2 \u00d7 3 + 1 = 7", "1 / 3 = 0.33",
                     "x / 3 = 4", "mass / charge = 4", "2^3 / 2 = 4", "5 to 7 %", "E = 2 + 3", "1 + x + 2 = 9", "2 / 3 = 4 / 6"):
            self.assertEqual(_false_sums(good), [], good)

    def test_overrun(self):
        s = Scene(voice=fixture_voice())
        t = Text("late")
        with s.say(ONE):
            s.at("b", fade_in(t, dur=2.5))          # starts at 1.0 s, ends at 3.5 s; the next line starts at 3.0 s
        with s.say(TWO):
            pass
        found = s.check()
        self.assertEqual({f.rule for f in found}, {"overrun"}, found)
        ok(t, "overrun")
        self.assertEqual(s.check(), [])

    def test_overrun_of_a_value(self):
        s = Scene(voice=fixture_voice())
        v = Value(0)
        with s.say(ONE):
            s.at("b", v.to(1, dur=2.5))
        with s.say(TWO):
            pass
        self.assertEqual({f.rule for f in s.check()}, {"overrun"})
        ok(v, "overrun")
        self.assertEqual(s.check(), [])

    def test_cue(self):
        s = Scene(voice=fixture_voice())
        with s.say(ONE):
            s.at("zz", fade_in(Text("x")))
        found = s.check()
        self.assertEqual({f.rule for f in found}, {"cue"}, found)
        self.assertIn("zz", found[0].message)

    # ---- a filled thing over a label
    def test_cover_by_a_dot(self):
        def build(s):
            t, d = Text("covered"), Dot((0, 0), 0.12)
            s.add(t, d)
            return d
        self.plant("cover", build)

    def test_cover_by_a_shape_under_part_of_a_label(self):
        def build(s):
            r = Rect(1.0, 1.0, BLUE, fill=1, stroke=0, pos=(-1.2, 0))
            s.add(r, Text("a long label here"))
            return r
        self.plant("cover", build)

    def test_cover_by_an_image(self):
        import cairocffi as cairo
        png = cairo.ImageSurface(cairo.FORMAT_ARGB32, 10, 10)
        path = Path(tempfile.mkdtemp()) / "a.png"
        png.write_to_png(str(path))

        def build(s):
            t, i = Text("label"), Image(path, 1.0)
            s.add(t, i)
            return i
        self.plant("cover", build)

    def test_a_panel_holding_its_label_is_clean(self):
        s = Scene(duration=2)
        s.add(Rect(3, 1, BLUE, fill=0.5), Text("inside"))
        self.assertEqual(s.check(), [])

    # ---- labels too close
    def test_gap_between_labels(self):
        def build(s):
            a = Text("first")
            b = Text("second").next_to(a, RIGHT, 0.03)
            s.add(a, b)
            return b
        self.plant("gap", build)

    def test_gap_to_a_box(self):
        def build(s):
            t = Text("label")
            r = Rect(1, 1).next_to(t, RIGHT, 0.04)
            s.add(t, r)
            return r
        self.plant("gap", build)

    def test_a_surround_does_not_touch_its_own_part(self):
        s = Scene(duration=2)
        m = Math("a{{q|x}}b", 72)                            # the neighbours sit closer to the box than MIN_GAP
        s.add(m, Surround(m.part("q"), buff=0.03))
        self.assertEqual(s.check(), [])

    def test_phone_width_floor(self):
        """A loop shown 354 px wide: 44 pt is 44*354/1920 = 8.1 px (refused), 60 pt is 11.06 px (allowed)."""
        s = Scene(duration=1)
        s.add(Text("small words", size=44), Text("large words", size=60).move_to((0, -2)))
        self.assertEqual(s.check(), [])
        with mock.patch.dict(os.environ, {"CKIT_PHONE_WIDTH": "354"}):
            f = s.check()
        self.assertEqual([(x.rule, "small words" in x.name) for x in f], [("size", True)])
        self.assertIn("8.1 px at 354 px wide", f[0].message)

    def test_taller_frame(self):
        """1440 px at 135 px per unit is 10.67 units, so y = 5 is inside it and outside the default 8."""
        tall = Scene(duration=1, height=1440)
        tall.add(Text("high up").move_to((0, 5)))
        self.assertEqual(tall.check(), [])
        self.assertEqual(tall.frame(0).shape, (1440, 1920, 4))
        plain = Scene(duration=1)
        plain.add(Text("high up").move_to((0, 5)))
        self.assertEqual({x.rule for x in plain.check()}, {"frame"})
        self.assertEqual(plain.frame(0).shape, (1080, 1920, 4))

    def test_upright_frame(self):
        """1080 x 1920 at 135 px per unit is 8 x 14.2 units: x = 5 is outside it, y = 6.5 inside; the next scene is 1920 wide again."""
        up = Scene(duration=1, width=1080, height=1920)
        up.add(Text("top").move_to((0, 6.5)))
        self.assertEqual(up.check(), [])
        self.assertEqual(up.frame(0).shape, (1920, 1080, 4))
        up.add(Text("side").move_to((5, 0)))
        self.assertEqual({x.rule for x in up.check()}, {"frame"})
        self.assertEqual(Scene(duration=1).frame(0).shape, (1080, 1920, 4))

    def test_live_never_shown(self):
        """A Live that is built but never added is invisible in the film (2 Jan 2027: a reel's rays and map); one shown passes."""
        s = Scene(duration=1)
        shown, lost = Live(lambda: Dot((0, 0))), Live(lambda: Dot((1, 0)))
        s.add(shown)
        self.assertEqual([(x.rule, x.name) for x in s.check()], [("unused", lost.name)])
        s.add(lost)
        self.assertEqual(s.check(), [])

    def test_exit_code(self):
        src = "from ckit import *\ns = Scene(duration=1)\ns.add(Text('x', size=8))\ns.main()\n"
        p = subprocess.run([sys.executable, "-c", src, "check"], capture_output=True, text=True,
                           env={**os.environ, "PYTHONPATH": str(HERE)})
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("size", p.stdout)


class Facts(unittest.TestCase):
    def test_cue_times_from_word_timings(self):
        s = Scene(voice=fixture_voice())
        with s.say(ONE):
            self.assertEqual((s.cue("a"), s.cue("b")), (0.0, 1.0))
        s.wait(0.5)
        with s.say(TWO):
            self.assertAlmostEqual(s.cue("c"), 3.0 + 0.5 + 0.5)
        self.assertAlmostEqual(s.duration, 5.5)

    def test_projection_looking_down_z(self):
        v = View(phi=0, theta=-90)
        np.testing.assert_allclose(v.screen((1, 2, 0)), (1, 2), atol=1e-9)
        v = View(phi=90, theta=-90)                       # from the front: world z is up
        np.testing.assert_allclose(v.screen((1, 0, 2)), (1, 2), atol=1e-9)

    def test_placement(self):
        a, b = Rect(2, 1), Rect(1, 1)
        b.next_to(a, RIGHT, buff=0.5)
        np.testing.assert_allclose(b.box(), (1.5, -0.5, 2.5, 0.5), atol=1e-9)

    def test_rotate_group_about_its_centre(self):
        g = Group(Rect(1, 1, pos=(-1, 0)), Rect(1, 1, pos=(1, 0))).rotate(np.pi / 2)    # a 3 x 1 row stood up
        np.testing.assert_allclose(g.box(), (-0.5, -1.5, 0.5, 1.5), atol=1e-9)

    def test_any_frame_alone(self):
        def build():
            s = Scene(duration=4)
            d, v = Dot((0, 0)), Value(1.0)
            s.add(Live(lambda: Dot((v(), 1))))
            s.at(1.0, move(d, (2, 0), dur=1), v.to(3.0, dur=2, rate=linear))
            return s
        a = build()
        for t in (3.5, 0.0):
            a.frame(t)
        np.testing.assert_array_equal(a.frame(2.0), build().frame(2.0))

    def test_written_text_is_hidden_until_its_turn(self):
        """The first two scenes showed every glyph whole from the start, then erased and rewrote each in turn."""
        s = Scene(cues={"a": 1}, duration=4)
        t = Text("overlap")
        s.at("a", write(t, 1.2))
        last = max(t.leaves(), key=lambda o: o.box()[0])
        self.assertEqual(last.val("draw", 1.05), 0.0)
        self.assertEqual(last.val("draw", 2.3), 1.0)

    def test_hole_stays_a_hole(self):
        s = Scene(duration=1, bg="#000000")
        o = Text("O", size=300)
        s.add(o)
        img = s.frame(0.5)
        self.assertEqual(int(img[540, 960, :3].max()), 0)
        self.assertGreater(int(img[540, :, :3].max()), 200)

    def test_morph_crossfades_unlike_glyphs(self):
        kinds = lambda a, b: [p.kind for p in plan_morph(a, b)]
        self.assertEqual(kinds(Math("z"), Math("8")), ["fade"])      # one contour against three
        self.assertEqual(kinds(Math("6"), Math("6").scale(2)), ["slide"])

    def test_morph_keeps_unchanged_glyphs_lit(self):
        s = Scene(duration=2, bg="#000000")
        a, b = Math("x", 300), Math("x", 300)          # nothing changes, so no frame may dim
        s.add(a)
        s.at(0.5, morph(a, b, 1.0))
        for t in (0.25, 0.75, 1.0, 1.25, 1.75):
            self.assertEqual(int(s.frame(t)[..., :3].max()), 255, t)

    def test_image_the_right_way_up(self):
        import cairocffi as cairo
        png = cairo.ImageSurface(cairo.FORMAT_ARGB32, 10, 10)       # red above blue
        c = cairo.Context(png)
        for y, col in ((0, (1, 0, 0)), (5, (0, 0, 1))):
            c.rectangle(0, y, 10, 5)
            c.set_source_rgb(*col)
            c.fill()
        path = Path(tempfile.mkdtemp()) / "two.png"
        png.write_to_png(str(path))
        s = Scene(duration=1)
        s.add(Image(path, 4))
        img = s.frame(0.5)                                          # BGRA; row 540 is the middle
        self.assertEqual(img[540 - 200, 960, :3].tolist(), [0, 0, 255])
        self.assertEqual(img[540 + 200, 960, :3].tolist(), [255, 0, 0])

    def test_part(self):
        m = Math("a + {{q|b c}}")
        self.assertEqual(len(m.part("q").leaves()), 2)
        with self.assertRaises(KeyError):
            m.part("nope")


def shown(s, t, leaves):
    """(prim, box) of the visible primitives at time t that come from any of `leaves`."""
    ids = {id(o) for o in leaves}
    return [(p, bbox_of(p.contours)) for p in s.prims(t) if id(p.owner) in ids and p.alpha > 0.05 and p.contours]


def meet(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


class Morphs(unittest.TestCase):
    def test_old_and_new_never_overprint(self):
        s = Scene(duration=3)
        a, b = Text("WMWM", 90), Text("8888", 90)
        s.add(a)
        s.at(1.0, morph(a, b, 1.0))
        seen = set()
        for t in np.linspace(1.0, 1.999, 61):
            old, new = shown(s, t, a.leaves()), shown(s, t, b.leaves())
            seen |= {"old"} if old else set()
            seen |= {"new"} if new else set()
            self.assertFalse([1 for _, x in old for _, y in new if meet(x, y)], f"old over new at {t:.3f}")
        self.assertEqual(seen, {"old", "new"})

    def test_a_new_glyph_starts_inside_the_box_round_it(self):
        s = Scene(duration=3)
        e2, e3 = (Math("K {{q|%s}}/beta^2" % q, 100) for q in ("6^2", "36"))
        b2, b3 = (Surround(e.part("q"), buff=0.07) for e in (e2, e3))
        s.add(e2, b2)
        s.at(1.0, morph(e2, e3, 0.8), morph(b2, b3, 0.8))
        three = min(e3.part("q").leaves(), key=lambda o: o.box()[0])
        boxed = 0
        for t in np.linspace(1.0, 1.799, 49):
            got = shown(s, t, [three])
            if not got:
                continue
            box = [bbox_of(p.contours) for p in s.prims(t) if p.kind == "stroke" and p.morph and p.text is None
                   and np.ptp(p.contours[0][:, 1]) > 0.3]
            self.assertEqual(len(box), 1)
            boxed += 1
            g, f = got[0][1], box[0]
            self.assertTrue((g[:2] >= f[:2] - 0.01).all() and (g[2:] <= f[2:] + 0.01).all(), f"t={t:.3f}: {g} not in {f}")
        self.assertGreater(boxed, 3)


class Features(unittest.TestCase):
    def test_easing_is_manims(self):
        # manim.utils.rate_functions.smooth of Manim Community 0.19
        for u, want in ((0, 0), (0.1, 0.011446579538697649), (0.25, 0.07010371654510815), (0.5, 0.5),
                        (0.75, 0.929896283454892), (1, 1)):
            self.assertAlmostEqual(smooth(u), want, places=12)

    def test_dash_count(self):
        s = Scene(duration=1, bg="#000000")
        line = Line((-5, 0), (5, 0), stroke=2, dashes=10)
        s.add(line)
        on = s.frame(0.5)[540, :, 0] > 128
        self.assertEqual(int((on[1:] & ~on[:-1]).sum()), 10)
        d, g = line.dash
        self.assertAlmostEqual(10 * d + 9 * g, 10.0)

    def test_dimension_cross_tick(self):
        d = Dimension((-2, 1), (2, 1), "4 cm")
        np.testing.assert_allclose(d[1].box(), (-2, 0.9, -2, 1.1), atol=1e-9)
        label = d[3].box()
        self.assertAlmostEqual((label[0] + label[2]) / 2, 0, places=6)
        self.assertAlmostEqual(label[1], 1.12, places=6)
        np.testing.assert_allclose(Cross(Rect(2, 1, pos=(1, 1))).box(), (0, 0.5, 2, 1.5), atol=1e-9)
        t = Tick((1, 2), 0.5)
        x0, y0, x1, y1 = t.box()
        np.testing.assert_allclose(((x0 + x1) / 2, (y0 + y1) / 2, x1 - x0), (1, 2, 0.5), atol=1e-9)

    def test_arrow_grows_from_its_tail(self):
        s = Scene(duration=2)
        a = Arrow((1, 0), (5, 0))
        s.at(0.5, grow(a, 1.0))
        NOW_ = 1.0                                           # half way: smooth(0.5) = 0.5
        pts = np.vstack([c for p in s.prims(NOW_) for c in p.contours])
        self.assertAlmostEqual(pts[:, 0].min(), 1.0, places=6)
        self.assertAlmostEqual(pts[:, 0].max(), 3.0, places=6)

    def test_multi_line_text_is_centred(self):
        t = Text("a much wider first line\nno")
        ys = [o.box()[1] for o in t.leaves()]
        cut = (max(ys) + min(ys)) / 2
        rows = [union([o.box() for o in t.leaves() if (o.box()[1] > cut) == top]) for top in (True, False)]
        self.assertAlmostEqual((rows[0][0] + rows[0][2]) / 2, (rows[1][0] + rows[1][2]) / 2, delta=0.04)

    def test_signed_log_axis_and_tick_labels(self):
        ax = Axes((0, 1), (-2, 2), 4, 4, y_signed_log=1 / 30, y_ticks={-1: "low", 0: "0", 1: "high"})
        top = np.log10(1 + 30 * 2)
        for w in (-1, 0, 0.1, 1):
            want = -2 + 4 * (np.sign(w) * np.log10(1 + 30 * abs(w)) + top) / (2 * top)
            self.assertAlmostEqual(float(ax.p(0, w)[1]), want)
        self.assertEqual(len([o for o in ax.objs if "low" in o.name or "high" in o.name]), 2)

    def test_stem(self):
        ax = Axes((0, 3), (-1, 1), 6, 2)
        dots = ax.stem([1, 2], [1, -0.5])[1::2]
        np.testing.assert_allclose([d.center() for d in dots], [(-1, 1), (1, -0.5)], atol=1e-9)
        half = ax.stem([1, 2], [1, -0.5], grown=0.5)[1::2]
        np.testing.assert_allclose([d.center() for d in half], [(-1, 1), (1, 0)], atol=1e-9)


class Solid(unittest.TestCase):
    def test_a_face_seen_head_on_has_the_colour_asked_for(self):
        for build in (lambda v: v.cuboid((0, 0, 0), (2, 2, 2), "#4c8fe0", fill=1, stroke=0),
                      lambda v: v.heightfield(lambda x, y: 0 * x, (-1, 1), (-1, 1), color="#4c8fe0", fill=1)):
            s = Scene(duration=1)
            v = View(phi=0, theta=-90)
            build(v)
            s.add(v)
            np.testing.assert_allclose(s.frame(0.5)[540 + 7, 960 + 11, 2::-1], (76, 143, 224), atol=1)

    def test_surface_follows_a_value(self):
        s = Scene(duration=3)
        h = Value(1.0)
        v = View(phi=90, theta=-90)                          # from the front: world z is up
        it = v.heightfield(lambda x, y: h() * np.exp(-x * x - y * y), (-2, 2), (-2, 2), color=BLUE, grid=5)
        s.add(v)
        s.at(1.0, h.to(2.0, 1.0))
        for t, top in ((0.5, 1.0), (2.5, 2.0)):
            ys = np.vstack([c for p in s.prims(t) for c in p.contours])[:, 1]
            self.assertAlmostEqual(ys.max(), top, places=6)

    def test_parametric_surface_and_rim(self):
        s = Scene(duration=1)
        v = View(phi=0, theta=-90)
        v.surface(lambda a, b: (a * np.cos(b), a * np.sin(b), 0 * a), (0, 2), (0, 2 * np.pi), (10, 40), rim=0.2,
                  fill=0.5)
        s.add(v)
        prims = s.prims(0.5)
        pts = np.vstack([c for p in prims for c in p.contours])
        self.assertAlmostEqual(float(np.linalg.norm(pts, axis=1).max()), 2 * 0.95, delta=0.11)
        self.assertLess(min(p.alpha for p in prims), 0.2)
        self.assertAlmostEqual(max(p.alpha for p in prims), 0.5)

    def test_move_and_grow_a_sphere(self):
        s = Scene(duration=3)
        v = View(phi=0, theta=-90)
        ball = v.sphere((0, 0, 0), 0.5)
        s.add(v)
        s.at(1.0, move(ball, (2, 1, 0), 1.0))
        s.at(2.0, resize(ball, 2.0, 0.5))

        def box(t):
            return bbox_of(s.prims(t)[0].contours)
        np.testing.assert_allclose(box(1.5), (0.5, 0.0, 1.5, 1.0), atol=1e-6)
        np.testing.assert_allclose(box(2.9), (1.0, 0.0, 3.0, 2.0), atol=1e-6)
        with self.assertRaises(TypeError):
            s.at(2.9, shift(ball, (1, 0)))

    def test_dashed_3d_line(self):
        s = Scene(duration=1)
        v = View(phi=0, theta=-90)
        v.line((-1, 0, 0), (1, 0, 0), dash=(0.1, 0.1))
        s.add(v)
        self.assertEqual(s.prims(0.5)[0].dash, (0.1, 0.1))

    def test_a_tied_label_pulses_and_resizes_about_itself(self):
        s = Scene(duration=4)
        v = View(phi=0, theta=-90, pos=(3, 1))
        tag = v.pin(Text("pinned"), (1, 0, 0), (0, 0.5))
        s.add(v, tag)
        s.at(1.0, pulse(tag, 1.5, dur=1.0))
        s.at(2.5, resize(tag, 2.0, 0.5))
        for t in (0.5, 1.5, 3.5):
            b = union([bbox_of(p.contours) for p in s.prims(t)])
            np.testing.assert_allclose((b[:2] + b[2:]) / 2, (4, 1.5), atol=0.02, err_msg=f"t={t}")

    def test_label_ignores_the_faded_part_of_a_surface(self):
        s = Scene(duration=1)
        v = View(phi=0, theta=-90)
        sheet = v.heightfield(lambda x, y: 0 * x, (-3, 3), (-1, 1), (60, 20), rim=lambda x, y, z: 1.0 * (x <= 0.5))
        tag = v.label(Text("edge"), (0, 0, 0), side=RIGHT, clear=[sheet], gap=0.15)
        s.add(v, tag)
        left = min(bbox_of(p.contours)[0] for p in s.prims(0.5) if p.text is not None)
        self.assertAlmostEqual(left, 0.65, delta=0.06)

    def test_label_stays_clear_through_a_turn(self):
        s = Scene(duration=5)
        v = View(phi=60, theta=-90, dist=20)
        cube = v.cuboid((0, 0, 0), (2, 2, 2))
        tag = v.label(Text("top corner"), (1, 1, 1), side=UP + RIGHT, clear=[cube], gap=0.15)
        s.add(v, tag)
        s.at(0.0, v.turn(theta=270, phi=20, dur=4.0, rate=linear))
        corners = np.array([(x, y, z) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)], float)
        edges = [(a, b) for a in corners for b in corners if np.abs(a - b).sum() == 2]
        along = np.linspace(0, 1, 201)[:, None]
        for t in np.linspace(0, 4.5, 40):
            lab = union([bbox_of(p.contours) for p in s.prims(t) if p.text is not None])
            pts = np.vstack([v.camera(a + (b - a) * along, t)[0] for a, b in edges])
            gap = np.hypot(*np.maximum(0, np.maximum(lab[:2] - pts, pts - lab[2:])).T).min()
            self.assertGreater(gap, 0.12, f"t={t:.2f}")
            self.assertLess(np.linalg.norm((lab[:2] + lab[2:]) / 2 - v.screen((1, 1, 1), t)), 5.0)


class LivePulse(unittest.TestCase):
    def test_pulse_on_a_live_is_refused(self):
        """mixed_beam Compare: a pulsed Live glow drifted off its beam end and no check saw it."""
        v = Value(0)
        glow = Live(lambda: [Circle(0.2, RED, p=(-3, 1))] if v() > 0.5 else [], name="glow")
        with self.assertRaises(TypeError):
            pulse(glow)


class Narration(unittest.TestCase):
    def test_voice_by_video_and_scene_under_the_render_root(self):
        root = Path(tempfile.mkdtemp())
        d = root / "vid" / "m_Sc" / "voiceovers"
        d.mkdir(parents=True)
        (d / "cache.json").write_text("[]")
        os.environ["RENDER_ROOT"] = str(root)
        try:
            self.assertEqual(Scene(voice="vid/Sc").voice, d)
        finally:
            del os.environ["RENDER_ROOT"]
        with self.assertRaises(FileNotFoundError):
            Scene(voice="vid/Absent")


class Doc(unittest.TestCase):
    def test_kit_md_example_runs_and_passes(self):
        code = (HERE / "KIT.md").read_text().split("```python\n")[1].split("```")[0]
        ns: dict = {"np": np}
        exec(code, ns)
        self.assertEqual(ns["s"].check(), [])
        ns["s"].frame(10.0)

    def test_every_public_call_is_documented(self):
        import inspect, ckit
        doc = (HERE / "KIT.md").read_text()
        classes = {"Scene", "Value", "View", "Axes", "Group", "Live", "Image"}
        internal = {"trim", "parse_path", "compile_glyphs", "plan_morph", "bbox_of", "union", "smooth", "linear", "there_and_back", "rgb", "xy"}
        names = [n for n, f in vars(ckit).items() if not n.startswith("_") and getattr(f, "__module__", "") == "ckit"
                 and (inspect.isfunction(f) and n not in internal or n in classes)]
        self.assertEqual([n for n in names if n + "(" not in doc], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
