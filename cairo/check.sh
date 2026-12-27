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
echo "== $V: $(echo $S | wc -w | tr -d ' ') Cairo scenes, $bad with errors"
[ "$bad" = 0 ]
