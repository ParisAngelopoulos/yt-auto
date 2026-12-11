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

# Hetzelfde model in twee uitvoeringen. De eerste zegt bij elke klank wanneer
# die klinkt, zodat de ondertiteling precies met de stem meeloopt; de stem is
# tot op de laatste sample dezelfde. De tweede is de reserve, voor als de
# eerste niet op te halen is: dan schat de ondertiteling de tijden.
MODEL_FILE = VOICES_DIR / "kokoro-v1.0-timed.onnx"
PLAIN_MODEL_FILE = VOICES_DIR / "kokoro-v1.0.onnx"
VOICES_FILE = VOICES_DIR / "kokoro-voices-v1.0.bin"

TIMED_URL = ("https://huggingface.co/onnx-community/Kokoro-82M-v1.0-ONNX-timestamped/"
             "resolve/main/onnx/model.onnx")
RELEASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
DOWNLOADS = {
    VOICES_FILE: RELEASE + "voices-v1.0.bin",
}
MODELS = {
    MODEL_FILE: TIMED_URL,
    PLAIN_MODEL_FILE: RELEASE + "kokoro-v1.0.onnx",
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


def _complete(pad: Path, minimum: int) -> bool:
    return pad.exists() and pad.stat().st_size > minimum


def model_path() -> Path | None:
    """Het model dat er staat, het liefst dat met klanktijden."""
    return next((pad for pad in MODELS if _complete(pad, 100_000_000)), None)


def is_downloaded() -> bool:
    return model_path() is not None and _complete(VOICES_FILE, 1_000_000)


def ensure_model(log=print) -> Path:
    if _complete(MODEL_FILE, 100_000_000) and _complete(VOICES_FILE, 1_000_000):
        return MODEL_FILE
    log("  Stemmodel Kokoro wordt eenmalig opgehaald (ongeveer 350 MB)...")
    for doel, url in DOWNLOADS.items():
        if not _complete(doel, 1_000_000):
            try:
                _download(url, doel)
            except piper.PiperUnavailable as exc:
                raise KokoroUnavailable(f"Het Kokoro-model kon niet opgehaald worden ({doel.name}). "
                                        "Staat je internet aan? Dit is eenmalig.") from exc
    # Eerst het model met klanktijden. Lukt dat niet, dan het gewone: zelfde
    # stem, alleen schat de ondertiteling dan zelf wanneer elk woord valt.
    for doel, url in MODELS.items():
        if _complete(doel, 100_000_000):
            return doel
        try:
            _download(url, doel)
            log(f"  Opgeslagen in {VOICES_DIR}. Dit gebeurt maar één keer.")
            return doel
        except piper.PiperUnavailable as exc:
            log(f"  {doel.name} niet op te halen ({exc}); de reserve wordt geprobeerd.")
    raise KokoroUnavailable("Het Kokoro-model kon niet opgehaald worden. "
                            "Staat je internet aan? Dit is eenmalig.")


def load_model():
    if not is_installed():
        raise KokoroUnavailable("De package 'kokoro-onnx' ontbreekt. Draai: pip install -e \".[voice]\"")
    if "model" not in _LOADED:
        from kokoro_onnx import Kokoro

        model = Kokoro(str(ensure_model()), str(VOICES_FILE))
        # kokoro-onnx herkent klanktijden aan een uitgang die "duration"
        # heet; deze uitvoering noemt hem "durations". Het is dezelfde uitgang.
        uitgangen = {o.name for o in model.sess.get_outputs()} if hasattr(model, "sess") else set()
        if "durations" in uitgangen and hasattr(model, "create_timed"):
            model.has_timings = True
        _LOADED["model"] = model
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

    instellingen = dict(
        voice=stem, speed=_speed(cfg), lang=language(stem),
        # Een verteller laat tussen zinnen iets meer ruimte dan een
        # nieuwslezer; het model zelf zit op 0,25 s.
        sentence_pause=float(cfg.tts.get("sentence_pause", 0.35)),
    )
    klanken = []
    if getattr(model, "has_timings", False):
        samples, rate, klanken = model.create_timed(text, **instellingen)
    else:
        samples, rate = model.create(text, **instellingen)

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
    _save_word_times(text, klanken, out_path)


def _save_word_times(text: str, klanken: list, out_path: Path) -> None:
    """Zet naast het audiobestand wanneer elk woord gezegd wordt.

    Lukt dat niet, dan staat er niets en schat de ondertiteling het zelf;
    de stem zelf mag hier nooit op stuklopen.
    """
    from . import timing

    if not klanken:
        return
    try:
        woorden = timing.spoken_word_times(text, [(k.phoneme, k.start, k.end) for k in klanken])
        if woorden:
            timing.save(timing.sidecar(out_path), text, woorden)
    except Exception as exc:                                    # noqa: BLE001
        print(f"  Woordtijden niet te bepalen ({exc}); de ondertiteling schat ze.")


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
