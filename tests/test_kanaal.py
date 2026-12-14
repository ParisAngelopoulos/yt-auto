"""De kanaalpagina: uitlezen wat er op YouTube staat."""

import io
import json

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


# ---------------------------------------------------------------------------
#  Bijwerken volgens channel.yaml
# ---------------------------------------------------------------------------

from pathlib import Path
from types import SimpleNamespace

from ytauto.config import load_config
from ytauto.youtube import upload


def _cfg(**kanaal_instellingen):
    return SimpleNamespace(raw={"kanaal": kanaal_instellingen}, channel={"language": "en"})


def _stand(**over):
    stand = {
        "id": "UC123", "instellingen": {"title": "Lumparty", "description": "Subscribe;)",
                                         "country": "NL", "defaultLanguage": "en"},
        "secties": [{"id": f"s{i}", "type": "channelsectiontypeundefined", "titel": "",
                     "positie": i, "lijsten": []} for i in range(5)]
        + [{"id": "s5", "type": "recentuploads", "titel": "", "positie": 5, "lijsten": []}],
        "afspeellijsten": [
            {"id": "PLfeit", "titel": "Strange but True", "omschrijving": "", "taal": "",
             "zichtbaarheid": "public", "aantal": 1, "videos": ["v3"]},
            {"id": "PLmys", "titel": "Mysteries in a Minute", "omschrijving": "", "taal": "",
             "zichtbaarheid": "public", "aantal": 0, "videos": []},
        ],
    }
    stand.update(over)
    return stand


def _uitvoeren(wijzigingen):
    for wijziging in wijzigingen:
        wijziging.uitvoeren()


def test_de_omschrijving_gaat_erop_en_de_rest_blijft_staan():
    youtube = NepYouTube({})
    wens = kanaal.gewenst(_cfg(description="Old tales.", keywords=["folklore", "folk tales"]))
    wijzigingen, _ = kanaal.plan(youtube, _stand(), wens, Path("."))
    _uitvoeren(wijzigingen)

    bron, methode, vraag = youtube.geschreven()[0]
    assert (bron, methode, vraag["part"]) == ("channels", "update", "brandingSettings")
    assert vraag["body"]["brandingSettings"]["channel"] == {
        "description": "Old tales.", "keywords": 'folklore "folk tales"',
        "defaultLanguage": "en",
        "country": "NL",                # niet in channel.yaml, dus blijft zoals het was
    }
    assert vraag["body"]["id"] == "UC123"
    regels = "\n".join(kanaal.toon_plan(wijzigingen, []))
    assert "omschrijving, was: Subscribe;)" in regels and "| Old tales." in regels


def test_de_trailer_gaat_apart_zodat_een_weigering_de_rest_niet_tegenhoudt():
    youtube = NepYouTube({})
    wens = kanaal.gewenst(_cfg(description="Old tales.", trailer="BPKS7AWOVsg"))
    wijzigingen, _ = kanaal.plan(youtube, _stand(), wens, Path("."))
    assert [w.wat for w in wijzigingen][:2] == ["kanaalinstellingen",
                                                "trailer voor wie nog niet geabonneerd is"]
    _uitvoeren(wijzigingen[1:2])
    kanaal_na = youtube.geschreven()[0][2]["body"]["brandingSettings"]["channel"]
    assert kanaal_na["unsubscribedTrailer"] == "BPKS7AWOVsg"
    assert kanaal_na["description"] == "Old tales."       # de rest gaat mee


def test_een_afspeellijst_krijgt_een_omschrijving_met_titel_en_taal():
    youtube = NepYouTube({})
    wens = kanaal.gewenst(_cfg(playlists={"Strange but True": "One fact a day.",
                                          "True Mysteries": "Long mysteries."}))
    wijzigingen, notities = kanaal.plan(youtube, _stand(), wens, Path("."))
    _uitvoeren(wijzigingen)
    assert youtube.geschreven() == [("playlists", "update", {"part": "snippet", "body": {
        "id": "PLfeit", "snippet": {"title": "Strange but True",
                                    "description": "One fact a day.",
                                    "defaultLanguage": "en"}}})]
    assert any("True Mysteries" in n and "bestaat nog niet" in n for n in notities)


def test_rijen_komen_bovenaan_en_lege_lijsten_wachten():
    youtube = NepYouTube({})
    wens = kanaal.gewenst(_cfg(shelves=["Strange but True", "Mysteries in a Minute"]))
    wijzigingen, notities = kanaal.plan(youtube, _stand(), wens, Path("."))
    _uitvoeren(wijzigingen)
    assert youtube.geschreven() == [("channelSections", "insert", {
        "part": "snippet,contentDetails",
        "body": {"snippet": {"type": "singlePlaylist", "position": 1},
                 "contentDetails": {"playlists": ["PLfeit"]}}})]
    assert any("Mysteries in a Minute" in n and "video's heeft" in n for n in notities)


def test_een_rij_die_er_al_is_komt_er_niet_nog_een_keer():
    stand = _stand()
    stand["secties"].append({"id": "s6", "type": "singleplaylist", "titel": "", "positie": 1,
                             "lijsten": ["PLfeit"]})
    wens = kanaal.gewenst(_cfg(shelves=["Strange but True"]))
    wijzigingen, notities = kanaal.plan(NepYouTube({}), stand, wens, Path("."))
    assert wijzigingen == [] and notities == []
    assert "Niets te veranderen" in kanaal.toon_plan([], [])[0]


def test_niet_meer_dan_tien_rijen():
    stand = _stand()
    stand["secties"] += [{"id": f"x{i}", "type": "recentuploads", "titel": "", "positie": 6 + i,
                          "lijsten": []} for i in range(4)]
    wens = kanaal.gewenst(_cfg(shelves=["Strange but True"]))
    wijzigingen, notities = kanaal.plan(NepYouTube({}), stand, wens, Path("."))
    assert wijzigingen == []
    assert any("hooguit 10 rijen" in n for n in notities)


def test_oudere_videos_komen_op_volgorde_in_de_lijst_van_hun_soort():
    youtube = NepYouTube({("videos", "list"): {"items": [
        {"id": "v1", "status": {"privacyStatus": "public"}},
        {"id": "v2", "status": {"privacyStatus": "private"}},        # privé-proef
        {"id": "v4", "status": {"privacyStatus": "private", "publishAt": "2026-12-15T07:00:00Z"}},
        {"id": "m1", "status": {"privacyStatus": "public"}},
    ]}})
    uploads = [
        {"id": "v1", "titel": "Oud feit", "wanneer": "2026-12-10T07:00:00", "lijst": "Strange but True"},
        {"id": "v2", "titel": "Proef", "wanneer": "2026-12-11T07:00:00", "lijst": "Strange but True"},
        {"id": "v3", "titel": "Staat er al", "wanneer": "2026-12-12T07:00:00", "lijst": "Strange but True"},
        {"id": "v4", "titel": "Ingepland", "wanneer": "2026-12-15T07:00:00", "lijst": "Strange but True"},
        {"id": "v9", "titel": "Weg", "wanneer": "2026-12-13T07:00:00", "lijst": "Strange but True"},
        {"id": "m1", "titel": "Mysterie", "wanneer": "2026-12-11T18:00:00", "lijst": "Mysteries in a Minute"},
        {"id": "x1", "titel": "Lang", "wanneer": "2026-12-11T12:00:00", "lijst": "True Mysteries"},
    ]
    wens = kanaal.gewenst(_cfg(shelves=["Mysteries in a Minute"]))
    wijzigingen, notities = kanaal.plan(youtube, _stand(), wens, Path("."), uploads)
    assert [w.wat for w in wijzigingen] == [
        'afspeellijst "Strange but True" aanvullen',
        'afspeellijst "Mysteries in a Minute" aanvullen',
        'rij "Mysteries in a Minute" op de startpagina',      # nu er een video in komt
    ]
    _uitvoeren(wijzigingen[:1])
    toegevoegd = [(v["body"]["snippet"]["resourceId"]["videoId"], v["body"]["snippet"]["position"])
                  for _, methode, v in youtube.geschreven() if methode == "insert"]
    # v1 is ouder dan v3 (al in de lijst): ervoor. v4 is nieuwer: erachter.
    assert toegevoegd == [("v1", 0), ("v4", 2)]
    assert any('"Weg" staat niet meer op YouTube' in n for n in notities)
    assert any('"True Mysteries" bestaat nog niet' in n for n in notities)


def test_een_lijst_die_geen_plek_aanneemt_krijgt_de_video_achteraan():
    pogingen = []

    def insert(**vraag):
        pogingen.append(vraag["body"]["snippet"].get("position"))
        if len(pogingen) == 1:
            return RuntimeError("manualSortRequired: the playlist is not sorted manually")
        return {}

    youtube = NepYouTube({("playlistItems", "insert"): insert})
    kanaal._voeg_toe(youtube, [{"snippet": {"playlistId": "PL", "position": 0,
                                            "resourceId": {"kind": "youtube#video",
                                                           "videoId": "v1"}}}])
    assert pogingen == [0, None]


def test_bij_toepassen_houdt_een_fout_de_rest_niet_tegen(capsys):
    gedaan = []

    def mislukt():
        raise RuntimeError("quotaExceeded")

    wijzigingen = [kanaal.Wijziging("een", [], mislukt),
                   kanaal.Wijziging("twee", [], lambda: gedaan.append("twee"))]
    assert kanaal.pas_toe(wijzigingen) == 1
    assert gedaan == ["twee"]
    uit = capsys.readouterr().out
    assert "MISLUKT  een: quotaExceeded" in uit and "gedaan   twee" in uit


def test_een_banner_alleen_als_hij_er_is(tmp_path):
    (tmp_path / "banner.jpg").write_bytes(b"\xff\xd8" + b"0" * 4096)
    wijzigingen, notities = kanaal.plan(NepYouTube({}), _stand(),
                                        kanaal.gewenst(_cfg(banner="banner.jpg")), tmp_path)
    assert [w.wat for w in wijzigingen] == ["banner"]
    wijzigingen, notities = kanaal.plan(NepYouTube({}), _stand(),
                                        kanaal.gewenst(_cfg(banner="weg.jpg")), tmp_path)
    assert wijzigingen == [] and "de oude blijft staan" in notities[0]


def _jpeg(kleur, maat=(2560, 1440), kwaliteit=90, streep=None):
    from PIL import Image, ImageDraw

    beeld = Image.new("RGB", maat, kleur)
    if streep:
        ImageDraw.Draw(beeld).rectangle((0, 0, maat[0] // 3, maat[1]), fill=streep)
    buffer = io.BytesIO()
    beeld.save(buffer, "JPEG", quality=kwaliteit)
    return buffer.getvalue()


def test_de_huidige_banner_wordt_eerst_bewaard(tmp_path):
    (tmp_path / "banner.jpg").write_bytes(_jpeg((20, 30, 60), streep=(200, 160, 60)))
    oud = _jpeg((180, 40, 40))
    gevraagd = []

    def ophalen(url):
        gevraagd.append(url)
        return oud

    youtube = NepYouTube({})
    wijzigingen, notities = kanaal.plan(
        youtube, _stand(banner="https://yt3.example/abc"),
        kanaal.gewenst(_cfg(banner="banner.jpg")), tmp_path, ophalen=ophalen)
    assert [w.wat for w in wijzigingen] == ["banner"] and notities == []
    assert gevraagd == ["https://yt3.example/abc=s0"]
    assert "out/kanaal/vorige-banner.jpg" in wijzigingen[0].regels[1]
    _uitvoeren(wijzigingen)
    assert (tmp_path / "out" / "kanaal" / "vorige-banner.jpg").read_bytes() == oud
    assert [(bron, methode) for bron, methode, _ in youtube.geschreven()] == \
        [("channelBanners", "insert")]


def test_staat_de_banner_er_al_dan_gebeurt_er_niets(tmp_path):
    (tmp_path / "banner.jpg").write_bytes(_jpeg((20, 30, 60), streep=(200, 160, 60)))
    # Zoals YouTube hem teruggeeft: opnieuw opgeslagen, kleiner en slechter.
    van_youtube = _jpeg((20, 30, 60), maat=(1280, 720), kwaliteit=60, streep=(200, 160, 60))
    wijzigingen, notities = kanaal.plan(
        NepYouTube({}), _stand(banner="https://yt3.example/abc"),
        kanaal.gewenst(_cfg(banner="banner.jpg")), tmp_path, ophalen=lambda url: van_youtube)
    assert wijzigingen == [] and notities == []


def test_zonder_kopie_van_de_huidige_geen_nieuwe_banner(tmp_path):
    (tmp_path / "banner.jpg").write_bytes(_jpeg((20, 30, 60)))

    def ophalen(url):
        raise OSError("geen verbinding")

    youtube = NepYouTube({})
    wijzigingen, notities = kanaal.plan(
        youtube, _stand(banner="https://yt3.example/abc"),
        kanaal.gewenst(_cfg(banner="banner.jpg")), tmp_path, ophalen=ophalen)
    assert wijzigingen == [] and "blijft staan" in notities[0]
    assert youtube.geschreven() == []


def test_haal_banner_neemt_het_origineel_en_maakt_er_png_van():
    from PIL import Image

    webp = io.BytesIO()
    Image.new("RGB", (2560, 1440), (1, 2, 3)).save(webp, "WEBP")
    gevraagd = []

    def ophalen(url):
        gevraagd.append(url)
        if url.endswith("=s0"):
            return webp.getvalue()
        raise AssertionError("niet nodig")

    beeld = kanaal.haal_banner("https://yt3.example/abc=w1060-fcrop64=1,0-k", ophalen)
    assert gevraagd == ["https://yt3.example/abc=s0"]
    assert (beeld.breed, beeld.hoog, beeld.extensie) == (2560, 1440, ".png")
    assert Image.open(io.BytesIO(beeld.data)).format == "PNG"
    assert kanaal.haal_banner("geen-link", ophalen) is None


def test_trefwoorden_zoals_youtube_ze_wil():
    assert kanaal.trefwoorden_tekst(["folklore", "folk tales", "folklore", 'a "b"', "<x>"]) == \
        'folklore "folk tales" "a b" x'
    lang = kanaal.trefwoorden_tekst([f"woord{i}" for i in range(200)])
    assert len(lang) <= 500 and lang.endswith(lang.split()[-1])


def test_een_video_krijgt_een_nieuwe_titel_en_de_oude_wordt_eerst_bewaard(tmp_path):
    oud = {"title": "He Cheated Death by Turning the Bed Around", "description": "Een verhaal.",
           "tags": ["grimm"], "categoryId": "24", "defaultAudioLanguage": "en",
           "channelId": "UC123", "thumbnails": {"default": {"url": "x"}}}
    youtube = NepYouTube({("videos", "list"): {"items": [
        {"id": "PZ7", "snippet": oud},
        {"id": "AQN", "snippet": {"title": "The City of Brass: Al goed", "categoryId": "24"}},
    ]}})
    wens = kanaal.gewenst(_cfg(titels={
        "PZ7": "Godfather Death:   The Grimm Tale of the Doctor Who Cheated Death",
        "AQN": "The City of Brass: Al goed",
        "WEG": "Bestaat niet meer"}))
    wijzigingen, notities = kanaal.plan(youtube, _stand(), wens, tmp_path)

    assert [w.wat for w in wijzigingen] == ['titel van "He Cheated Death by Turning the Bed Around"']
    assert wijzigingen[0].regels == ["wordt: Godfather Death: The Grimm Tale of the Doctor Who "
                                     "Cheated Death"]
    assert any("WEG staat niet (meer) op YouTube" in n for n in notities)
    _uitvoeren(wijzigingen)
    (bron, methode, vraag), = youtube.geschreven()
    assert (bron, methode, vraag["part"]) == ("videos", "update", "snippet")
    # Alles wat er stond gaat mee terug, behalve wat alleen YouTube schrijft.
    assert vraag["body"] == {"id": "PZ7", "snippet": {
        "title": "Godfather Death: The Grimm Tale of the Doctor Who Cheated Death",
        "description": "Een verhaal.", "tags": ["grimm"], "categoryId": "24",
        "defaultAudioLanguage": "en"}}
    bewaard = json.loads((tmp_path / kanaal.VORIGE_TITELS).read_text(encoding="utf-8"))
    assert bewaard == {"PZ7": {"title": "He Cheated Death by Turning the Bed Around",
                               "description": "Een verhaal.", "tags": ["grimm"]}}


def test_de_kanaalpagina_van_dit_kanaal_past():
    wens = kanaal.gewenst(load_config())
    assert 0 < len(wens["omschrijving"]) <= kanaal.MAX_OMSCHRIJVING
    assert "Strange but True" in wens["omschrijving"]
    assert 0 < len(wens["trefwoorden"]) <= kanaal.MAX_TREFWOORDEN
    # Elke afspeellijst uit publish.playlists heeft een omschrijving en een rij.
    lijsten = {t for soort in load_config().publish["playlists"].values() for t in soort.values()}
    assert lijsten == set(wens["afspeellijsten"]) == set(wens["rijen"])
    # De lange video's: de naam waarop mensen zoeken vooraan, binnen de grens.
    assert wens["titels"] and all(0 < len(t) <= 70 and ": " in t for t in wens["titels"].values())


def test_een_nieuwe_afspeellijst_krijgt_meteen_zijn_omschrijving(monkeypatch):
    cfg = load_config()
    youtube = NepYouTube({("playlists", "list"): {"items": []},
                          ("playlists", "insert"): {"id": "PLnieuw"}})
    monkeypatch.setattr(upload, "privacy_status", lambda cfg: "public")
    bp = SimpleNamespace(shorts=True, genre="mystery")
    assert upload.add_to_playlist(cfg, youtube, bp, "vid1") == "PLnieuw"
    snippet = [v for b, m, v in youtube.geschreven() if b == "playlists"][0]["body"]["snippet"]
    assert snippet["title"] == "Mysteries in a Minute"
    assert snippet["description"].startswith("Real mysteries")


def test_de_vreemde_400_van_youtube_krijgt_een_tweede_kans():
    pogingen = []

    def update(**vraag):
        pogingen.append(vraag["part"])
        if len(pogingen) == 1:
            return RuntimeError("<HttpError 400 returned \"'snippet'\". Details: "
                                "\"[{'reason': 'unexpectedPart'}]\">")
        return {}

    youtube = NepYouTube({("channels", "update"): update})
    wens = kanaal.gewenst(_cfg(description="Old tales."))
    wijzigingen, _ = kanaal.plan(youtube, _stand(), wens, Path("."))
    assert kanaal.pas_toe(wijzigingen) == 0
    assert pogingen == ["brandingSettings", "brandingSettings"]


def test_een_andere_fout_wordt_niet_herhaald():
    pogingen = []

    def update(**vraag):
        pogingen.append(1)
        return RuntimeError("quotaExceeded")

    youtube = NepYouTube({("channels", "update"): update})
    wens = kanaal.gewenst(_cfg(description="Old tales."))
    wijzigingen, _ = kanaal.plan(youtube, _stand(), wens, Path("."))
    assert kanaal.pas_toe(wijzigingen) == 1
    assert pogingen == [1]
