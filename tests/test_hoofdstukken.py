"""Hoofdstukken in de beschrijving en afspeellijsten bij het uploaden.

YouTube wordt niet aangeroepen: een nagebootste client houdt bij wat er
gevraagd wordt.
"""

import json
from types import SimpleNamespace

import pytest

from ytauto.config import load_config
from ytauto.scripting.blueprint import Beat, Blueprint
from ytauto.youtube import chapters, upload


def _verhaal(hoofdstukken: dict[int, str], aantal: int = 12, shorts: bool = False) -> Blueprint:
    beats = [Beat(mode="tell", narration=f"Zin {i}.", scene=0, chapter=hoofdstukken.get(i))
             for i in range(aantal)]
    return Blueprint(idea="x", title="Titel", description="Een verhaal.\n\nWould you go?",
                     tags=[], lesson_kind="norse", backdrop_top="#000000",
                     backdrop_bottom="#000000", items=[], beats=beats, format="folklore",
                     shorts=shorts)


def test_hoofdstukken_beginnen_bij_nul_en_volgen_de_tijdlijn():
    bp = _verhaal({1: "The Bell", 4: "Under the Water", 8: "The Way Home"})
    starts = [i * 20.4 for i in range(12)]
    lijst = chapters.chapter_list(bp, starts, total=250.0)
    # Het eerste hoofdstuk staat op 0:00, ook al begint het pas bij beat 1.
    assert lijst == [(0, "The Bell"), (81, "Under the Water"), (163, "The Way Home")]
    tekst = chapters.with_chapters(bp.description, lijst, 250.0)
    assert tekst.endswith("Chapters:\n0:00 The Bell\n1:21 Under the Water\n2:43 The Way Home")
    assert tekst.startswith("Een verhaal.\n\nWould you go?")


def test_te_korte_of_te_weinig_hoofdstukken_vallen_weg():
    bp = _verhaal({0: "Begin", 1: "Te kort erna", 6: "Midden", 11: "Te laat"})
    starts = [i * 8.0 for i in range(12)]
    # Beat 1 komt na 8 seconden: te kort. Beat 11 laat minder dan 10 seconden over.
    assert chapters.chapter_list(bp, starts, total=95.0) == []        # nog maar twee over
    bp = _verhaal({0: "Begin", 4: "Midden", 8: "Eind"})
    assert [t for _, t in chapters.chapter_list(bp, starts, total=120.0)] == ["Begin", "Midden", "Eind"]


def test_een_short_of_een_tijdlijn_die_niet_past_krijgt_geen_hoofdstukken():
    bp = _verhaal({0: "A", 4: "B", 8: "C"}, shorts=True)
    assert chapters.chapter_list(bp, [i * 20.0 for i in range(12)], 250.0) == []
    bp = _verhaal({0: "A", 4: "B", 8: "C"})
    assert chapters.chapter_list(bp, [0.0, 10.0], 250.0) == []


def test_titels_worden_kort_en_zonder_verboden_tekens():
    assert chapters.clean_title("  1:23 - The <Drowned>\n Bell ") == "The Drowned Bell"
    lang = "A " + "very " * 30 + "long title"
    assert len(chapters.clean_title(lang)) <= chapters.MAX_TITLE
    assert chapters.stamp(3725, 4000) == "1:02:05"
    assert chapters.stamp(65, 600) == "1:05"


def test_hoofdstukken_twee_keer_toevoegen_geeft_er_één_lijst():
    lijst = [(0, "A"), (30, "B"), (60, "C")]
    een = chapters.with_chapters("Tekst.", lijst, 100.0)
    twee = chapters.with_chapters(een, lijst, 100.0)
    assert een == twee and twee.count("Chapters:") == 1


def test_uploaden_leest_de_tijdlijn_uit_de_werkmap(tmp_path):
    bp = _verhaal({0: "A", 4: "B", 8: "C"})
    (tmp_path / chapters.TIMELINE_FILE).write_text(json.dumps(
        {"starts": [i * 20.0 for i in range(12)], "total": 250.0}))
    nieuw = chapters.for_upload(bp, tmp_path)
    assert "0:00 A\n1:20 B\n2:40 C" in nieuw.description
    assert "Chapters:" not in bp.description          # het origineel blijft zoals het was
    assert chapters.for_upload(bp, tmp_path / "leeg") is bp
    assert chapters.for_upload(bp, None) is bp


def test_de_montage_schrijft_de_tijdlijn_weg(tmp_path):
    from ytauto.video.assemble import TIMELINE_FILE, Timeline, save_timeline

    scenes = [SimpleNamespace(id="000-hook"), SimpleNamespace(id="001-tell")]
    save_timeline(Timeline(scenes=scenes, starts=[0.0, 4.25], holds=[4.25, 5.0], total=9.25),
                  tmp_path)
    data = json.loads((tmp_path / TIMELINE_FILE).read_text())
    assert data == {"starts": [0.0, 4.25], "total": 9.25, "ids": ["000-hook", "001-tell"]}
    assert TIMELINE_FILE == chapters.TIMELINE_FILE


# ---------------------------------------------------------------------------
#  Afspeellijsten
# ---------------------------------------------------------------------------


class _Verzoek:
    def __init__(self, antwoord=None, fout=None):
        self.antwoord, self.fout = antwoord, fout

    def execute(self):
        if self.fout:
            raise self.fout
        return self.antwoord


class _NepYouTube:
    def __init__(self, lijsten=None, fout=None):
        self.lijsten = list(lijsten or [])
        self.fout = fout
        self.gemaakt, self.toegevoegd = [], []

    def playlists(self):
        nep = self

        class P:
            def list(self, **kw):
                return _Verzoek({"items": [{"id": i, "snippet": {"title": t}}
                                           for i, t in nep.lijsten]})

            def insert(self, part, body):
                nep.gemaakt.append(body)
                nep.lijsten.append(("PLnieuw", body["snippet"]["title"]))
                return _Verzoek({"id": "PLnieuw"})
        return P()

    def playlistItems(self):
        nep = self

        class I:
            def insert(self, part, body):
                if nep.fout:
                    return _Verzoek(fout=nep.fout)
                nep.toegevoegd.append(body["snippet"])
                return _Verzoek({"id": "item"})
        return I()


@pytest.fixture
def cfg(monkeypatch):
    monkeypatch.delenv("YTAUTO_PRIVACY", raising=False)
    cfg = load_config()
    cfg.raw["publish"]["privacy_status"] = "public"
    return cfg


def _upload(genre="mystery", shorts=False):
    return Blueprint(idea="x", title="T", description="d", tags=[], lesson_kind="",
                     backdrop_top="#000000", backdrop_bottom="#000000", items=[], beats=[],
                     format="folklore", shorts=shorts, genre=genre)


def test_een_upload_komt_in_de_bestaande_lijst_van_zijn_soort(cfg):
    yt = _NepYouTube(lijsten=[("PL1", "True Mysteries")])
    assert upload.add_to_playlist(cfg, yt, _upload("mystery"), "vid1") == "PL1"
    assert yt.toegevoegd == [{"playlistId": "PL1",
                              "resourceId": {"kind": "youtube#video", "videoId": "vid1"}}]
    assert yt.gemaakt == []


def test_een_lijst_die_er_nog_niet_is_wordt_openbaar_aangemaakt(cfg):
    yt = _NepYouTube()
    assert upload.add_to_playlist(cfg, yt, _upload("facts", shorts=True), "vid2") == "PLnieuw"
    assert yt.gemaakt[0]["snippet"]["title"] == "Strange but True"
    assert yt.gemaakt[0]["status"]["privacyStatus"] == "public"


def test_een_proef_of_privé_upload_komt_niet_in_een_lijst(cfg, monkeypatch):
    monkeypatch.setenv("YTAUTO_PRIVACY", "private")
    yt = _NepYouTube(lijsten=[("PL1", "True Mysteries")])
    assert upload.add_to_playlist(cfg, yt, _upload("mystery"), "vid3") is None
    assert yt.toegevoegd == []


def test_zonder_naam_in_de_config_geen_lijst(cfg):
    cfg.raw["publish"]["playlists"] = {"video": {}}
    yt = _NepYouTube()
    assert upload.add_to_playlist(cfg, yt, _upload("folklore"), "vid4") is None
    assert yt.gemaakt == [] and yt.toegevoegd == []


def test_een_oud_token_zonder_rechten_laat_de_upload_niet_mislukken(cfg, capsys):
    yt = _NepYouTube(lijsten=[("PL1", "True Mysteries")],
                     fout=RuntimeError("Request had insufficient authentication scopes."))
    assert upload.add_to_playlist(cfg, yt, _upload("mystery"), "vid5") is None
    assert "get_youtube_token.py" in capsys.readouterr().out


def test_vernieuwen_vraagt_geen_vaste_rechten(monkeypatch, cfg):
    """Met een vaste lijst zou een token zonder afspeellijsten niet meer vernieuwen."""
    import google.oauth2.credentials as creds
    import googleapiclient.discovery as discovery

    gezien = {}

    class Nep:
        def __init__(self, **kw):
            gezien.update(kw)

    monkeypatch.setattr(creds, "Credentials", Nep)
    monkeypatch.setattr(discovery, "build", lambda *a, **kw: "client")
    cfg.secrets.youtube_client_id = "id"
    cfg.secrets.youtube_client_secret = "geheim"
    cfg.secrets.youtube_refresh_token = "token"
    assert upload.build_client(cfg) == "client"
    assert "scopes" not in gezien and gezien["refresh_token"] == "token"


def test_titel_en_beschrijving_zonder_punthaken(cfg):
    bp = _upload()
    bp.title, bp.description = "The <Bell>", "A tale > a myth"
    body = upload.build_body(cfg, bp)
    assert body["snippet"]["title"] == "The Bell"
    assert body["snippet"]["description"] == "A tale  a myth"
