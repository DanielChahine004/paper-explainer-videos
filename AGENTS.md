# Instructions for coding agents

This repo turns a research paper (or a topic, or a set of papers) into a narrated, animated explainer
video: scenes drawn in Cairo with the kit in `cairo/` (CPU only; since 28 Dec 2026), a
Kokoro voice (Chatterbox optional) with Whisper word timings, and visuals synced to the narration word by word. Older
videos are Manim scenes (ManimGX or Manim Community) and are changed in Manim, in the API both share. When asked to make a video, follow this file and `DESIGN.md`.

## Before anything else

1. Read `DESIGN.md` in full. Part I (principles) decides what goes on screen; Parts II–IV are craft,
   workflow and known pitfalls. Most mistakes a new video can make are already written down there.
2. Look at the worked example closest to the task: `laser_rt/` for a single paper,
   `calib/` for a topic drawn from several papers.
3. On a new machine, set up once (Requirements, below), then `bash tools/check.sh kit_gallery` must end with
   0 errors before you start: the first run installs the rest (render env, Kokoro env, TinyTeX; ~10 min, several GB).
   - pixi missing: `curl -fsSL https://pixi.sh/install.sh | bash` (Linux, macOS), or on Windows
     `powershell -ExecutionPolicy ByPass -c "irm -useb https://pixi.sh/install.ps1 | iex"`; then open a new shell.
   - Windows: run every command in Git Bash (Git for Windows), never PowerShell or cmd: the tools are bash scripts.
   - A failure names its line (`render_lib.sh: stopped at line N`) or its log (`m_<Scene>.log`, `voice.log`,
     `kokoro.log` in `~/slab_render/<video>/`); read it before retrying.

## Making a video

One folder per video, at the repo root (`calib/` and `laser_rt/` are worked examples) or under `private/` (your
own videos; see the README, "Your own videos"). Every tool finds a video by name in either place.

1. **Inputs:** `bash tools/prep.sh <video> <paper.pdf>` writes the paper's text, every page at 300 and
   80 dpi, the front page and `<video>/brief.md`. Fill in its TODO lines (audience, format, length).
2. **Prompt:** `bash tools/brief.sh <video>` prints the whole prompt a building agent starts from. One agent
   makes one video from `brief.md` and `DESIGN.md`; `narration.md`, `plan.md`, `<name>_vo.py` and
   `render.sh` are its outputs. It follows DESIGN Part III, steps 1 to 8.
3. **Draw with the Cairo kit:** scenes use `from ckit import *`; read `cairo/KIT.md` before writing a helper. One file per scene.
   (An older Manim video: `from kit import *`, `KIT.md`, `python tools/kit_promote.py <video>`.)
4. **Scene writers (optional):** once `plan.md` exists, give each writer its scenes' part of it. Manim videos: `python tools/writers.py split <video>` cuts one folder
   per writer and `python tools/writers.py merge <video>` splices them back.
5. **Check and render** (in bash: Linux, macOS or Git Bash on Windows; through the `.sh` files, never manim directly):
   - `bash tools/check.sh <video>`: static checks, then every scene in skip mode (~25 s).
   - `bash cairo/voice.sh <video>` voices the plan, `bash cairo/render.sh <video>` renders what changed and joins it. `VOICE_ON` and `RENDER_ON` name a script that does it on another machine.
   - `bash cairo/look.sh <video> <Scene> cues` (or `strip`): a scene's frames at every cue, or at every step.
   - Manim videos: `QUALITY=-ql bash tools/run_v.sh <video>` to draft, `QUALITY=-qh` for the final.
   - `bash tools/watch.sh <video>`: the finished video sampled where the picture changes.
6. **Learn:** sharpen or add a rule in `DESIGN.md` (§0) before calling the video done. If a program could have
   caught the mistake, add a vlint rule with a planted bug (`tools/vlint/README.md`); a pre-commit hook runs
   `vlint selftest` (once per clone: `git config core.hooksPath tools/hooks`).

## Changing the pipeline

- **Keep what agents are handed short.** Every line in `brief.sh`, `WRITER.md` and `DESIGN.md` is read by every
  build agent and writer, and a bloated context makes them slower and sloppier. Deepen or replace an existing line
  rather than append; when DESIGN.md's §0 lessons pile up, fold them into the rules and cut them.
- `DESIGN.md` holds judgement; vlint holds what a program can decide from the code or the frames. A rule that fires
  more than about 20 times across the videos is a preference, and belongs removed rather than baselined.
- Any edit touching a LaTeX backslash goes through an exact-string edit, never a regex replace or `sed`.

## Requirements

Linux, macOS (Apple silicon) or Windows (from Git Bash), and [pixi](https://pixi.sh). Everything else (manim, ffmpeg,
Whisper, the Kokoro env, TinyTeX) is installed by the first check or render. Scripts run under bash 3.2 too (macOS's),
so the tools keep what differs between systems in `tools/platform.sh`: no GNU-only flags, no `python3`. Optional:
an NVIDIA GPU with CUDA 12 for Chatterbox (Linux or Windows), and [ManimGX](https://github.com/academa-labs/manimgx)
for GPU rendering (README, "Rendering engines").

## Voice

Narration is generated automatically during the draft render. Read [`docs/VOICE.md`](docs/VOICE.md) before writing
narration: it explains the voices, the Whisper check, how to write text the voice reads well, how
to find and fix sentences that failed the check (`grep "\[tts\] best take only" m_*.log`), and the
alternatives (`TTS=espeak`, a robotic voice for checking timing without a GPU, `TTS_VOICE=clip.wav` to clone a voice you have
permission to use).
