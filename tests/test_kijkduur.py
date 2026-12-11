"""Kijkduur uit YouTube Analytics: ophalen, bewaren en aan Claude laten zien."""

import json
from datetime import datetime, timedelta, timezone

from ytauto import cli
from ytauto.config import load_config
from ytauto.db import Store
from ytauto.scripting import genres
from ytauto.youtube import stats

NU = datetime(2026, 12, 20, tzinfo=timezone.utc)


def _online(tmp_path, *videos):
    """Een database met gepubliceerde video's: (sleutel, video-id, dagen geleden)."""
    store = Store(tmp_path / "db.sqlite")
    nu = datetime.now(timezone.utc)
    for sleutel, video, dagen in videos:
        store.mark_planned(sleutel, "norse", "t", sleutel.upper())
        store.mark_uploaded(sleutel, video, published_at=nu - timedelta(days=dagen))
    return store


class NepAnalytics:
    """Doet alsof het YouTube Analytics is, en onthoudt wat er gevraagd werd."""

    def __init__(self, rijen, fout=None):
        self.rijen, self.fout, self.vraag = rijen, fout, None

    def reports(self):
        return self

    def query(self, **vraag):
        self.vraag = vraag
        return self

    def execute(self):
        if self.fout:
            raise self.fout
        return {"columnHeaders": [{"name": "video"}, {"name": "views"},
                                  {"name": "averageViewDuration"},
                                  {"name": "averageViewPercentage"}],
                "rows": self.rijen}


def test_kijkduur_wordt_bewaard(tmp_path):
    store = _online(tmp_path, ("k1", "vidA", 3))
    assert store.published_videos()[0]["avg_view_seconds"] is None
    store.save_watch_time("vidA", 52.0, 85.5)
    rij = store.published_videos()[0]
    assert (rij["avg_view_seconds"], rij["avg_view_percent"]) == (52.0, 85.5)


def test_kijkduur_ophalen_bij_youtube_analytics(tmp_path, monkeypatch):
    store = _online(tmp_path, ("k1", "vidA", 9), ("k2", "vidB", 2))
    nep = NepAnalytics([["vidB", 40, 31, 104.2],
                        ["vidA", 900, 250, 41.7],
                        ["iemand-anders", 5, 10, 50.0]])     # niet van ons: overslaan
    monkeypatch.setattr(stats, "build_analytics_client", lambda cfg: nep)

    vandaag = datetime.now(timezone.utc).date()
    assert stats.refresh_watch_time(load_config(), store, today=vandaag) == 2
    assert nep.vraag == {"ids": "channel==MINE",
                         "startDate": (vandaag - timedelta(days=9)).isoformat(),
                         "endDate": vandaag.isoformat(),
                         "metrics": "views,averageViewDuration,averageViewPercentage",
                         "dimensions": "video", "sort": "-views", "maxResults": 200}
    kijk = {r["video_id"]: (r["avg_view_seconds"], r["avg_view_percent"])
            for r in store.published_videos()}
    assert kijk == {"vidA": (250.0, 41.7), "vidB": (31.0, 104.2)}


def test_zonder_gepubliceerde_video_geen_aanroep(tmp_path, monkeypatch):
    def nooit(cfg):
        raise AssertionError("YouTube Analytics hoort niet gevraagd te worden")

    monkeypatch.setattr(stats, "build_analytics_client", nooit)
    assert stats.refresh_watch_time(load_config(), Store(tmp_path / "db.sqlite")) == 0


def test_de_melding_zegt_wat_je_moet_doen():
    oud_token = RuntimeError('<HttpError 403 returned "Request had insufficient '
                             'authentication scopes.">')
    api_uit = RuntimeError("YouTube Analytics API has not been used in project 123 "
                           "before or it is disabled.")
    assert "get_youtube_token.py" in stats.watch_time_problem(oud_token)
    assert "YouTube Analytics API" in stats.watch_time_problem(api_uit)
    assert stats.watch_time_problem(RuntimeError("time-out\nmeer")) == "time-out"


def test_stats_gaat_door_als_de_kijkduur_niet_mag(tmp_path, monkeypatch, capsys):
    store = _online(tmp_path, ("k1", "vidA", 3))
    store.save_stats("vidA", 120, 4, 1)
    monkeypatch.setattr(cli, "Store", lambda: store)
    for naam in ("YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET", "YOUTUBE_REFRESH_TOKEN"):
        monkeypatch.setenv(naam, "x")
    monkeypatch.setattr(stats, "refresh_stats", lambda cfg, store: 1)
    monkeypatch.setattr(stats, "build_analytics_client", lambda cfg: NepAnalytics(
        [], fout=RuntimeError("Request had insufficient authentication scopes.")))

    class Args:
        top = 5

    assert cli.cmd_stats(Args()) == 0
    uit = capsys.readouterr().out
    assert "cijfers bijgewerkt voor 1" in uit
    assert "kijkduur overgeslagen" in uit and "get_youtube_token.py" in uit
    assert "120 weergaven" in uit


def _rij(views, titel, seconden=None, deel=None, short=True):
    return {"genre": "folklore", "shorts": int(short), "views": views,
            "published_at": (NU - timedelta(days=3)).isoformat(), "title": titel,
            "raw_json": json.dumps({"beats": [{"narration": f"Begin van {titel}."}]}),
            "avg_view_seconds": seconden, "avg_view_percent": deel}


def test_claude_ziet_hoe_lang_kijkers_bleven():
    rijen = [_rij(12000, "Hit", 52, 85.4), _rij(4000, "Redelijk", 40, 60.0),
             _rij(900, "Matig", 61, 112.0), _rij(50, "Flop", 12, 20.0)]
    tekst = genres.feedback_lines(rijen, "short", now=NU)
    assert "hoe lang kijkers gemiddeld bleven" in tekst
    assert ('"Hit" (12000 weergaven, gemiddeld 0:52 bekeken, 85% van de video), '
            'begint met: "Begin van Hit."') in tekst
    # Wat het langst vasthield, zonder te herhalen wat al bij 'Liep goed' staat,
    # en zonder iets dat kijkers juist snel kwijtraakte.
    vast = tekst.split("Hield kijkers het langst vast:")[1]
    assert '"Matig"' in vast and "1:01 bekeken, 112% van de video" in vast
    assert '"Hit"' not in vast and '"Flop"' not in vast


def test_zonder_kijkduur_blijft_de_feedback_zoals_hij_was():
    rijen = [_rij(v, f"Titel {v}") for v in (50, 4000, 900, 12000)]
    tekst = genres.feedback_lines(rijen, "short", now=NU)
    assert "bekeken" not in tekst and "langst vast" not in tekst
    assert "met hun eerste zin. Leer ervan:" in tekst


def test_te_weinig_kijkduur_geeft_geen_lijst_met_wat_het_langst_vasthield():
    rijen = [_rij(12000, "A", 52, 85.0), _rij(4000, "B", 40, 60.0),
             _rij(900, "C"), _rij(50, "D")]
    tekst = genres.feedback_lines(rijen, "short", now=NU)
    assert "gemiddeld 0:52 bekeken" in tekst and "langst vast" not in tekst
