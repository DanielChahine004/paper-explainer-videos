#!/bin/bash
# bash cairo/voice.sh <video> [Scene ...]: checks plan.md, writes <video>_vo.py from it when that is missing or older,
# lints the words, voices them into $RENDER_ROOT/<video> and prints each sentence the speech check heard wrong.
# VOICE_ON=<script>: `<script> <repo> <work folder> <video>_vo.py <Scene ...>` voices in place of this machine.
set -euo pipefail
[ $# -ge 1 ] || { sed -n 2,4p "$0" >&2; exit 2; }
source "$(dirname "$0")/common.sh"
cairo_video "$1"; shift
tool() { pixi run --manifest-path "$H/pixi.toml" python "$H/tools/$@"; }

tool vlint plan "$D" --check || fail "plan.md has problems (above)"
S=$(scenes "$@")
mkdir -p "$W"
# written whether or not it is needed, so that a plan with no Paper: line stops here every time
py "$H/tools/planvo.py" "$D" vo > "$W/vo.new" || fail "no narration script from plan.md"
if [ ! -f "$D/${V}_vo.py" ] || [ "$D/plan.md" -nt "$D/${V}_vo.py" ]; then
  cp "$W/vo.new" "$D/${V}_vo.py"; echo "wrote $D/${V}_vo.py"
fi
rm -f "$W/vo.new"

# what the lint and the voice read, beside each other in the render root
cp "$D/plan.md" "$D/${V}_vo.py" "$W/"
for f in heard_ok.txt vlint.toml; do if [ -f "$D/$f" ]; then cp "$D/$f" "$W/"; fi; done
for f in "$D"/src/*.txt "$D"/src/*.pdf; do if [ -f "$f" ]; then mkdir -p "$W/src"; cp "$f" "$W/src/"; fi; done
py "$H/tools/planvo.py" "$D" words > "$W/w_words.py"
tool vlint check -q "$W/w_words.py" || fail "the words have errors (above)"

# the narrator a video is pinned to (render.sh: export TTS=...)
if [ -f "$D/render.sh" ]; then eval "$(grep -E '^export TTS=' "$D/render.sh" | tr -d '\r' || true)"; fi
if [ -n "${VOICE_ON:-}" ]; then "$VOICE_ON" "$H" "$W" "${V}_vo.py" $S < /dev/null || fail "$VOICE_ON failed"; exit 0; fi
ensure_kokoro
cd "$W"
VOICE_WORKERS=${VOICE_WORKERS:-$(voice_workers)} tool voice_prepass.py "${V}_vo.py" $S
