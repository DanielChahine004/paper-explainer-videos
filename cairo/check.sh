#!/bin/bash
# bash cairo/check.sh <video> [Scene ...]: the layout checks of a video whose scenes are Cairo, side by side, nothing rendered.
# tools/check.sh runs it for such a video. Prints each finding and an error count; exit 1 on any. Scenes at once: JOBS (default 3).
set -euo pipefail
H=$(cd "$(dirname "$0")/.." && pwd); V=${1:?usage: bash cairo/check.sh <video> [Scene ...]}; shift
D="$H/$V"; [ -d "$D" ] || D="$H/private/$V"; [ -d "$D" ] || { echo "check.sh: no video folder $V" >&2; exit 2; }
S="$*"; [ -n "$S" ] || S=$(cd "$D" && grep -l "s.main()" *.py | sed 's/\.py$//')
[ -n "$S" ] || { echo "check.sh: no Cairo scene in $D" >&2; exit 2; }
T=$(mktemp -d); export H D T
echo $S | tr ' ' '\n' | xargs -P "${JOBS:-3}" -I{} bash -c 'cd "$D" && JOB_THREADS=2 bash "$H/cairo/run.sh" {}.py check > "$T/{}" 2>&1; echo $? > "$T/{}.rc"'
bad=0
for s in $S; do
  [ "$(cat "$T/$s.rc")" = 0 ] || bad=$((bad + 1))
  sed "s/^/  $s: /" "$T/$s"
done
# every number on screen is in the paper's text, or its line says where it came from (vlint's own rule; a '#c98090' is a colour)
for s in $S; do
  (pixi run --manifest-path "$H/pixi.toml" python "$H/tools/vlint" check "$D/$s.py" || true) > "$T/v" 2>&1
  grep -q "^vlint:" "$T/v" || { sed "s/^/  $s: /" "$T/v"; echo "check.sh: vlint did not run on $s" >&2; exit 1; }
  if grep "number-unsourced" "$T/v" | grep -v "source: '#" | sed 's/^/  /'; then bad=$((bad + 1)); fi
done
echo "== $V: $(echo $S | wc -w | tr -d ' ') Cairo scenes, $bad failed checks"
[ "$bad" = 0 ]
