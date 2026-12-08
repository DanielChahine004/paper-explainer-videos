"""Speech services for manim-voiceover.

TTS=kokoro (default since 2026-10-25): Kokoro-82M, voice af_heart (TTS_VOICE picks another preset, e.g.
    af_alloy, bf_emma); ~60x faster than real time. Runs in its own env (see KokoroService).
TTS=chatterbox: Resemble AI's Chatterbox on the GPU, the narrator of every video before metamono (their render.sh
    pin it).
    Each sentence is synthesised separately, transcribed back with Whisper and
    re-synthesised with another seed if the words do not match, so a mumbled or
    truncated take never reaches the video. TTS_VOICE=/path/to/clip.wav clones that
    voice (10-20 s of clean speech); unset uses Chatterbox's built-in voice.
TTS=chatterbox-turbo: Chatterbox Turbo (350M), ~2x faster than Chatterbox, same check.
TTS=espeak: robotic, needs only espeak-ng; good for checking timing.

Every service also returns word timings, so scenes can sync to <bookmark mark='x'/> tags placed
in the narration text (see DESIGN.md). Bookmarks are stripped before synthesis and before the
cache lookup, so adding or moving one never regenerates the audio.
"""
import difflib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np
from manim_voiceover.helper import remove_bookmarks
from manim_voiceover.services.base import SpeechService
from manim_voiceover.tracker import AUDIO_OFFSET_RESOLUTION

_ASR = None


def _asr():
    """Whisper on the CPU for word timings, so cached-audio renders never touch the GPU."""
    global _ASR
    if _ASR is None:
        from faster_whisper import WhisperModel

        _ASR = WhisperModel("small.en", device="cpu", compute_type="int8")
    return _ASR


_ALIGN = None


def _forced_starts(audio_path, toks):
    """Forced alignment of the known script to the audio, the method WhisperX uses for English: a wav2vec2
    letter model scores every 20 ms of audio, and the one path through the script's letters that fits best
    gives each word's first frame. Returns ({text offset: start in s}, duration). A word with no letter in
    it ('2019') gets no time here and is interpolated by the caller. Needs torchaudio; raises without it."""
    global _ALIGN
    import torch
    import torchaudio
    from faster_whisper import decode_audio

    if _ALIGN is None:
        bundle = torchaudio.pipelines.WAV2VEC2_ASR_BASE_960H
        _ALIGN = (bundle.get_model().eval(), {c: i for i, c in enumerate(bundle.get_labels())})
    model, index = _ALIGN
    wave = torch.from_numpy(decode_audio(str(audio_path), sampling_rate=16000))
    duration = len(wave) / 16000
    with torch.inference_mode():
        emission = torch.log_softmax(model(wave.unsqueeze(0))[0], dim=-1)
    ids, first = [], {}                      # letter ids of the whole script; text offset -> index of its first letter
    for off, t in toks:
        letters = [index[c] for c in t.upper() if c in index and c not in "-|"]
        if not letters:
            continue
        if ids:
            ids.append(index["|"])
        first[off] = len(ids)
        ids += letters
    if not ids:
        return {}, duration
    path, _ = torchaudio.functional.forced_align(emission, torch.tensor([ids]), blank=index["-"])
    path = path[0].tolist()                  # per frame: the letter id sounding, or blank
    step = duration / len(path)
    starts, prev = [], index["-"]            # first frame of each letter of `ids`, in order (a doubled
    for frame, tok in enumerate(path):       # letter is always split by a blank frame)
        if tok != index["-"] and tok != prev:
            starts.append(frame * step)
        prev = tok
    if len(starts) != len(ids):
        raise RuntimeError(f"forced alignment found {len(starts)} of {len(ids)} letters")
    return {off: starts[i] for off, i in first.items()}, duration


def _whisper_starts(audio_path, toks):
    """Whisper's word timestamps matched to the script word by word: ({text offset: start in s}, duration)."""
    segs, info = _asr().transcribe(str(audio_path), language="en", word_timestamps=True, beam_size=5)
    heard = [(w.word, w.start) for s in segs for w in s.words]
    norm = lambda w: re.sub(r"[^a-z0-9]", "", w.lower())
    sm = difflib.SequenceMatcher(None, [norm(t) for _, t in toks], [norm(w) for w, _ in heard], autojunk=False)
    found = {}
    for blk in sm.get_matching_blocks():
        for k in range(blk.size):
            found[toks[blk.a + k][0]] = heard[blk.b + k][1]
    return found, info.duration


def _word_boundaries(audio_path, text):
    """Start time of every word of `text` in the audio, cached beside the audio as <name>.words.json.
    WORD_TIMES=align (default): forced alignment of the script to the audio (about half the timing error of
    Whisper's word timestamps on laser_rt, measured at words after a pause); falls back to Whisper where
    torchaudio is missing (a Mac) or the alignment fails. WORD_TIMES=whisper: Whisper's word timestamps.
    Words neither method timed ('4mm' for 'four millimetres') are interpolated by character offset."""
    side = Path(audio_path).with_suffix(".words.json")
    if side.exists():
        return json.loads(side.read_text())
    toks = [(m.start(), m.group()) for m in re.finditer(r"\S+", text)]
    found = None
    if os.environ.get("WORD_TIMES", "align") == "align":
        try:
            found, duration = _forced_starts(audio_path, toks)
        except Exception as e:
            print(f"[words] forced alignment unavailable ({type(e).__name__}: {e}); using Whisper's word times", flush=True)
    if found is None:
        found, duration = _whisper_starts(audio_path, toks)
    info = type("Info", (), {"duration": duration})
    anchors = {0: 0.0, **found}
    anchors[len(text)] = info.duration
    xs = np.array(sorted(anchors))
    ys = np.maximum.accumulate(np.array([anchors[x] for x in xs]))
    out = [{"audio_offset": int(float(np.interp(off, xs, ys)) * AUDIO_OFFSET_RESOLUTION), "text_offset": off,
            "word_length": len(t), "text": t, "boundary_type": "Word"} for off, t in toks]
    out.append({"audio_offset": int(info.duration * AUDIO_OFFSET_RESOLUTION), "text_offset": len(text),
                "word_length": 0, "text": "", "boundary_type": "Word"})
    side.write_text(json.dumps(out))
    return out


def _to_mp3(wav, mp3):
    # trim trailing silence (not leading: a soft first word can sit under any threshold) and
    # normalise loudness so every line sits at the same level
    af = ("areverse,silenceremove=start_periods=1:start_threshold=-55dB:start_silence=0.08,areverse,"
          "loudnorm=I=-16:TP=-1.5:LRA=7")
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(wav), "-af", af, "-ar", "48000",
                    "-b:a", "192k", str(mp3)], check=True)
    Path(wav).unlink()


class _FileService(SpeechService):
    name = "base"

    def synth_wav(self, text, wav_path):
        raise NotImplementedError

    def cache_key(self, spoken):
        """What a cached line is looked up by (voice_prepass.py uses this too)."""
        return {"input_text": spoken, "service": self.name, "voice": getattr(self, "voice", "")}

    def generate_from_text(self, text, cache_dir=None, path=None, **kwargs):
        cache_dir = cache_dir or self.cache_dir
        spoken = " ".join(remove_bookmarks(text).split())
        input_data = self.cache_key(spoken)
        cached = self.get_cached_result(input_data, cache_dir)
        if cached is not None:
            audio = cached["original_audio"]
        else:
            audio = path or self.get_audio_basename(input_data) + ".mp3"
            wav = Path(cache_dir) / (Path(audio).stem + ".wav")
            self.synth_wav(spoken, wav)
            _to_mp3(wav, Path(cache_dir) / audio)
        # the tracker locates bookmarks in input_text, so it keeps them; offsets refer to `spoken`
        return {"input_text": text, "input_data": input_data, "original_audio": audio,
                "word_boundaries": _word_boundaries(Path(cache_dir) / audio, spoken)}


class EspeakService(_FileService):
    name = "espeak"

    def __init__(self, voice="en-us", speed=165, **kwargs):
        self.voice, self.speed = voice, speed
        super().__init__(**kwargs)

    def synth_wav(self, text, wav_path):
        subprocess.run(["espeak-ng", "-v", self.voice, "-s", str(self.speed), "-w", str(wav_path), text], check=True)


_LONE_A = re.compile(r"(?<![\w'’\-\[])A(?![\w'’\-\]])")


def letters_for_kokoro(text):
    """Pin each lone capital A that is a letter to its name, /eɪ/ ("ay"). Kokoro's phonemiser reads a lone A before a
    lowercase word as the article, a quick "uh" that runs into the word before (c12_pet_dose's "a P M M A block" was
    heard as "P M Emma"; "site A", "t A", "A major" likewise). A sentence's first word is left alone: there "A" is
    the article ("A beam enters", "A G A N"). Only the text sent to the voice changes, never the script."""
    def pin(m):
        before = text[:m.start()].rstrip()
        return "A" if not before or before[-1] in ".?!:" else "[A](/ˈA/)"
    return _LONE_A.sub(pin, text)


class KokoroService(_FileService):
    """Kokoro-82M, run in its own env (KOKORO_ENV, default ~/kokoro_env: Python 3.12 with kokoro, misaki[en] and
    espeakng_loader; without espeak, out-of-dictionary words come out garbled) by tools/kokoro_synth.py."""
    name = "kokoro"

    def __init__(self, voice="af_heart", speed=1.0, **kwargs):
        self.voice, self.speed = voice, speed
        super().__init__(**kwargs)

    _proc = {}   # one kokoro_synth.py process per (voice, speed), kept alive so the model loads once

    def cache_key(self, spoken):
        # a line the letter pinning changes is keyed by what is said, so audio voiced before the pinning is redone
        key = super().cache_key(spoken)
        said = letters_for_kokoro(spoken)
        return {**key, "said": said} if said != spoken else key

    @staticmethod
    def _log():
        return Path.cwd() / "kokoro.log"   # kokoro_synth.py's stderr, quoted when it dies

    def synth_wav(self, text, wav_path):
        key = (self.voice, self.speed)
        p = KokoroService._proc.get(key)
        if p is None or p.poll() is not None:
            env_dir = Path(os.environ.get("KOKORO_ENV", Path.home() / "kokoro_env"))
            pixi = shutil.which("pixi") or str(Path.home() / ".pixi" / "bin" / "pixi")
            env = {k: v for k, v in os.environ.items() if not k.startswith(("PIXI_", "CONDA_"))}
            p = subprocess.Popen([pixi, "run", "--manifest-path", str(env_dir / "pixi.toml"), "python",
                                  str(Path(__file__).resolve().parent / "tools" / "kokoro_synth.py"), self.voice,
                                  str(self.speed)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=open(KokoroService._log(), "a"), text=True, encoding="utf-8", env=env)
            KokoroService._proc[key] = p
        out = str(Path(wav_path).resolve())
        p.stdin.write(f"{' '.join(letters_for_kokoro(text).split())}\t{out}\n")
        p.stdin.flush()
        while True:
            line = p.stdout.readline()
            if not line:
                tail = "".join(KokoroService._log().read_text(errors="replace").splitlines(True)[-15:])
                raise RuntimeError(f"kokoro_synth.py exited; the end of {KokoroService._log()}:\n{tail}")
            if line.strip() == out:
                return


def _letters(s):
    """Script or transcript reduced to bare letters, normalised the same way on both sides so that
    Whisper's '8x8', '1,600', '6mm', 'idealized', 'photo peak' and 'L' match the script's
    'eight by eight', 'sixteen hundred', 'six millimetre', 'idealised', 'photopeak' and 'ell'."""
    from num2words import num2words

    s = s.lower().replace("%", " percent").replace(",", "")
    s = re.sub(r"(\d)\s*x\s*(?=\d)", r"\1 by ", s)
    s = re.sub(r"(\d)\s*mm\b", r"\1 millimetre", s)
    s = re.sub(r"\d+(?:\.\d+)?", lambda m: " " + num2words(float(m.group()) if "." in m.group() else int(m.group())) + " ", s)
    s = s.replace(",", "")  # num2words writes 'one thousand, six hundred'
    s = re.sub(r"\bone thousand (\w+) hundred\b", r"\1teen hundred", s)  # 1,600 -> sixteen hundred
    s = re.sub(r"\bell\b", "l", s)
    s = re.sub(r"is(e|ed|es|ing|ation)\b", r"iz\1", s).replace("metre", "meter")
    return re.sub(r"[^a-z]", "", s)


def _match(script, heard):
    return difflib.SequenceMatcher(None, _letters(script), _letters(heard), autojunk=False).ratio()


def _sentences(text):
    return [s.strip() for s in re.split(r"(?<=[.?!:])\s+", text) if s.strip()]


class ChatterboxService(_FileService):
    name = "chatterbox"
    _model = None
    _asr = None

    def __init__(self, voice="", exaggeration=0.45, cfg_weight=0.5, min_match=0.95, tries=5, **kwargs):
        self.voice, self.exaggeration, self.cfg_weight = voice, exaggeration, cfg_weight
        self.min_match, self.tries = min_match, tries
        super().__init__(**kwargs)

    @classmethod
    def _load(cls):
        if cls._model is None:
            from faster_whisper import WhisperModel

            cls._model = cls._model_class().from_pretrained(device="cuda")
            cls._asr = WhisperModel("small.en", device="cuda", compute_type="float16")
        return cls._model, cls._asr

    @staticmethod
    def _model_class():
        from chatterbox.tts import ChatterboxTTS
        return ChatterboxTTS

    def _generate(self, model, sent):
        return model.generate(sent, audio_prompt_path=self.voice or None, exaggeration=self.exaggeration,
                              cfg_weight=self.cfg_weight)

    def _match(self, wav, sr, text):
        import numpy as np
        import torchaudio.functional as AF

        audio = AF.resample(wav, sr, 16000).squeeze(0).cpu().numpy().astype(np.float32)
        segs, _ = self._asr.transcribe(audio, language="en", beam_size=5)
        return _match(text, " ".join(s.text for s in segs))

    def synth_wav(self, text, wav_path):
        import torch
        import torchaudio

        model, _ = self._load()
        gap = torch.zeros(1, int(0.28 * model.sr))
        parts = []
        for k, sent in enumerate(_sentences(text)):
            best, best_score = None, -1.0
            for attempt in range(self.tries):
                torch.manual_seed(1000 * k + attempt + len(sent))
                wav = self._generate(model, sent)
                score = self._match(wav, model.sr, sent)
                if score > best_score:
                    best, best_score = wav, score
                if score >= self.min_match:
                    break
            if best_score < self.min_match:
                print(f"[tts] best take only {best_score:.2f} for: {sent!r}")
            parts += [best.cpu(), gap]
        torchaudio.save(str(wav_path), torch.cat(parts[:-1], dim=1), model.sr)


class ChatterboxTurboService(ChatterboxService):
    """Chatterbox Turbo (350M, same package): same Whisper check; no exaggeration or CFG settings."""
    name = "chatterbox-turbo"
    _model = None
    _asr = None

    @staticmethod
    def _model_class():
        from chatterbox.tts_turbo import ChatterboxTurboTTS
        return ChatterboxTurboTTS

    def _generate(self, model, sent):
        return model.generate(sent, audio_prompt_path=self.voice or None)


def make_service(**kw):
    choice = os.environ.get("TTS", "kokoro")
    voice = os.environ.get("TTS_VOICE", "")
    if choice == "chatterbox":
        return ChatterboxService(voice=voice, **kw)
    if choice == "chatterbox-turbo":
        return ChatterboxTurboService(voice=voice, **kw)
    if choice == "kokoro":
        return KokoroService(voice=voice or "af_heart", **kw)
    return EspeakService(**kw)
