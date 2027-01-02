"""A local streaming page for the rendered explainers: every <video>/*_narrated.mp4 under the project, served to
phones, tablets and TVs on the home network. The list is rescanned on every request, so a video shows up as soon as
its render finishes; open pages poll for new ones. Standard library only; run with Windows Python so the LAN can
reach it (WSL2's network sits behind NAT):

    python tools/catalog.py            # then open http://<this PC's LAN address>:8765 on any device

Thumbnails are cut by ffmpeg (through WSL, from the render env) into .catalog/ and cached; without ffmpeg the page
falls back to the video's own first frames. Playback position is remembered per device.

The same page is the friends' website (tools/publish.py writes it out with site/public/site.js, which sets window.SITE):
there the list comes from index.json, notes are comments by signed-in GitHub users, and Reels is reels.html.

Playlists live in playlists.json at the project root, {"name": ["folder", ...]}. Each shows as its own row above the
full list, newest paper first (the videos have no watch order), counting the videos rendered so far; inside a playlist,
the card after the one playing plays on its own. NEW marks a paper started in the last day and not yet opened on this
device; a re-render does not make an old one new.

Reels (/reels, linked from the header): every scene as a swipe-through clip for phones, each video an account;
see tools/reels.py.

Feedback: in the player, Note (or the n key) pauses and saves a note at that moment into <video>/feedback.json, with
the scene playing there and a frame grab in <video>/review/feedback/. tools/feedback.py lists the open notes for
triage (an incidental fix, or a DESIGN/vlint rule for every future video).
"""
import json
import mimetypes
import os
import re
import socket
import struct
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

import captions
import reels
import renderroot as rr
import videofolders as vf  # noqa: E402  (a video is at the root or under private/)

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / ".catalog"
PORT = int(os.environ.get("CATALOG_PORT", "8765"))
PLAYLISTS = vf.data("playlists.json")   # your own, in private/ when there is one
SHELVES = vf.data("shelves.json")       # {"topics": {name: {video: plain title}}, "projects": {name: [video]}}; optional
PAPERS = ROOT / "papers.json"   # {video: {"cite", "url"}}: the paper each explains, linked under its title
RENDER = rr.RENDER                                       # the render root (tools/renderroot.py)
FFMPEG = os.environ.get("FFMPEG") or rr.env_bin("ffmpeg")   # the render env's own
SKIP = {"voice_ab", "kit_gallery"}                       # voice tests and kit.py's gallery, not explainers
_meta, _lock = {}, threading.Lock()


def duration(path):
    """Seconds, from the mp4's mvhd box (at the front with +faststart, else near the end)."""
    size = path.stat().st_size
    with open(path, "rb") as f:
        for off in (0, max(0, size - 4_000_000)):
            f.seek(off)
            d = f.read(4_000_000)
            i = d.find(b"mvhd")
            if i >= 0:
                v = d[i + 4]
                ts, du = struct.unpack(">II", d[i + 16:i + 24]) if v == 0 else struct.unpack(">IQ", d[i + 24:i + 36])
                return du / ts
    return 0.0


def title(folder):
    """The first clause of the video script's docstring ("Explainer: ..."), else the folder name."""
    for py in sorted(folder.glob("*_vo.py")):
        m = re.match(r'\s*"""(.*?)(?:"""|\n\s*\n)', py.read_text(encoding="utf-8", errors="ignore"), re.S)
        if m:
            t = " ".join(m.group(1).split())
            t = re.sub(r"^.*?[Ee]xplainer(?: \([^)]*\))?(?: of)?:?\s*", "", t, count=1)
            t = re.sub(rf"^{re.escape(folder.name)}:\s*", "", t)   # newer scripts open '<folder>: Authors, "Title", venue'
            q = re.search(r"(?:^|[\s,])(?:'([^']{12,})'|\"([^\"]{12,})\")", t)   # a paper's quoted title, named up front, wins
            t = (q.group(1) or q.group(2)) if q and q.start() < 100 else re.split(r" \(|\. |; | -- ", t)[0]
            t = t.strip(" .'\"")
            if t:
                t = t if len(t) <= 90 else t[:88].rsplit(" ", 1)[0] + "…"
                return t[0].upper() + t[1:]
    return folder.name.replace("_", " ")


def born(folder):
    """When a video was started: its folder's creation time (Windows keeps it as st_ctime), which a re-render does
    not touch, so NEW and a playlist's newest-first order follow new papers, not fresh re-renders."""
    st = folder.stat()
    return getattr(st, "st_birthtime", st.st_ctime)


def scan():
    """All explainers, newest first: one entry per folder, its full render plus the small copy if there is one."""
    out = []
    newest = {}   # one render per folder: an older cut left beside it (v1_narrated.mp4) is not a second video
    for full in vf.glob("*/*_narrated.mp4", ROOT):
        if full.parent.name not in SKIP and (full.parent not in newest or full.stat().st_mtime > newest[full.parent].stat().st_mtime):
            newest[full.parent] = full
    for folder, full in newest.items():
        st = full.stat()
        key = (str(full), st.st_mtime, st.st_size)
        with _lock:
            m = _meta.get(key)
        if m is None:
            m = {"title": title(folder), "dur": duration(full)}
            with _lock:
                _meta[key] = m
        small = max(folder.glob("*small*.mp4"), key=lambda p: p.stat().st_mtime, default=None)   # newest, if a stale one is left
        out.append({"id": folder.name, "notes": sum(n.get("status") == "open" for n in load_notes(folder.name)), "title": m["title"], "dur": m["dur"], "mtime": st.st_mtime,
                    "born": born(folder),
                    "size": st.st_size, "src": f"/v/{full.relative_to(ROOT).as_posix()}",
                    "small": f"/v/{small.relative_to(ROOT).as_posix()}" if small else None,
                    "thumb": f"/thumb/{folder.name}.jpg?{int(st.st_mtime)}"})
    ps, plain = papers(), plain_titles()
    for v in out:
        v["plain"] = plain.get(v["id"])
        v["paper"] = ps.get(v["id"])
        v["vtt"] = f"/vtt/{v['id']}.vtt?{int(v['mtime'])}"
    return sorted(out, key=lambda v: -v["mtime"])


def papers():
    try:
        return {k: v for k, v in json.loads(PAPERS.read_text(encoding="utf-8")).items() if isinstance(v, dict)}
    except (OSError, ValueError, AttributeError):
        return {}


def shelves():
    """shelves.json, or no shelves when there is none: then the page is one list, as it always was. A file that is there
    and wrong raises: a video on two topics, or a project's video on no topic."""
    if not SHELVES.exists():
        return {"topics": {}, "projects": {}}
    d = json.loads(SHELVES.read_text(encoding="utf-8"))
    placed = [v for t in d["topics"].values() for v in t]
    twice = sorted({v for v in placed if placed.count(v) > 1})
    lost = sorted({v for p in d["projects"].values() for v in p} - set(placed))
    if twice or lost:
        raise ValueError(f"{SHELVES}: on two topics {twice}; in a project but on no topic {lost}")
    return d


def plain_titles():
    return {v: t for topic in shelves()["topics"].values() for v, t in topic.items()}


def playlists():
    """[{name, ids, kind}] in file order, kind "topic", "project" or "list"; a malformed playlists.json is shown as no
    playlists rather than a broken page."""
    d = shelves()
    out = [{"name": k, "ids": list(v), "kind": kind} for kind, part in (("topic", "topics"), ("project", "projects")) for k, v in d[part].items()]
    try:
        return out + [{"name": k, "ids": [str(i) for i in v], "kind": "list"} for k, v in json.loads(PLAYLISTS.read_text(encoding="utf-8")).items()]
    except (OSError, ValueError, AttributeError):
        return out


def scene_spans(vid):
    """[(scene, start, end)] in seconds of the joined video, from the render's scene list in the WSL mirror."""
    out, t = [], 0.0
    try:
        for f in rr.scene_files(vid, RENDER):
            d = duration(f)
            out.append((f.stem, t, t + d))
            t += d
    except OSError:
        return []
    return out


def scene_at(vid, t):
    for name, a, b in scene_spans(vid):
        if a <= t < b:
            return name, round(t - a, 1)
    return None, None


_fb_lock = threading.Lock()


def load_notes(vid):
    try:
        return json.loads((vf.folder(vid, ROOT) / "feedback.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def save_notes(vid, notes):
    (vf.folder(vid, ROOT) / "feedback.json").write_text(json.dumps(notes, indent=1, ensure_ascii=False), encoding="utf-8")


def grab(vid, t, nid):
    """The frame a note is about, cut once (in the background) so it survives a re-render."""
    full = next(iter((vf.folder(vid, ROOT)).glob("*_narrated.mp4")), None)
    if full is None:
        return
    out = vf.folder(vid, ROOT) / "review" / "feedback" / f"{nid}.jpg"
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [FFMPEG, "-loglevel", "error", "-y", "-ss", f"{t:.2f}", "-i", wsl_path(full), "-frames:v", "1",
           "-vf", "scale=1280:-2", "-q:v", "3", wsl_path(out)]
    try:
        rr.run(cmd, timeout=60, capture_output=True)
    except (OSError, subprocess.TimeoutExpired):
        pass


def add_note(vid, t, text):
    full = next(iter((vf.folder(vid, ROOT)).glob("*_narrated.mp4")))
    scene, local = scene_at(vid, t)
    n = {"nid": uuid.uuid4().hex[:8], "t": round(t, 1), "scene": scene, "scene_t": local, "text": text.strip(),
         "at": time.strftime("%Y-%m-%d %H:%M"), "render": int(full.stat().st_mtime), "status": "open"}
    with _fb_lock:
        notes = load_notes(vid)
        notes.append(n)
        save_notes(vid, notes)
    threading.Thread(target=grab, args=(vid, t, n["nid"]), daemon=True).start()
    return n


wsl_path = rr.inside   # a path as the render env's ffmpeg sees it


def thumb(vid):
    """A 480-px frame from 30% of the way in, cut once per render and cached."""
    full = next(iter((vf.folder(vid, ROOT)).glob("*_narrated.mp4")), None)
    if full is None:
        return None
    out = CACHE / f"{vid}_{int(full.stat().st_mtime)}.jpg"
    if not out.exists():
        CACHE.mkdir(exist_ok=True)
        t = duration(full) * 0.3
        cmd = [FFMPEG, "-loglevel", "error", "-y", "-ss", f"{t:.1f}", "-i", wsl_path(full), "-frames:v", "1",
               "-vf", "scale=480:-2", "-q:v", "4", wsl_path(out)]
        try:
            rr.run(cmd, timeout=60, capture_output=True)
        except (OSError, subprocess.TimeoutExpired):
            return None
        for old in CACHE.glob(f"{vid}_*.jpg"):
            if old != out:
                old.unlink(missing_ok=True)
    return out if out.exists() else None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def send(self, code, body, ctype, extra=()):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_POST(self):
        path = unquote(self.path.split("?", 1)[0])
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0) or 0)) or b"{}")
            vid = str(body.get("id", ""))
            if vid not in {v["id"] for v in scan()}:
                return self.send(404, b"no such video", "text/plain")
            if path == "/api/notes" and str(body.get("text", "")).strip():
                n = add_note(vid, float(body.get("t", 0)), str(body["text"])[:4000])
                return self.send(200, json.dumps(n).encode(), "application/json")
            if path == "/api/notes/delete":
                with _fb_lock:
                    save_notes(vid, [n for n in load_notes(vid) if n["nid"] != body.get("nid")])
                return self.send(200, b"{}", "application/json")
            self.send(400, b"bad request", "text/plain")
        except (ValueError, TypeError):
            self.send(400, b"bad request", "text/plain")
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = unquote(self.path.split("?", 1)[0])
        try:
            if path == "/":
                self.send(200, PAGE.encode(), "text/html; charset=utf-8", [("Cache-Control", "no-cache")])
            elif path == "/api/videos":
                self.send(200, json.dumps(scan()).encode(), "application/json", [("Cache-Control", "no-cache")])
            elif path == "/api/notes":
                vid = unquote(self.path.split("id=", 1)[1]) if "id=" in self.path else ""
                ok = vid in {v["id"] for v in scan()}
                self.send(200, json.dumps(load_notes(vid) if ok else []).encode(), "application/json",
                          [("Cache-Control", "no-cache")])
            elif path == "/reels":
                self.send(200, reels.PAGE.encode(), "text/html; charset=utf-8", [("Cache-Control", "no-cache")])
            elif path == "/api/reels":
                self.send(200, json.dumps(reels.index(scan(), RENDER)).encode(), "application/json",
                          [("Cache-Control", "no-cache")])
            elif path.startswith("/rthumb/") or path.startswith("/avatar/"):
                vid, _, rest = path.split("/", 2)[2].partition("/")
                ok = vid.removesuffix(".jpg") in {v["id"] for v in scan()}
                t = None
                if ok and path.startswith("/avatar/"):
                    t = reels.avatar(FFMPEG, vid.removesuffix(".jpg"))
                elif ok and rest.removesuffix(".jpg").isdigit():
                    t = reels.poster(FFMPEG, RENDER, vid, int(rest.removesuffix(".jpg")))
                if t is None:
                    self.send(404, b"", "text/plain")
                else:
                    self.send(200, t.read_bytes(), "image/jpeg", [("Cache-Control", "max-age=86400")])
            elif path.startswith("/vtt/"):
                vid = path[5:].removesuffix(".vtt")
                full = next((ROOT / v["src"][3:] for v in scan() if v["id"] == vid), None)
                st = full.stat() if full else None
                f = captions.make(vid, f"{int(st.st_mtime)}-{st.st_size}", CACHE / "captions") if st else None
                if f is None:
                    self.send(404, b"", "text/plain")
                else:
                    self.send(200, f.read_bytes(), "text/vtt; charset=utf-8", [("Cache-Control", "max-age=3600")])
            elif path == "/api/chapters":
                vid = unquote(self.path.split("id=", 1)[1]) if "id=" in self.path else ""
                acc = next((a for a in reels.index([v for v in scan() if v["id"] == vid], RENDER)), None)
                self.send(200, json.dumps([[r["name"], r["a"]] for r in acc["reels"]] if acc else []).encode(),
                          "application/json", [("Cache-Control", "no-cache")])
            elif path == "/api/playlists":
                self.send(200, json.dumps(playlists()).encode(), "application/json", [("Cache-Control", "no-cache")])
            elif path.startswith("/thumb/"):
                t = thumb(path[7:].removesuffix(".jpg"))
                if t is None:
                    self.send(404, b"", "text/plain")
                else:
                    self.send(200, t.read_bytes(), "image/jpeg", [("Cache-Control", "max-age=86400")])
            elif path.startswith("/v/"):
                self.video(path[3:])
            elif path.startswith("/rev/"):
                vid = path[5:].removesuffix(".mp4")
                f = reels.reverse(FFMPEG, vid) if vid in {v["id"] for v in scan()} else None
                if f is None:
                    self.send(404, b"not ready", "text/plain")
                else:
                    self.stream(f)
            else:
                self.send(404, b"not found", "text/plain")
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def video(self, rel):
        """Stream one listed video, honouring Range so players can seek (Safari won't play without it)."""
        vs = scan()
        allowed = {v["src"][3:] for v in vs} | {v["small"][3:] for v in vs if v["small"]}
        if rel not in allowed:
            return self.send(404, b"not found", "text/plain")
        self.stream(ROOT / rel)

    def stream(self, f):
        size = f.stat().st_size
        a, b = 0, size - 1
        m = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                a, b = int(m.group(1)), int(m.group(2)) if m.group(2) else size - 1
            else:
                a = size - int(m.group(2))
            b = min(b, size - 1)
            if a > b:
                return self.send(416, b"", "text/plain", [("Content-Range", f"bytes */{size}")])
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {a}-{b}/{size}")
        else:
            self.send_response(200)
        self.send_header("Content-Type", mimetypes.guess_type(f.name)[0] or "video/mp4")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(b - a + 1))
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(f, "rb") as fh:
            fh.seek(a)
            left = b - a + 1
            while left > 0:
                chunk = fh.read(min(1 << 20, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Explainers</title>
<style>
:root{--bg:#0e1015;--card:#171a21;--line:#262a33;--text:#e8e6e1;--mute:#9a9ca3;--acc:#e8915a}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:15px/1.4 system-ui,-apple-system,sans-serif}
header{padding:20px 16px 8px;max-width:1200px;margin:auto;display:flex;align-items:baseline;gap:12px;flex-wrap:wrap}
h1{font-size:22px;margin:0;font-weight:600}#reels{color:var(--acc);text-decoration:none;font-weight:600}#count{color:var(--mute)}
#q{margin-left:auto;background:var(--card);border:1px solid var(--line);color:var(--text);border-radius:8px;padding:8px 10px;
  font:inherit;width:min(260px,100%)}
main{max-width:1200px;margin:auto;padding:0 16px 40px}
h2{font-size:17px;margin:22px 0 10px;font-weight:600;cursor:pointer;user-select:none}h2::before{content:'▾';display:inline-block;width:18px;color:var(--mute)}section.fold h2::before{content:'▸'}section.fold .grid{display:none}h2 .n{color:var(--mute);font-weight:400;margin-left:8px;font-size:14px}
.grid{display:grid;gap:16px;grid-template-columns:repeat(auto-fill,minmax(260px,1fr))}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;overflow:hidden;cursor:pointer;transition:transform .15s}
.card:hover{transform:translateY(-2px)}.card:focus-visible{outline:2px solid var(--acc)}
.th{position:relative;aspect-ratio:16/9;background:#000}.th img,.th video{width:100%;height:100%;object-fit:cover;display:block}
.dur{position:absolute;right:8px;bottom:8px;background:#000c;padding:1px 6px;border-radius:4px;font-size:12px}
.new{position:absolute;left:8px;top:8px;background:var(--acc);color:#111;padding:1px 7px;border-radius:4px;font-size:12px;font-weight:600}.new.upd{background:#6fd1a0}
.bar{position:absolute;left:0;bottom:0;height:3px;background:var(--acc)}
.meta{padding:10px 12px 12px}.t{font-weight:600}.s{color:var(--mute);font-size:13px;margin-top:4px}
#count:empty{display:none}#who{white-space:nowrap}.home h2,.view h2{cursor:default;margin:13px 0 6px;display:flex;justify-content:space-between}.home h2::before,.view h2::before{content:none}.home h2 a,.up{color:var(--acc);text-decoration:none;font-weight:500;cursor:pointer}
.home{max-width:760px;margin:auto}.view{max-width:760px;margin:auto}.view h1{margin:8px 0 6px}.up{display:inline-block;padding:6px 0}
.duo{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}.trio{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px}
.tile{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:8px 10px 10px;font:inherit;font-size:14px;font-weight:600;color:var(--text);text-align:left;cursor:pointer;min-width:0;display:flex;flex-direction:column}.tile .prog{margin-top:auto}.tile .s{padding-bottom:5px}.trio .tile{font-size:13px;white-space:nowrap}
.tile .s,.row .s{font-weight:400;margin-top:1px}.trio .tile{background:#1b2230}.prog{height:3px;background:var(--line);border-radius:2px;margin-top:6px;overflow:hidden}.prog i{display:block;height:3px;background:var(--acc)}
.duo .card .meta{padding:7px 10px 9px}.duo .card .t{font-size:14px;display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;overflow:hidden}
section>.row,.view>.row{display:flex;align-items:center;gap:10px;padding:8px 0;border-bottom:1px solid var(--line);cursor:pointer}.row .th{width:104px;flex:none;border-radius:7px;overflow:hidden}.row .dur{right:4px;bottom:4px;font-size:11px;padding:0 5px}
.row .tx{flex:1;min-width:0}.num{flex:none;width:34px;height:44px;background:none;border:0;color:var(--mute);font:inherit;cursor:pointer;padding:0}.num.ok{color:#35c4b0}.tag{color:var(--acc);font-size:13px;font-weight:600}
#player{position:fixed;inset:0;background:#000;display:none;flex-direction:column;z-index:9}
#player.on{display:flex}#player video{flex:1;width:100%;min-height:0;background:#000}
#pbar{display:flex;gap:10px;align-items:center;padding:10px 16px;background:#111;flex-wrap:wrap}
#pbar button,#pbar select,#pbar a{background:#222;color:var(--text);border:1px solid #333;border-radius:8px;padding:8px 14px;font:inherit;cursor:pointer;text-decoration:none}
#pbar select{max-width:220px;padding:8px 10px}#pbar .on{border-color:var(--acc);color:var(--acc)}
#ptools{display:contents}#nadd{display:none}
#ptitle{flex:1;min-width:120px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.cite{font-style:italic}video::cue{font-size:clamp(14px,2.6vw,28px);background:#000b}
#pbody{flex:1;display:flex;min-height:0}
#capline{display:none;flex:0 0 auto;color:#fff;text-align:center;font-size:17px;line-height:1.35;padding:8px 14px;min-height:calc(2.7em + 16px);white-space:pre-line}#pbody video{flex:1;min-width:0}
#notes{width:min(340px,40vw);background:#14161c;border-left:1px solid #262a33;display:none;flex-direction:column;min-height:0}
#notes.on{display:flex}#nlist{flex:1;overflow:auto;padding:8px}
.note{display:flex;gap:8px;padding:8px;border-bottom:1px solid #222;font-size:14px}
.note .ts{color:var(--acc);cursor:pointer;font-variant-numeric:tabular-nums;white-space:nowrap}
.note .tx{flex:1;white-space:pre-wrap;word-break:break-word}.note .sc{color:var(--mute);font-size:12px}
.note .x{background:none;border:0;color:var(--mute);cursor:pointer;font-size:16px}
.note.done{opacity:.55}.note .rs{color:var(--mute);font-size:12px;margin-top:4px}.note .k{color:var(--acc);font-weight:600}
#rtog{background:none;border:0;color:var(--mute);cursor:pointer;font:inherit;font-size:13px;padding:10px 8px;text-align:left;width:100%}
#nform{padding:10px;border-top:1px solid #262a33;display:none;flex-direction:column;gap:8px}#nform.on{display:flex}
#nform textarea{background:#0e1015;color:var(--text);border:1px solid #333;border-radius:8px;padding:8px;font:inherit;min-height:90px;resize:vertical}
#nform .row{display:flex;gap:8px;align-items:center}#nat{color:var(--acc);flex:1}
#nform button,#notes .hd button{background:#222;color:var(--text);border:1px solid #333;border-radius:8px;padding:6px 12px;font:inherit;cursor:pointer}
#notes .hd{display:flex;align-items:center;padding:10px;border-bottom:1px solid #262a33;gap:8px}#notes .hd b{flex:1}
#srcs{width:min(360px,42vw);background:#14161c;border-left:1px solid #262a33;display:none;flex-direction:column;min-height:0}
#srcs.on{display:flex}#slist{flex:1;overflow:auto;padding:8px}#srcs .hd{display:flex;align-items:center;padding:10px;border-bottom:1px solid #262a33;gap:8px}#srcs .hd b{flex:1}
#srcs .hd button{background:#222;color:var(--text);border:1px solid #333;border-radius:8px;padding:6px 12px;font:inherit;cursor:pointer}
.src{padding:8px;border-bottom:1px solid #222;font-size:14px;border-left:3px solid transparent}.src.now{border-left-color:var(--acc);background:#1b1e26}
.src .ts{color:var(--acc);cursor:pointer;font-variant-numeric:tabular-nums}.src .sc{color:var(--mute);font-size:12px;margin-left:8px}
.src .w{margin-top:6px}.src .pg{color:var(--mute);font-size:12px}.src a.pg{color:var(--acc)}
.nb{position:absolute;right:8px;top:8px;background:#e05d5d;color:#fff;padding:1px 7px;border-radius:4px;font-size:12px;font-weight:600}
body.in header{display:none}
@media (max-width:700px){#q{width:100%}header{padding:12px 16px 0;row-gap:8px}main{padding-bottom:16px}.tile{padding:6px 10px 8px}#pbar{gap:6px;padding:8px 10px}#pbar button,#pbar select,#pbar a{padding:6px 9px;font-size:14px}
  #back{order:-2}#ptitle{order:-1;flex-basis:calc(100% - 90px)}#pbar select{max-width:none;flex:1 0 100%}
  /* one even row whatever is in it: each button takes its text plus an equal share of what is left */
  #ptools{display:flex;flex:1 0 100%;gap:5px}#pbar #ptools>*{flex:1 1 auto;padding:7px 0;text-align:center;font-size:13px;white-space:nowrap}#pbar #nbtn{display:none}#nadd{display:block}#pbody{flex-direction:column}
  #pbody video{flex:0 0 auto;aspect-ratio:16/9;height:auto;margin:auto 0}#pbody.tall video{flex:1 1 0;min-height:0;aspect-ratio:auto}#pbody.under video{margin-bottom:0}#pbody.under #capline{margin-bottom:auto}#notes,#srcs{width:100%;max-height:45vh;border-left:0;border-top:1px solid #262a33}}
</style></head><body>
<header><h1>Explainers</h1><span id="count"></span><a id="reels" href="/reels">Reels &rsaquo;</a><input id="q" placeholder="Search" aria-label="Search"></header>
<main id="grid"></main>
<div id="player"><div id="pbar"><button id="back">&larr; Back</button><span id="ptitle"></span>
<select id="chap" aria-label="Jump to a scene"></select><div id="ptools"><button id="spd" title="Playback speed">1&times;</button>
<button id="cc" title="Captions (c)">CC</button><button id="qual"></button>
<a id="paper" target="_blank" rel="noopener">Paper &#8599;</a>
<button id="sbtn" title="Where the narration's facts come from in the paper (lit while one is being said)">Sources</button>
<button id="share" title="Share a link that opens this video">Share</button><button id="nbtn" title="Note at this moment (n)">Note</button><button id="ntog">Notes</button></div></div>
<div id="pbody"><video id="vid" controls playsinline preload="metadata" onloadedmetadata="this.parentNode.classList.toggle('tall',this.videoHeight>this.videoWidth)"></video><div id="capline" aria-live="off"></div>
<div id="notes"><div class="hd"><b>Feedback</b><button id="nadd">Add note</button><button id="nclose">Hide</button></div><div id="nlist"></div>
<div id="nform"><div class="row"><span id="nat"></span></div>
<textarea id="ntext" placeholder="What should change here? (Enter saves, Shift+Enter for a new line)"></textarea>
<div class="row"><button id="nsave">Save</button><button id="ncancel">Cancel</button></div></div></div>
<div id="srcs"><div class="hd"><b>Sources</b><button id="sclose">Hide</button></div><div id="slist"></div></div></div></div>
<script>
// window.SITE is set on the website (site/public/site.js): the list, playlists and notes come from there instead of this server
const SITE=window.SITE||null,HOME=SITE?'./':'/',NEWDAYS=SITE?7:1;
if(SITE)document.getElementById('reels').href='reels.html';
const grid=document.getElementById('grid'),vid=document.getElementById('vid'),player=document.getElementById('player');
let list=[],pls=[],cur=null,curPl=null,small=false;
const fmt=s=>{s=Math.round(s);return Math.floor(s/60)+':'+String(s%60).padStart(2,'0')};
const pos=id=>{try{return +localStorage.getItem('pos:'+id)||0}catch(e){return 0}};
const save=(id,t)=>{try{localStorage.setItem('pos:'+id,t)}catch(e){}};
// seen:<id> holds the render last opened here (its mtime), so a newer render shows as UPDATED; older pages stored 1
const seenAt=id=>{try{const s=localStorage.getItem('seen:'+id);return s===null?null:+s}catch(e){return 0}};
const markSeen=v=>{try{localStorage.setItem('seen:'+v.id,Math.floor(v.mtime))}catch(e){}};
function card(v){
  const d=document.createElement('div');d.className='card';d.tabIndex=0;
  const age=(Date.now()/1000-v.born)/86400,p=pos(v.id),s=seenAt(v.id);
  const badge=age<NEWDAYS&&s===null&&!p?'<span class="new">NEW</span>':s>1&&v.mtime>=s+1?'<span class="new upd">UPDATED</span>':'';
  d.innerHTML=`<div class="th"><img loading="lazy" alt=""><span class="dur">${fmt(v.dur)}</span>${badge}${v.notes?`<span class="nb">${v.notes} note${v.notes>1?'s':''}</span>`:''}
    ${p>5?`<div class="bar" style="width:${Math.min(100,100*p/v.dur)}%"></div>`:''}</div>
    <div class="meta"><div class="t"></div>${v.paper&&v.paper.cite?'<div class="s cite"></div>':''}<div class="s">${new Date(v.mtime*1000).toLocaleDateString()} · ${(v.size/1048576).toFixed(0)} MB</div></div>`;
  d.querySelector('.t').textContent=v.title;if(d.querySelector('.cite'))d.querySelector('.cite').textContent=v.paper.cite;
  const img=d.querySelector('img');img.src=v.thumb;
  img.onerror=()=>{const f=document.createElement('video');f.src=v.src+'#t=20';f.muted=true;f.preload='metadata';f.playsInline=true;img.replaceWith(f)};
  d.onclick=()=>play(v,d.dataset.pl);d.onkeydown=e=>{if(e.key==='Enter')play(v,d.dataset.pl)};
  return d}
// a row folds away on a tap of its heading, remembered per device; a search shows every row open
const folded=k=>{try{return localStorage.getItem('fold:'+k)==='1'}catch(e){return false}};
function section(name,n,cards){const s=document.createElement('section'),h=document.createElement('h2'),g=document.createElement('div');
  h.textContent=name||'All videos';if(n){const c=document.createElement('span');c.className='n';c.textContent=n;h.append(c)}
  const k=name||'All videos';if(folded(k)&&!document.getElementById('q').value)s.className='fold';
  h.onclick=()=>{const f=s.classList.toggle('fold');try{localStorage.setItem('fold:'+k,f?'1':'0')}catch(e){}};
  g.className='grid';g.append(...cards);s.append(h,g);return s}
// --- the shelved home (shelves.json): catch up, projects, topics; each opens to a list of its own (#s=name)
const mmss=s=>s>90?Math.round(s/60)+' min':Math.round(s)+' s',nameOf=v=>v.plain||v.title;
const done=v=>{const d=ls('done:'+v.id,null);return d===null?seenAt(v.id)!==null&&!pos(v.id)||pos(v.id)>.95*v.dur:d==='1'};
const half=v=>!done(v)&&pos(v.id)>5,fresh=v=>!done(v)&&!half(v);
const el=(tag,cls,text)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(text!==undefined)e.textContent=text;return e};
const view=()=>{const m=location.hash.match(/^#s=(.+)$/);return m?decodeURIComponent(m[1]):null};
const openShelf=n=>{history.pushState(null,'','#s='+encodeURIComponent(n));document.getElementById('q').value='';render();scrollTo(0,0)};
function poster(v){const t=el('div','th'),i=el('img');i.loading='lazy';i.alt='';i.src=v.thumb;t.append(i,el('span','dur',mmss(v.dur)));
  if(half(v)){const b=el('div','bar');b.style.width=100*pos(v.id)/v.dur+'%';t.append(b)}return t}
function act(e,f){e.tabIndex=0;e.onclick=f;e.onkeydown=k=>{if(k.key==='Enter'&&k.target===e)f()};return e}
function big(v){const c=el('div','card'),m=el('div','meta');m.append(el('div','t',nameOf(v)),el('div','s',half(v)?mmss(v.dur-pos(v.id))+' left':'added '+new Date(v.born*1000).toLocaleDateString(undefined,{day:'numeric',month:'short'})));
  c.append(poster(v),m);return act(c,()=>play(v))}
function progress(vs){const d=vs.filter(done).length,b=el('div','prog'),i=el('i');i.style.width=100*d/Math.max(1,vs.length)+'%';b.append(i);return [el('div','s',d+' of '+vs.length+' watched'),b]}
// one video in a list; its number (or tick) is a button that marks it watched or not
function row(v,k,pl,tag){const r=el('div','row'),x=el('div','tx'),b=el('button','num'+(done(v)?' ok':''),done(v)?'✓':k||'○');
  b.title=b.ariaLabel=done(v)?'Mark as not watched':'Mark as watched';b.onclick=e=>{e.stopPropagation();lset('done:'+v.id,done(v)?'0':'1');render()};
  if(tag)x.append(el('div','tag',tag));x.append(el('div','t',nameOf(v)));
  x.append(el('div','s',(v.paper&&v.paper.cite)||'added '+new Date(v.born*1000).toLocaleDateString(undefined,{day:'numeric',month:'short'})));
  r.append(b,poster(v),x);return act(r,()=>play(v,pl))}
function shelf(title,...kids){const s=el('section'),h=el('h2','',title);s.append(h,...kids);return s}
const mine=()=>ls('mine','')==='1';   // the projects are the owner's: shown once signed in as the owner, or after opening #mine
function members(n){const p=pls.find(p=>p.name===n);return p?order(p):[]}
function home(){const h=el('div','home'),recent=(a,b)=>+ls('at:'+b.id,0)-+ls('at:'+a.id,0),born=(a,b)=>b.born-a.born;
  const going=list.filter(half).sort(recent),unseen=list.filter(fresh).sort(born),two=[...going.slice(0,1),...unseen,...going.slice(1)].slice(0,2);
  const n=unseen.filter(v=>Date.now()/1000-v.born<NEWDAYS*86400).length;
  if(two.length){const d=el('div','duo'),s=shelf('Catch up',d),a=el('a','',(n?n+' new':'all')+' ›');d.append(...two.map(big));act(a,()=>openShelf('Catch up'));s.firstChild.append(a);h.append(s)}
  const tile=p=>{const t=el('button','tile',p.name),vs=order(p);t.append(...(p.kind==='project'?[el('div','s',vs.length+(vs.length===1?" video":" videos"))]:progress(vs)));t.onclick=()=>openShelf(p.name);return t};
  const pr=pls.filter(p=>p.kind==='project');if(pr.length&&mine()){const d=el('div','trio');d.append(...pr.map(tile));h.append(shelf('For your work',d))}
  const d=el('div','duo');d.append(...pls.filter(p=>p.kind!=='project').map(tile));const s=shelf('Learn a topic',d);h.append(s);
  const on=new Set(pls.filter(p=>p.kind==='topic').flatMap(p=>p.ids)),off=list.filter(v=>!on.has(v.id));
  if(off.length)h.append(shelf('Not sorted yet',...off.map(v=>row(v))));return h}
function opened(n){const w=el('div','view'),up=el('a','up','‹ Explainers');act(up,()=>{history.pushState(null,'',location.pathname+location.search);render();scrollTo(0,0)});w.append(up,el('h1','',n));
  if(n==='Catch up'){const g=list.filter(half).sort((a,b)=>+ls('at:'+b.id,0)-+ls('at:'+a.id,0)),f=list.filter(fresh).sort((a,b)=>b.born-a.born);
    if(g.length)w.append(shelf('Half watched',...g.map(v=>row(v))));if(f.length)w.append(shelf('Not watched, newest first',...f.map(v=>row(v))));return w}
  const vs=members(n),next=vs.findIndex(v=>!done(v));w.append(...progress(vs));
  vs.forEach((v,i)=>w.append(row(v,i+1,n,i===next?(i?'Next':'Start here'):'')));return w}
function found(q){const w=el('div','view'),words=q.split(/\s+/).filter(Boolean);
  const text=v=>[v.title,v.plain,v.id,v.paper&&v.paper.cite,...pls.filter(p=>p.ids.includes(v.id)).map(p=>p.name)].join(' ').toLowerCase();
  const hits=list.filter(v=>{const t=text(v);return words.every(x=>t.includes(x))});w.append(shelf(hits.length+(hits.length===1?' video':' videos'),...hits.map(v=>row(v))));return w}
function shelved(){const q=document.getElementById('q'),n=view(),t=q.value.trim().toLowerCase();q.placeholder='Search '+list.length+' videos';document.body.classList.toggle('in',!!n&&!t);
  grid.replaceChildren(t?found(t):n?opened(n):home())}
function render(){if(pls.some(p=>p.kind==='topic'))return shelved();
  const q=document.getElementById('q').value.toLowerCase(),by=Object.fromEntries(list.map(v=>[v.id,v]));
  const hit=v=>v.title.toLowerCase().includes(q)||v.id.includes(q),out=[];
  for(const p of pls){const cards=[];order(p).forEach(v=>{if(hit(v)){const c=card(v);c.dataset.pl=p.name;cards.push(c)}});
    const have=p.ids.filter(id=>by[id]).length;if(cards.length)out.push(section(p.name,have+' of '+p.ids.length+' ready',cards))}
  const shown=list.filter(hit).map(v=>card(v));if(shown.length)out.push(section(pls.length?'All videos':'',null,shown));
  grid.replaceChildren(...out);document.getElementById('count').textContent=list.length+' videos'}
// a playlist's rendered videos, newest paper first; a topic or project keeps its own order
function order(p){const by=Object.fromEntries(list.map(v=>[v.id,v]));return p.ids.map(id=>by[id]).filter(Boolean).sort((a,b)=>p.kind==="topic"||p.kind==="project"?0:b.born-a.born)}
function next(){if(!cur||!curPl)return null;const p=pls.find(p=>p.name===curPl);if(!p)return null;
  const o=order(p),i=o.findIndex(v=>v.id===cur.id);return i>=0&&o[i+1]||null}
function play(v,pl){cur=v;curPl=pl||null;markSeen(v);document.getElementById('ptitle').textContent=nameOf(v);lset('at:'+v.id,Date.now());
  document.getElementById('qual').style.display=v.small?'':'none';
  const pa=document.getElementById('paper');pa.style.display=v.paper&&v.paper.url?'':'none';
  if(v.paper&&v.paper.url){pa.href=v.paper.url;pa.title=v.paper.cite||''}
  load(pos(v.id));loadChapters(v);loadSources(v);player.classList.add('on');
  const u=location.pathname+location.search+'#v='+encodeURIComponent(v.id);   // the address bar holds this video's own link
  if(!history.state||!history.state.p)history.pushState({p:1},'',u);else history.replaceState(history.state,'',u)}
// speed and captions are remembered per device; the subtitles are fetched and handed over as a blob, so the video
// itself never needs to be requested with CORS
const ls=(k,d)=>{try{const v=localStorage.getItem(k);return v===null?d:v}catch(e){return d}},lset=(k,v)=>{try{localStorage.setItem(k,v)}catch(e){}};
const RATES=[1,1.25,1.5,1.75,2];let rate=+ls('speed',1)||1,cc=ls('cc','0')==='1',capUrl=null,capFor=null;
function showRate(){const b=document.getElementById('spd');b.textContent=rate+'×';b.classList.toggle('on',rate!==1);vid.defaultPlaybackRate=vid.playbackRate=rate}
document.getElementById('spd').onclick=()=>{rate=RATES[(RATES.indexOf(rate)+1)%RATES.length];lset('speed',rate);showRate()};
// on a phone held upright the captions go in the empty space under the picture, so they never cover it; fullscreen
// and wide screens keep them on the video
const capline=document.getElementById('capline'),below=matchMedia('(max-width:700px) and (orientation:portrait)');
const isFull=()=>!!(document.fullscreenElement||document.webkitFullscreenElement||vid.webkitDisplayingFullscreen);
function drawCue(){const t=vid.textTracks[0],c=t&&t.activeCues;capline.textContent=c&&c.length?[...c].map(x=>x.text).join('\n'):''}
function showCC(){const b=document.getElementById('cc'),under=cc&&below.matches&&!isFull();b.classList.toggle('on',cc);
  for(const t of vid.textTracks)t.mode=cc&&!under?'showing':'hidden';capline.style.display=under?'block':'none';
  document.getElementById('pbody').classList.toggle('under',under);drawCue()}
below.addEventListener('change',showCC);['fullscreenchange','webkitfullscreenchange'].forEach(e=>document.addEventListener(e,showCC));
['webkitbeginfullscreen','webkitendfullscreen'].forEach(e=>vid.addEventListener(e,()=>setTimeout(showCC,0)));
document.getElementById('cc').onclick=()=>{cc=!cc;lset('cc',cc?'1':'0');showCC()};
async function loadCaptions(v){vid.querySelectorAll('track').forEach(t=>t.remove());const b=document.getElementById('cc');
  b.style.display=v.vtt?'':'none';if(!v.vtt)return;
  if(capFor!==v.vtt){try{const r=await fetch(v.vtt);if(!r.ok)throw 0;if(capUrl)URL.revokeObjectURL(capUrl);
    capUrl=URL.createObjectURL(new Blob([await r.text()],{type:'text/vtt'}));capFor=v.vtt}catch(e){b.style.display='none';return}}
  if(cur!==v)return;const t=document.createElement('track');Object.assign(t,{kind:'subtitles',srclang:'en',label:'English',src:capUrl});
  vid.append(t);t.track.addEventListener('cuechange',drawCue);showCC();t.addEventListener('load',showCC)}
function load(t){loadNotes();vid.src=small&&cur.small?cur.small:cur.src;document.getElementById('qual').textContent=small?'SD':'HD';
  loadCaptions(cur);
  vid.addEventListener('loadedmetadata',()=>{showRate();if(t>5&&t<vid.duration-10)vid.currentTime=t;vid.play().catch(()=>{})},{once:true})}
// scenes as chapters: a picker that follows the playhead and jumps on a pick
const chap=document.getElementById('chap');let chaps=[];
async function loadChapters(v){chaps=[];chap.style.display='none';
  try{chaps=SITE?(v.chapters||[]):await (await fetch('/api/chapters?id='+encodeURIComponent(v.id))).json()}catch(e){}
  if(cur!==v||chaps.length<2)return;
  chap.replaceChildren(...chaps.map(([n,a],i)=>Object.assign(document.createElement('option'),{value:i,textContent:(i+1)+'. '+n+' · '+fmt(a)})));
  chap.style.display='';syncChap()}
function syncChap(){if(!chaps.length||document.activeElement===chap)return;let i=0;
  for(let k=0;k<chaps.length;k++)if(vid.currentTime+0.25>=chaps[k][1])i=k;if(chap.selectedIndex!==i)chap.selectedIndex=i}
chap.onchange=()=>{const c=chaps[+chap.value];if(c){vid.currentTime=c[1];vid.play().catch(()=>{})}chap.blur()};
vid.addEventListener('timeupdate',syncChap);vid.addEventListener('seeked',syncChap);
// where each claim comes from: the plan's cite lines, checked against the paper and timed by the captions
// (tools/sources.py). The button is lit while a cited block is being said; the panel follows the playhead.
const srcs=document.getElementById('srcs'),sbtn=document.getElementById('sbtn'),slist=document.getElementById('slist');let srcNow=-1;
// a page link opens that page: in the paper store holding the PDF (papers.json "store", the viewer's #/Key, which takes
// /p<page>/<quote> and highlights the quote; it needs access to that store), or on arXiv; a DOI only reaches a landing page
const pageUrl=(p,pg,q)=>{const u=p&&p.url||'';return p&&p.store?p.store+'/p'+pg+'/'+encodeURIComponent(q||''):/arxiv\.org\/abs\//.test(u)?u.replace('/abs/','/pdf/')+'#page='+pg:''};
function loadSources(v){srcNow=-1;const s=v.sources||[];sbtn.style.display=s.length?'':'none';sbtn.classList.remove('on');srcs.classList.remove('on');
  slist.replaceChildren(...s.map(b=>{const d=document.createElement('div');d.className='src';
    const ts=document.createElement('span');ts.className='ts';ts.textContent=fmt(b.t);ts.onclick=()=>{vid.currentTime=b.t};
    const sc=document.createElement('span');sc.className='sc';sc.textContent=b.scene;d.append(ts,sc);
    for(const [pg,text,kind] of b.cites){const w=document.createElement('div');w.className='w';
      const link=pg&&pageUrl(v.paper,pg,kind==='quote'?text:''),where=document.createElement(link?'a':'span');where.className='pg';
      where.textContent=kind==='computed'?'worked out: ':kind==='figure'?'read off a figure, p. '+pg+': ':'p. '+pg+' ';
      if(link)Object.assign(where,{href:link,target:'_blank',rel:'noopener',title:v.paper.store?'Opens the paper at this passage in the paper store (needs access to it)':'Opens the paper at this page'});
      const q=document.createElement('span');q.textContent=kind==='quote'?'“'+text+'”':text;w.append(where,q);d.append(w)}
    return d}))}
function syncSrc(){const s=cur&&cur.sources;if(!s||!s.length)return;const t=vid.currentTime,i=s.findIndex(b=>t>=b.t&&t<b.e);
  sbtn.classList.toggle('on',i>=0);if(i===srcNow)return;srcNow=i;[...slist.children].forEach((d,k)=>d.classList.toggle('now',k===i));
  if(i>=0&&srcs.classList.contains('on')){const d=slist.children[i];requestAnimationFrame(()=>slist.scrollTo({top:d.offsetTop-slist.offsetTop-8,behavior:'smooth'}))}}
sbtn.onclick=()=>{srcs.classList.toggle('on');srcNow=-2;syncSrc()};document.getElementById('sclose').onclick=()=>srcs.classList.remove('on');
vid.addEventListener('timeupdate',syncSrc);vid.addEventListener('seeked',syncSrc);
const notesEl=document.getElementById('notes'),nform=document.getElementById('nform'),ntext=document.getElementById('ntext');
let noteT=0,notes=[],showDone=false;
// Open notes are the to-do list. Resolved ones stay in feedback.json as the record of what each led to, folded
// away below them; one made on an earlier cut may point at a moment that has since moved.
function noteRow(n){const d=document.createElement('div');d.className='note'+(n.status==='open'?'':' done');
  d.innerHTML='<span class="ts"></span><div class="tx"></div><button class="x" title="Delete">&times;</button>';
  const ts=d.querySelector('.ts');ts.textContent=fmt(n.t);ts.onclick=()=>{vid.currentTime=n.t;vid.pause()};
  const tx=d.querySelector('.tx');tx.textContent=n.text;
  if(n.by){const b=document.createElement('div');b.className='sc';b.textContent='@'+n.by;tx.prepend(b)}
  if(SITE&&!n.mine)d.querySelector('.x').remove();   // on the site, only your own comments can be deleted
  if(n.scene){const s=document.createElement('div');s.className='sc';s.textContent=n.scene+' @ '+n.scene_t+' s'+
    (n.status!=='open'&&n.render&&cur.mtime&&Math.abs(n.render-cur.mtime)>2?' · earlier cut':'');tx.append(s)}
  if(n.resolution){const r=document.createElement('div');r.className='rs';const k=document.createElement('span');k.className='k';
    k.textContent=(n.kind||'done')+': ';r.append(k,n.resolution);tx.append(r)}
  if(d.querySelector('.x'))d.querySelector('.x').onclick=async()=>{if(!confirm('Delete this note?'))return;
    if(SITE){await SITE.delNote(cur.id,n);return loadNotes()}
    await fetch('/api/notes/delete',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:cur.id,nid:n.nid})});loadNotes()};
  return d}
async function loadNotes(){if(!cur)return;try{notes=SITE?await SITE.notes(cur.id):await (await fetch('/api/notes?id='+encodeURIComponent(cur.id))).json()}catch(e){notes=[]}
  const by=(a,b)=>a.t-b.t,open=notes.filter(n=>n.status==='open').sort(by),done=notes.filter(n=>n.status!=='open').sort(by);
  const rows=open.map(noteRow);
  if(!open.length)rows.push(Object.assign(document.createElement('div'),{className:'sc',textContent:'No open notes.',style:'padding:8px'}));
  if(done.length){const b=document.createElement('button');b.id='rtog';b.textContent=(showDone?'▾':'▸')+' Resolved ('+done.length+')';
    b.onclick=()=>{showDone=!showDone;loadNotes()};rows.push(b);if(showDone)rows.push(...done.map(noteRow))}
  document.getElementById('nlist').replaceChildren(...rows);
  document.getElementById('ntog').textContent='Notes'+(open.length?' ('+open.length+')':'')}
function startNote(){if(!cur)return;vid.pause();noteT=vid.currentTime;notesEl.classList.add('on');nform.classList.add('on');
  document.getElementById('nat').textContent='at '+fmt(noteT);ntext.value='';ntext.focus()}
async function saveNote(){const text=ntext.value.trim();if(!text||!cur)return;
  if(SITE){if(!await SITE.addNote(cur.id,noteT,text))return}else
  await fetch('/api/notes',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:cur.id,t:noteT,text})});
  nform.classList.remove('on');loadNotes()}
document.getElementById('nbtn').onclick=startNote;document.getElementById('nadd').onclick=startNote;
document.getElementById('ntog').onclick=()=>notesEl.classList.toggle('on');
document.getElementById('nclose').onclick=()=>notesEl.classList.remove('on');
document.getElementById('nsave').onclick=saveNote;
document.getElementById('ncancel').onclick=()=>nform.classList.remove('on');
ntext.onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();saveNote()}if(e.key==='Escape')nform.classList.remove('on');e.stopPropagation()};
document.addEventListener('keydown',e=>{const a=document.activeElement;
  if(cur&&e.key==='n'&&a!==ntext&&a!==document.getElementById('q')){e.preventDefault();startNote()}
  if(cur&&e.key==='c'&&a!==ntext&&a!==document.getElementById('q')&&vid.textTracks.length){cc=!cc;lset('cc',cc?'1':'0');showCC()}});
function close(){nform.classList.remove('on');if(cur)save(cur.id,vid.currentTime);vid.pause();vid.removeAttribute('src');vid.load();player.classList.remove('on');cur=null;render()}
document.getElementById('qual').onclick=()=>{small=!small;load(vid.currentTime)};
document.getElementById('back').onclick=()=>history.back();
// Share: the phone's share sheet where there is one, else the link is copied (#v=id opens this video, see refresh)
document.getElementById('share').onclick=async()=>{if(!cur)return;const b=document.getElementById('share');
  const url=location.origin+location.pathname+'#v='+encodeURIComponent(cur.id);
  if(navigator.share){try{await navigator.share({title:nameOf(cur),url})}catch(e){}return}
  try{await navigator.clipboard.writeText(url);b.textContent='Link copied'}catch(e){prompt('Copy this link:',url);return}
  setTimeout(()=>{b.textContent='Share'},2000)};
window.onpopstate=()=>{if(cur)close();else render()};
vid.ontimeupdate=()=>{if(cur&&Math.floor(vid.currentTime)%5===0)save(cur.id,vid.currentTime)};
vid.onended=()=>{if(!cur)return;save(cur.id,0);lset('done:'+cur.id,'1');const n=next();if(n)play(n,curPl)};
document.getElementById('q').oninput=render;
async function refresh(){try{const [n,p]=SITE?await SITE.videos():await Promise.all([fetch('/api/videos').then(r=>r.json()),fetch('/api/playlists').then(r=>r.json())]);
  if(JSON.stringify([n,p])!==JSON.stringify([list,pls])){list=n;pls=p;if(!cur)render()}}catch(e){}
  if(location.hash==='#mine'){lset('mine','1');history.replaceState(null,'',location.pathname+location.search);render()}
  const m=location.hash.match(/^#v=([^&]+)(?:&t=(\d+))?/);   // a shared link (#v=id) or a reel's Full button (#v=id&t=s)
  if(m&&!(cur&&cur.id===decodeURIComponent(m[1]))){const v=list.find(x=>x.id===decodeURIComponent(m[1]));history.replaceState(null,'',location.pathname+location.search);
    if(v){if(m[2]!==undefined)save(v.id,+m[2]);play(v)}}}
refresh();setInterval(()=>{refresh();if(cur&&!document.hidden&&document.activeElement!==ntext)loadNotes()},20000);window.addEventListener('hashchange',refresh);   // notes others leave appear within 20 s
</script></body></html>"""


def lan_ip():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.168.0.1", 9))                       # no packet is sent; this just picks the LAN route
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


if __name__ == "__main__":
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    threading.Thread(target=lambda: reels.warm(FFMPEG, RENDER, reels.index(scan(), RENDER)), daemon=True).start()
    print(f"{len(scan())} videos; open http://{lan_ip()}:{PORT} on any device on this network", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        sys.exit(0)
