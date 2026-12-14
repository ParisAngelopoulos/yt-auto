"""ElevenLabs: de betaalde stem, natuurlijker dan Kokoro.

Aan met de sleutel ELEVENLABS_API_KEY (in .env of als GitHub-secret) en
`tts.provider: elevenlabs` in channel.yaml. Alleen voor de Shorts:
`shorts.tts.provider: elevenlabs`. Zonder sleutel spreekt Kokoro in.

Hoe het werkt:

- Elke zin gaat apart, met de zin ervoor en erna als context (previous_text
  en next_text). Zo loopt de toon door alsof het één verhaal is, en blijft
  elke zin apart te cachen.
- Het antwoord zegt per letter wanneer die klinkt. Daar komen de
  woordtijden uit waarmee de ondertiteling meeloopt, net als bij Kokoro.
- Wat het kost staat in de kop 'character-cost' van elk antwoord. USAGE
  telt het op, zodat het logboek per aflevering laat zien wat er afging.

Kosten (december 2026): eleven_v4 en eleven_multilingual_v2 kosten 1
tegoedpunt per teken, Flash en Turbo een half. Een lange video is ongeveer
7.300 tekens, een Short ongeveer 800.

Lukt het niet (tegoed op, sleutel geweigerd, dienst onbereikbaar), dan
spreekt Kokoro de hele aflevering in; zie tts.narrate.
"""

from __future__ import annotations

import base64
import binascii
import time
from pathlib import Path

import requests

from ..config import Config

API = "https://api.elevenlabs.io"
SPEECH_URL = API + "/v1/text-to-speech/{voice_id}/with-timestamps"
SUBSCRIPTION_URL = API + "/v1/user/subscription"
OUTPUT_FORMAT = "mp3_44100_128"
MAX_ATTEMPTS = 4
TIMEOUT = 120

DEFAULT_MODEL = "eleven_multilingual_v2"

# eleven_v4 kent alleen stabiliteit en gelijkenis; stijl en tempo bestaan
# daar niet. Het tempo komt bij v4 uit de tekst zelf.
ONLY_STABILITY = {"eleven_v4", "eleven_v4_turbo"}
# eleven_v3 kan niets met de zinnen ervoor en erna.
NO_CONTEXT = {"eleven_v3", "eleven_v3_conversational"}
# Deze kennen language_code niet.
NO_LANGUAGE = {"eleven_multilingual_v2", "eleven_multilingual_v1"}
# Deze kosten een half tegoedpunt per teken, de rest één.
HALF_PRICE = {"eleven_flash_v2_5", "eleven_flash_v2", "eleven_turbo_v2_5",
              "eleven_turbo_v2", "eleven_v3_conversational"}
SPEED_RANGE = (0.7, 1.2)

# Voorgestelde stemmen uit de standaardset van ElevenLabs; die kan elk
# abonnement gebruiken. Naast elkaar horen:
#   ytauto voice --compare --provider elevenlabs
SUGGESTED = {
    "JBFqnCBsd6RMkjVDRZzb": "George: Britse man, warm, vertellerstoon",
    "onwK4e9ZLuTAKqWW03F9": "Daniel: Britse man, diep, nieuwslezer",
    "nPczCjzI2devNBz1zQrb": "Brian: Amerikaanse man, diep, verteller",
    "pFZP5JQG7iQjIQuC4Bku": "Lily: Britse vrouw, warm",
}

# Wat dit proces bij ElevenLabs uitgaf: tegoed volgens ElevenLabs zelf, en
# hoeveel zinnen echt ingesproken werden (niet uit de cache).
USAGE = {"credits": 0, "requests": 0}

# Modellen die in dit proces een instelling weigerden (taal, stijl, tempo of
# de zinnen eromheen) en het kale verzoek wel aannamen. Die krijgen meteen
# het kale verzoek, zonder eerst een geweigerde poging per zin.
PLAIN_ONLY: set[str] = set()

# Wat een foutstatus van ElevenLabs betekent, in gewone woorden.
MESSAGES = {
    "quota_exceeded": "het ElevenLabs-tegoed van deze maand is op",
    "detected_unusual_activity": "ElevenLabs blokkeert het gratis tegoed vanaf deze server; "
                                 "met een betaald abonnement gebeurt dat niet",
    "missing_permissions": "de ElevenLabs-sleutel mist het recht 'Text to Speech'",
    "voice_not_found": "deze stem bestaat niet bij ElevenLabs (tts.voice_id in channel.yaml)",
    "invalid_api_key": "ElevenLabs weigert de sleutel; kloppen alle tekens van ELEVENLABS_API_KEY?",
}


class ElevenLabsError(RuntimeError):
    """ElevenLabs gaf geen bruikbare stem."""


# ---------------------------------------------------------------------------
#  Instellingen
# ---------------------------------------------------------------------------


def model_id(cfg: Config) -> str:
    return str(cfg.tts.get("model_id") or DEFAULT_MODEL).strip()


def voice_id(cfg: Config) -> str:
    return str(cfg.tts.get("voice_id") or "").strip()


def voice_label(stem: str) -> str:
    """De naam van een voorgestelde stem ('George'), anders de id zelf."""
    omschrijving = SUGGESTED.get(stem)
    return omschrijving.split(":")[0] if omschrijving else stem


def credits_per_character(model: str) -> float:
    return 0.5 if model in HALF_PRICE else 1.0


def voice_settings(cfg: Config, model: str | None = None) -> dict:
    model = model or model_id(cfg)
    settings = {
        "stability": float(cfg.tts.get("stability", 0.5)),
        "similarity_boost": float(cfg.tts.get("similarity_boost", 0.75)),
    }
    if model in ONLY_STABILITY:
        return settings
    settings["style"] = float(cfg.tts.get("style", 0.0))
    settings["use_speaker_boost"] = True
    speed = cfg.tts.get("speed")
    if speed is not None:
        laag, hoog = SPEED_RANGE
        settings["speed"] = round(min(max(float(speed), laag), hoog), 3)
    return settings


def _language(cfg: Config) -> str:
    taal = str(cfg.channel.get("language") or "en").strip().lower()[:2]
    return taal if taal.isalpha() else "en"


def build_payload(cfg: Config, text: str, previous_text: str = "",
                  next_text: str = "") -> dict:
    model = model_id(cfg)
    payload: dict = {"text": text, "model_id": model,
                     "voice_settings": voice_settings(cfg, model)}
    if model not in NO_LANGUAGE:
        payload["language_code"] = _language(cfg)
    if model not in NO_CONTEXT:
        if previous_text:
            payload["previous_text"] = previous_text
        if next_text:
            payload["next_text"] = next_text
    return payload


def _plain(payload: dict) -> dict:
    """Alleen het hoognodige: voor als ElevenLabs een instelling niet kent."""
    instellingen = payload.get("voice_settings") or {}
    return {
        "text": payload["text"],
        "model_id": payload["model_id"],
        "voice_settings": {k: instellingen[k] for k in ("stability", "similarity_boost")
                           if k in instellingen},
    }


# ---------------------------------------------------------------------------
#  Inspreken
# ---------------------------------------------------------------------------


def _detail(response) -> tuple[str, str]:
    """(status, bericht) uit een foutantwoord van ElevenLabs."""
    try:
        data = response.json()
    except ValueError:
        return "", (response.text or "")[:200]
    detail = data.get("detail") if isinstance(data, dict) else data
    if isinstance(detail, dict):
        status = str(detail.get("status") or detail.get("code") or "")
        return status, str(detail.get("message") or "")[:300]
    if isinstance(detail, list):
        delen = [str(d.get("msg", d)) if isinstance(d, dict) else str(d) for d in detail[:3]]
        return "validation", "; ".join(delen)[:300]
    return "", str(detail or "")[:300]


def _wait(attempt: int, retry_after: str | None = None) -> None:
    try:
        seconden = float(retry_after) if retry_after else 2.0 ** attempt
    except ValueError:
        seconden = 2.0 ** attempt
    time.sleep(min(max(seconden, 0.5), 30.0))


def speak(cfg: Config, text: str, out_path: Path, previous_text: str = "",
          next_text: str = "") -> int:
    """Spreekt één zin in, met de woordtijden ernaast. Geeft het verbruik terug.

    Gooit ElevenLabsError als het niet lukt; de aanroeper beslist of de
    aflevering dan op de gratis stem verder gaat.
    """
    api_key = cfg.secrets.elevenlabs_api_key
    if not api_key:
        raise ElevenLabsError("ELEVENLABS_API_KEY ontbreekt")
    stem = voice_id(cfg)
    if not stem:
        raise ElevenLabsError("tts.voice_id ontbreekt in channel.yaml")

    payload = build_payload(cfg, text, previous_text, next_text)
    headers = {"xi-api-key": api_key, "Content-Type": "application/json",
               "Accept": "application/json"}
    url = SPEECH_URL.format(voice_id=stem)

    laatste = ""
    eenvoudig = payload["model_id"] in PLAIN_ONLY
    if eenvoudig:
        payload = _plain(payload)
    for poging in range(MAX_ATTEMPTS):
        try:
            response = requests.post(url, json=payload, headers=headers,
                                     params={"output_format": OUTPUT_FORMAT}, timeout=TIMEOUT)
        except requests.RequestException as exc:
            laatste = f"netwerkfout: {type(exc).__name__}"
            _wait(poging)
            continue

        if response.status_code == 200:
            model = payload["model_id"]
            if eenvoudig and model not in PLAIN_ONLY:
                # Eén keer zeggen, anders merkt niemand dat de zinnen
                # eromheen niet meer meegaan.
                PLAIN_ONLY.add(model)
                print(f"  ElevenLabs weigerde een instelling voor {model} ({laatste}); "
                      "verder zonder taal, stijl, tempo en de zinnen eromheen.")
            return _store(response, text, out_path, model)

        status, bericht = _detail(response)
        if response.status_code in (400, 422) and not eenvoudig and status not in MESSAGES:
            # Meestal kent dit model een instelling niet (tempo, stijl, taal).
            # Eén keer opnieuw met alleen het hoognodige.
            payload, eenvoudig = _plain(payload), True
            laatste = f"{response.status_code} {status} {bericht}".strip()
            continue
        if status in MESSAGES:
            raise ElevenLabsError(MESSAGES[status])
        if response.status_code in (401, 403):
            raise ElevenLabsError(MESSAGES["invalid_api_key"])
        if response.status_code == 404:
            raise ElevenLabsError(MESSAGES["voice_not_found"])
        if response.status_code == 429 or response.status_code >= 500:
            laatste = f"status {response.status_code} {status}".strip()
            _wait(poging, response.headers.get("retry-after"))
            continue
        raise ElevenLabsError(f"ElevenLabs gaf status {response.status_code}: "
                              f"{bericht or status or 'geen uitleg'}")

    raise ElevenLabsError(f"ElevenLabs bleef falen na {MAX_ATTEMPTS} pogingen ({laatste})")


def _store(response, text: str, out_path: Path, model: str) -> int:
    try:
        data = response.json()
        audio = base64.b64decode(data["audio_base64"], validate=True)
    except (ValueError, KeyError, TypeError, binascii.Error) as exc:
        raise ElevenLabsError(f"ElevenLabs gaf een onleesbaar antwoord ({type(exc).__name__})") from exc
    if len(audio) < 512:
        raise ElevenLabsError("ElevenLabs gaf een leeg audiobestand terug")
    out_path.write_bytes(audio)
    _save_word_times(text, data.get("alignment"), out_path)

    kosten = _cost(response, text, model)
    USAGE["credits"] += kosten
    USAGE["requests"] += 1
    return kosten


def _cost(response, text: str, model: str) -> int:
    """Wat ElevenLabs afschreef; staat het er niet bij, dan een schatting."""
    kop = response.headers.get("character-cost") if response.headers else None
    try:
        return int(float(kop))
    except (TypeError, ValueError):
        return round(len(text) * credits_per_character(model))


def word_times(alignment) -> list[tuple[str, float, float]] | None:
    """Begin en eind van elk woord, uit de tijden per letter.

    Een woord loopt van de eerste tot de laatste letter of cijfer;
    aanhalingstekens en leestekens tellen niet mee. Een los streepje is
    geen woord. De woorden zijn in dezelfde vorm als bij Kokoro
    (timing.core), zodat timing.word_times_for ze kan teruglezen.
    """
    from .timing import core

    if not isinstance(alignment, dict):
        return None
    tekens = alignment.get("characters") or []
    begins = alignment.get("character_start_times_seconds") or []
    eindes = alignment.get("character_end_times_seconds") or []
    if not tekens or not len(tekens) == len(begins) == len(eindes):
        return None

    woorden: list[tuple[str, float, float]] = []
    huidig: list[tuple[str, float, float]] = []

    def sluit() -> None:
        if not huidig:
            return
        kern = core("".join(teken for teken, _, _ in huidig))
        letters = [(b, e) for teken, b, e in huidig if teken.isalnum()]
        if kern and letters:
            woorden.append((kern, float(letters[0][0]), float(letters[-1][1])))
        huidig.clear()

    for teken, begin, eind in zip(tekens, begins, eindes):
        if not teken or teken.isspace():
            sluit()
            continue
        huidig.append((str(teken), begin, eind))
    sluit()
    return woorden or None


def _save_word_times(text: str, alignment, out_path: Path) -> None:
    """Zet de woordtijden naast het audiobestand. Lukt dat niet, dan schat
    de ondertiteling ze; de stem zelf mag hier nooit op stuklopen."""
    from . import timing

    try:
        woorden = word_times(alignment)
        if woorden:
            timing.save(timing.sidecar(out_path), text, woorden)
    except Exception as exc:                                    # noqa: BLE001
        print(f"  Woordtijden niet te bepalen ({exc}); de ondertiteling schat ze.")


# ---------------------------------------------------------------------------
#  Tegoed
# ---------------------------------------------------------------------------


def check_credentials(cfg: Config) -> dict:
    """Het abonnement en het tegoed. Kost niets.

    'ok' met tier, used, limit en remaining; anders 'reason', en 'unknown'
    als de sleutel wel mag inspreken maar het tegoed niet mag lezen.
    """
    api_key = cfg.secrets.elevenlabs_api_key
    if not api_key:
        return {"ok": False, "reason": "Geen ELEVENLABS_API_KEY gevonden"}
    try:
        response = requests.get(SUBSCRIPTION_URL, headers={"xi-api-key": api_key}, timeout=20)
    except requests.RequestException:
        # De onderliggende melding is een lange stacktrace-achtige tekst die
        # niemand helpt. Wat je moet weten is dat de dienst onbereikbaar is.
        return {"ok": False, "unreachable": True,
                "reason": "ElevenLabs is niet bereikbaar. Staat je internet aan?"}

    if response.status_code != 200:
        status, _ = _detail(response)
        if status == "missing_permissions":
            return {"ok": False, "unknown": True,
                    "reason": "de sleutel mag het tegoed niet lezen (recht 'User: Read'); "
                              "inspreken kan wel"}
        if response.status_code in (401, 403):
            return {"ok": False, "reason": MESSAGES.get(status)
                    or "De sleutel wordt geweigerd. Kloppen alle tekens?"}
        return {"ok": False, "unreachable": response.status_code >= 500,
                "reason": f"ElevenLabs antwoordde met status {response.status_code}"}

    try:
        data = response.json()
        used = int(data.get("character_count") or 0)
        limit = int(data.get("character_limit") or 0)
    except (ValueError, TypeError, AttributeError):
        return {"ok": False, "unknown": True, "reason": "onleesbaar antwoord over het tegoed"}
    info = {"ok": True, "tier": data.get("tier") or "onbekend", "used": used,
            "limit": limit, "remaining": max(0, limit - used)}
    reset = data.get("next_character_count_reset_unix")
    if reset:
        try:
            info["reset"] = time.strftime("%d-%m-%Y", time.gmtime(int(reset)))
        except (TypeError, ValueError, OverflowError):
            pass
    return info


def preflight(cfg: Config, needed: int) -> tuple[str | None, int | None]:
    """Mag deze aflevering met ElevenLabs? (reden om het niet te doen, tegoed).

    Is het tegoed in het abonnement lager dan wat de aflevering vraagt, dan
    niet: liever de hele video met Kokoro dan halverwege wisselen. Is het
    tegoed niet te lezen of de dienst even weg, dan wordt het gewoon
    geprobeerd; mislukt het inspreken, dan valt de aflevering alsnog terug.
    """
    info = check_credentials(cfg)
    if info.get("ok"):
        over = int(info["remaining"])
        if over < needed:
            return (f"nog {dots(over)} tegoed, deze aflevering vraagt er ongeveer "
                    f"{dots(needed)}"), over
        return None, over
    if info.get("unknown") or info.get("unreachable"):
        return None, None
    return str(info.get("reason") or "ElevenLabs weigert"), None


def dots(getal: int) -> str:
    """12345 -> '12.345'."""
    return f"{int(getal):,}".replace(",", ".")
