"""The resident process of one extra voice engine (D127): JSON lines on stdin and stdout, no port.

Started by the node as ``python -I worker.py <engine> <model dir> <threads>``. It loads the model,
says ``{"ready": true}`` and answers each ``{"id", "text", "speaker", "language", "speed"}`` with
``{"id", "wav"}`` (base64, 16-bit mono) or ``{"id", "error"}``. It ends when stdin closes.
"""

import base64
import io
import json
import os
import sys
import wave


def load_pokka(model_dir, threads):
    os.environ["RAYON_NUM_THREADS"] = str(threads)
    from pokka import PokkaTTS

    tts = PokkaTTS.from_pretrained(model_dir, variant="pokka")

    def speak(text, speaker, language, _speed):
        samples, _info = tts.generate(text, lang=language, voice=speaker, temp=0.25)
        return samples, 24000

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
