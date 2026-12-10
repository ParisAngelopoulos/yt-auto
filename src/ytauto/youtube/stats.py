"""Haalt de cijfers van gepubliceerde video's op: weergaven, likes, reacties.

Gebruikt dezelfde sleutels als het uploaden; de readonly-rechten zitten al
in het token. Eén aanroep per vijftig video's, dus dit kost vrijwel niets
van het dagelijkse YouTube-quotum.
"""

from __future__ import annotations

from ..config import Config
from ..db import Store
from .upload import build_client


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
