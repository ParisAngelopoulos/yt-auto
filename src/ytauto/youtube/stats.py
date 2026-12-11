"""Haalt de cijfers van gepubliceerde video's op: weergaven, likes, reacties,
en uit YouTube Analytics hoe lang kijkers gemiddeld bleven.

Gebruikt dezelfde sleutels als het uploaden; de readonly-rechten zitten al
in het token. Eén aanroep per vijftig video's, dus dit kost vrijwel niets
van het dagelijkse YouTube-quotum. De kijkduur is één aanroep extra, met een
eigen quotum, en werkt pas met een token dat yt-analytics.readonly mag.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

from ..config import Config
from ..db import Store
from .upload import build_analytics_client, build_client

# YouTube Analytics geeft per keer de 200 meest bekeken video's. Wat daarbuiten
# valt, liep zo slecht dat de kijkduur weinig toevoegt.
MAX_VIDEOS = 200


def refresh_stats(cfg: Config, store: Store | None = None) -> int:
    """Werkt de cijfers bij in de database. Geeft het aantal video's terug."""
    store = store or Store()
    ids = [row["video_id"] for row in store.published_videos() if row["video_id"]]
    if not ids:
        return 0
    youtube = build_client(cfg)
    bijgewerkt = 0
    for begin in range(0, len(ids), 50):
        antwoord = youtube.videos().list(part="statistics",
                                         id=",".join(ids[begin:begin + 50])).execute()
        for item in antwoord.get("items", []):
            cijfers = item.get("statistics", {})
            store.save_stats(item["id"], int(cijfers.get("viewCount", 0)),
                             int(cijfers.get("likeCount", 0)),
                             int(cijfers.get("commentCount", 0)))
            bijgewerkt += 1
    return bijgewerkt


def refresh_watch_time(cfg: Config, store: Store | None = None,
                       today: date | None = None) -> int:
    """Werkt de kijkduur bij: gemiddeld bekeken seconden en percentage per video.

    Over de hele tijd dat de video's online staan. Een Short die vaak
    herhaald wordt, kan boven de 100% uitkomen. Geeft het aantal video's terug.
    """
    store = store or Store()
    rijen = [r for r in store.published_videos() if r["video_id"]]
    if not rijen:
        return 0
    eigen = {r["video_id"] for r in rijen}
    begin = min(str(r["published_at"])[:10] for r in rijen)
    eind = (today or datetime.now(timezone.utc).date()).isoformat()
    antwoord = build_analytics_client(cfg).reports().query(
        ids="channel==MINE", startDate=min(begin, eind), endDate=eind,
        metrics="views,averageViewDuration,averageViewPercentage",
        dimensions="video", sort="-views", maxResults=MAX_VIDEOS,
    ).execute()
    kolommen = [kolom.get("name") for kolom in antwoord.get("columnHeaders") or []]
    bijgewerkt = 0
    for rij in antwoord.get("rows") or []:
        waarden = dict(zip(kolommen, rij))
        video = waarden.get("video")
        seconden = waarden.get("averageViewDuration")
        deel = waarden.get("averageViewPercentage")
        if video not in eigen or seconden is None or deel is None:
            continue
        store.save_watch_time(video, float(seconden), float(deel))
        bijgewerkt += 1
    return bijgewerkt


def watch_time_problem(exc: Exception) -> str:
    """Wat er misging bij de kijkduur, in een zin die zegt wat je eraan doet."""
    melding = str(exc)
    klein = melding.lower()
    if "insufficient" in klein or "scope" in klein:
        return ("het YouTube-token mag de kijkduur nog niet lezen. Haal een nieuw "
                "token op met scripts/get_youtube_token.py.")
    if "accessnotconfigured" in klein or "has not been used" in klein or "disabled" in klein:
        return ("de YouTube Analytics API staat nog uit in je Google Cloud-project. "
                "Zet hem aan bij APIs & Services > Library.")
    return (melding.splitlines() or [""])[0][:180]
