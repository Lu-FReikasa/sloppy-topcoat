"""The resident process of one extra voice engine (D127): JSON lines on stdin and stdout, no port.

Started by the node as ``python -I worker.py <engine> <model dir> <threads>``. It loads the model,
says ``{"ready": true}`` and answers each ``{"id", "text", "speaker", "language", "speed"}`` with
``{"id", "wav"}`` (base64, 16-bit mono) or ``{"id", "error"}``. It ends when stdin closes.
"""

import base64
import io
import json
import os
import re
import sys
import wave

# Pokka misses the end of about half of the short sentences and says them again and again, whatever
# the seed or the temperature (measured 2026-12-22 on 28 answers of 3 to 139 characters; none above
# 43 characters did). Between two sayings lie more than 1.1 s of silence, inside a sentence at most
# 0.8 s; a whole saying takes at least 0.047 s per character, a part up to a comma 0.033 s.
FRAME = 0.02  # seconds of one loudness value
LOUD = 0.01  # rms of speech; the silence between is near 0
LONG_PAUSE = 1.0
SECONDS_PER_CHAR = 0.04
SHORT_TEXT = 90  # characters: longer sentences are left as they are
KEPT_PAUSE = 0.35
TAIL = 0.1
SENTENCE_PAUSE = 0.22
_SENTENCE_END = re.compile(
    r"(?<=[^\W\d_]{2}[.!?])(?<!\bDr\.)(?<!\bNr\.)(?<!\bSt\.)(?<!\bca\.)(?<!\bMr\.)(?<!\bMrs\.)"
    r"(?<!\bHr\.)(?<!\bFr\.)(?<![Ss]tr\.)(?<!\bProf\.)(?<!\bbzw\.)(?<!\binkl\.)\s+(?=[A-ZÄÖÜ\d])"
)


def sentences(text):
    """The sentences of a text; "z. B. Backups", "Dr. Muster" and "18. Dezember" stay whole."""
    return [s for s in _SENTENCE_END.split(text) if s.strip()]


def one_saying(loudness, chars):
    """The stretches (start, end in frames) of the first whole saying of a text of ``chars``
    characters. A long pause inside it (after "Hallo,") splits it into several."""
    runs, start, last = [], None, 0
    for i, value in enumerate(loudness):
        if value <= LOUD:
            continue
        if start is None:
            start = i
        elif (i - last) * FRAME >= LONG_PAUSE:
            runs.append((start, last + 1))
            if sum(b - a for a, b in runs) * FRAME >= chars * SECONDS_PER_CHAR:
                return runs
            start = i
        last = i
    return runs if start is None else [*runs, (start, last + 1)]


def without_repeats(samples, rate, text):
    import numpy as np

    flat = np.asarray(samples, dtype=np.float32).reshape(-1)
    if len(text) > SHORT_TEXT:
        return flat
    size = int(rate * FRAME)
    frames = flat[: len(flat) // size * size].reshape(-1, size)
    runs = one_saying(np.sqrt((frames**2).mean(axis=1)).tolist(), len(text))
    if not runs:
        return flat
    parts = []
    for start, end in runs:
        if parts:
            parts.append(np.zeros(int(rate * KEPT_PAUSE), dtype=np.float32))
        parts.append(flat[start * size : end * size + int(rate * TAIL)])
    return np.concatenate(parts)


def load_pokka(model_dir, threads):
    os.environ["RAYON_NUM_THREADS"] = str(threads)
    import numpy as np
    from pokka import PokkaTTS

    tts = PokkaTTS.from_pretrained(model_dir, variant="pokka")

    def speak(text, speaker, language, _speed):
        said = []
        for sentence in sentences(text):
            samples, _info = tts.generate(sentence, lang=language, voice=speaker, temp=0.25)
            if said:
                said.append(np.zeros(int(24000 * SENTENCE_PAUSE), dtype=np.float32))
            said.append(without_repeats(samples, 24000, sentence))
        return np.concatenate(said), 24000

    return speak


def load_tinyvoca(model_dir, threads):
    import torch

    torch.set_num_threads(threads)
    sys.path[:0] = [model_dir, os.path.join(model_dir, "src")]
    from kartoffel_tinyvoca_v6 import KartoffelTinyVocaV6

    tts = KartoffelTinyVocaV6.from_pretrained(model_dir, device="cpu")
    pace = {"speed": 1.0}

    def shorten(_module, _inputs, out):
        # the model predicts log(1 + frames) for each sound: fewer frames = faster, same pitch
        if pace["speed"] == 1.0:
            return out
        out = out.clone()
        frames = torch.expm1(out[..., 0].clamp(0.0, 5.5)) / pace["speed"]
        out[..., 0] = torch.log1p(frames)
        return out

    tts.dur_head.register_forward_hook(shorten)

    def speak(text, speaker, _language, speed):
        pace["speed"] = speed
        return tts.synthesize(text, voice=speaker, emotion="neutral"), tts.sample_rate

    return speak


ENGINES = {"pokka": load_pokka, "tinyvoca": load_tinyvoca}


def wav_of(samples, rate):
    import numpy as np

    flat = np.asarray(samples, dtype=np.float32).reshape(-1)
    pcm = (np.clip(flat, -1.0, 1.0) * 32767.0).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(rate))
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


def main():
    engine, model_dir, threads = sys.argv[1], sys.argv[2], int(sys.argv[3])
    # the protocol keeps the real stdout; whatever a library prints goes to stderr
    out = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)
    lines = io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8")

    def say(message):
        out.write(json.dumps(message) + "\n")
        out.flush()

    speak = ENGINES[engine](model_dir, threads)
    say({"ready": True})
    for line in lines:
        ask = json.loads(line)
        try:
            samples, rate = speak(
                ask["text"], ask["speaker"], ask["language"], ask.get("speed") or 1.0
            )
            wav = base64.b64encode(wav_of(samples, rate)).decode("ascii")
            say({"id": ask["id"], "wav": wav})
        except Exception as err:  # one bad text must not end the voice
            say({"id": ask["id"], "error": f"{type(err).__name__}: {err}"[:300]})


if __name__ == "__main__":
    main()
