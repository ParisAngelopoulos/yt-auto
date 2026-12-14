"""Uploadt een afgemonteerde video naar YouTube.

Er wordt bewust met een refresh token gewerkt en niet met de browser-flow:
de pipeline moet 's nachts kunnen draaien zonder dat er iemand op een knop
klikt. Het token haal je één keer op met scripts/get_youtube_token.py.
"""

from __future__ import annotations

import os
import time
from datetime import datetime, timezone
from pathlib import Path

from ..config import Config
from ..scripting.blueprint import Blueprint

TOKEN_URI = "https://oauth2.googleapis.com/token"
# Wat scripts/get_youtube_token.py vraagt. upload en readonly zijn genoeg om
# te uploaden en cijfers op te halen; force-ssl is nodig voor afspeellijsten
# en yt-analytics.readonly voor kijkduur. Een token van voor die laatste twee
# blijft werken: dan slaat de pipeline de afspeellijst over.
SCOPES = ["https://www.googleapis.com/auth/youtube.upload",
          "https://www.googleapis.com/auth/youtube.readonly",
          "https://www.googleapis.com/auth/youtube.force-ssl",
          "https://www.googleapis.com/auth/yt-analytics.readonly"]
MAX_ATTEMPTS = 4
# Wat elk recht in gewone taal betekent, voor 'ytauto check'.
RIGHTS = {
    "https://www.googleapis.com/auth/youtube.upload": "uploaden",
    "https://www.googleapis.com/auth/youtube.readonly": "cijfers lezen",
    "https://www.googleapis.com/auth/youtube.force-ssl": "afspeellijsten beheren",
    "https://www.googleapis.com/auth/yt-analytics.readonly": "kijkduur lezen",
}
TOKENINFO_URL = "https://oauth2.googleapis.com/tokeninfo"


class UploadError(RuntimeError):
    pass


def build_client(cfg: Config):
    """De YouTube Data API: uploaden, afspeellijsten, weergaven."""
    credentials = _credentials(cfg)
    from googleapiclient.discovery import build

    return build("youtube", "v3", credentials=credentials, cache_discovery=False)


def build_analytics_client(cfg: Config):
    """YouTube Analytics: kijkduur per video. Hetzelfde token als het uploaden,
    maar alleen bruikbaar als dat token yt-analytics.readonly mag."""
    credentials = _credentials(cfg)
    from googleapiclient.discovery import build

    return build("youtubeAnalytics", "v2", credentials=credentials, cache_discovery=False)


def _credentials(cfg: Config):
    try:
        from google.oauth2.credentials import Credentials
        import googleapiclient.discovery  # noqa: F401
    except ImportError as exc:                                  # pragma: no cover
        raise UploadError(
            "Google-packages ontbreken. Draai: pip install -r requirements.txt"
        ) from exc

    secrets = cfg.secrets
    if not secrets.can_upload():
        raise UploadError(
            "YouTube-gegevens ontbreken. Nodig zijn YOUTUBE_CLIENT_ID, "
            "YOUTUBE_CLIENT_SECRET en YOUTUBE_REFRESH_TOKEN. Draai "
            "scripts/get_youtube_token.py om ze op te halen."
        )

    # Bewust zonder scopes: dan vraagt het vernieuwen geen bepaalde rechten
    # en krijgt het toegangstoken alles wat het refresh token mag. Met een
    # vaste lijst zou een oud token (zonder afspeellijsten) niet meer
    # vernieuwen, en een nieuw token alleen de rechten uit die lijst krijgen.
    return Credentials(
        token=None,
        refresh_token=secrets.youtube_refresh_token,
        client_id=secrets.youtube_client_id,
        client_secret=secrets.youtube_client_secret,
        token_uri=TOKEN_URI,
    )


PRIVACY = ("public", "unlisted", "private")


def privacy_status(cfg: Config) -> str:
    """Zichtbaarheid van de upload. YTAUTO_PRIVACY gaat voor de config,
    zodat je één keer privé kunt testen zonder de instelling te wijzigen."""
    keuze = os.getenv("YTAUTO_PRIVACY", "").strip().lower()
    if keuze in PRIVACY:
        return keuze
    return str(cfg.publish.get("privacy_status", "public"))


def build_body(cfg: Config, bp: Blueprint, publish_at: datetime | None = None) -> dict:
    publish = cfg.publish
    description = bp.description.strip()

    body = {
        "snippet": {
            # YouTube weigert < en > in titel en beschrijving.
            "title": _no_brackets(bp.title)[:100],
            "description": _no_brackets(description)[:4900],
            "tags": [t[:30] for t in bp.tags][:15],
            "categoryId": str(publish.get("category_id", "27")),
            "defaultLanguage": cfg.channel.get("language", "en"),
            "defaultAudioLanguage": cfg.channel.get("language", "en"),
        },
        "status": {
            "privacyStatus": privacy_status(cfg),
            # Verplicht voor kindercontent. YouTube schakelt hiermee zelf
            # reacties, meldingen en gepersonaliseerde advertenties uit.
            "selfDeclaredMadeForKids": bool(publish.get("made_for_kids", True)),
            "embeddable": True,
            "license": "youtube",
        },
    }
    if publish_at is not None:
        # Ingepland: YouTube houdt hem privé en zet hem zelf op dat moment online.
        body["status"]["privacyStatus"] = "private"
        body["status"]["publishAt"] = publish_at.astimezone(timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ")
    return body


def _no_brackets(tekst: str) -> str:
    return tekst.replace("<", "").replace(">", "")


def playlist_title(cfg: Config, bp: Blueprint) -> str:
    """In welke afspeellijst deze upload hoort (publish.playlists), of leeg."""
    return playlist_for(cfg, bp.shorts, bp.genre)


def playlist_for(cfg: Config, shorts: bool, genre: str | None) -> str:
    lijsten = cfg.publish.get("playlists") or {}
    per_soort = lijsten.get("short" if shorts else "video") or {}
    return _no_brackets(str(per_soort.get(genre or "folklore") or "")).strip()[:150]


def playlist_description(cfg: Config, titel: str) -> str:
    """De omschrijving van een afspeellijst uit 'kanaal' -> 'playlists'."""
    lijsten = (cfg.raw.get("kanaal") or {}).get("playlists") or {}
    return _no_brackets(str(lijsten.get(titel) or "")).strip()[:5000]


def _find_playlist(youtube, titel: str) -> str | None:
    pagina = None
    while True:
        antwoord = youtube.playlists().list(part="snippet", mine=True, maxResults=50,
                                            pageToken=pagina).execute()
        for lijst in antwoord.get("items", []):
            if lijst.get("snippet", {}).get("title", "").strip() == titel:
                return lijst["id"]
        pagina = antwoord.get("nextPageToken")
        if not pagina:
            return None


def add_to_playlist(cfg: Config, youtube, bp: Blueprint, video_id: str) -> str | None:
    """Zet de upload in de afspeellijst van zijn soort; maakt die zo nodig aan.

    Mag nooit een upload laten mislukken. Een token zonder de rechten voor
    afspeellijsten, een vol quotum of een haperende verbinding: dan staat
    de video er gewoon, alleen niet in de lijst.
    """
    titel = playlist_title(cfg, bp)
    if not titel:
        return None
    if privacy_status(cfg) != "public":
        # Een proef of privé-upload hoort niet in een openbare lijst.
        return None
    try:
        lijst_id = _find_playlist(youtube, titel)
        if lijst_id is None:
            snippet = {"title": titel, "defaultLanguage": cfg.channel.get("language", "en")}
            # Dezelfde omschrijving die 'ytauto kanaal --toepassen' zou zetten.
            omschrijving = playlist_description(cfg, titel)
            if omschrijving:
                snippet["description"] = omschrijving
            lijst_id = youtube.playlists().insert(part="snippet,status", body={
                "snippet": snippet,
                "status": {"privacyStatus": "public"},
            }).execute()["id"]
            print(f"  nieuwe afspeellijst: {titel}")
        youtube.playlistItems().insert(part="snippet", body={"snippet": {
            "playlistId": lijst_id,
            "resourceId": {"kind": "youtube#video", "videoId": video_id},
        }}).execute()
    except Exception as exc:                                    # noqa: BLE001
        melding = str(exc)
        if "insufficient" in melding.lower() or "scope" in melding.lower():
            print("  afspeellijst overgeslagen: het YouTube-token mag nog geen "
                  "afspeellijsten beheren. Haal een nieuw token op met "
                  "scripts/get_youtube_token.py.")
        else:
            print(f"  afspeellijst niet bijgewerkt: {melding.splitlines()[0][:160]}")
        return None
    print(f"  in afspeellijst: {titel}")
    return lijst_id


def upload_video(
    cfg: Config,
    bp: Blueprint,
    video_path: Path,
    thumbnail_path: Path | None = None,
    publish_at: datetime | None = None,
) -> str:
    from googleapiclient.errors import HttpError
    from googleapiclient.http import MediaFileUpload

    youtube = build_client(cfg)
    media = MediaFileUpload(str(video_path), chunksize=8 * 1024 * 1024,
                            resumable=True, mimetype="video/mp4")

    request = youtube.videos().insert(
        part="snippet,status", body=build_body(cfg, bp, publish_at), media_body=media,
    )

    response = None
    attempt = 0
    while response is None:
        try:
            status, response = request.next_chunk()
            if status:
                print(f"  uploaden: {int(status.progress() * 100)}%")
        except HttpError as exc:
            if exc.resp.status in (500, 502, 503, 504) and attempt < MAX_ATTEMPTS:
                attempt += 1
                time.sleep(2 ** attempt)
                continue
            raise UploadError(f"YouTube weigerde de upload: {exc}") from exc

    video_id = response["id"]
    if publish_at is not None:
        print(f"  ingepland voor {publish_at:%Y-%m-%d %H:%M} UTC: https://youtu.be/{video_id}")
    else:
        print(f"  gepubliceerd: https://youtu.be/{video_id}")

    if thumbnail_path and thumbnail_path.exists():
        try:
            youtube.thumbnails().set(
                videoId=video_id,
                media_body=MediaFileUpload(str(thumbnail_path), mimetype="image/jpeg"),
            ).execute()
        except HttpError as exc:
            # Een eigen thumbnail vereist een geverifieerd kanaal. Zonder die
            # verificatie mislukt alleen deze stap; de video staat er wel.
            print(f"  thumbnail niet geplaatst ({exc.resp.status}). "
                  "Kanaal moet daarvoor geverifieerd zijn.")

    add_to_playlist(cfg, youtube, bp, video_id)
    return video_id


def check_credentials(cfg: Config) -> dict:
    """Kijkt of het kanaal bereikbaar is. Voor de bedieningspagina."""
    if not cfg.secrets.can_upload():
        return {"ok": False, "reason": "Geen YouTube-gegevens in .env"}
    try:
        youtube = build_client(cfg)
        response = youtube.channels().list(part="snippet", mine=True).execute()
    except Exception as exc:                                    # noqa: BLE001
        melding = str(exc)
        if "invalid_grant" in melding:
            return {"ok": False, "reason": (
                "Het refresh token werkt niet meer. Staat je app in de Google "
                "Cloud Console nog op 'Testing'? Dan verloopt hij na 7 dagen. "
                "Zet de publishing status op 'In production' en haal met "
                "scripts/get_youtube_token.py een nieuw token op.")}
        if "invalid_client" in melding:
            return {"ok": False, "reason": "Client id of secret klopt niet."}
        if "accessNotConfigured" in melding or "has not been used" in melding:
            return {"ok": False, "reason": "YouTube Data API v3 staat nog uit "
                                           "in je Google Cloud-project."}
        return {"ok": False, "reason": melding.splitlines()[0][:180]}

    items = response.get("items", [])
    if not items:
        return {"ok": False, "reason": "Geen kanaal gevonden bij dit account"}
    info = {"ok": True, "channel": items[0]["snippet"]["title"]}
    try:
        heeft = token_scopes(cfg)
    except Exception:                                           # noqa: BLE001
        return info                     # de rechten zijn extra; het kanaal werkt
    info["rights"] = [naam for scope, naam in RIGHTS.items() if scope in heeft]
    info["missing"] = [naam for scope, naam in RIGHTS.items() if scope not in heeft]
    return info


def token_scopes(cfg: Config) -> set[str]:
    """Welke rechten het refresh token echt geeft, volgens Google zelf.

    Vernieuwt het toegangstoken en vraagt Google welke rechten erbij horen.
    Zo zie je zonder iets te uploaden of afspeellijsten werken.
    """
    import requests
    from google.auth.transport.requests import Request

    credentials = _credentials(cfg)
    credentials.refresh(Request())
    antwoord = requests.get(TOKENINFO_URL, params={"access_token": credentials.token},
                            timeout=30)
    antwoord.raise_for_status()
    return set(str(antwoord.json().get("scope", "")).split())
