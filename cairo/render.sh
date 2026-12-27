#!/bin/bash
# bash cairo/render.sh <video> [Scene ...]: renders the scenes that are missing or older than their file, shared.py,
# ckit.py or their voice, one after another; with no scene named it then joins them in the plan's order.
# RENDER_ON=<script>: `<script> <video folder> <Scene> <output.mp4>` renders in place of this machine.
set -euo pipefail
[ $# -ge 1 ] || { sed -n 2,4p "$0" >&2; exit 2; }
source "$(dirname "$0")/common.sh"
cairo_video "$1"; shift
export CAIRO_KIT="$H/cairo"   # for a RENDER_ON script: the kit of this checkout
S=$(scenes "$@")
video() { echo "$W/m_$1/videos/${V}_vo/1080p60/$1.mp4"; }
for s in $S; do
  [ -f "$D/$s.py" ] || fail "no scene file $D/$s.py"
  cache="$W/m_$s/voiceovers/cache.json"
  [ -f "$cache" ] || fail "no voice for $s ($cache): run cairo/voice.sh first"
done
i=0; n=$(echo $S | wc -w | tr -d ' ')
for s in $S; do
  i=$((i + 1)); out=$(video "$s")
  if [ -f "$out" ]; then
    newer=""
    for f in "$D/$s.py" "$D/shared.py" "$H/cairo/ckit.py" "$W/m_$s/voiceovers/cache.json"; do
      if [ -e "$f" ] && [ "$f" -nt "$out" ]; then newer=$f; fi
    done
    [ -n "$newer" ] || { echo "$s: up to date"; echo "PROGRESS $i/$n $s"; continue; }
    echo "$s: older than $newer"
  fi
  mkdir -p "${out%/*}"
  part="${out%.mp4}.part.mp4"; rm -f "$part"
  : > "$out.stamp"   # the video takes this time, so a file edited while it renders still counts as newer
  if [ -n "${RENDER_ON:-}" ]; then "$RENDER_ON" "$D" "$s" "$part" < /dev/null || fail "$s: $RENDER_ON failed"
  else bash "$H/cairo/run.sh" "$D/$s.py" render "$part" || fail "$s did not render"; fi
  [ -s "$part" ] || fail "$s: the render wrote no video ($part)"
  mv "$part" "$out"; touch -r "$out.stamp" "$out"; rm -f "$out.stamp"
  echo "$s: $out"; echo "PROGRESS $i/$n $s"
done

[ $# -eq 0 ] || exit 0
small="$D/${V}_explainer_small.mp4"; stale=""
[ -f "$small" ] || stale=1
[ "$D/plan.md" -nt "$small" ] && stale=1
for s in $S; do [ "$(video "$s")" -nt "$small" ] && stale=1; done
[ -n "$stale" ] || { echo "join: $small is up to date"; exit 0; }
bash "$H/cairo/join.sh" "$D" $S
