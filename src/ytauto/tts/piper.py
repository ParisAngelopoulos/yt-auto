"""Gratis stem die op je eigen computer draait.

Piper is een neuraal stemmodel dat lokaal werkt: geen sleutel, geen tegoed,
geen limiet op het aantal tekens. Het model wordt één keer opgehaald (rond de
60 MB) en staat daarna in `assets/voices/`. Daarna heb je geen internet meer
nodig om in te spreken.

Dit is de stem waarmee je kunt publiceren. De espeak-stem in `offline.py`
blijft bestaan als laatste redmiddel voor het geval Piper er niet is; die
klinkt als een robot en is alleen om de timing te controleren.
"""

from __future__ import annotations

import re
import shutil
import wave
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

from ..config import ROOT, Config
from ..media import run as ffmpeg

VOICES_DIR = ROOT / "assets" / "voices"

# De modellen staan in één publieke verzameling; de map is per taal
# opgebouwd. Voorbeeld: en/en_GB/alan/medium/en_GB-alan-medium.onnx
URL_FORMAT = (
    "https://huggingface.co/rhasspy/piper-voices/resolve/main/"
    "{family}/{lang}/{name}/{quality}/{lang}-{name}-{quality}{extension}"
    "?download=true"
)

DEFAULT_MODEL = "en_GB-alan-medium"

# Een korte lijst waar je uit kunt kiezen zonder te hoeven zoeken. De hele
# lijst staat op https://rhasspy.github.io/piper-samples — daar kun je elke
# stem eerst beluisteren.
SUGGESTED = {
    "en_GB-alan-medium":      "Britse man, bedaard — past bij volksverhalen",
    "en_GB-semaine-medium":   "Britse vrouw, warm",
    "en_GB-northern_english_male-medium": "Noord-Engelse man, donkerder",
    "en_US-ryan-high":        "Amerikaanse man, helder",
    "en_US-lessac-high":      "Amerikaanse vrouw, neutraal en duidelijk",
    "nl_NL-mls-medium":       "Nederlandse stem",
    "de_DE-thorsten-medium":  "Duitse man",
    "fr_FR-siwis-medium":     "Franse vrouw",
    "es_ES-sharvard-medium":  "Spaanse stem",
}

NAME_PATTERN = re.compile(r"^(?P<family>[a-z]{2,3})_(?P<region>[A-Z]{2})-(?P<name>.+)-(?P<quality>x_low|low|medium|high)$")

_LOADED: dict[str, object] = {}


class PiperUnavailable(RuntimeError):
    """Piper is niet geïnstalleerd, of het stemmodel ontbreekt."""


# ---------------------------------------------------------------------------
#  Beschikbaarheid
# ---------------------------------------------------------------------------


def _piper_module():
    """De package heet sinds 1.7 'piper_tts'; 'piper' verdwijnt in 2.0."""
    try:
        import piper_tts as module
    except ImportError:
        import warnings

        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            import piper as module
    return module


def is_installed() -> bool:
    """Of de package er is. Zonder Piper valt de studio terug op espeak."""
    try:
        _piper_module()
    except Exception:                                           # noqa: BLE001
        return False
    return True


def model_name(cfg: Config) -> str:
    return str(cfg.tts.get("voice_model") or DEFAULT_MODEL).strip()


def model_paths(name: str) -> tuple[Path, Path]:
    """Waar het model en zijn instellingenbestand horen te staan."""
    if not NAME_PATTERN.match(name):
        raise PiperUnavailable(
            f"{name!r} is geen geldige Piper-stem. De vorm is taal-naam-kwaliteit, "
            f"bijvoorbeeld {DEFAULT_MODEL!r}."
        )
    return VOICES_DIR / f"{name}.onnx", VOICES_DIR / f"{name}.onnx.json"


def is_downloaded(name: str) -> bool:
    try:
        model, config = model_paths(name)
    except PiperUnavailable:
        return False
    return model.exists() and model.stat().st_size > 1_000_000 and config.exists()


# ---------------------------------------------------------------------------
#  Ophalen
# ---------------------------------------------------------------------------


def _download(url: str, target: Path) -> None:
    """Haalt één bestand op via een tijdelijke naam.

    Die tussenstap is er zodat een afgebroken download geen half bestand
    achterlaat dat de volgende keer voor compleet wordt aangezien.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    tijdelijk = target.with_suffix(target.suffix + ".part")
    try:
        with urlopen(url, timeout=60) as antwoord, open(tijdelijk, "wb") as bestand:
            shutil.copyfileobj(antwoord, bestand)
    except HTTPError as exc:
        tijdelijk.unlink(missing_ok=True)
        raise PiperUnavailable(
            f"De stem kon niet opgehaald worden (status {exc.code}). "
            f"Bestaat {target.stem!r} wel? Kijk op https://rhasspy.github.io/piper-samples"
        ) from exc
    except (URLError, OSError) as exc:
        tijdelijk.unlink(missing_ok=True)
        raise PiperUnavailable(
            f"De stem kon niet opgehaald worden: {exc}. Staat je internet aan? "
            "Dit is eenmalig; daarna werkt de stem zonder verbinding."
        ) from exc
    tijdelijk.replace(target)


def ensure_model(name: str, log=print) -> Path:
    """Zorgt dat het stemmodel op schijf staat en geeft het pad terug."""
    model, config = model_paths(name)
    if is_downloaded(name):
        return model

    onderdelen = NAME_PATTERN.match(name).groupdict()
    velden = {
        "family": onderdelen["family"],
        "lang": f"{onderdelen['family']}_{onderdelen['region']}",
        "name": onderdelen["name"],
        "quality": onderdelen["quality"],
    }

    log(f"  Stem {name} wordt eenmalig opgehaald (ongeveer 60 MB)...")
    _download(URL_FORMAT.format(extension=".onnx", **velden), model)
    _download(URL_FORMAT.format(extension=".onnx.json", **velden), config)
    log(f"  Stem opgeslagen in {VOICES_DIR}. Dit gebeurt maar één keer.")
    return model


# ---------------------------------------------------------------------------
#  Spreken
# ---------------------------------------------------------------------------


def _synthesis_config(cfg: Config):
    SynthesisConfig = _piper_module().config.SynthesisConfig

    # ElevenLabs telt snelheid: onder de 1 is langzamer. Piper telt lengte:
    # boven de 1 is langzamer. Dus omgekeerd, zodat dezelfde regel in
    # channel.yaml voor beide stemmen hetzelfde betekent.
    snelheid = float(cfg.tts.get("speed") or 1.0)
    snelheid = min(max(snelheid, 0.5), 2.0)

    return SynthesisConfig(
        length_scale=1.0 / snelheid,
        noise_scale=float(cfg.tts.get("noise", 0.667)),
        noise_w_scale=float(cfg.tts.get("noise_w", 0.8)),
        normalize_audio=True,
    )


def load_voice(cfg: Config):
    """Laadt het model één keer per proces; laden kost een seconde."""
    if not is_installed():
        raise PiperUnavailable(
            "De package 'piper-tts' ontbreekt. Draai: pip install -r requirements.txt"
        )

    naam = model_name(cfg)
    if naam in _LOADED:
        return _LOADED[naam]

    PiperVoice = _piper_module().PiperVoice

    model = ensure_model(naam)
    stem = PiperVoice.load(model, config_path=model.with_suffix(".onnx.json"))
    _LOADED[naam] = stem
    return stem


# Nabewerking, zoals een geluidstechnicus een voice-over afmaakt. Het model
# levert 22 kHz met een dun, wat nasaal klankbeeld. Van onder naar boven:
#   - rommel onder 70 Hz weg (adem, plofklanken),
#   - wat warmte rond 160 Hz, zodat de stem borst krijgt,
#   - de doffe 'kartonnen doos'-klank rond 350 Hz iets terug,
#   - presentie rond 3 kHz, zodat de woorden verstaanbaar boven muziek uitkomen,
#   - een vleugje lucht boven 5,5 kHz (het model heeft daar bijna niets),
#   - scherpe s-klanken die daardoor opvallen weer temmen,
#   - zachte compressie zodat zachte en harde lettergrepen dichter bij
#     elkaar liggen,
#   - een begrenzer, en een fade van een paar milliseconden tegen tikken.
# De loudness van het geheel regelt mux_audio daarna voor de hele aflevering.
ENHANCE_CHAIN = ",".join([
    "aresample=44100:filter_size=64:cutoff=0.97",
    "highpass=f=70:p=2",
    "equalizer=f=160:t=q:w=0.9:g=2.5",
    "equalizer=f=350:t=q:w=1.4:g=-2",
    "equalizer=f=3000:t=q:w=1.6:g=2",
    "aexciter=amount=1.5:drive=5:freq=5500:ceil=16000",
    "deesser=i=0.35:m=0.5:f=0.5",
    "acompressor=threshold=0.125:ratio=2:attack=10:release=160:makeup=1.4:knee=4",
    "alimiter=limit=0.89:level=false",
    "afade=t=in:d=0.008",
])

# VBR rond 190 kbit/s: de stem gaat daarna nog een keer door de AAC-encoder
# van de video, en twee keer comprimeren op 128k hoor je in de s-klanken.
ENCODE = ["-codec:a", "libmp3lame", "-q:a", "2", "-ar", "44100"]


def enhance_enabled(cfg: Config) -> bool:
    return bool(cfg.tts.get("enhance", True))


def encode(wav_pad: Path, out_path: Path, enhance: bool = True, chain: str = ENHANCE_CHAIN) -> None:
    """Zet de ruwe wav om naar mp3, met nabewerking als dat kan.

    Niet elke ffmpeg-build heeft alle filters (de meegeleverde van
    imageio-ffmpeg soms niet). Dan liever een kale stem dan geen stem.
    """
    if enhance:
        resultaat = ffmpeg(["-y", "-i", str(wav_pad), "-af", chain,
                            *ENCODE, str(out_path)], check=False)
        if resultaat.returncode == 0 and out_path.exists() and out_path.stat().st_size > 512:
            return
    ffmpeg(["-y", "-i", str(wav_pad), *ENCODE, str(out_path)], check=True)


def speak(cfg: Config, text: str, out_path: Path) -> None:
    stem = load_voice(cfg)
    wav_pad = out_path.with_suffix(".wav")

    with wave.open(str(wav_pad), "wb") as bestand:
        stem.synthesize_wav(text, bestand, _synthesis_config(cfg))

    try:
        encode(wav_pad, out_path, enhance_enabled(cfg))
    finally:
        wav_pad.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
#  Controle voor 'ytauto check' en de bedieningspagina
# ---------------------------------------------------------------------------


def check_voice(cfg: Config, download: bool = False) -> dict:
    """Zegt of er straks echt gesproken kan worden, zonder iets in te spreken."""
    if not is_installed():
        return {"ok": False, "reason": "piper-tts is niet geïnstalleerd "
                                       "(pip install -r requirements.txt)"}

    naam = model_name(cfg)
    try:
        model_paths(naam)
    except PiperUnavailable as exc:
        return {"ok": False, "reason": str(exc)}

    if is_downloaded(naam):
        return {"ok": True, "voice": naam, "detail": f"{naam}, staat lokaal klaar"}

    if not download:
        return {"ok": True, "voice": naam,
                "detail": f"{naam}, wordt bij de eerste video opgehaald"}

    try:
        ensure_model(naam)
    except PiperUnavailable as exc:
        return {"ok": False, "reason": str(exc)}
    return {"ok": True, "voice": naam, "detail": f"{naam}, opgehaald"}
