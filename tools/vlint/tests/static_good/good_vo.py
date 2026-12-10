# A clean script for `vlint selftest`: no rule may report a warning or error here.
from common import *  # noqa

LASER_C, ION_C = "#ff4d6d", "#4d9fff"        # two concepts, two colours: fine


def card(path):
    return Group(ImageMobject(path).set_height(2), Square())


class Intro(Narrated):
    def construct(self):
        pic = card("x.png")
        eq = MathTex(r"\tau = \frac{1}{2}")
        lab = Tex(r"\textbf{1.8} mm, $a$ and $b$, ``quoted''", font_size=28)
        self.add_fixed_in_frame_mobjects(lab)
        self.remove(lab)
        row = Group(pic, VGroup(eq, lab).arrange(DOWN))
        with self.voiceover(text="The <bookmark mark='p'/>picture comes first. Then the <bookmark mark='e'/>equation, "
                                 "and the <bookmark mark='n'/>number."):
            self.at("p", FadeIn(pic))
            self.at("e", Write(eq))
            self.at("n", FadeIn(lab))
        with self.voiceover(text="Now we <bookmark mark='i'/>point at it again."):
            self.at("i", Indicate(lab))
        eq2 = MathTex(r"\tau", r"=", r"0.5")
        with self.voiceover(text="We <bookmark mark='s'/>simplify the fraction, and a factor of two alone is not a step."):
            self.at("s", TransformMatchingTex(eq, eq2))


def _flow_ok(self):
    return flow(["a", "b", "c", "d", "e", "f"])
