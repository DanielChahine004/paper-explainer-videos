#!/bin/bash
# bash cairo/run.sh <scene.py> check | stills T.. | sheet [T..] | render [out.mp4]
set -euo pipefail
H=$(cd "$(dirname "$0")" && pwd)
[ $# -ge 2 ] || { echo "usage: bash cairo/run.sh <scene.py> check|stills|sheet|render [...]" >&2; exit 2; }
[ -f "$1" ] || { echo "run.sh: no scene file $1" >&2; exit 2; }
exec pixi run --manifest-path "$H/../pixi.toml" -e cairo python -c '
import runpy, sys
from pathlib import Path
kit, scene = sys.argv[1], sys.argv[2]
sys.argv = sys.argv[2:]
sys.path[:0] = [kit, str(Path(scene).resolve().parent)]
runpy.run_path(scene, run_name="__main__")' "$H" "$@"
