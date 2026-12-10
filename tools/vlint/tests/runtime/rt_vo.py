"""Runtime fixture for `vlint selftest`: a silent scene with planted layout bugs. EXPECT counts the findings each
runtime rule must report; the exempted and switched-off cases must report nothing."""
import sys
from pathlib import Path

from manim import *

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from vlint.runtime import Checked, vlint_ok  # noqa: E402

EXPECT = {"frame-clip": 1, "text-overlap": 1, "vanished-after-intro": 1, "bookmark-unfired": 2, "indicate-image": 1, "text-chain": 1, "arrow-over-label": 1, "layout-crowded": 1, "layout-balance": 1, "arrow-skew": 1, "title-margin": 1, "redraw-jitter": 1, "title-gap": 1, "faint-mark": 2, "frame-margin": 1, "icon-idle": 1, "intro-of-visible": 1, "number-undrawn": 1, "image-edge-cut": 1, "front-box-cut": 1, "number-flash": 1, "text-on-figure": 1, "label-on-ink": 2, "label-overhang": 1, "fig-box-cut": 1, "ink-through-label": 1, "colour-blind-pair": 1, "hue-count": 1, "text-small": 1, "line-through-box": 1}


class Fixture(Checked, Scene):
    def construct(self):
        clipped = Text("cut off", font_size=40).move_to(RIGHT * 7.0)                 # frame-clip
        gone = Text("offscreen", font_size=40).move_to(RIGHT * 12)                  # wholly outside: fine
        a = Text("label one", font_size=36).move_to(UP * 2)
        b = Text("label two", font_size=36).move_to(UP * 2 + RIGHT * 0.3)          # text-overlap
        c = Text("pulsed", font_size=36).move_to(DOWN * 2)
        self.play(FadeIn(clipped), FadeIn(gone), FadeIn(a), FadeIn(b), run_time=0.2)
        self.play(FadeIn(c), Indicate(c), run_time=0.2)                             # vanished-after-intro
        d = vlint_ok(Text("allowed", font_size=36).move_to(DOWN * 0.5), "text-overlap")
        e = Text("allowed too", font_size=36).move_to(DOWN * 0.5 + RIGHT * 0.2)
        # these two are exempt from text-overlap on purpose, but they really are drawn on each
        # other, so label-on-ink counts one of them too (hence 2, not 1)
        self.play(FadeIn(d), FadeIn(e), run_time=0.2)                               # exempt: fine
        pic = Group(ImageMobject(np.full((8, 8, 4), 200, dtype=np.uint8)).set_height(1).move_to(LEFT * 4), Square(1).move_to(LEFT * 4))
        self.add(pic)
        self.play(Indicate(pic), run_time=0.2)                                      # indicate-image
        self.play(Indicate(pic[1]), run_time=0.2)                                   # the frame: fine
        onfig = vlint_ok(Text("on", font_size=20), "text-small").move_to(pic.get_center())   # short: must not reach pic's own frame   # text-on-figure, label-on-ink
        self.play(FadeIn(onfig), run_time=0.2)                                      # text-on-figure
        self.remove(onfig)
        def chain(icon):
            bx = VGroup(*[VGroup(RoundedRectangle(width=1.4, height=0.6), vlint_ok(Text(w, font_size=20), "text-small")) for w in ("in", "net", "out")])
            bx.arrange(RIGHT, buff=0.6).move_to(UP * 3.1)
            if icon:
                bx[1][1].scale(0.6).shift(DOWN * 0.15)
                bx[1].add(Circle(radius=0.1).move_to(bx[1][0].get_center() + UP * 0.12))
            return VGroup(bx, *[Arrow(bx[k].get_right(), bx[k + 1].get_left(), buff=0.05) for k in range(2)])
        good = chain(True)
        self.play(FadeIn(good), run_time=0.2)                                       # a drawn node breaks it: fine
        self.play(FadeOut(good), run_time=0.2)
        bad = chain(False)
        self.play(FadeIn(bad), run_time=0.2)                                        # text-chain
        self.play(FadeOut(bad), run_time=0.2)
        mid = Text("struck", font_size=30).move_to(DOWN * 3.2)
        thru = Arrow(LEFT * 3 + DOWN * 3.2, RIGHT * 3 + DOWN * 3.2, buff=0)
        self.play(FadeIn(mid), GrowArrow(thru), run_time=0.2)                       # arrow-over-label
        self.play(FadeOut(mid), FadeOut(thru), run_time=0.2)
        sk = Arrow(LEFT * 2 + DOWN * 1.0, RIGHT * 2 + DOWN * 1.35, buff=0)          # arrow-skew
        ok1 = Arrow(LEFT * 2 + DOWN * 2.0, RIGHT * 2 + DOWN * 2.0, buff=0)           # level: fine
        ok2 = Arrow(LEFT * 2 + UP * 0.5, RIGHT * 0 + UP * 1.6, buff=0)               # a real diagonal: fine
        self.play(GrowArrow(sk), GrowArrow(ok1), GrowArrow(ok2), run_time=0.2)
        self.play(FadeOut(sk), FadeOut(ok1), FadeOut(ok2), run_time=0.2)
        hi = Text("a title set too high", font_size=32).to_edge(UP, buff=0.3)        # title-margin
        lo = Text("a title set right", font_size=32).to_edge(UP, buff=0.8).shift(RIGHT * 3)
        bar = Rectangle(width=1.5, height=0.3).next_to(lo, DOWN, buff=0.05)                  # title-gap
        sub = Text("a subtitle", font_size=24).next_to(lo, DOWN, buff=0.08)                     # text may sit close: fine
        sub.shift(LEFT * 2.5)
        self.play(FadeIn(hi), FadeIn(lo), FadeIn(bar), FadeIn(sub), run_time=0.2)
        self.remove(bar, sub)
        self.play(FadeOut(hi), FadeOut(lo), run_time=0.2)
        thin = Rectangle(width=0.42, height=2.0, color=GREY_B).move_to(LEFT * 1.8 + DOWN * 1.6)
        on = Text("the score", font_size=30).move_to(thin.get_center() + UP * 0.4)            # label-overhang
        off = Text("beside the bar", font_size=30).next_to(thin, RIGHT, buff=0.25)               # fine
        box = SurroundingRectangle(off, buff=0.1)                                   # an outline around a label: fine
        self.play(Create(thin), FadeIn(on), FadeIn(off), Create(box), run_time=0.2)
        self.play(FadeOut(thin), FadeOut(on), FadeOut(off), FadeOut(box), run_time=0.2)
        k = ValueTracker(0.0)
        saw = always_redraw(lambda: VMobject().set_points_as_corners([[x, -1 + 0.4 * ((k.get_value() * 9) % 1), 0] for x in np.linspace(-3, 3, 30)]))
        glide = always_redraw(lambda: VMobject().set_points_as_corners([[x, 1 + 0.3 * np.sin(x + k.get_value()), 0] for x in np.linspace(-3, 3, 30)]))
        self.add(saw, glide)
        self.play(k.animate.set_value(1.0), run_time=0.2)                          # redraw-jitter (saw only)
        self.remove(saw, glide)
        with self.vlint_off("frame-clip"):
            self.play(FadeIn(Text("edge on purpose", font_size=30).move_to(LEFT * 7.2 + DOWN * 3)), run_time=0.2)
        self.play(*[FadeOut(m) for m in self.mobjects], run_time=0.2)
        faint = Dot(RIGHT * 5 + DOWN * 3, color="#1a1d26")                               # faint-mark
        dim = Dot(RIGHT * 5.6 + DOWN * 3, fill_opacity=0.25)                            # dim but visible: fine
        pad = Square(1, fill_color=WHITE, fill_opacity=1, stroke_width=0).move_to(RIGHT * 3 + DOWN * 3)
        pale = Dot(pad.get_center() + LEFT * 0.25, color="#eeeeee")                     # faint-mark (on the pad)
        eye = Dot(pad.get_center() + RIGHT * 0.25, color=BLACK)                         # black on white: fine
        low = MathTex(r"\frac{a}{b}", font_size=48).to_edge(DOWN, buff=0.08).shift(LEFT * 3)    # frame-margin
        cred = vlint_ok(Text("credit line", font_size=16), "text-small").to_edge(DOWN, buff=0.08)                      # a footnote: fine
        self.play(FadeIn(faint), FadeIn(dim), FadeIn(pad), FadeIn(pale), FadeIn(eye), FadeIn(low), FadeIn(cred), run_time=0.2)
        self.remove(faint, dim, pad, pale, eye, low, cred)
        cut = np.full((40, 60, 4), 255, dtype=np.uint8)
        cut[10:, 20:40, :3] = 0                                                     # image-edge-cut (bottom)
        whole = np.full((40, 60, 4), 255, dtype=np.uint8)
        whole[10:30, 20:40, :3] = 0                                                 # white all round: fine
        page = np.full((80, 60, 4), 255, dtype=np.uint8)
        page[20:30, 10:50, :3] = 0                                                  # a "title" line
        i1, i2 = ImageMobject(cut).set_height(1).move_to(LEFT * 4 + UP * 2), ImageMobject(whole).set_height(1).move_to(LEFT * 2 + UP * 2)
        fp = ImageMobject(page).set_height(1.6).move_to(RIGHT * 3 + UP * 1.5)
        fp._front_page = True
        bad = Rectangle(width=0.5, height=0.3).move_to(fp)
        bad._px_frame = (fp, (5, 15, 40, 35), (60, 80))                            # front-box-cut (right edge on ink)
        self.play(FadeIn(i1), FadeIn(i2), FadeIn(fp), Create(bad), run_time=0.2)
        self.remove(bad)
        good = Rectangle(width=0.7, height=0.3).move_to(fp)
        good._px_frame = (fp, (5, 15, 55, 35), (60, 80))                           # clear of the ink: fine
        self.play(Create(good), run_time=0.2)
        self.remove(i1, i2, fp, good)
        plot = np.full((40, 80, 4), 255, dtype=np.uint8)
        for x in range(5, 75):                                                      # a curve rising across the figure (a
            plot[18 + round(4 * (x - 5) / 70), x, :3] = 0                           # dead-flat line would read as a panel border)
        pim = ImageMobject(plot).set_height(1.2).move_to(LEFT * 3 + UP * 1.5)
        on_curve = Rectangle(width=1, height=0.3).move_to(pim)
        on_curve._fig_frame = (pim, (0.1, 0.3, 0.9, 20.5 / 40))                     # fig-box-cut (bottom edge on the curve)
        round_it = Rectangle(width=1, height=0.4).move_to(pim)
        round_it._fig_frame = (pim, (0.1, 0.3, 0.9, 0.7))                           # around it, edges on white: fine
        self.play(FadeIn(pim), Create(on_curve), Create(round_it), run_time=0.2)
        self.remove(pim, on_curve, round_it)
        word = Text("width", font_size=30).move_to(RIGHT * 3 + UP * 2.5)
        pole = Line(word.get_center() + UP * 0.6, word.get_center() + DOWN * 0.6, color=BLUE)  # ink-through-label (a line through it)
        crossed = Text("wrong", font_size=30).move_to(RIGHT * 3 + UP * 1.2)
        strike = Line(crossed.get_left(), crossed.get_right(), color=RED)          # struck out on purpose: fine
        self.play(FadeIn(word), Create(pole), FadeIn(crossed), Create(strike), run_time=0.2)
        self.remove(word, pole, crossed, strike)
        e1, e2 = MathTex("a", "+", "b"), MathTex("b", "+", "a", "+", "c")
        self.add(e1)
        self.play(TransformMatchingShapes(e1, e2), run_time=0.2)                     # pieces fade in inside it: fine
        self.remove(e2)
        t1 = Triangle(fill_opacity=0.5).scale(0.8).move_to(LEFT * 5.6 + UP * 1.7)
        t2 = Triangle(fill_opacity=0.5).scale(0.8).move_to(LEFT * 5.1 + UP * 1.2)                 # shape-overlap
        lay = Square(0.7, fill_opacity=0.3).move_to(LEFT * 3.4 + UP * 1.6)
        dot_in = Circle(0.2, fill_opacity=1).move_to(lay)                                         # a layer inside: fine
        self.add(t1, t2, lay, dot_in)
        idle = VGroup(*[Square(0.3).shift(RIGHT * 0.4 * k) for k in range(3)]).move_to(RIGHT * 4 + UP * 1.5)
        idle_l = Text("idea", font_size=24).next_to(idle, DOWN, buff=0.15)                         # icon-idle
        used = VGroup(*[Circle(0.15).shift(RIGHT * 0.4 * k) for k in range(3)]).move_to(RIGHT * 4 + DOWN * 1.5)
        used_l = Text("used", font_size=24).next_to(used, DOWN, buff=0.15)
        self.play(FadeIn(idle), FadeIn(idle_l), FadeIn(used), FadeIn(used_l), run_time=0.2)
        self.play(Indicate(used[1]), run_time=0.2)                                  # a part pulsed: fine
        self.play(FadeOut(idle), FadeOut(idle_l), FadeOut(used), FadeOut(used_l), run_time=0.2)
        early = Square(0.5).move_to(LEFT * 5 + DOWN * 2.6)
        self.add(early)                                                             # on screen before its cue
        self.wait(0.1)
        self.play(FadeIn(early), run_time=0.2)                                      # intro-of-visible
        late = Square(0.5).move_to(LEFT * 3.5 + DOWN * 2.6)
        self.play(FadeIn(late), run_time=0.2)                                       # introduced when added: fine
        quick = Square(0.5).move_to(LEFT * 2 + DOWN * 2.6)
        self.add(quick)
        self.play(FadeIn(quick), run_time=0.2)                                      # no frame between: fine
        self.play(FadeOut(early), FadeOut(late), FadeOut(quick), run_time=0.2)
        self.vlint.event("vo_open", text="It is twenty two centimetres wide and tilts fifty seven degrees.")
        spec = vlint_ok(Text("22 cm", font_size=30), "number-flash").move_to(RIGHT * 4 + DOWN * 2.6)
        self.play(FadeIn(spec), run_time=0.2)                                       # 22 drawn: fine
        self.vlint.event("vo_close")                                                # number-undrawn (57)
        self.play(FadeOut(spec), run_time=0.2)
        self.vlint.event("vo_open", text="It reaches one hundred and fifteen picoseconds.")
        mark = Square(0.6).move_to(RIGHT * 4 + DOWN * 2.6)                         # where spec was: balanced
        mark._shows = (115,)                                                      # marks 115 on a page: fine
        self.play(Create(mark), run_time=0.2)
        self.vlint.event("vo_close")
        self.play(FadeOut(mark), run_time=0.2)
        was = Text("1.02", font_size=30).move_to(RIGHT * 4 + DOWN * 2.6)
        now = Text("1.5", font_size=30).move_to(RIGHT * 4 + DOWN * 2.6)
        self.play(FadeIn(was), run_time=0.2)
        self.play(ReplacementTransform(was, now), run_time=0.2)                  # number-flash
        self.wait(1.6)
        self.play(FadeOut(now), run_time=0.2)                                       # read for 1.6 s: fine
        grow = ValueTracker(10.0)
        readout = always_redraw(lambda: DecimalNumber(grow.get_value(), num_decimal_places=0).move_to(DOWN * 2.6))
        self.add(readout)
        with self.vlint_off("layout-balance"):
            self.vlint.event("vo_open", text="It climbs to forty percent.")
            self.play(grow.animate.set_value(39.8), run_time=0.2)                  # a live readout showing 40: fine
            self.vlint.event("vo_close")
        self.remove(readout)
        tiny = Text("tiny label", font_size=10).move_to(LEFT * 4 + DOWN * 2.5)                 # text-small
        grown = Text("grown label", font_size=6).scale(3).move_to(LEFT * 4 + DOWN * 3.2)      # 26 pt on screen: fine
        self.play(FadeIn(tiny), FadeIn(grown), run_time=0.2)
        self.remove(tiny, grown)
        red = Dot(LEFT * 1.0 + DOWN * 2.6, radius=0.3, color="#3fb27f")                            # colour-blind-pair (with green)
        green = Dot(LEFT * 0.3 + DOWN * 2.6, radius=0.3, color="#e07a8a")
        blue = Dot(RIGHT * 0.4 + DOWN * 2.6, radius=0.3, color="#0072b2")                          # blue and orange stay apart: fine
        orange = Dot(RIGHT * 1.1 + DOWN * 2.6, radius=0.3, color="#e69f00")
        self.play(FadeIn(red), FadeIn(green), FadeIn(blue), FadeIn(orange), run_time=0.2)
        self.remove(red, green, blue, orange)
        wheel = [vlint_ok(Dot(LEFT * (1.8 - 0.5 * k) + DOWN * 2.6, radius=0.2, color=c), "colour-blind-pair")
                 for k, c in enumerate(["#ff0000", "#ffbf00", "#80ff00", "#00ff40", "#00ffff", "#0040ff", "#8000ff", "#ff00bf"])]   # hue-count (8 hues)
        self.play(*[FadeIn(d) for d in wheel], run_time=0.2)
        self.remove(*wheel)
        store = Rectangle(width=1.6, height=1.0, color=WHITE).move_to(LEFT * 4.5 + DOWN * 0.2)
        far = Arrow(LEFT * 6 + DOWN * 0.2, LEFT * 3 + DOWN * 0.2, buff=0, color=BLUE)           # line-through-box
        meet = Arrow(LEFT * 6 + DOWN * 1.2, store.get_bottom(), buff=0, color=BLUE)              # ends on the box: fine
        frame_o = Rectangle(width=2.6, height=1.6, color=GREY_B).move_to(RIGHT * 4 + DOWN * 1.0)
        frame_i = Rectangle(width=1.0, height=0.6, color=WHITE).move_to(frame_o.get_center() + UP * 0.9 + RIGHT * 0.5)
        within = Arrow(frame_o.get_left() + RIGHT * 0.2, frame_o.get_right() + LEFT * 0.2, buff=0, color=BLUE)  # inside the frame: fine
        self.play(Create(store), Create(far), Create(meet), Create(frame_o), Create(frame_i), Create(within), run_time=0.2)
        self.remove(store, far, meet, frame_o, frame_i, within)
        p1 = Square(1.5).move_to(LEFT * 5 + DOWN * 0.5)
        p2 = Square(1.5).next_to(p1, RIGHT, buff=0.1)                               # layout-crowded, layout-balance
        self.play(FadeIn(p1), FadeIn(p2), run_time=0.2)
        self.vlint.event("vo_open", text="One <bookmark mark='a'/>two <bookmark mark='b'/>three.")
        self.vlint.event("cue", mark="a")
        self.vlint.event("cue", mark="zz")                                          # not in the text
        self.vlint.event("vo_close")                                                # 'b' never reached
