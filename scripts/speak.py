"""Speaks words into a WAV file (16 bits, one channel, 24 kHz) with a voice of Kokoro-82M, an open speech model, through
sherpa-onnx, which the scribe has for its wake word. Nothing is played aloud, and nothing leaves this computer.
scripts/make_clips.sh runs this to build the clips in server/:

    python scripts/speak.py VOICE SPEED OUT.wav PAUSE WORDS [PAUSE WORDS ...] PAUSE

SPEED is 1 for the voice as it comes, and less for slower. A PAUSE is seconds of silence, before the words that follow
it or at the end. The voices come at different volumes, so each clip is brought to the same one (LOUDEST). The model
adds a little noise of its own to every sentence, so the same words never give the same bytes twice. It is a one-time
download: scripts/get_models.sh voices.
"""
import array
import os
import sys
import wave

MODEL = os.path.expanduser("~/.cache/s2t/models/tts/kokoro-multi-lang-v1_0")
VOICES = {"heart": 3, "bella": 2, "puck": 18}  # their numbers in that model, which calls them af_heart, af_bella, am_puck
LOUDEST = 0.7  # of full scale: the loudest moment of a clip


def speaker():
    """Kokoro, on the CPU."""
    import sherpa_onnx
    path = {key: os.path.join(MODEL, name) for key, name in (
        ("model", "model.onnx"), ("voices", "voices.bin"), ("tokens", "tokens.txt"), ("lexicon", "lexicon-us-en.txt"),
        ("data_dir", "espeak-ng-data"), ("dict_dir", "dict"))}
    if not os.path.isfile(path["model"]):
        raise SystemExit(f"speak: there is no voice model in {MODEL}; run once: scripts/get_models.sh voices")
    kokoro = sherpa_onnx.OfflineTtsKokoroModelConfig(**path, lang="en-us")
    model = sherpa_onnx.OfflineTtsModelConfig(kokoro=kokoro, num_threads=4, provider="cpu")
    return sherpa_onnx.OfflineTts(sherpa_onnx.OfflineTtsConfig(model=model, max_num_sentences=1))


def main(argv):
    if len(argv) < 6 or len(argv) % 2 or argv[0] not in VOICES:
        raise SystemExit(f"usage: speak.py {'|'.join(VOICES)} SPEED OUT.wav PAUSE WORDS [PAUSE WORDS ...] PAUSE")
    voice, speed, out, *rest = argv
    tts = speaker()
    parts = [(float(pause), tts.generate(words, sid=VOICES[voice], speed=float(speed)).samples if words else [])
             for pause, words in zip(rest[::2], rest[1::2] + [""])]
    louder = LOUDEST * 32767 / max(abs(s) for _, said in parts for s in said)
    clip = array.array("h")
    for pause, said in parts:
        clip.frombytes(bytes(2 * int(pause * tts.sample_rate)))  # silence
        clip.extend(int(s * louder) for s in said)
    if sys.byteorder == "big":
        clip.byteswap()  # a WAV file holds its samples lowest byte first
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(tts.sample_rate)
        w.writeframes(clip.tobytes())


if __name__ == "__main__":
    main(sys.argv[1:])
