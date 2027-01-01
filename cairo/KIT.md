# ckit: write an explainer scene in Cairo

A scene file builds objects, then says when things happen. From the repository root (needs only pixi):
`bash cairo/run.sh cairo/demo.py check` (modes: `check`, `stills 3 7.5`, `sheet [T..]`, `render [out/x.mp4]`; output
paths are relative to where you run it). Render processes: `$JOB_THREADS`, else one per core.
Units are Manim's (frame 14.22 x 8, centre origin, y up), sizes are Manim font sizes, colours '#rrggbb' or WHITE, GREY, BLUE,
TEAL, GREEN, YELLOW, ORANGE, RED, PURPLE, CYAN. `UP DOWN LEFT RIGHT` are vectors.

A whole video: one scene file each in the video's folder; `bash tools/check.sh <video>` checks them all, `bash cairo/join.sh <video> <Scene...>` joins the rendered scenes.
A loop for a web page (silent, up to about 30 s, ends as it began): `bash cairo/loop.sh <scene.py> <out.avif>` (60 frames a second; also .webp, .png). On a phone page it is 354 px wide: text at least 60 (loop.sh refuses less); `Scene(height=1440)` gives a taller frame (y +-5.33).
An upright phone video: `Scene(voice=..., width=1080, height=1920)` (x +-4, y +-7.11), text at least 40.

```python
from ckit import *
s = Scene(cues={"a": 0.5, "b": 3, "c": 6, "d": 9}, duration=16)   # silent scene. Narrated: s = Scene(voice="video/Scene")
# --- text and maths (typst): {{name|...}} marks a part
title = Text("Why it stops", 56).to_edge(UP)                      # Text(s, size=36, color, pos, colors={part: c}, bold)
eq = Math("E = {{m|m}} c^2", 72, colors={"m": ORANGE}).move_to((-4.5, 0.8))  # typst maths: sqrt(x), a/b, x_1, beta, upright(d), "word"
m = eq.part("m")
eq2 = Math("E/c^2 = {{m|m}}", 72, colors={"m": ORANGE}).move_to(eq)
# --- shapes: all take color, stroke, z (higher is on top)
box = Rect(2, 0.8, BLUE, fill=0.2, radius=0.1).move_to((-4, -2))
ball = Dot((3, -2), 0.15, YELLOW)
ring = Circle(0.5, p=(5, -2))
tri = Polygon([(-1, -3), (0, -3), (-0.5, -2.2)], GREEN, fill=0.3)
rule = Line((-6, 2), (-4, 2), GREY, dash=(0.1, 0.1))
ar = Arrow((0.8, -2.6), (2.4, -2.6), double=True)
zig = Curve(wavy((-3, -3.4), (3, -3.4), amp=0.1, wl=0.4), YELLOW)  # Curve: any (N, 2) points
frame = Surround(m, YELLOW)                                        # a box round an object or part
cut = Line((-6, 3), (-3, 3), dashes=8)                             # exactly 8 dashes (also Curve, Polygon)
width = Dimension((-6, -1), (-4, -1), "4 cm")                      # a bar across each end; label above, or left
no, yes = Cross((-2, 3), 0.4), Tick((-1, 3), 0.5)                  # Cross(obj) spans the object
# pic = Image("fig.png", height=3)
# --- placement (before animating): move_to, shift, next_to, align_to, to_edge, scale, rotate, set_color, set_opacity
name = Text("mass", 28).next_to(box, UP, buff=0.2)                # .box() .center() .side(RIGHT) .width .height
row = Group(Text("a"), Text("b")).arrange(RIGHT, 0.4).move_to((0.8, 2)) # Group: indexable; every anim takes it
# --- timeline
s.add(rule)                                                        # on screen with no animation
s.at("a", write(title), fade_in(box, shift=UP * 0.3), lag=0.2)     # lag: stagger; delay=, dur= override
s.then(draw(ring), draw(tri))                                      # after the last at()
s.at("b", write(eq), fade_in(Group(name, ball, ar, zig, row)))
s.at("b", draw(frame), delay=1.5)
s.at("c", morph(eq, eq2, 1.2), fade_out(frame))                    # eq is gone, go on with eq2
s.at("c", move(ball, (3, -1)), shift(box, LEFT * 0.5), recolor(ring, RED), fade_to(tri, 0.3), pulse(ar))
s.at("d", resize(eq2, 0.6, to=(-4.5, 1.0)))                            # resize(obj, k, to=point)
s.at("d", grow(ar))                                                # from an arrow's tail, else the centre
# --- values: Live(fn) is rebuilt each frame from them (curves, moving labels). A Live cannot be pulsed (error): swell it with a Value
g = Value(0.5)
ax = Axes((0, 4), (0, 1), 5, 2.4, pos=(1, 0), xlabel="z", ylabel="power", x_ticks=(0, 2, 4), y_ticks=(0, 1))
curve = Live(lambda: ax.curve(lambda z: np.exp(-g() * z), CYAN))   # ax.p(x, y) -> point; curve(f, x1=, extra=[kink])
# ticks: values or {value: label}. y_signed_log=w0 (x_signed_log): axis is sign(y) log10(1 + |y|/w0)
wax = Axes((0, 3), (-10, 10), 1.0, 1.2, pos=(-5.8, -0.6), y_signed_log=0.1, y_ticks={-10: "−10", 0: "0", 10: "10"})
stems = Live(lambda: wax.stem([1, 2], [g(), -g()], YELLOW, grown=min(g(), 1)))   # raised one after another
label = Live(lambda: Text(f"g = {g():.1f}", 28).move_to(ax.p(3, 0.8)))
s.at("c", draw(ax), fade_in(curve), fade_in(label), fade_in(wax), fade_in(stems))
s.at("d", g.to(1.5, 2.0))                                          # rate=linear for constant speed
# --- 3D: Manim camera angles in degrees
view = View(phi=65, theta=-45, pos=(4.5, 1.2), zoom=0.6, dist=20)  # dist=0: no perspective
slab = view.cuboid((0, 0, 0), (2, 1, 1), BLUE, angle=20)           # also mesh(verts, faces)
tube = view.cylinder((0, 0, -1), 0.8, 0.4)
ray = view.line((0, 0, 0), (1.5, 0, 1), CYAN)
path = view.curve([(t, t * t, 0) for t in np.linspace(-1, 1, 50)], YELLOW)
sun = view.sphere((0, 0, 1), 0.2, ORANGE)
dots = view.points([(1, 1, 0), (-1, 1, 0)], 0.06, WHITE)
tag = view.pin(Text("slab", 28), (1, -0.5, -0.5), (-1.7, -0.3))     # a label at a fixed offset from a 3-D point
low = View(phi=65, theta=-45, pos=(5.2, -0.9), zoom=0.4, dist=20)
amp = Value(0.5)                                                   # surface fn may read Values: it grows live
bump = low.heightfield(lambda x, y: amp() * np.exp(-x * x - y * y), (-2, 2), (-2, 2), color=GREEN, fill=0.3, grid=5,
                        rim=lambda x, y, z: z / 0.1)               # rim: 0.15 = fading outer edge, or opacity(x, y, z)
ball = low.surface(lambda u, v: (np.cos(u) * np.sin(v), np.sin(u) * np.sin(v), np.cos(v)), (0, 2 * np.pi),
                    (0, np.pi), (24, 12), color=RED, fill=0.5).shift((3.4, 0, 0))     # parametric; items shift in 3-D
net = low.lines([[(-2, -2, 0), (2, -2, 0)], [(-2, 2, 0), (2, 2, 0)]], dash=(0.1, 0.1))  # dash= on line, curve too
pad = low.polygon([(-2, -2, 0), (2, -2, 0), (2, 2, 0), (-2, 2, 0)], GREY, fill=0.15, floor=True)   # stays underneath
top = low.label(Text("peak", 28), lambda: (0, 0, amp()), side=UP, clear=[bump], gap=0.15)   # never over `clear`
s.at("b", fade_in(view), draw(ray), fade_in(tag), fade_in(low), fade_in(top))    # items take every anim too
s.at("c", view.turn(theta=30, phi=50, dur=2.0), amp.to(1.2))
s.at("d", move(sun, (1, 0, 1)), resize(ball, 0.7), shift(tube, (0, 0, -0.5)))   # 3-D points; grow(item) too
ok(zig, "crossing")                                                # allow one rule on one object, on purpose
# end of file: s.main()
```

Easing is Manim's `smooth` (also `linear`, `there_and_back`): `rate=` on move, shift, resize, draw, turn, Value.to.
Multi-line `Text` is centred (`align="left"`). `morph` fades old glyphs out, moves what stays, then fades new ones in.

## Narration
`Scene(voice=V)`: V is a folder holding `cache.json` and its audio, a name under `voice/` beside the scene file, or
`video/Scene` for `$RENDER_ROOT/video/m_Scene/voiceovers` (default `~/slab_render`), where the pipeline caches it.
```
with s.say("<bookmark mark='a'/>A carbon ion enters. <bookmark mark='b'/>It slows."):   # text exactly as recorded
    s.at("a", fade_in(ion))
    s.at("b", move(ion, (3, 0)))
s.wait(1.0)        # silence before the next block
```
The next block starts when this one's audio ends. `s.cue("b")` is a cue's time in seconds.

## Checks (`check` and `render` exit 1 on any finding)
`frame` outside the frame; `overlap` text over text; `crossing` a line over a label; `cover` a dot, filled shape, 3-D
face or image over a label (a panel drawn under a label and holding all of it is fine); `gap` a label within 0.08 of
another label or of a closed outline (Surround excepted); `size` text below 24; `runon` two labels of one
colour so near on one line that they read as one; `sum` a false sum (`12 / 3 = 3.999`), whole or in pieces; `overrun` an animation runs into the
next narration block (or past the end); `cue` no such bookmark; `unused` a `Live` built in the scene file and never shown. Silence with `ok(obj, "rule")`.
Not checked: shapes over shapes, a colour that cannot be seen, one symbol set in two styles.

## Habits
- Build and place objects first, in the order they will move: `next_to` reads where things end up after the anims so far.
- An object first named by `fade_in`, `draw` or `write` is hidden until then; `add` it to show it earlier.
- `Live` fn must only build and return objects (never call `s.at` in it). Its labels are checked like any other.
