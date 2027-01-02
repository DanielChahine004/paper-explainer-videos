#!/bin/bash
# bash cairo/test_commands.sh: what voice.sh and render.sh decide (when to render, what stops them), on a made-up video
# in a temporary folder. RENDER_ON stands in for the renderer, so no frame is drawn and nothing is voiced.
set -uo pipefail
H=$(cd "$(dirname "$0")/.." && pwd)
T=$(mktemp -d); export RENDER_ROOT="$T/root" LOG="$T/calls"; : > "$LOG"
D="$T/demo_v"; mkdir -p "$D"; bad=0
ok() { if eval "$2"; then echo "ok   $1"; else echo "FAIL $1"; bad=1; sed 's/^/     /' "$T/out"; fi; }
run() { "$@" > "$T/out" 2>&1; rc=$?; }
calls() { wc -l < "$LOG" | tr -d ' '; }
plan() {   # plan <line before the scenes> [cite line]
  cat > "$D/plan.md" <<P
# demo_v: staging plan

$1

## One
focus: \`d\` -- a dot

> A dot [a]appears.

a  new: the dot appears  -- there is something to look at
${2:-}
## Two
focus: \`e\` -- another dot

> Then it [b]stays.

b  the dot stays  -- it does not go away
P
}
PAPER='Paper: A. Author, B. Writer, "A Title Long Enough", Some Venue (2026)'
plan "$PAPER"
for s in One Two; do : > "$D/$s.py"; mkdir -p "$RENDER_ROOT/demo_v/m_$s/voiceovers"; echo '[]' > "$RENDER_ROOT/demo_v/m_$s/voiceovers/cache.json"; done
: > "$D/shared.py"
printf '#!/bin/sh\necho "$1 $2" >> "$LOG"\necho video > "$3"\n' > "$T/fake"; printf '#!/bin/sh\nexit 0\n' > "$T/empty"; chmod +x "$T/fake" "$T/empty"
export RENDER_ON="$T/fake"
out="$RENDER_ROOT/demo_v/m_One/videos/demo_v_vo/1080p60/One.mp4"

run bash "$H/cairo/render.sh" "$D" One
ok "renders a missing scene through RENDER_ON" '[ $rc = 0 ] && [ -s "$out" ] && [ "$(cat "$LOG")" = "$(cd "$D" && pwd) One" ]'
run bash "$H/cairo/render.sh" "$D" One
ok "a second run renders nothing" '[ $rc = 0 ] && [ "$(calls)" = 1 ]'
n=1
for f in "$D/One.py" "$D/shared.py" "$RENDER_ROOT/demo_v/m_One/voiceovers/cache.json"; do
  sleep 1.1; touch "$f"; run bash "$H/cairo/render.sh" "$D" One; n=$((n + 1))
  ok "renders again after ${f##*/} changes" '[ $rc = 0 ] && [ "$(calls)" = $n ]'
done
run env RENDER_ON="$T/empty" bash "$H/cairo/render.sh" "$D" Two
ok "a renderer that writes nothing is an error" '[ $rc != 0 ] && grep -q "no video" "$T/out"'
run bash "$H/cairo/render.sh" "$D" Three
ok "a scene the plan does not have is an error" '[ $rc != 0 ] && grep -q "not in plan.md" "$T/out"'
mv "$RENDER_ROOT/demo_v/m_Two/voiceovers/cache.json" "$T/cache.two"
run bash "$H/cairo/render.sh" "$D" Two
ok "a scene with no voice is an error" '[ $rc != 0 ] && grep -q "voice.sh" "$T/out"'

printf '#!/bin/sh\nshift; echo "$*" > "$LOG.voice"\n' > "$T/voice"; printf '#!/bin/sh\nexit 3\n' > "$T/novoice"; chmod +x "$T/voice" "$T/novoice"
run env VOICE_ON="$T/voice" bash "$H/cairo/voice.sh" "$D" Two
ok "voices through VOICE_ON" '[ $rc = 0 ] && [ "$(cat "$LOG.voice")" = "$RENDER_ROOT/demo_v demo_v_vo.py Two" ]'
run env VOICE_ON="$T/novoice" bash "$H/cairo/voice.sh" "$D" Two
ok "a voice script that fails is an error" '[ $rc != 0 ] && grep -q "novoice failed" "$T/out"'

run pixi run --manifest-path "$H/pixi.toml" -e cairo python "$H/tools/planvo.py" "$D" vo
cp "$T/out" "$D/demo_v_vo.py"
run pixi run --manifest-path "$H/pixi.toml" -e cairo python -c 'import sys, pathlib; sys.path.insert(0, sys.argv[1]); import catalog; print(catalog.title(pathlib.Path(sys.argv[2])))' "$H/tools" "$D"
ok "the narration script gives the site the paper's title" '[ "$(tail -1 "$T/out")" = "A Title Long Enough" ]'
rm -f "$D/demo_v_vo.py"
plan "Intent: none."
run bash "$H/cairo/voice.sh" "$D"
ok "voice.sh stops on a plan with no Paper: line" '[ $rc != 0 ] && grep -q "Paper:" "$T/out" && [ ! -e "$D/demo_v_vo.py" ]'
plan "$PAPER" 'cite: p1 "words the paper does not have"'
run bash "$H/cairo/voice.sh" "$D"
ok "voice.sh stops on a broken cite" '[ $rc != 0 ] && grep -q "for this cite" "$T/out" && [ ! -e "$D/demo_v_vo.py" ]'

[ $bad = 0 ] && echo "test_commands.sh: all passed" || echo "test_commands.sh: FAILED (files left in $T)"
exit $bad
