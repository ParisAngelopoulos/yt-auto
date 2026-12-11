"""Spraak: tekst naar audiobestand.

De pipeline vraagt alleen om 'zeg deze zin en geef me het bestand'. Welke
stem dat doet staat in channel.yaml. Elke zin wordt gecachet op een hash
van tekst en steminstellingen, zodat opnieuw renderen van dezelfde
aflevering niets extra kost.

Er zijn vier stemmen:

    kokoro      gratis, draait op je eigen computer en klinkt natuurlijk.
                Dit is de standaard.
    piper       gratis en lokaal, klinkt vlakker. Reserve als Kokoro er
                niet is.
    elevenlabs  betaald, klinkt nog natuurlijker. Alleen met een sleutel.
    offline     espeak: een robotstem, puur om de timing te controleren
                als Piper er niet is.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path

from ..config import Config
from ..media import duration as media_duration

PROVIDERS = ("kokoro", "piper", "elevenlabs", "offline")

LABELS = {
    "kokoro": "Kokoro (gratis, lokaal)",
    "piper": "Piper (gratis, lokaal)",
    "elevenlabs": "ElevenLabs (betaald)",
    "offline": "teststem (espeak, robotachtig)",
}

# Welke stemmen niets kosten. De bedieningspagina en 'ytauto check' gebruiken
# dit om te laten zien dat er niets afgeschreven wordt.
FREE = {"kokoro", "piper", "offline"}

# Ophogen als de manier van inspreken verandert (nabewerking, uitspraak),
# zodat oude zinnen in de cache opnieuw ingesproken worden.
# 3: Kokoro geeft woordtijden mee, en zet na een komma een korte adempauze.
VOICE_VERSION = 3


class TTSError(RuntimeError):
    pass


def audio_duration(path: Path) -> float:
    """Lengte van een audiobestand in seconden."""
    return media_duration(path)


def _cache_key(text: str, settings: dict) -> str:
    payload = json.dumps({"text": text, **settings}, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()[:20]


def effective_provider(cfg: Config) -> str:
    """Welke stem er werkelijk gebruikt wordt.

    Staat ElevenLabs ingesteld maar ontbreekt de sleutel, dan wordt het
    Kokoro: gratis en goed genoeg om mee te publiceren. Ontbreekt Kokoro,
    dan Piper, en ontbreekt die ook, dan de teststem. Een knop die niets
    doet is erger dan een knop die een robotstem oplevert met de melding
    erbij.
    """
    from . import kokoro, piper

    provider = str(cfg.tts.get("provider", "kokoro"))

    if provider == "elevenlabs" and not cfg.secrets.elevenlabs_api_key:
        provider = "kokoro"
    if provider in ("kokoro", "auto") and kokoro.is_installed():
        return "kokoro"
    if provider in ("kokoro", "piper", "auto"):
        return "piper" if piper.is_installed() else "offline"
    if provider not in PROVIDERS:
        raise TTSError(f"Onbekende tts.provider: {provider!r}")
    return provider


def provider_label(provider: str) -> str:
    return LABELS.get(provider, provider)


def voice_status(cfg: Config) -> dict:
    """Korte samenvatting voor 'ytauto check' en de bedieningspagina."""
    from . import kokoro, piper

    provider = effective_provider(cfg)
    info: dict = {
        "provider": provider,
        "label": provider_label(provider),
        "free": provider in FREE,
        "publishable": provider != "offline",
    }
    if provider == "kokoro":
        info.update(kokoro.check_voice(cfg))
    elif provider == "piper":
        info.update(piper.check_voice(cfg))
    elif provider == "offline":
        info["reason"] = (
            "kokoro-onnx en piper-tts ontbreken, dus de video krijgt de robotstem. "
            "Herstellen met: pip install -r requirements.txt"
        )
    return info


def synthesize(cfg: Config, text: str, out_path: Path, cache_dir: Path | None = None,
               pace: float = 1.0) -> float:
    """Spreekt één zin in en geeft de duur terug.

    De tekst gaat eerst door text.prepare_for_speech (jaartallen, afkortingen,
    uitspraak van namen); de ondertitels houden de tekst zoals hij er staat.
    Geeft de stem woordtijden mee, dan staan die naast het bestand
    (timing.sidecar); timing.word_times_for leest ze terug.
    Bestaat het bestand al met dezelfde tekst en instellingen, dan wordt de
    cache gebruikt en gebeurt er geen enkele aanroep.
    """
    from .text import load_lexicon, prepare_for_speech

    if abs(pace - 1.0) > 1e-3:
        # Tempo per zin: een wending langzamer, een achtervolging sneller.
        # Werkt via tts.speed, dus elke stem die snelheid kent doet mee.
        basis = float(cfg.tts.get("speed") or 1.0)
        cfg = replace(cfg, raw={**cfg.raw, "tts": {**cfg.tts, "speed": round(basis * pace, 3)}})

    provider = effective_provider(cfg)
    lexicon = load_lexicon()
    spoken = prepare_for_speech(text, lexicon)
    settings = dict(cfg.tts)
    settings["_provider"] = provider          # cache per stem gescheiden houden
    settings["_voice_version"] = VOICE_VERSION
    out_path.parent.mkdir(parents=True, exist_ok=True)

    cache_dir = cache_dir or out_path.parent.parent / "voice-cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached = cache_dir / f"{_cache_key(spoken, settings)}.mp3"

    # Woordtijden staan in een eigen bestand naast de audio. Een oud bestand
    # van een andere zin mag nooit blijven staan.
    from .timing import sidecar

    sidecar(out_path).unlink(missing_ok=True)

    if cached.exists() and cached.stat().st_size > 512:
        out_path.write_bytes(cached.read_bytes())
        if sidecar(cached).exists():
            sidecar(out_path).write_bytes(sidecar(cached).read_bytes())
        return audio_duration(out_path)

    if provider == "elevenlabs":
        from .elevenlabs import speak
    elif provider == "kokoro":
        from .kokoro import speak
    elif provider == "piper":
        from .piper import speak
    elif provider == "offline":
        from .offline import speak
    else:
        raise TTSError(f"Onbekende tts.provider: {provider!r}")

    speak(cfg, spoken, out_path)
    cached.write_bytes(out_path.read_bytes())
    if sidecar(out_path).exists():
        sidecar(cached).write_bytes(sidecar(out_path).read_bytes())
    return audio_duration(out_path)
