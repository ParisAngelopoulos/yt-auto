"""De dagplanning: elk uur kijken of er een upload van vandaag gemist is."""

from datetime import datetime, timedelta, timezone

import pytest

from ytauto import dagplanning as dp
from ytauto.db import Store, connect

SLOTS = dp.parse_slots(None)
DAG = datetime(2026, 12, 10, tzinfo=timezone.utc)


def _nu(uur, minuut=17):
    return DAG.replace(hour=uur, minute=minuut)


def _stand(short=0, video=0, pogingen=None, laatste=None, week=0):
    return dp.Stand({"short": short, "video": video},
                    {"short": 0, "video": 0, **(pogingen or {})},
                    laatste or {}, week)


def _kies(nu, stand, **kw):
    opties = {"min_hours": 3, "max_failed": 2, "max_per_week": 21, **kw}
    return dp.decide(SLOTS, nu, stand, **opties)[0]


def test_volgt_de_dag():
    assert _kies(_nu(6, 30), _stand()) == "niets"
    assert _kies(_nu(7), _stand()) == "short"
    ochtend = {"short": _nu(7, 25)}
    assert _kies(_nu(8), _stand(short=1, laatste=ochtend)) == "niets"
    assert _kies(_nu(12), _stand(short=1, laatste=ochtend)) == "video"
    middag = {"short": _nu(7, 25), "video": _nu(12, 50)}
    assert _kies(_nu(13), _stand(short=1, video=1, laatste=middag)) == "niets"
    assert _kies(_nu(18), _stand(short=1, video=1, laatste=middag)) == "short"
    avond = {"short": _nu(18, 25), "video": _nu(12, 50)}
    assert _kies(_nu(23), _stand(short=2, video=1, laatste=avond)) == "niets"


def test_een_gemiste_upload_wordt_ingehaald():
    # Zoals op 10 december: de Short van 18:00 kwam nooit.
    stand = _stand(short=1, video=1, laatste={"short": _nu(14, 16), "video": _nu(18, 2)})
    assert _kies(_nu(19), stand) == "short"
    # Is alles gemist, dan gaat het vroegst geplande voor.
    assert _kies(_nu(12), _stand()) == "short"


def test_twee_shorts_vlak_na_elkaar_wachten_op_de_tussentijd():
    # De Short van 07:00 is pas om 18:05 ingehaald; die van 18:00 wacht drie uur.
    stand = _stand(short=1, video=1, laatste={"short": _nu(18, 5), "video": _nu(12, 50)})
    assert _kies(_nu(19), stand) == "niets"
    assert _kies(_nu(21), stand) == "short"


def test_na_twee_mislukte_pogingen_pas_morgen_weer():
    ochtend = {"short": _nu(7, 25)}
    stand = _stand(short=1, pogingen={"short": 1, "video": 2}, laatste=ochtend)
    assert _kies(_nu(14), stand) == "niets"
    stand = _stand(short=1, pogingen={"short": 1, "video": 1}, laatste=ochtend)
    assert _kies(_nu(14), stand) == "video"


def test_weeklimiet():
    assert _kies(_nu(7), _stand(week=21)) == "niets"


def test_leest_de_stand_uit_de_database(tmp_path):
    db = tmp_path / "e.db"
    store = Store(db)
    store.mark_planned("a-short", "x", "t", "A")
    store.mark_uploaded("a-short", "vid1")
    store.mark_planned("b", "x", "t", "B")
    store.mark_uploaded("b", "vid2")
    with connect(db) as conn:
        conn.execute("UPDATE episodes SET shorts = 1 WHERE key = 'a-short'")
        conn.execute("UPDATE episodes SET published_at = '2026-12-01T12:40:00+00:00' WHERE key = 'b'")
    store.record_attempt(shorts=True)
    store.record_attempt(shorts=True)

    stand = dp.read_state(db, datetime.now(timezone.utc))
    assert stand.gepubliceerd == {"short": 1, "video": 0}
    assert stand.pogingen == {"short": 2, "video": 0}
    assert stand.laatste["video"].day == 1
    leeg = dp.read_state(tmp_path / "bestaat-niet.db", datetime.now(timezone.utc))
    assert leeg.gepubliceerd == {"short": 0, "video": 0}


def test_de_opdrachtregel_print_alleen_de_keuze(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(dp, "ROOT", tmp_path)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "channel.yaml").write_text(
        "publish:\n  daily:\n    - {at: '07:00', soort: short}\n", encoding="utf-8")
    assert dp.main(["--nu", "2026-12-10T07:17:00+00:00"]) == 0
    assert capsys.readouterr().out.strip() == "short"


def test_de_dagplanning_in_channel_yaml():
    from ytauto.config import load_config

    slots = dp.parse_slots(load_config().publish.get("daily"))
    assert [(s.at.strftime("%H:%M"), s.soort) for s in slots] == [
        ("07:00", "short"), ("12:00", "video"), ("18:00", "short")]


def test_een_publicerende_run_telt_als_poging(monkeypatch, tmp_path):
    from ytauto import pipeline

    store = Store(tmp_path / "db.sqlite")
    monkeypatch.setattr(pipeline, "Store", lambda: store)
    monkeypatch.setattr(pipeline, "check_rate_limit", lambda *a, **k: None)

    class Gestopt(Exception):
        pass

    def stop(*a, **k):
        raise Gestopt

    monkeypatch.setattr(pipeline, "make_script", stop)
    monkeypatch.setattr(pipeline, "make_short", stop)
    for run in (lambda: pipeline.run_once(None, do_publish=True),
                lambda: pipeline.run_short(None, do_publish=True),
                lambda: pipeline.run_once(None, do_publish=False)):   # testrun: telt niet
        with pytest.raises(Gestopt):
            run()

    begin = datetime.now(timezone.utc) - timedelta(hours=1)
    assert store.attempts_since(begin, shorts=False) == 1
    assert store.attempts_since(begin, shorts=True) == 1
