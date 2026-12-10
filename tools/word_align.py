"""Word start times by forced alignment: the known script is aligned to the narration audio with a wav2vec2
letter model (torchaudio), the method WhisperX uses for English. On laser_rt, at 197 words after a pause, half the
starts fell within 23 ms of the audible start, against 45 ms for Whisper's word timestamps (worst 141 against 450).

tools/voice_prepass.py calls retime() on each line it voices, after voices.py has timed the line with Whisper (whose
transcript the misread-word check needs). It lives here and not in voices.py because voices.py is part of every
scene's fingerprint. WORD_TIMES=whisper, or a machine without torchaudio (a Mac), keeps Whisper's times; so does a
line voiced inside a scene (a computed text), which never passes through the pre-pass.
"""
import json
import os
import re
from pathlib import Path

import numpy as np

_ALIGN = None
CHUNK = 30 * 16000   # samples per pass: the model's attention grows with the square of the length, and a scene
                     # spoken as one 3 min block took over 6 GB in one pass


def forced_starts(audio_path, toks):
    """({text offset: start in s}, duration) for toks = [(text offset, word)]. A word with no letter in it
    ('2019') gets no time. Raises where torchaudio is missing or the alignment fails."""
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
        emission = torch.cat([torch.log_softmax(model(wave[i:i + CHUNK].unsqueeze(0))[0], dim=-1)
                              for i in range(0, len(wave), CHUNK) if len(wave) - i >= 400], dim=1)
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


def retime(audio_path, text, resolution):
    """Rewrite <audio>.words.json (voices._word_boundaries' format, `resolution` ticks per second) with aligned
    starts; words the alignment did not time are interpolated by character offset. Returns the new list, or None
    (file untouched) where alignment is switched off or unavailable."""
    if os.environ.get("WORD_TIMES", "align") != "align":
        return None
    toks = [(m.start(), m.group()) for m in re.finditer(r"\S+", text)]
    try:
        found, duration = forced_starts(audio_path, toks)
    except Exception as e:
        print(f"  [words] forced alignment unavailable ({type(e).__name__}: {e}); keeping Whisper's word times", flush=True)
        return None
    anchors = {0: 0.0, **found, len(text): duration}
    xs = np.array(sorted(anchors))
    ys = np.maximum.accumulate(np.array([anchors[x] for x in xs]))
    out = [{"audio_offset": int(float(np.interp(off, xs, ys)) * resolution), "text_offset": off,
            "word_length": len(t), "text": t, "boundary_type": "Word"} for off, t in toks]
    out.append({"audio_offset": int(duration * resolution), "text_offset": len(text),
                "word_length": 0, "text": "", "boundary_type": "Word"})
    Path(audio_path).with_suffix(".words.json").write_text(json.dumps(out))
    return out
