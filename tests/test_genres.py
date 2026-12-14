"""Soorten video's en leren van de cijfers."""

import random
from datetime import datetime, timedelta, timezone

from ytauto.config import load_config
from ytauto.db import Store
from ytauto.scripting import claude_writer, genres
from ytauto.scripting.blueprint import Blueprint

NU = datetime(2026, 12, 20, tzinfo=timezone.utc)


def _rij(genre, views, short=True, dagen=4, titel=None):
    return {"genre": genre, "shorts": int(short), "views": views,
            "published_at": (NU - timedelta(days=dagen)).isoformat(),
            "title": titel or f"{genre} {views}"}


def test_zonder_cijfers_gelden_de_ingestelde_gewichten():
    cfg = load_config()
    # Feitjes staan op 2 sinds ze veruit het best liepen (14-12-2026).
    assert genres.weights(cfg, "short", []) == {"folklore": 1.0, "mystery": 1.0, "facts": 2.0}
    assert "facts" not in genres.weights(cfg, "video", [])


def test_een_soort_die_beter_loopt_komt_vaker_maar_niet_onbeperkt():
    cfg = load_config()
    rijen = ([_rij("mystery", 9000) for _ in range(3)]
             + [_rij("folklore", 300) for _ in range(3)]
             + [_rij("facts", 1000) for _ in range(2)])        # te weinig om te tellen
    w = genres.weights(cfg, "short", rijen, now=NU)
    assert w["mystery"] > w["folklore"]
    assert w["mystery"] <= genres.MAX_FACTOR and w["folklore"] >= genres.MIN_FACTOR
    assert w["facts"] == 2.0            # het ingestelde gewicht, nog zonder cijfers


def test_twee_shorts_van_dezelfde_soort_achter_elkaar_worden_vermeden():
    cfg = load_config()
    gekozen = {genres.choose_genre(cfg, "short", [], rng=random.Random(i), last="facts")
               for i in range(40)}
    assert "facts" not in gekozen and gekozen <= {"folklore", "mystery"}


def test_claude_krijgt_te_horen_wat_goed_liep():
    rijen = [_rij("mystery", v, titel=f"Titel {v}") for v in (50, 4000, 900, 12000, 30)]
    tekst = genres.feedback_lines(rijen, "short", now=NU)
    assert "Titel 12000" in tekst.split("Liep minder")[0]
    assert "Titel 30" in tekst.split("Liep minder")[1]
    assert genres.feedback_lines(rijen[:2], "short", now=NU) == ""   # te weinig


def test_de_soort_zit_in_de_prompt():
    cfg = load_config()
    assert "WAARGEBEURD" in claude_writer.build_system_prompt(cfg, "mystery")
    assert "WAARGEBEURD" not in claude_writer.build_system_prompt(cfg, "folklore")
    gebruiker = claude_writer.build_user_prompt([], feedback="Liep goed: X", story=True)
    assert "vijf kandidaten" in gebruiker and "Liep goed: X" in gebruiker


def test_soort_en_cijfers_worden_bewaard(tmp_path):
    from test_claude_writer import short_van_claude

    store = Store(tmp_path / "db.sqlite")
    data = short_van_claude()
    bp = Blueprint.from_dict({**data, "lesson_kind": "mystery", "items": [],
                              "format": "folklore", "shorts": True, "genre": "mystery"})
    bp.key = "bel-short"
    store.save_blueprint(bp)
    store.mark_uploaded("bel-short", "vid9")
    store.save_stats("vid9", 1234, 56, 7)

    rij = store.published_videos()[0]
    assert (rij["genre"], rij["shorts"], rij["views"], rij["likes"]) == ("mystery", 1, 1234, 56)
    assert store.load_blueprint("bel-short").genre == "mystery"


def test_cijfers_ophalen_bij_youtube(tmp_path, monkeypatch):
    from ytauto.youtube import stats

    store = Store(tmp_path / "db.sqlite")
    store.mark_planned("k1", "norse", "t", "T")
    store.mark_uploaded("k1", "vidA")

    class Nep:
        def videos(self):
            return self

        def list(self, part, id):
            assert part == "statistics" and id == "vidA"
            return self

        def execute(self):
            return {"items": [{"id": "vidA", "statistics": {"viewCount": "321",
                                                           "likeCount": "9"}}]}

    monkeypatch.setattr(stats, "build_client", lambda cfg: Nep())
    assert stats.refresh_stats(load_config(), store) == 1
    assert store.published_videos()[0]["views"] == 321


def test_run_once_zonder_upload_negeert_rem(monkeypatch):
    """Een testrun zonder upload mag niet door de uploadrem stoppen."""
    from ytauto import pipeline
    from ytauto.planner import NothingToDo

    def rem(*a, **k):
        raise NothingToDo("te snel")

    monkeypatch.setattr(pipeline, "check_rate_limit", rem)
    monkeypatch.setattr(pipeline, "Store", lambda: object())
    assert pipeline.run_once(None, do_publish=True)["status"] == "skipped"

    class Gemaakt(Exception):
        pass

    def schrijf(*a, **k):
        raise Gemaakt

    monkeypatch.setattr(pipeline, "make_script", schrijf)
    import pytest
    with pytest.raises(Gemaakt):
        pipeline.run_once(None, do_publish=False)


def test_de_proef_met_korte_shorts_naast_elkaar():
    import json

    def proef(variant, views, seconden=None, deel=None, short=True):
        return {"shorts": int(short), "views": views, "avg_view_seconds": seconden,
                "avg_view_percent": deel, "raw_json": json.dumps({"variant": variant})}

    assert genres.proef_regels([proef("", 40), proef("kort", 9, short=False)]) == []
    regels = genres.proef_regels([
        proef("kort", 10, 30, 80), proef("kort", 900), proef("kort", 30, 20, 60),
        proef("gewoon", 50, 33, 50), proef("", 1000),
        {"shorts": 1, "views": 5, "avg_view_seconds": None, "avg_view_percent": None,
         "raw_json": "kapot"},
    ])
    assert "Proef korte Shorts" in regels[0]
    assert regels[1].split() [:3] == ["kort", "3", "Shorts,"]
    # De middelste, niet het gemiddelde: één uitschieter van 900 telt niet zwaar.
    assert "middelste 30 weergaven" in regels[1]
    assert "gemiddeld 70% bekeken (25 s, 2 met kijkduur)" in regels[1]
    assert "gewoon" in regels[2] and "middelste 50 weergaven" in regels[2]


def test_de_cartoons_staan_naast_de_andere_helften():
    import json

    def proef(variant, views):
        return {"shorts": 1, "views": views, "avg_view_seconds": None,
                "avg_view_percent": None, "raw_json": json.dumps({"variant": variant})}

    regels = genres.proef_regels([proef("kort", 10), proef("cartoon", 400),
                                  proef("cartoon", 200), proef("gewoon", 50)])
    assert "Proeven met Shorts" in regels[0]
    namen = [r.split()[0] for r in regels[1:]]
    assert namen == ["kort", "cartoon", "gewoon"]
    assert "middelste 300 weergaven" in regels[2]
