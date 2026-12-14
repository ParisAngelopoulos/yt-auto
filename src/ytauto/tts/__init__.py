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

Een hele aflevering gaat via narrate: die houdt één stem van begin tot
eind aan. Lukt ElevenLabs niet (tegoed op, sleutel geweigerd, dienst weg),
dan spreekt de gratis stem de hele aflevering in.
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
# 4: ElevenLabs geeft woordtijden mee en hoort de zinnen eromheen.
VOICE_VERSION = 4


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
    elif provider == "elevenlabs":
        from . import elevenlabs

        info["ok"] = True
        info["detail"] = (f"{elevenlabs.voice_label(elevenlabs.voice_id(cfg))} met "
                          f"{elevenlabs.model_id(cfg)}; valt terug op Kokoro als het tegoed op is")
    elif provider == "offline":
        info["reason"] = (
            "kokoro-onnx en piper-tts ontbreken, dus de video krijgt de robotstem. "
            "Herstellen met: pip install -r requirements.txt"
        )
    if str(cfg.tts.get("provider")) == "elevenlabs" and provider != "elevenlabs":
        info["reason"] = ("ElevenLabs staat aan, maar ELEVENLABS_API_KEY ontbreekt; "
                          "daarom spreekt de gratis stem in.")
    return info


def synthesize(cfg: Config, text: str, out_path: Path, cache_dir: Path | None = None,
               pace: float = 1.0, context: tuple[str, str] | None = None) -> float:
    """Spreekt één zin in en geeft de duur terug.

    De tekst gaat eerst door text.prepare_for_speech (jaartallen, afkortingen,
    uitspraak van namen); de ondertitels houden de tekst zoals hij er staat.
    Geeft de stem woordtijden mee, dan staan die naast het bestand
    (timing.sidecar); timing.word_times_for leest ze terug.
    `context` is (zin ervoor, zin erna): ElevenLabs laat de toon daarop
    aansluiten, de gratis stemmen negeren hem.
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
    vorige = volgende = ""
    if provider == "elevenlabs" and context:
        vorige, volgende = (prepare_for_speech(t, lexicon) if t else "" for t in context)
        # Dezelfde zin klinkt anders tussen andere buren.
        settings["_context"] = [vorige, volgende]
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
        from .elevenlabs import speak as eleven_speak

        eleven_speak(cfg, spoken, out_path, previous_text=vorige, next_text=volgende)
    else:
        if provider == "kokoro":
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


# ---------------------------------------------------------------------------
#  Een hele aflevering
# ---------------------------------------------------------------------------

Line = tuple[str, Path, float]          # (tekst, doelbestand, tempo)


def without_elevenlabs(cfg: Config) -> Config:
    """Dezelfde config, maar met de gratis stem."""
    return replace(cfg, raw={**cfg.raw, "tts": {**cfg.tts, "provider": "kokoro"}})


def _speak_lines(cfg: Config, lines: list[Line], cache_dir: Path, progress=None,
                 with_context: bool = False) -> list[float]:
    duren: list[float] = []
    for index, (tekst, pad, tempo) in enumerate(lines):
        context = None
        if with_context:
            context = (lines[index - 1][0] if index > 0 else "",
                       lines[index + 1][0] if index + 1 < len(lines) else "")
        duren.append(synthesize(cfg, tekst, pad, cache_dir=cache_dir, pace=tempo,
                                context=context))
        if progress:
            progress(index + 1, len(lines))
    return duren


def narrate(cfg: Config, lines: list[Line], cache_dir: Path, progress=None,
            log=print) -> list[float]:
    """Spreekt een hele aflevering in, met één stem van begin tot eind.

    `lines` is per zin (tekst, doelbestand, tempo); terug komt de duur per
    zin. Bij ElevenLabs krijgt elke zin de zin ervoor en erna mee, zodat de
    toon doorloopt. Is het tegoed te laag voor deze aflevering, of valt
    ElevenLabs halverwege uit, dan spreekt de gratis stem de hele aflevering
    in: nooit twee stemmen door elkaar in één video.
    """
    if effective_provider(cfg) != "elevenlabs":
        return _speak_lines(cfg, lines, cache_dir, progress)

    from . import elevenlabs
    from .text import prepare_for_speech

    model = elevenlabs.model_id(cfg)
    nodig = round(sum(len(prepare_for_speech(tekst)) for tekst, _, _ in lines)
                  * elevenlabs.credits_per_character(model))
    reden, over = elevenlabs.preflight(cfg, nodig)
    if reden is None:
        voor = dict(elevenlabs.USAGE)
        try:
            duren = _speak_lines(cfg, lines, cache_dir, progress, with_context=True)
        except elevenlabs.ElevenLabsError as exc:
            reden = str(exc)
        else:
            kosten = elevenlabs.USAGE["credits"] - voor["credits"]
            nieuw = elevenlabs.USAGE["requests"] - voor["requests"]
            regel = (f"  stem: ElevenLabs {elevenlabs.voice_label(elevenlabs.voice_id(cfg))} "
                     f"({model}), {len(lines)} zinnen, {elevenlabs.dots(kosten)} tegoed")
            if nieuw < len(lines):
                regel += f" ({len(lines) - nieuw} uit de cache)"
            if over is not None:
                regel += f"; nog {elevenlabs.dots(max(0, over - kosten))} over"
            log(regel)
            return duren

    gratis = without_elevenlabs(cfg)
    log(f"  stem: {provider_label(effective_provider(gratis))} voor de hele aflevering; "
        f"ElevenLabs niet gebruikt: {reden}")
    return _speak_lines(gratis, lines, cache_dir, progress)


def join_audio(parts: list[Path], out_path: Path, pause: float = 0.35) -> None:
    """Plakt audiobestanden achter elkaar, met een korte stilte ertussen."""
    from ..media import run

    if not parts:
        raise TTSError("niets om achter elkaar te zetten")
    args = ["-y", "-hide_banner", "-loglevel", "error"]
    for pad in parts:
        args += ["-i", str(pad)]
    stukken = [f"[{i}:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=mono,"
               f"apad=pad_dur={pause}[a{i}]" for i in range(len(parts))]
    stukken.append("".join(f"[a{i}]" for i in range(len(parts)))
                   + f"concat=n={len(parts)}:v=0:a=1[uit]")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    klaar = run([*args, "-filter_complex", ";".join(stukken), "-map", "[uit]",
                 "-c:a", "libmp3lame", "-q:a", "2", str(out_path)])
    if klaar.returncode != 0 or not out_path.exists():
        fout = (klaar.stderr or b"").decode("utf-8", "replace").strip().splitlines()
        raise TTSError(f"audio achter elkaar zetten mislukt: {fout[-1] if fout else 'onbekend'}")


def sample(cfg: Config, sentences: list[str], out_path: Path, cache_dir: Path) -> float:
    """Een paar zinnen achter elkaar, zoals in een video: voor een stemproef.

    Gaat zoals een aflevering (met de zinnen eromheen als context), maar
    zonder terugval: een stem die niet werkt moet hier opvallen.
    """
    werk = out_path.parent / f".{out_path.stem}"
    regels = [(zin, werk / f"{i:02d}.mp3", 1.0) for i, zin in enumerate(sentences)]
    _speak_lines(cfg, regels, cache_dir, with_context=True)
    join_audio([pad for _, pad, _ in regels], out_path)
    for _, pad, _ in regels:
        pad.unlink(missing_ok=True)
        pad.with_suffix(".words.json").unlink(missing_ok=True)
    try:
        werk.rmdir()
    except OSError:
        pass
    return audio_duration(out_path)
