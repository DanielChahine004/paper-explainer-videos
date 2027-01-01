#!/bin/bash
# bash cairo/loop.sh <scene.py> <out.webp> [width, default 960]: a silent Cairo scene as an animated picture that repeats, for a web page.
# The scene is checked first. The last frame must match the first, so that the loop has no jump; over 4 MB is an error.
set -euo pipefail
H=$(cd "$(dirname "$0")/.." && pwd)
[ $# -ge 2 ] || { sed -n 2,3p "$0" >&2; exit 2; }
S=$1; OUT=$2; W=${3:-960}; T=$(mktemp -d)
case "$OUT" in *.webp) ;; *) echo "loop.sh: $OUT must end in .webp" >&2; exit 2 ;; esac
ff() { pixi run --manifest-path "$H/pixi.toml" -e cairo "$@"; }
bash "$H/cairo/run.sh" "$S" check
bash "$H/cairo/run.sh" "$S" render "$T/loop.mp4"
ff ffmpeg -nostdin -v error -y -i "$T/loop.mp4" -frames:v 1 "$T/a.png"
ff ffmpeg -nostdin -v error -y -sseof -0.2 -i "$T/loop.mp4" -update 1 "$T/b.png"
ff python -c '
import sys, subprocess
import numpy as np
def px(f): return np.frombuffer(subprocess.run(["ffmpeg", "-v", "error", "-i", f, "-vf", "scale=480:270", "-f", "rawvideo", "-pix_fmt", "gray", "-"], check=True, capture_output=True).stdout, np.uint8).astype(int)
share = (abs(px(sys.argv[1]) - px(sys.argv[2])) > 24).mean()
sys.exit(f"loop.sh: the last frame differs from the first in {share:.1%} of the picture: end where the scene began" if share > 0.004 else 0)' "$T/a.png" "$T/b.png"
ff ffmpeg -nostdin -v error -y -i "$T/loop.mp4" -an -vf "fps=25,scale=$W:-2:flags=lanczos" -c:v libwebp_anim -q:v 75 -loop 0 "$OUT"
n=$(wc -c < "$OUT" | tr -d ' ')
[ "$n" -le 4000000 ] || { echo "loop.sh: $OUT is $n bytes, over 4 MB: shorten it or lower the width" >&2; exit 1; }
echo "$OUT ($n bytes)"
