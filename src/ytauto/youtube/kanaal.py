"""De kanaalpagina: wat iemand ziet die op de kanaalnaam tikt.

'ytauto kanaal' laat zien wat er nu op YouTube staat: omschrijving,
trefwoorden, banner, trailer, de rijen op de startpagina, de afspeellijsten
en of de laatste uploads als kindervideo te boek staan. Daaronder staat wat
er zou veranderen om de pagina gelijk te trekken met 'kanaal' in
config/channel.yaml. Alleen lezen; dat kost een handvol punten van het
dagelijkse quotum van 10.000.

'ytauto kanaal --toepassen' voert die veranderingen ook echt door. Wat in
channel.yaml leeg is of ontbreekt, blijft op YouTube zoals het is; er wordt
nooit een rij of afspeellijst weggehaald. De naam, de handle en de
profielfoto kan alleen YouTube Studio veranderen.

Onder 'kanaal' -> 'titels' kan een video die al online staat een andere
titel krijgen. De oude titel, beschrijving en tags worden eerst bewaard.
"""

from __future__ import annotations

import io
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

# Wat channels.update in brandingSettings.channel schrijft. Bijwerken
# overschrijft ze allemaal: wat ontbreekt wordt gewist. Dus wat er al staat
# gaat mee terug, ook als we het niet veranderen.
SCHRIJFBAAR = ("country", "defaultLanguage", "description", "keywords",
               "trackingAnalyticsAccountId", "unsubscribedTrailer")
NAMEN = {"country": "land", "defaultLanguage": "taal", "description": "omschrijving",
         "keywords": "trefwoorden", "trackingAnalyticsAccountId": "Google Analytics",
         "unsubscribedTrailer": "trailer"}
MAX_OMSCHRIJVING = 1000         # tekens, voor het kanaal
MAX_TREFWOORDEN = 500
MAX_LIJST_OMSCHRIJVING = 5000   # tekens, per afspeellijst
MAX_RIJEN = 10                  # rijen op de startpagina, alles bij elkaar
# Achter de link naar de banner: =s0 is het origineel; daarna het hele beeld
# op 2560 breed, zoals een tv hem laat zien; kaal is een kleine versie.
BANNERMATEN = ("=s0", "=w2560-fcrop64=1,00000000ffffffff-k-c0xffffffff-no-nd-rj", "")
# Hier komt de banner die vervangen wordt, voordat de nieuwe erop gaat.
VORIGE_BANNER = Path("out") / "kanaal" / "vorige-banner"
VORIGE_TITELS = Path("out") / "kanaal" / "vorige-titels.json"
MAX_TITEL = 100                 # tekens, de grens van YouTube voor een videotitel
# Wat videos.update(part="snippet") meekrijgt. Wat ontbreekt, wist YouTube;
# dus alles wat er staat gaat mee terug, alleen de titel is nieuw.
SNIPPET_VELDEN = ("title", "description", "tags", "categoryId",
                  "defaultLanguage", "defaultAudioLanguage")


class KanaalFout(RuntimeError):
    pass


@dataclass
class Wijziging:
    """Eén ding dat op YouTube verandert, met wat er in gewone taal gebeurt."""

    wat: str
    regels: list[str]
    uitvoeren: Callable[[], object]


def lees_kanaal(youtube, aantal_uploads: int = 10) -> dict:
    """Alles van de kanaalpagina in één woordenboek, zoals YouTube het nu heeft."""
    antwoord = youtube.channels().list(
        part="snippet,brandingSettings,status,statistics,contentDetails",
        mine=True).execute()
    items = antwoord.get("items") or []
    if not items:
        raise KanaalFout("Geen kanaal gevonden bij dit YouTube-token.")
    kanaal = items[0]
    snippet = kanaal.get("snippet", {})
    branding = kanaal.get("brandingSettings", {})
    instellingen = dict(branding.get("channel", {}))
    status = kanaal.get("status", {})
    cijfers = kanaal.get("statistics", {})
    plaatjes = snippet.get("thumbnails", {})
    uploads = (kanaal.get("contentDetails", {}).get("relatedPlaylists", {})
               .get("uploads", ""))
    stand = {
        "id": kanaal.get("id", ""),
        "titel": snippet.get("title", ""),
        "handle": snippet.get("customUrl", ""),
        "omschrijving": instellingen.get("description", snippet.get("description", "")),
        "trefwoorden": instellingen.get("keywords", ""),
        "land": instellingen.get("country", snippet.get("country", "")),
        "taal": instellingen.get("defaultLanguage", snippet.get("defaultLanguage", "")),
        "trailer": instellingen.get("unsubscribedTrailer", ""),
        "banner": branding.get("image", {}).get("bannerExternalUrl", ""),
        "profielfoto": (plaatjes.get("high") or plaatjes.get("default") or {}).get("url", ""),
        "voor_kinderen": status.get("madeForKids"),
        "zelf_voor_kinderen": status.get("selfDeclaredMadeForKids"),
        "abonnees": None if cijfers.get("hiddenSubscriberCount") else cijfers.get("subscriberCount"),
        "weergaven": cijfers.get("viewCount"),
        "videos": cijfers.get("videoCount"),
        # Wat er nu in brandingSettings.channel staat. Bijwerken overschrijft
        # alles daarin, dus wat we niet veranderen moet mee terug.
        "instellingen": instellingen,
    }
    stand["secties"] = _secties(youtube)
    stand["afspeellijsten"] = _afspeellijsten(youtube)
    stand["laatste"] = _laatste_uploads(youtube, uploads, aantal_uploads)
    return stand


def _secties(youtube) -> list[dict]:
    antwoord = youtube.channelSections().list(part="snippet,contentDetails",
                                              mine=True).execute()
    secties = []
    for sectie in antwoord.get("items", []):
        snippet = sectie.get("snippet", {})
        secties.append({
            "id": sectie.get("id", ""),
            "type": snippet.get("type", ""),
            "titel": snippet.get("title", ""),
            "positie": snippet.get("position"),
            "lijsten": list(sectie.get("contentDetails", {}).get("playlists", [])),
        })
    return sorted(secties, key=lambda s: (s["positie"] is None, s["positie"] or 0))


def _afspeellijsten(youtube) -> list[dict]:
    lijsten, pagina = [], None
    while True:
        antwoord = youtube.playlists().list(part="snippet,status,contentDetails", mine=True,
                                            maxResults=50, pageToken=pagina).execute()
        for lijst in antwoord.get("items", []):
            snippet = lijst.get("snippet", {})
            lijsten.append({
                "id": lijst.get("id", ""),
                "titel": snippet.get("title", ""),
                "omschrijving": snippet.get("description", ""),
                "taal": snippet.get("defaultLanguage", ""),
                "zichtbaarheid": lijst.get("status", {}).get("privacyStatus", ""),
                "aantal": lijst.get("contentDetails", {}).get("itemCount", 0),
                "videos": _lijst_videos(youtube, lijst.get("id", "")),
            })
        pagina = antwoord.get("nextPageToken")
        if not pagina:
            return lijsten


def _lijst_videos(youtube, lijst_id: str) -> list[str]:
    """De video's in een afspeellijst, in de volgorde van de lijst."""
    videos, pagina = [], None
    while lijst_id:
        antwoord = youtube.playlistItems().list(part="contentDetails", playlistId=lijst_id,
                                                maxResults=50, pageToken=pagina).execute()
        videos += [i.get("contentDetails", {}).get("videoId", "")
                   for i in antwoord.get("items", [])]
        pagina = antwoord.get("nextPageToken")
        if not pagina:
            break
    return [v for v in videos if v]


def _laatste_uploads(youtube, uploads: str, aantal: int) -> list[dict]:
    if not uploads or aantal <= 0:
        return []
    antwoord = youtube.playlistItems().list(part="contentDetails", playlistId=uploads,
                                            maxResults=min(aantal, 50)).execute()
    ids = [i.get("contentDetails", {}).get("videoId", "") for i in antwoord.get("items", [])]
    ids = [i for i in ids if i]
    if not ids:
        return []
    antwoord = youtube.videos().list(part="snippet,status", id=",".join(ids)).execute()
    per_id = {v.get("id"): v for v in antwoord.get("items", [])}
    laatste = []
    for video_id in ids:
        video = per_id.get(video_id)
        if not video:
            continue
        status = video.get("status", {})
        laatste.append({
            "id": video_id,
            "titel": video.get("snippet", {}).get("title", ""),
            "wanneer": status.get("publishAt") or video.get("snippet", {}).get("publishedAt", ""),
            "zichtbaarheid": status.get("privacyStatus", ""),
            "voor_kinderen": status.get("madeForKids"),
        })
    return laatste


def _ja_nee(waarde) -> str:
    if waarde is None:
        return "onbekend"
    return "ja" if waarde else "nee"


def _getal(waarde) -> str:
    if waarde in (None, ""):
        return "verborgen"
    return f"{int(waarde):,}".replace(",", ".")


def toon(stand: dict) -> list[str]:
    """De stand in gewone taal, regel voor regel."""
    regels = [
        f"  Kanaal        : {stand['titel']}  {stand['handle']}  ({stand['id']})",
        f"  Cijfers       : {_getal(stand['abonnees'])} abonnees, "
        f"{_getal(stand['weergaven'])} weergaven, {_getal(stand['videos'])} video's",
        f"  Voor kinderen : {_ja_nee(stand['voor_kinderen'])} "
        f"(zelf ingesteld: {_ja_nee(stand['zelf_voor_kinderen'])})",
        f"  Taal / land   : {stand['taal'] or '-'} / {stand['land'] or '-'}",
        f"  Trailer       : {stand['trailer'] or 'geen'}",
        f"  Banner        : {stand['banner'] or 'geen'}",
        f"  Profielfoto   : {stand['profielfoto'] or 'geen'}",
        f"  Trefwoorden   : {stand['trefwoorden'] or 'geen'}",
        "  Omschrijving  :",
    ]
    omschrijving = stand["omschrijving"].strip()
    regels += [f"    {r}" for r in omschrijving.splitlines()] if omschrijving else ["    (leeg)"]

    regels.append(f"  Rijen op de startpagina ({len(stand['secties'])}):")
    if not stand["secties"]:
        regels.append("    (geen eigen rijen; YouTube vult de startpagina zelf)")
    namen = {lijst["id"]: lijst["titel"] for lijst in stand["afspeellijsten"]}
    for nummer, sectie in enumerate(stand["secties"], 1):
        lijsten = ", ".join(namen.get(i, i) for i in sectie["lijsten"])
        titel = f' "{sectie["titel"]}"' if sectie["titel"] else ""
        regels.append(f"    {nummer}. {sectie['type']}{titel}{': ' + lijsten if lijsten else ''}")

    regels.append(f"  Afspeellijsten ({len(stand['afspeellijsten'])}):")
    for lijst in stand["afspeellijsten"]:
        regels.append(f"    - {lijst['titel']} ({lijst['zichtbaarheid']}, "
                      f"{lijst['aantal']} video's)")
        tekst = lijst["omschrijving"].strip()
        regels.append(f"        {tekst.splitlines()[0][:150] if tekst else '(geen omschrijving)'}")

    if stand["laatste"]:
        regels.append(f"  Laatste {len(stand['laatste'])} uploads:")
        for video in stand["laatste"]:
            regels.append(f"    - {video['wanneer'][:16].replace('T', ' ')}  "
                          f"{video['zichtbaarheid']:<8} kinderen: "
                          f"{_ja_nee(video['voor_kinderen']):<4} {video['titel']}")
    return regels


# ---------------------------------------------------------------------------
#  Wat er volgens channel.yaml op de pagina hoort, en wat er dan verandert
# ---------------------------------------------------------------------------


def _schoon(tekst) -> str:
    """YouTube weigert < en > in omschrijvingen."""
    return str(tekst or "").replace("<", "").replace(">", "").strip()


def trefwoorden_tekst(woorden) -> str:
    """Zoals YouTube trefwoorden wil: spaties ertussen, woordgroepen tussen
    aanhalingstekens, samen hooguit 500 tekens."""
    if isinstance(woorden, str):
        woorden = [woorden]
    delen: list[str] = []
    for woord in woorden:
        woord = _schoon(woord).replace('"', "")
        if not woord:
            continue
        deel = f'"{woord}"' if " " in woord else woord
        if deel in delen:
            continue
        if len(" ".join([*delen, deel])) > MAX_TREFWOORDEN:
            break
        delen.append(deel)
    return " ".join(delen)


def gewenst(cfg) -> dict:
    """Wat er onder 'kanaal' in channel.yaml staat, klaar om te vergelijken."""
    kanaal = cfg.raw.get("kanaal") or {}
    lijsten = kanaal.get("playlists") or {}
    return {
        "omschrijving": _schoon(kanaal.get("description"))[:MAX_OMSCHRIJVING],
        "trefwoorden": trefwoorden_tekst(kanaal.get("keywords") or []),
        "taal": str(cfg.channel.get("language") or "").strip(),
        "land": str(kanaal.get("country") or "").strip(),
        "trailer": str(kanaal.get("trailer") or "").strip(),
        "afspeellijsten": {str(titel).strip(): _schoon(tekst)[:MAX_LIJST_OMSCHRIJVING]
                           for titel, tekst in lijsten.items() if _schoon(tekst)},
        "rijen": [str(titel).strip() for titel in (kanaal.get("shelves") or [])
                  if str(titel).strip()],
        "banner": str(kanaal.get("banner") or "").strip(),
        "titels": {str(video).strip(): " ".join(str(titel).split())[:MAX_TITEL]
                   for video, titel in (kanaal.get("titels") or {}).items()
                   if str(video).strip() and str(titel or "").strip()},
    }


def _kort(waarde, lengte: int = 70) -> str:
    tekst = " ".join(str(waarde or "").split())
    if not tekst:
        return "(leeg)"
    return tekst if len(tekst) <= lengte else tekst[:lengte - 1] + "…"


def _instellingen_regels(oud: dict, nieuw: dict) -> list[str]:
    regels = []
    for sleutel in SCHRIJFBAAR:
        if nieuw.get(sleutel) == oud.get(sleutel):
            continue
        if sleutel == "description":
            regels.append(f"{NAMEN[sleutel]}, was: {_kort(oud.get(sleutel))}")
            regels += [f"  | {r}" if r else "  |" for r in nieuw[sleutel].splitlines()]
        else:
            regels.append(f"{NAMEN[sleutel]}: {_kort(oud.get(sleutel))} -> "
                          f"{_kort(nieuw.get(sleutel), 400)}")
    return regels


def plan(youtube, stand: dict, wens: dict, root: Path,
         uploads: list[dict] | None = None,
         ophalen: Callable[[str], bytes] | None = None) -> tuple[list[Wijziging], list[str]]:
    """Wat er moet veranderen, en wat er (nog) niet kan, met de reden.

    `uploads` zijn de video's uit de boekhouding: id, titel, wanneer en de
    afspeellijst waar ze in horen. Wat er nog niet in die lijst staat, komt
    erbij. `ophalen` haalt een plaatje van internet (alleen de huidige
    banner); de tests geven er een eigen.
    """
    wijzigingen: list[Wijziging] = []
    notities: list[str] = []

    # De kanaalinstellingen: één verzoek voor alles samen. De trailer apart:
    # weigert YouTube die video, dan staat de rest er toch.
    oud = {k: v for k, v in stand["instellingen"].items() if k in SCHRIJFBAAR and v}
    nieuw = dict(oud)
    for sleutel, waarde in (("description", wens["omschrijving"]),
                            ("keywords", wens["trefwoorden"]),
                            ("defaultLanguage", wens["taal"]),
                            ("country", wens["land"])):
        if waarde:
            nieuw[sleutel] = waarde
    if nieuw != oud:
        lichaam = {"id": stand["id"], "brandingSettings": {"channel": dict(nieuw)}}
        wijzigingen.append(Wijziging(
            "kanaalinstellingen", _instellingen_regels(oud, nieuw),
            lambda: _nog_eens_bij_unexpected_part(
                lambda: youtube.channels().update(part="brandingSettings",
                                                  body=lichaam).execute())))
    if wens["trailer"] and wens["trailer"] != oud.get("unsubscribedTrailer"):
        met_trailer = {**nieuw, "unsubscribedTrailer": wens["trailer"]}
        lichaam_trailer = {"id": stand["id"], "brandingSettings": {"channel": met_trailer}}
        wijzigingen.append(Wijziging(
            "trailer voor wie nog niet geabonneerd is",
            [f"https://youtu.be/{wens['trailer']}"],
            lambda: youtube.channels().update(part="brandingSettings",
                                              body=lichaam_trailer).execute()))

    # Een omschrijving per afspeellijst. Bijwerken wist wat ontbreekt, dus de
    # titel en de taal gaan mee.
    per_titel = {lijst["titel"]: lijst for lijst in stand["afspeellijsten"]}
    for titel, tekst in wens["afspeellijsten"].items():
        lijst = per_titel.get(titel)
        if lijst is None:
            notities.append(f'afspeellijst "{titel}" bestaat nog niet; hij krijgt deze '
                            "omschrijving zodra de eerste video erin komt")
            continue
        taal = lijst["taal"] or wens["taal"]
        if lijst["omschrijving"].strip() == tekst and lijst["taal"] == taal:
            continue
        snippet = {"title": titel, "description": tekst}
        if taal:
            snippet["defaultLanguage"] = taal
        lichaam = {"id": lijst["id"], "snippet": snippet}
        wijzigingen.append(Wijziging(
            f'afspeellijst "{titel}"', [f"omschrijving: {_kort(tekst, 400)}"],
            lambda lichaam=lichaam: youtube.playlists().update(
                part="snippet", body=lichaam).execute()))

    # Video's die nog niet in de lijst van hun soort staan, zoals alles van
    # voor er afspeellijsten waren.
    erbij = _aanvullen(youtube, per_titel, uploads or [], wijzigingen, notities)

    # Rijen op de startpagina: per afspeellijst een rij, bovenaan, onder de
    # eerste rij van YouTube zelf. Wat er al staat blijft staan.
    al_een_rij = {tuple(s["lijsten"]) for s in stand["secties"]
                  if s["type"].lower() == "singleplaylist"}
    aantal = len(stand["secties"])
    plek = 1
    for titel in wens["rijen"]:
        lijst = per_titel.get(titel)
        inhoud = 0 if lijst is None else (max(len(lijst["videos"]), int(lijst["aantal"] or 0))
                                          + erbij.get(titel, 0))
        if not inhoud:
            notities.append(f'rij "{titel}" komt er pas als die afspeellijst video\'s heeft')
            continue
        if (lijst["id"],) in al_een_rij:
            plek += 1
            continue
        if aantal >= MAX_RIJEN:
            notities.append(f'rij "{titel}" past niet: YouTube staat hooguit {MAX_RIJEN} '
                            "rijen toe; haal er in YouTube Studio een weg")
            continue
        positie = min(plek, aantal)
        aantal += 1
        plek += 1
        lichaam = {"snippet": {"type": "singlePlaylist", "position": positie},
                   "contentDetails": {"playlists": [lijst["id"]]}}
        wijzigingen.append(Wijziging(
            f'rij "{titel}" op de startpagina', [f"op plek {positie + 1} van {aantal}"],
            lambda lichaam=lichaam: youtube.channelSections().insert(
                part="snippet,contentDetails", body=lichaam).execute()))

    # De banner: alleen als er een staat ingesteld.
    if wens["banner"]:
        wijziging, notitie = _banner(youtube, stand.get("banner") or "", wens["banner"],
                                     root, ophalen or _ophalen)
        if wijziging:
            wijzigingen.append(wijziging)
        if notitie:
            notities.append(notitie)

    # Andere titels voor video's die al online staan.
    if wens.get("titels"):
        _titels(youtube, wens["titels"], root, wijzigingen, notities)
    return wijzigingen, notities


def _titels(youtube, titels: dict[str, str], root: Path,
            wijzigingen: list[Wijziging], notities: list[str]) -> None:
    """Plant een nieuwe titel voor elke video waarvan hij afwijkt."""
    ids = list(titels)
    snippets: dict[str, dict] = {}
    for begin in range(0, len(ids), 50):
        antwoord = youtube.videos().list(part="snippet",
                                         id=",".join(ids[begin:begin + 50])).execute()
        for video in antwoord.get("items", []):
            snippets[video["id"]] = video.get("snippet", {})
    for video_id, titel in titels.items():
        snippet = snippets.get(video_id)
        if snippet is None:
            notities.append(f"video {video_id} staat niet (meer) op YouTube; "
                            "zijn titel blijft liggen")
            continue
        if snippet.get("title") == titel:
            continue
        nieuw = {k: snippet[k] for k in SNIPPET_VELDEN if snippet.get(k) not in (None, "", [])}
        nieuw["title"] = titel
        wijzigingen.append(Wijziging(
            f'titel van "{_kort(snippet.get("title"), 60)}"', [f"wordt: {titel}"],
            lambda video_id=video_id, oud=snippet, nieuw=nieuw: _zet_titel(
                youtube, video_id, oud, nieuw, root / VORIGE_TITELS)))


def _zet_titel(youtube, video_id: str, oud: dict, nieuw: dict, bewaar: Path):
    """Bewaart eerst de oude titel, beschrijving en tags; dan de nieuwe titel."""
    bewaar.parent.mkdir(parents=True, exist_ok=True)
    al = json.loads(bewaar.read_text(encoding="utf-8")) if bewaar.exists() else {}
    al[video_id] = {k: oud.get(k) for k in ("title", "description", "tags") if k in oud}
    bewaar.write_text(json.dumps(al, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return youtube.videos().update(part="snippet",
                                   body={"id": video_id, "snippet": nieuw}).execute()


@dataclass
class Beeld:
    """Een plaatje zoals het van internet kwam, als JPEG of PNG."""

    data: bytes
    breed: int
    hoog: int
    extensie: str


def _banner(youtube, url: str, banner: str, root: Path,
            ophalen: Callable[[str], bytes]) -> tuple[Wijziging | None, str | None]:
    """YouTube zet een nieuwe banner meteen op de pagina, en wat er stond is
    daarna weg. Dus eerst de huidige ophalen: staat de onze er al, dan
    gebeurt er niets; anders wordt de huidige eerst bewaard. Lukt het ophalen
    niet, dan blijft de huidige staan."""
    pad = Path(banner)
    pad = pad if pad.is_absolute() else root / pad
    if not pad.exists():
        return None, f"banner {banner} bestaat niet; de oude blijft staan"
    regels = [f"{banner} ({pad.stat().st_size // 1024} kB) komt in plaats van de huidige"]
    huidige, bewaar = None, None
    if url:
        huidige = haal_banner(url, ophalen)
        if huidige is None:
            return None, ("de huidige banner was niet op te halen om hem te bewaren; "
                          "hij blijft staan")
        if zelfde_beeld(huidige.data, pad):
            return None, None
        bewaar = root / VORIGE_BANNER.with_suffix(huidige.extensie)
        regels.append(f"de huidige ({huidige.breed}x{huidige.hoog}) wordt eerst bewaard in "
                      f"{bewaar.relative_to(root)}")
    return Wijziging("banner", regels,
                     lambda: _vervang_banner(youtube, pad, huidige, bewaar)), None


def _ophalen(url: str) -> bytes:
    import requests

    antwoord = requests.get(url, timeout=30)
    antwoord.raise_for_status()
    return antwoord.content


def _beeld(data: bytes) -> Beeld:
    """Leest een plaatje; wat geen JPEG of PNG is, wordt PNG (dat neemt
    YouTube Studio aan als je hem ooit terug wilt zetten)."""
    from PIL import Image

    with Image.open(io.BytesIO(data)) as beeld:
        beeld.load()
        soort, (breed, hoog) = beeld.format, beeld.size
        if soort not in ("JPEG", "PNG"):
            buffer = io.BytesIO()
            beeld.save(buffer, "PNG")
            data, soort = buffer.getvalue(), "PNG"
    return Beeld(data, breed, hoog, ".jpg" if soort == "JPEG" else ".png")


def haal_banner(url: str, ophalen: Callable[[str], bytes] | None = None) -> Beeld | None:
    """De banner die nu op de pagina staat, zo groot als YouTube hem geeft;
    None als hij niet op te halen is."""
    if not url.startswith(("https://", "http://")):
        return None
    kop, _, staart = url.rpartition("/")
    basis = f"{kop}/{staart.split('=')[0]}"
    beste = None
    for maat in BANNERMATEN:
        try:
            beeld = _beeld((ophalen or _ophalen)(basis + maat))
        except Exception:                                       # noqa: BLE001
            continue
        if beste is None or beeld.breed > beste.breed:
            beste = beeld
        if beste.breed >= 2048:
            break
    return beste


def zelfde_beeld(data: bytes, pad: Path, drempel: float = 12.0) -> bool:
    """Of twee banners hetzelfde beeld zijn. YouTube slaat een banner opnieuw
    op, dus bit voor bit vergelijken kan niet: beide klein maken en kijken
    hoeveel de kleuren gemiddeld schelen, op een schaal van 0 tot 255."""
    from PIL import Image, ImageChops, ImageStat

    def klein(beeld):
        beeld = beeld.convert("RGB")
        breed, hoog = beeld.size
        if breed * 9 > hoog * 16:
            smal = hoog * 16 // 9
            beeld = beeld.crop(((breed - smal) // 2, 0, (breed + smal) // 2, hoog))
        else:
            laag = breed * 9 // 16
            beeld = beeld.crop((0, (hoog - laag) // 2, breed, (hoog + laag) // 2))
        return beeld.resize((64, 36), Image.BOX)

    try:
        with Image.open(io.BytesIO(data)) as a, Image.open(pad) as b:
            verschil = ImageChops.difference(klein(a), klein(b))
    except Exception:                                           # noqa: BLE001
        return False
    return sum(ImageStat.Stat(verschil).mean) / 3 < drempel


def _vervang_banner(youtube, pad: Path, huidige: Beeld | None, bewaar: Path | None):
    if huidige is not None and bewaar is not None:
        bewaar.parent.mkdir(parents=True, exist_ok=True)
        bewaar.write_bytes(huidige.data)
    return zet_banner(youtube, pad)


def _nog_eens_bij_unexpected_part(verzoek: Callable[[], object]) -> object:
    """Op 14-12-2026 gaf YouTube bij het eerste keer zetten van de taal een 400
    'unexpectedPart' over 'snippet', die er niet in zat; hetzelfde verzoek
    lukte meteen daarna wel. Daarom bij precies die fout één keer opnieuw."""
    try:
        return verzoek()
    except Exception as exc:                                    # noqa: BLE001
        if "unexpectedpart" not in str(exc).lower():
            raise
        return verzoek()


def _statussen(youtube, ids: list[str]) -> dict[str, dict]:
    """Zichtbaarheid per video, zoals YouTube die nu heeft."""
    statussen = {}
    for begin in range(0, len(ids), 50):
        antwoord = youtube.videos().list(part="status",
                                         id=",".join(ids[begin:begin + 50])).execute()
        for video in antwoord.get("items", []):
            statussen[video["id"]] = video.get("status", {})
    return statussen


def _aanvullen(youtube, per_titel: dict, uploads: list[dict],
               wijzigingen: list[Wijziging], notities: list[str]) -> dict[str, int]:
    """Plant voor elke afspeellijst de video's die er nog niet in staan.

    Op volgorde van verschijnen, net als bij nieuwe uploads: wat ouder is dan
    wat er al in staat, komt ervoor. Privé-proeven en verwijderde video's
    blijven erbuiten. Geeft per lijst terug hoeveel er bij komen.
    """
    wanneer = {u["id"]: str(u.get("wanneer") or "") for u in uploads}
    kandidaten = [u for u in uploads if u.get("id") and u.get("lijst") in per_titel
                  and u["id"] not in per_titel[u["lijst"]]["videos"]]
    zonder_lijst = sorted({u["lijst"] for u in uploads
                           if u.get("lijst") and u["lijst"] not in per_titel})
    for titel in zonder_lijst:
        notities.append(f'afspeellijst "{titel}" bestaat nog niet; die maakt de volgende '
                        "upload van die soort")
    if not kandidaten:
        return {}
    statussen = _statussen(youtube, [u["id"] for u in kandidaten])
    per_lijst: dict[str, list[dict]] = {}
    for upload in sorted(kandidaten, key=lambda u: wanneer[u["id"]]):
        status = statussen.get(upload["id"])
        if status is None:
            notities.append(f'"{upload["titel"]}" staat niet meer op YouTube')
            continue
        if status.get("privacyStatus") != "public" and not status.get("publishAt"):
            continue                    # een privé-proef hoort niet in een openbare lijst
        per_lijst.setdefault(upload["lijst"], []).append(upload)

    for titel, videos in per_lijst.items():
        lijst = per_titel[titel]
        ouder = [wanneer[v] for v in lijst["videos"] if wanneer.get(v)]
        lichamen = []
        for nummer, video in enumerate(videos):
            positie = sum(1 for t in ouder if t < wanneer[video["id"]]) + nummer
            lichamen.append({"snippet": {
                "playlistId": lijst["id"], "position": positie,
                "resourceId": {"kind": "youtube#video", "videoId": video["id"]}}})
        wijzigingen.append(Wijziging(
            f'afspeellijst "{titel}" aanvullen', [f"+ {v['titel']}" for v in videos],
            lambda lichamen=lichamen: _voeg_toe(youtube, lichamen)))
    return {titel: len(videos) for titel, videos in per_lijst.items()}


def _voeg_toe(youtube, lichamen: list[dict]) -> None:
    for lichaam in lichamen:
        try:
            youtube.playlistItems().insert(part="snippet", body=lichaam).execute()
        except Exception as exc:                                # noqa: BLE001
            # Een lijst die YouTube zelf sorteert, neemt geen plek aan: dan achteraan.
            if "position" not in str(exc).lower() and "manualsort" not in str(exc).lower():
                raise
            zonder = {"snippet": {k: v for k, v in lichaam["snippet"].items()
                                  if k != "position"}}
            youtube.playlistItems().insert(part="snippet", body=zonder).execute()


def zet_banner(youtube, pad: Path):
    """Uploadt de banner; channelBanners.insert zet hem ook meteen op de pagina."""
    from googleapiclient.http import MediaFileUpload

    soort = "image/png" if pad.suffix.lower() == ".png" else "image/jpeg"
    return youtube.channelBanners().insert(
        media_body=MediaFileUpload(str(pad), mimetype=soort)).execute()


def toon_plan(wijzigingen: list[Wijziging], notities: list[str]) -> list[str]:
    if not wijzigingen:
        regels = ["  Niets te veranderen: de pagina klopt met 'kanaal' in channel.yaml."]
    else:
        regels = []
        for wijziging in wijzigingen:
            regels.append(f"  - {wijziging.wat}")
            regels += [f"      {r}" for r in wijziging.regels]
    regels += [f"  (niet nu: {n})" for n in notities]
    return regels


def pas_toe(wijzigingen: list[Wijziging]) -> int:
    """Voert alles door; een fout bij het een houdt het ander niet tegen.
    Geeft het aantal mislukte veranderingen terug."""
    mislukt = 0
    for wijziging in wijzigingen:
        try:
            wijziging.uitvoeren()
        except Exception as exc:                                # noqa: BLE001
            mislukt += 1
            print(f"  MISLUKT  {wijziging.wat}: {str(exc).splitlines()[0][:300]}")
        else:
            print(f"  gedaan   {wijziging.wat}")
    return mislukt
