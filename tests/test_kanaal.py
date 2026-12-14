"""De kanaalpagina: uitlezen wat er op YouTube staat."""

import pytest

from ytauto.youtube import kanaal


class _Verzoek:
    def __init__(self, antwoord):
        self.antwoord = antwoord

    def execute(self):
        if isinstance(self.antwoord, Exception):
            raise self.antwoord
        return self.antwoord


class _Bron:
    def __init__(self, nep, naam):
        self.nep, self.naam = nep, naam

    def __getattr__(self, methode):
        def roep(**vraag):
            self.nep.aanroepen.append((self.naam, methode, vraag))
            antwoord = self.nep.antwoorden.get((self.naam, methode), {})
            if callable(antwoord):
                antwoord = antwoord(**vraag)
            return _Verzoek(antwoord)
        return roep


class NepYouTube:
    """Doet alsof het de YouTube Data API is, en onthoudt elke aanroep."""

    def __init__(self, antwoorden):
        self.antwoorden = antwoorden
        self.aanroepen = []

    def __getattr__(self, naam):
        return lambda: _Bron(self, naam)

    def geschreven(self):
        return [(bron, methode, vraag) for bron, methode, vraag in self.aanroepen
                if methode not in ("list",)]


def _kanaal(**branding):
    return {"items": [{
        "id": "UC123",
        "snippet": {"title": "Lumparty", "customUrl": "@lumparty",
                    "thumbnails": {"default": {"url": "https://yt3.example/ytc/a"}}},
        "brandingSettings": {"channel": {"title": "Lumparty", **branding}},
        "status": {"madeForKids": False, "selfDeclaredMadeForKids": False},
        "statistics": {"subscriberCount": "41", "viewCount": "1400", "videoCount": "38",
                       "hiddenSubscriberCount": False},
        "contentDetails": {"relatedPlaylists": {"uploads": "UU123"}},
    }]}


def _youtube(**branding):
    return NepYouTube({
        ("channels", "list"): _kanaal(**branding),
        ("channelSections", "list"): {"items": [
            {"id": "s2", "snippet": {"type": "singlePlaylist", "position": 1},
             "contentDetails": {"playlists": ["PLfeit"]}},
            {"id": "s1", "snippet": {"type": "popularUploads", "position": 0}},
        ]},
        ("playlists", "list"): {"items": [
            {"id": "PLfeit", "snippet": {"title": "Strange but True", "description": ""},
             "status": {"privacyStatus": "public"}, "contentDetails": {"itemCount": 6}},
        ]},
        ("playlistItems", "list"): {"items": [{"contentDetails": {"videoId": "v1"}},
                                              {"contentDetails": {"videoId": "v2"}}]},
        ("videos", "list"): {"items": [
            {"id": "v2", "snippet": {"title": "Twee", "publishedAt": "2026-12-13T18:00:00Z"},
             "status": {"privacyStatus": "public", "madeForKids": False}},
            {"id": "v1", "snippet": {"title": "Een", "publishedAt": "2026-12-14T07:00:00Z"},
             "status": {"privacyStatus": "private", "publishAt": "2026-12-15T07:00:00Z",
                        "madeForKids": False}},
        ]},
    })


def test_de_kanaalpagina_wordt_helemaal_uitgelezen():
    youtube = _youtube(description="Old tales.", keywords="folklore myths",
                       unsubscribedTrailer="v2", country="NL")
    stand = kanaal.lees_kanaal(youtube)

    assert (stand["titel"], stand["handle"], stand["id"]) == ("Lumparty", "@lumparty", "UC123")
    assert stand["omschrijving"] == "Old tales."
    assert stand["trefwoorden"] == "folklore myths"
    assert (stand["trailer"], stand["land"]) == ("v2", "NL")
    assert stand["voor_kinderen"] is False
    # Wat er in brandingSettings.channel staat, gaat bij bijwerken mee terug.
    assert stand["instellingen"]["unsubscribedTrailer"] == "v2"
    assert [s["type"] for s in stand["secties"]] == ["popularUploads", "singlePlaylist"]
    # In de volgorde van de uploads-lijst, niet die van het antwoord.
    assert [v["id"] for v in stand["laatste"]] == ["v1", "v2"]
    assert stand["laatste"][0]["wanneer"] == "2026-12-15T07:00:00Z"
    assert youtube.geschreven() == []          # alleen lezen


def test_de_stand_is_leesbaar():
    tekst = "\n".join(kanaal.toon(kanaal.lees_kanaal(_youtube(description="Old tales."))))
    assert "Lumparty  @lumparty" in tekst
    assert "41 abonnees, 1.400 weergaven, 38 video's" in tekst
    assert "Voor kinderen : nee" in tekst
    assert "2. singlePlaylist: Strange but True" in tekst
    assert "(geen omschrijving)" in tekst
    assert "2026-12-15 07:00  private  kinderen: nee  Een" in tekst


def test_een_leeg_kanaal_zegt_wat_er_ontbreekt():
    youtube = NepYouTube({("channels", "list"): _kanaal()})
    tekst = "\n".join(kanaal.toon(kanaal.lees_kanaal(youtube)))
    assert "Omschrijving  :\n    (leeg)" in tekst
    assert "Trefwoorden   : geen" in tekst
    assert "geen eigen rijen" in tekst


def test_zonder_kanaal_een_duidelijke_fout():
    with pytest.raises(kanaal.KanaalFout, match="Geen kanaal"):
        kanaal.lees_kanaal(NepYouTube({("channels", "list"): {"items": []}}))
