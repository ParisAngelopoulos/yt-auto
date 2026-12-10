"""Gratis stem van hoge kwaliteit die op je eigen computer draait.

Kokoro is een klein, nieuw stemmodel (82 miljoen parameters) dat veel
natuurlijker klinkt dan Piper, en net zo goed zonder sleutel, tegoed of
internet werkt. Model en stemmen staan onder de Apache-2.0-licentie: je mag
er dus geld mee verdienen op YouTube.

Het model wordt één keer opgehaald (rond de 350 MB) en staat daarna in
`assets/voices/`. Inspreken gaat op een gewone processor ongeveer vijf keer
sneller dan afspelen: de stem van een video van tien minuten kost een paar
minuten.

De stem kies je met `tts.kokoro_voice` in channel.yaml. De eerste letter is
de uitspraak (a = Amerikaans, b = Brits), de tweede man of vrouw.
"""

from __future__ import annotations

import wave
from pathlib import Path

from ..config import Config
from . import piper
from .piper import VOICES_DIR, _download

MODEL_FILE = VOICES_DIR / "kokoro-v1.0.onnx"
VOICES_FILE = VOICES_DIR / "kokoro-voices-v1.0.bin"

RELEASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
DOWNLOADS = {
    MODEL_FILE: RELEASE + "kokoro-v1.0.onnx",
    VOICES_FILE: RELEASE + "voices-v1.0.bin",
}

DEFAULT_VOICE = "af_heart"

# De Engelse stemmen die het best klinken. Alle stemmen: 'ytauto voice'.
SUGGESTED = {
    "af_heart":   "Amerikaanse vrouw, warm — de best beoordeelde stem",
    "af_bella":   "Amerikaanse vrouw, levendig",
    "am_michael": "Amerikaanse man, rustig",
    "am_fenrir":  "Amerikaanse man, donker",
    "bf_emma":    "Britse vrouw",
    "bm_george":  "Britse man, diep",
    "bm_fable":   "Britse man, vertellerstoon",
    "bm_lewis":   "Britse man",
}

LANGUAGES = {"a": "en-us", "b": "en-gb", "e": "es", "f": "fr-fr", "h": "hi",
             "i": "it", "p": "pt-br", "j": "ja", "z": "cmn"}

# Kokoro levert 24 kHz en klinkt al vol; Piper's zware EQ zou hem doffer
# maken. Hier alleen het afwerken: rommel eruit, s-klanken getemd, zachte
# compressie, begrenzer en een fade tegen tikken.
ENHANCE_CHAIN = ",".join([
    "aresample=44100:filter_size=64:cutoff=0.97",
    "highpass=f=60:p=2",
    "deesser=i=0.25:m=0.5:f=0.5",
    "acompressor=threshold=0.125:ratio=2:attack=10:release=160:makeup=1.3:knee=4",
    "alimiter=limit=0.89:level=false",
    "afade=t=in:d=0.008",
])

_LOADED: dict[str, object] = {}


class KokoroUnavailable(RuntimeError):
    """kokoro-onnx is niet geïnstalleerd, of het model ontbreekt."""


def is_installed() -> bool:
    try:
        import kokoro_onnx  # noqa: F401
    except Exception:                                           # noqa: BLE001
        return False
    return True


def voice_name(cfg: Config) -> str:
    return str(cfg.tts.get("kokoro_voice") or DEFAULT_VOICE).strip()


def language(voice: str) -> str:
    return LANGUAGES.get(voice[:1], "en-us")


def is_downloaded() -> bool:
    return (MODEL_FILE.exists() and MODEL_FILE.stat().st_size > 100_000_000
            and VOICES_FILE.exists() and VOICES_FILE.stat().st_size > 1_000_000)


def ensure_model(log=print) -> Path:
    if is_downloaded():
        return MODEL_FILE
    log("  Stemmodel Kokoro wordt eenmalig opgehaald (ongeveer 350 MB)...")
    for doel, url in DOWNLOADS.items():
        if not (doel.exists() and doel.stat().st_size > 1_000_000):
            try:
                _download(url, doel)
            except piper.PiperUnavailable as exc:
                raise KokoroUnavailable(f"Het Kokoro-model kon niet opgehaald worden ({doel.name}). "
                                        "Staat je internet aan? Dit is eenmalig.") from exc
    log(f"  Opgeslagen in {VOICES_DIR}. Dit gebeurt maar één keer.")
    return MODEL_FILE


def load_model():
    if not is_installed():
        raise KokoroUnavailable("De package 'kokoro-onnx' ontbreekt. Draai: pip install -e \".[voice]\"")
    if "model" not in _LOADED:
        from kokoro_onnx import Kokoro

        ensure_model()
        _LOADED["model"] = Kokoro(str(MODEL_FILE), str(VOICES_FILE))
    return _LOADED["model"]


def available_voices() -> list[str]:
    return sorted(load_model().get_voices())


def _speed(cfg: Config) -> float:
    return min(max(float(cfg.tts.get("speed") or 1.0), 0.5), 2.0)


def speak(cfg: Config, text: str, out_path: Path) -> None:
    model = load_model()
    stem = voice_name(cfg)
    if stem not in model.get_voices():
        raise KokoroUnavailable(f"Kokoro kent geen stem {stem!r}. Kies er een uit 'ytauto voice'.")

    samples, rate = model.create(
        text, voice=stem, speed=_speed(cfg), lang=language(stem),
        # Een verteller laat tussen zinnen iets meer ruimte dan een
        # nieuwslezer; het model zelf zit op 0,25 s.
        sentence_pause=float(cfg.tts.get("sentence_pause", 0.35)),
    )

    import numpy as np

    wav_pad = out_path.with_suffix(".wav")
    with wave.open(str(wav_pad), "wb") as bestand:
        bestand.setnchannels(1)
        bestand.setsampwidth(2)
        bestand.setframerate(rate)
        bestand.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
    try:
        piper.encode(wav_pad, out_path, piper.enhance_enabled(cfg), chain=ENHANCE_CHAIN)
    finally:
        wav_pad.unlink(missing_ok=True)


def check_voice(cfg: Config, download: bool = False) -> dict:
    if not is_installed():
        return {"ok": False, "reason": "kokoro-onnx is niet geïnstalleerd (pip install -e \".[voice]\")"}
    stem = voice_name(cfg)
    if is_downloaded():
        return {"ok": True, "voice": stem, "detail": f"Kokoro {stem}, staat lokaal klaar"}
    if not download:
        return {"ok": True, "voice": stem, "detail": f"Kokoro {stem}, wordt bij de eerste video opgehaald"}
    try:
        ensure_model()
    except KokoroUnavailable as exc:
        return {"ok": False, "reason": str(exc)}
    return {"ok": True, "voice": stem, "detail": f"Kokoro {stem}, opgehaald"}
