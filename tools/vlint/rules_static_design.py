"""Rules from DESIGN.md that a program decides exactly (Part IV pitfalls and the plan-notes rule)."""
import ast
import re

from .core import opt, rule
from .plan import CITE, COMMENT, SECTION, PROSE, load
from .script import call_name


@rule("lagged-start-map", "static", "error", "LaggedStartMap crashes the render.", "Part IV, Manim 0.19",
      "LaggedStart(*[anim(m) for m in mobs])")
def lagged_start_map(s):
    for n in ast.walk(s.tree):
        if call_name(n) == "LaggedStartMap":
            yield n, "LaggedStartMap crashes"


@rule("mathtex-empty", "static", "warn", "MathTex('') or Tex('') fails to render.", "Part IV, Manim 0.19",
      "build the object without an empty string")
def mathtex_empty(s):
    for n in ast.walk(s.tree):
        if call_name(n) in ("MathTex", "Tex") and any(
                isinstance(a, ast.Constant) and a.value == "" for a in n.args):
            yield n, f"{call_name(n)}('') fails"


@rule("grow-curved-arrow", "static", "error", "GrowArrow on a CurvedArrow crashes Manim CE (scale_tips).",
      "Part IV, Manim 0.19", "Create(arrow)")
def grow_curved_arrow(s):
    scopes = [n for n in ast.walk(s.tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    seen = set()
    for sc in scopes:
        curved = set()
        for n in ast.walk(sc):
            if isinstance(n, ast.Assign) and call_name(n.value) == "CurvedArrow":
                curved |= {t.id for t in n.targets if isinstance(t, ast.Name)}
        for n in ast.walk(sc):
            if call_name(n) == "GrowArrow" and n.args and id(n) not in seen:
                a = n.args[0]
                if call_name(a) == "CurvedArrow" or (isinstance(a, ast.Name) and a.id in curved):
                    seen.add(id(n))
                    yield n, "GrowArrow on a CurvedArrow crashes"


@rule("scipy-import", "static", "error", "The ManimGX venv has no scipy, so the import fails there.",
      "Part IV, ManimGX", "write the numpy")
def scipy_import(s):
    for n in ast.walk(s.tree):
        mods = [a.name for a in n.names] if isinstance(n, ast.Import) else \
            [n.module or ""] if isinstance(n, ast.ImportFrom) and not n.level else []
        if any(m == "scipy" or m.startswith("scipy.") for m in mods):
            yield n, "scipy is not installed in the GX venv"


@rule("plan-placeholder", "static", "warn", "A plan note still holds '??' or '...': a writer cannot tell which "
      "half is the instruction.", "Part III, plan notes", "rewrite the note once the decision is made")
def plan_placeholder(s):
    plan = load(s.path.parent)
    if plan is None:
        return
    for i, raw in enumerate(plan.path.read_text(encoding="utf-8").splitlines(), 1):
        ln = COMMENT.sub("", raw)
        if PROSE.match(ln) or CITE.match(ln.strip()) or SECTION.match(ln) or ln.startswith("#"):
            continue
        ln = re.sub(r"`[^`]*`", "", ln)
        if "??" in ln or "..." in ln:
            yield ("plan.md", i), "a '??' or '...' in a plan note"


_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def _hex_bindings(tree):
    """(name, '#rrggbb', node) for every module-level `NAME = "#hex"`, including tuple targets."""
    for st in tree.body:
        if not isinstance(st, ast.Assign):
            continue
        for tgt in st.targets:
            pairs = []
            if isinstance(tgt, ast.Name):
                pairs = [(tgt, st.value)]
            elif isinstance(tgt, (ast.Tuple, ast.List)) and isinstance(st.value, (ast.Tuple, ast.List)) \
                    and len(tgt.elts) == len(st.value.elts):
                pairs = list(zip(tgt.elts, st.value.elts))
            for t, v in pairs:
                if isinstance(t, ast.Name) and isinstance(v, ast.Constant) and isinstance(v.value, str) \
                        and _HEX.match(v.value):
                    yield t.id, v.value.lower(), t


@rule("colour-two-names", "static", "warn", "One colour name is bound to two hex values, or two names to one hex "
      "value, at the top of a script: the viewer's one colour per concept breaks, or one concept has two names.",
      "Part IV, Colour: one colour per concept", "bind each concept to one name and each name to one hex value")
def colour_two_names(s):
    by_name, by_hex = {}, {}
    for name, hx, node in _hex_bindings(s.tree):
        if name in by_name and by_name[name] != hx:
            yield node, f"{name} is {by_name[name]} and now {hx}"
        by_name.setdefault(name, hx)
        if hx in by_hex and by_hex[hx] != name:
            yield node, f"{name} and {by_hex[hx]} are both {hx}"
        by_hex.setdefault(hx, name)


@rule("flow-stages", "static", "warn", "A flow helper is called with more than six stages: a process past six boxes "
      "is not followed, it is read.", "Part I, process shapes (three to six stages)",
      "group the stages into at most six named stages, with the detail one level down")
def flow_stages(s):
    helpers = set(opt(s, "flow_helpers", ["flow", "flow_row", "pipeline"]))
    most = int(opt(s, "max_stages", 6))
    for n in ast.walk(s.tree):
        if call_name(n) not in helpers or not n.args:
            continue
        a = n.args[0]
        k = len(a.elts) if isinstance(a, (ast.List, ast.Tuple)) and not any(isinstance(e, ast.Starred) for e in a.elts) \
            else len(n.args) if len(n.args) > 1 and all(isinstance(x, ast.Constant) for x in n.args) else 0
        if k > most:
            yield n, f"{call_name(n)} with {k} stages (limit {most})"
