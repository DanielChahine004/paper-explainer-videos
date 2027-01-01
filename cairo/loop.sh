#!/bin/bash
# bash cairo/loop.sh <scene.py> <out.webp | out.png> [width, default 960, png 780]: a silent Cairo scene as an animated picture that repeats,
# for a web page. png (animated, 64 colours, 15 frames a second) goes where only PNG is taken, such as study-kit's overview pages.
# The scene is checked first, with text under 11 px at 354 px wide (60 pt) refused. The last frame must match the first, so that the loop has no jump; over 4 MB is an error.
set -euo pipefail
H=$(cd "$(dirname "$0")/.." && pwd)
[ $# -ge 2 ] || { sed -n 2,4p "$0" >&2; exit 2; }
S=$1; OUT=$2; T=$(mktemp -d)
case "$OUT" in *.webp) W=${3:-960} ;; *.png) W=${3:-780} ;; *) echo "loop.sh: $OUT must end in .webp or .png" >&2; exit 2 ;; esac
ff() { pixi run --manifest-path "$H/pixi.toml" -e cairo "$@"; }
CKIT_PHONE_WIDTH=354 bash "$H/cairo/run.sh" "$S" check     # no text under 11 px on a phone page
bash "$H/cairo/run.sh" "$S" render "$T/loop.mp4"
ff ffmpeg -nostdin -v error -y -i "$T/loop.mp4" -frames:v 1 "$T/a.png"
ff ffmpeg -nostdin -v error -y -sseof -0.2 -i "$T/loop.mp4" -update 1 "$T/b.png"
ff python -c '
import sys, subprocess
import numpy as np
def px(f): return np.frombuffer(subprocess.run(["ffmpeg", "-v", "error", "-i", f, "-vf", "scale=480:270", "-f", "rawvideo", "-pix_fmt", "gray", "-"], check=True, capture_output=True).stdout, np.uint8).astype(int)
share = (abs(px(sys.argv[1]) - px(sys.argv[2])) > 24).mean()
sys.exit(f"loop.sh: the last frame differs from the first in {share:.1%} of the picture: end where the scene began" if share > 0.004 else 0)' "$T/a.png" "$T/b.png"
case "$OUT" in
*.webp) ff ffmpeg -nostdin -v error -y -i "$T/loop.mp4" -an -vf "fps=25,scale=$W:-2:flags=lanczos" -c:v libwebp_anim -q:v 92 -loop 0 "$OUT" ;;
*.png) ff ffmpeg -nostdin -v error -y -i "$T/loop.mp4" -an -vf "fps=15,scale=$W:-2:flags=lanczos,split[a][b];[a]palettegen=max_colors=64:stats_mode=full[p];[b][p]paletteuse=dither=none:diff_mode=rectangle" -f apng -plays 0 -pred mixed "$OUT" ;;
esac
n=$(wc -c < "$OUT" | tr -d ' ')
[ "$n" -le 4000000 ] || { echo "loop.sh: $OUT is $n bytes, over 4 MB: shorten it or lower the width" >&2; exit 1; }
echo "$OUT ($n bytes)"
