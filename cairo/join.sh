#!/bin/bash
# bash cairo/join.sh <video | folder> <Scene...>: joins the rendered Cairo scenes with their sound into <video>_explainer_narrated.mp4 and a smaller
# <video>_explainer_small.mp4 (same size, crf 26, as tools/render_lib.sh makes it), and copies both to the video's folder.
# Reads $RENDER_ROOT/<video>/m_<Scene>/videos/<video>_vo/1080p60/<Scene>.mp4 (default root ~/slab_render).
set -euo pipefail
H=$(cd "$(dirname "$0")/.." && pwd)
[ $# -ge 2 ] || { echo "usage: bash cairo/join.sh <video> <Scene...>" >&2; exit 2; }
V=$1; shift
case "$V" in   # a name, or the video's folder
  */*) D=$V ;;
  *) D="$H/$V"; [ -d "$D" ] || D="$H/private/$V" ;;
esac
[ -d "$D" ] || { echo "join.sh: no video folder $V" >&2; exit 2; }
D=$(cd "$D" && pwd); V=${D##*/}
W="${RENDER_ROOT:-$HOME/slab_render}/$V"; OUT=${V}_explainer_narrated.mp4; SMALL=${V}_explainer_small.mp4
ff() { pixi run --manifest-path "$H/pixi.toml" -e cairo "$@"; }
cd "$W"; : > list.txt; want=0
for s in "$@"; do
  f="m_$s/videos/${V}_vo/1080p60/$s.mp4"
  [ -f "$f" ] || { echo "join.sh: scene $s is not rendered ($W/$f)" >&2; exit 1; }
  [ "$D/$s.py" -nt "$f" ] && { echo "join.sh: $s.py is newer than its video: render it again" >&2; exit 1; }
  n=$(ff ffprobe -v error -show_entries stream=codec_type -of csv=p=0 "$f" | sort -u | wc -l)
  [ "$n" = 2 ] || { echo "join.sh: $s has no picture or no sound" >&2; exit 1; }
  want=$(ff ffprobe -v error -show_entries format=duration -of csv=p=0 "$f" | awk -v w="$want" '{ printf "%.3f", w + $1 }')
  echo "file '$W/$f'" >> list.txt
done
ff ffmpeg -nostdin -loglevel error -y -f concat -safe 0 -i list.txt -c:v copy -af aresample=async=1:first_pts=0 -c:a aac -b:a 192k \
  -movflags +faststart "$OUT"
for k in v:0 a:0; do
  got=$(ff ffprobe -v error -select_streams $k -show_entries stream=duration -of csv=p=0 "$OUT")
  awk -v g="$got" -v w="$want" 'BEGIN { d = g - w; exit !(d < 0.5 && d > -0.5) }' \
    || { echo "join.sh: the joined $k stream lasts $got s, the scenes $want s" >&2; exit 1; }
done
ff ffmpeg -nostdin -loglevel error -y -i "$OUT" -c:v libx264 -crf 26 -preset slow -threads "${JOB_THREADS:-4}" -c:a aac -b:a 128k \
  -movflags +faststart "$SMALL"
cp "$OUT" "$SMALL" "$D/"
echo "$D/$OUT ($want s)"; echo "$D/$SMALL"
