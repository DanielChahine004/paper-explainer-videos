# sync a video folder ($1) into the render root and run its render.sh with the given QUALITY/JOBS; the videos are
# copied back.   bash tools/run_v.sh <video>        (Linux, macOS, or Git Bash on Windows)
V=$1
source "$(dirname "$0")/platform.sh"
# One render of a video at a time: a second launch used to sync over the first one's files and both wrote the same
# scenes. The lock is a folder (mkdir is atomic everywhere; macOS has no flock) holding the launcher's pid; a lock
# whose process is gone is stale and is taken over.
mkdir -p "$RENDER_ROOT"; LOCK="$RENDER_ROOT/.render_lock_$(basename "$V")"
if ! mkdir "$LOCK" 2>/dev/null; then
  pid=$(cat "$LOCK/pid" 2>/dev/null)
  if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
    echo "render REFUSED: $(basename "$V") is already rendering (pid $pid): wait for that render or stop it" >&2; exit 75
  fi
  rm -rf "$LOCK"; mkdir "$LOCK" || exit 75
fi
echo $$ > "$LOCK/pid"; trap 'rm -rf "$LOCK"' EXIT
source "$(dirname "$0")/sync.sh"
# a review sheet for every scene rendered since its last one (look at them before sending), made while render.sh
# encodes the small copy
case "${QUALITY:--qh}" in -ql) RES=480p15 ;; -qm) RES=720p30 ;; *) RES=1080p60 ;; esac
export AFTER_JOIN="RES=$RES NOSYNC=1 bash '$SRC/tools/review.sh' '$V' | tail -1"
date +"START %T" > run.log
bash render.sh >> run.log 2>&1; rc=$?
echo "EXIT $rc $(date +%T)" >> run.log
grep -E "START|== |done|FAILED|error\[|warn\[|vlint:|EXIT|wrote|review sheets" run.log
# A failed render copies nothing back and fails this script too: it used to end on `ls`, so `job wait` read exit 0
# and the last good video in the render root came back looking like the new one.
[ "$rc" = 0 ] || { echo "render FAILED (exit $rc): no video copied back; see $PWD/run.log"; exit "$rc"; }
for f in *_explainer_narrated.mp4 *_explainer_small.mp4; do [ -f "$f" ] && cp "$f" "${VDIR:-$SRC/$V}/"; done
ls -la "${VDIR:-$SRC/$V}/"*.mp4 2>/dev/null
# the joined video sampled where the picture changes (<video>/watch/): made on every final render, because the
# glitches between narration blocks (a stray dot, a smeared morph, a page left on screen) were only ever found there
[ "$RES" = 1080p60 ] && bash "$SRC/tools/watch.sh" "$V" | tail -1
exit 0
