"""De dagplanning: elke plek ruim van tevoren maken, op tijd online zetten."""

from datetime import datetime, timedelta, timezone

import pytest

from ytauto import dagplanning as dp
from ytauto.db import Store, connect

SLOTS = dp.parse_slots(None)
DAG = datetime(2026, 12, 10, tzinfo=timezone.utc)


def _t(uur, minuut=0, dag=0):
    return DAG + timedelta(days=dag, hours=uur, minutes=minuut)


def _kies(nu, gevuld=(), pogingen=None):
    soort, moment, _ = dp.decide(SLOTS, nu, set(gevuld), pogingen or {},
                                 lead_hours=12, late_hours=6, max_failed=3)
    return soort, moment


def test_elke_plek_wordt_ruim_van_tevoren_gemaakt():
    vandaag = {(_t(7), "short"), (_t(12), "video"), (_t(18), "short")}
    assert _kies(_t(18, 17), vandaag) == ("niets", None)        # 07:00 nog ruim 12 uur weg
    assert _kies(_t(19, 17), vandaag) == ("short", _t(7, dag=1))
    morgen = vandaag | {(_t(7, dag=1), "short")}
    assert _kies(_t(0, 17, dag=1), morgen) == ("video", _t(12, dag=1))
    morgen |= {(_t(12, dag=1), "video")}
    assert _kies(_t(6, 17, dag=1), morgen) == ("short", _t(18, dag=1))


def test_een_mislukte_poging_wordt_het_volgende_uur_herhaald():
    plek = (_t(7, dag=1), "short")
    assert _kies(_t(20, 17), [], {plek: 2})[1] == _t(18)        # eerst de gemiste van vandaag
    gevuld = {(_t(18), "short")}
    assert _kies(_t(20, 17), gevuld, {plek: 2}) == ("short", _t(7, dag=1))
    assert _kies(_t(20, 17), gevuld, {plek: 3}) == ("niets", None)


def test_een_gemiste_plek_wordt_nog_even_ingehaald():
    # Zoals op 10 december: de Short van 18:00 kwam nooit.
    assert _kies(_t(19, 17)) == ("short", _t(18))
    # Meer dan zes uur te laat heeft geen zin meer; dan de volgende.
    assert _kies(_t(0, 17, dag=1)) == ("short", _t(7, dag=1))


def test_leest_de_plekken_uit_de_database(tmp_path):
    db = tmp_path / "e.db"
    store = Store(db)
    for key in ("a-short", "b", "c-short"):
        store.mark_planned(key, "x", "t", key)
    store.mark_uploaded("a-short", "vid1")
    store.mark_uploaded("b", "vid2")
    store.mark_uploaded("c-short", "vid3", published_at=_t(7, dag=1), slot=_t(7, dag=1))
    with connect(db) as conn:
        conn.execute("UPDATE episodes SET shorts = 1 WHERE key LIKE '%-short'")
        # Van vóór de vaste tijden: alleen een tijdstip, geen plek.
        conn.execute("UPDATE episodes SET published_at = '2026-12-10T14:16:00+00:00' WHERE key = 'a-short'")
        conn.execute("UPDATE episodes SET published_at = '2026-12-10T18:02:50+00:00' WHERE key = 'b'")
    store.record_attempt(shorts=False, slot=_t(12, dag=1))
    store.record_attempt(shorts=False, slot=_t(12, dag=1))
    store.record_attempt(shorts=True)                       # met de hand: geen plek

    gevuld, pogingen = dp.read_state(db, SLOTS)
    assert gevuld == {(_t(7), "short"), (_t(12), "video"), (_t(7, dag=1), "short")}
    assert pogingen == {(_t(12, dag=1), "video"): 2}
    assert dp.read_state(tmp_path / "bestaat-niet.db", SLOTS) == (set(), {})


def test_een_database_van_voor_de_vaste_tijden(tmp_path):
    db = tmp_path / "oud.db"
    with connect(db) as conn:                               # alleen nog de oude kolommen
        conn.execute("INSERT INTO episodes (key, slug, title, lesson_kind, status, created_at, "
                     "video_id, published_at, shorts) VALUES ('x', 'x', 'x', 'x', 'uploaded', "
                     "'2026-12-10T14:00:00+00:00', 'v', '2026-12-10T14:16:00+00:00', 1)")
        conn.execute("ALTER TABLE episodes DROP COLUMN slot")
        conn.execute("DROP TABLE publish_attempts")
    assert dp.read_state(db, SLOTS) == ({(_t(7), "short")}, {})


def test_de_opdrachtregel_print_soort_en_tijd(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(dp, "ROOT", tmp_path)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "channel.yaml").write_text(
        "publish:\n  daily:\n    - {at: '07:00', soort: short}\n", encoding="utf-8")
    assert dp.main(["--nu", "2026-12-10T19:17:00+00:00"]) == 0
    assert capsys.readouterr().out.strip() == "short 2026-12-11T07:00:00+00:00"
    assert dp.main(["--nu", "2026-12-10T14:17:00+00:00"]) == 0
    assert capsys.readouterr().out.strip() == "niets"


def test_staat_de_automatische_productie_uit_dan_maakt_de_dagplanning_niets(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(dp, "ROOT", tmp_path)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "channel.yaml").write_text(
        "publish:\n  automatisch: false\n  daily:\n    - {at: '07:00', soort: short}\n", encoding="utf-8")
    assert dp.main(["--nu", "2026-12-10T19:17:00+00:00"]) == 0
    uit = capsys.readouterr()
    assert uit.out.strip() == "niets" and "staat uit" in uit.err


def test_de_dagplanning_in_channel_yaml():
    from ytauto.config import load_config

    publish = load_config().publish
    slots = dp.parse_slots(publish.get("daily"))
    assert [(s.at.strftime("%H:%M"), s.soort) for s in slots] == [
        ("07:00", "short"), ("12:00", "video"), ("18:00", "short")]
    # Er moet tijd zijn voor een paar nieuwe pogingen voordat de plek voorbij is.
    assert publish["lead_hours"] >= publish["max_failed_per_slot"] + 2


def test_een_publicerende_run_telt_als_poging(monkeypatch, tmp_path):
    from ytauto import pipeline

    store = Store(tmp_path / "db.sqlite")
    monkeypatch.setattr(pipeline, "Store", lambda: store)

    class Gestopt(Exception):
        pass

    def stop(*a, **k):
        raise Gestopt

    monkeypatch.setattr(pipeline, "make_script", stop)
    monkeypatch.setattr(pipeline, "make_short", stop)
    for run in (lambda: pipeline.run_once(None, do_publish=True, slot=_t(12)),
                lambda: pipeline.run_short(None, do_publish=True, slot=_t(18)),
                lambda: pipeline.run_short(None, do_publish=True, slot=_t(18)),
                lambda: pipeline.run_once(None, do_publish=False, slot=_t(12))):  # testrun
        with pytest.raises(Gestopt):
            run()

    _, pogingen = dp.read_state(store.db_path, SLOTS)
    assert pogingen == {(_t(12), "video"): 1, (_t(18), "short"): 2}


def test_een_gevulde_plek_wordt_niet_nog_eens_gemaakt(monkeypatch, tmp_path):
    from ytauto import pipeline

    store = Store(tmp_path / "db.sqlite")
    store.mark_planned("a-short", "x", "t", "A")
    with connect(store.db_path) as conn:
        conn.execute("UPDATE episodes SET shorts = 1")
    store.mark_uploaded("a-short", "vid1", published_at=_t(18), slot=_t(18))
    monkeypatch.setattr(pipeline, "Store", lambda: store)
    monkeypatch.setattr(pipeline, "make_short", lambda *a, **k: pytest.fail("niet maken"))

    uitkomst = pipeline.run_short(None, do_publish=True, slot=_t(18))
    assert uitkomst["status"] == "skipped"
    # Een video op hetzelfde tijdstip is een andere plek.
    assert not store.slot_filled(_t(18), shorts=False)


@pytest.mark.parametrize("slot, privacy, ingepland", [
    (timedelta(hours=11), "public", True),       # op tijd klaar: YouTube zet hem online
    (timedelta(minutes=5), "public", False),     # net te laat om in te plannen: meteen
    (timedelta(hours=-2), "public", False),      # ingehaald: meteen
    (timedelta(hours=11), "unlisted", False),    # bewust niet openbaar: zo laten
])
def test_publiceren_op_de_vaste_tijd(monkeypatch, tmp_path, slot, privacy, ingepland):
    from types import SimpleNamespace

    from ytauto import pipeline
    from ytauto.youtube import upload

    nu = datetime.now(timezone.utc).replace(microsecond=0)
    plek = nu + slot
    gezien = {}
    monkeypatch.setattr(upload, "upload_video",
                        lambda cfg, bp, video, thumb, publish_at=None: gezien.update(at=publish_at)
                        or "vid9")
    monkeypatch.setenv("YTAUTO_PRIVACY", privacy)
    store = Store(tmp_path / "db.sqlite")
    store.mark_planned("k", "x", "t", "K")
    bp = SimpleNamespace(key="k", shorts=False)
    episode = SimpleNamespace(blueprint=bp, has_video=True, video_path=tmp_path / "v.mp4",
                              thumbnail_path=None)

    assert pipeline.publish(SimpleNamespace(publish={}), episode, store=store, slot=plek) == "vid9"
    assert gezien["at"] == (plek if ingepland else None)
    assert store.slot_filled(plek, shorts=False)
    # Een ingeplande video telt pas mee als hij echt online staat.
    assert (store.hours_since_last_publish(shorts=False) is None) == ingepland


def test_de_upload_wordt_ingepland_bij_youtube(monkeypatch):
    from types import SimpleNamespace

    from ytauto.youtube.upload import build_body

    monkeypatch.delenv("YTAUTO_PRIVACY", raising=False)
    cfg = SimpleNamespace(publish={"privacy_status": "public"}, channel={})
    bp = SimpleNamespace(title="T", description="D", tags=[])
    gewoon = build_body(cfg, bp)
    assert gewoon["status"]["privacyStatus"] == "public"
    assert "publishAt" not in gewoon["status"]
    ingepland = build_body(cfg, bp, datetime(2026, 12, 11, 7, tzinfo=timezone.utc))
    assert ingepland["status"]["privacyStatus"] == "private"
    assert ingepland["status"]["publishAt"] == "2026-12-11T07:00:00Z"
