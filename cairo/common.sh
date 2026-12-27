# Sourced by voice.sh, render.sh and look.sh: the platform settings, and where a video is.
H=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
source "$H/tools/platform.sh"
case "$RENDER_ROOT" in /*) ;; *) RENDER_ROOT="$PWD/$RENDER_ROOT" ;; esac   # the tools change folder
export RENDER_ROOT

fail() { echo "${0##*/}: $*" >&2; exit 1; }
py() { pixi run --manifest-path "$H/pixi.toml" -e cairo python "$@"; }

# cairo_video <video | folder>: sets D (the video's folder), V (its name) and W (its folder in the render root)
cairo_video() {
  case "$1" in */*) D=$1 ;; *) D="$H/$1"; [ -d "$D" ] || D="$H/private/$1" ;; esac
  [ -f "$D/plan.md" ] || fail "no video $1 (no plan.md in $D)"
  D=$(cd "$D" && pwd); V=${D##*/}; W="$RENDER_ROOT/$V"
}

# scenes [Scene ...]: the scenes asked for, each checked against the plan; with none, all in the plan's order
scenes() {
  local all s
  all=$(py "$H/tools/planvo.py" "$D" scenes | tr -d '\r') || fail "cannot read $D/plan.md"
  [ -n "$all" ] || fail "no scene in $D/plan.md"
  [ $# -gt 0 ] || { echo "$all"; return; }
  for s in "$@"; do case " $all " in *" $s "*) ;; *) fail "scene $s is not in plan.md (it has: $all)" ;; esac; done
  echo "$*"
}
