#!/bin/bash
# bash cairo/look.sh <video> <Scene> cues | strip [step] [from] [to]: pictures of a rendered scene into <video>/review/<Scene>/
#   cues: one frame 0.8 s after every cue, 4 across (cues.png); strip: a frame every <step> s (default 1), 24 to a sheet
set -euo pipefail
usage() { sed -n 2,3p "$0" >&2; exit 2; }
[ $# -ge 3 ] || usage
source "$(dirname "$0")/common.sh"
cairo_video "$1"; s=$2; mode=$3; shift 3
f="$W/m_$s/videos/${V}_vo/1080p60/$s.mp4"
[ -f "$f" ] || fail "$s is not rendered ($f): run cairo/render.sh"
for src in "$D/$s.py" "$D/shared.py"; do
  if [ -e "$src" ] && [ "$src" -nt "$f" ]; then fail "${src##*/} is newer than the video: render $s again"; fi
done
O="$D/review/$s"; mkdir -p "$O"
ff() { pixi run --manifest-path "$H/pixi.toml" -e cairo ffmpeg -nostdin -v error -y "$@"; }
case "$mode" in
  cues)
    [ $# -eq 0 ] || usage
    # the scene is built, not drawn, to read when each cue falls
    T=$(cd "$D" && py -c '
import runpy, sys
sys.path[:0] = [sys.argv[1], "."]
import ckit
ckit.Scene.main = lambda s, a=None: print("CUES", *[round(min(b.t0 + m + 0.8, s.duration - 0.1), 2)
                                                     for b in s.blocks for m in sorted(b.marks.values())])
scene, sys.argv = sys.argv[2], sys.argv[2:]
runpy.run_path(scene, run_name="__main__")' "$H/cairo" "$s.py" | tr -d '\r' | sed -n 's/^CUES//p')
    [ -n "$T" ] || fail "no cue in $s.py"
    mkdir -p "$O/cue"; rm -f "$O"/cue/*.png; i=0
    for t in $T; do
      i=$((i + 1)); p="$O/cue/$(printf %02d $i).png"
      ff -ss "$t" -i "$f" -frames:v 1 -vf "scale=640:-1,drawtext=text='$t':x=6:y=334:fontsize=18:fontcolor=yellow" "$p"
      [ -s "$p" ] || fail "no frame at $t s of $f"
    done
    ff -start_number 1 -i "$O/cue/%02d.png" -frames:v 1 -vf "tile=4x$(( (i + 3) / 4 )):padding=3:color=gray" "$O/cues.png"
    echo "$s: $i cues -> $O/cues.png" ;;
  strip)
    [ $# -le 3 ] || usage
    step=${1:-1}; from=${2:-0}; to=${3:-999}
    rm -f "$O"/strip*.png
    ff -ss "$from" -to "$to" -i "$f" -vf "fps=1/$step:start_time=0:round=near,scale=640:-1,drawtext=text='%{pts\:flt\:$from}':x=6:y=4:fontsize=20:fontcolor=yellow,tile=4x6:padding=3:color=gray" "$O/strip%02d.png"
    ls "$O"/strip*.png ;;
  *) usage ;;
esac
