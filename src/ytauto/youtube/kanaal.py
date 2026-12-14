"""De kanaalpagina: wat iemand ziet die op de kanaalnaam tikt.

'ytauto kanaal' laat zien wat er nu op YouTube staat: omschrijving,
trefwoorden, banner, trailer, de rijen op de startpagina, de afspeellijsten
en of de laatste uploads als kindervideo te boek staan. Alleen lezen; dat
kost een handvol punten van het dagelijkse quotum van 10.000.
"""

from __future__ import annotations


class KanaalFout(RuntimeError):
    pass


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
            })
        pagina = antwoord.get("nextPageToken")
        if not pagina:
            return lijsten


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
