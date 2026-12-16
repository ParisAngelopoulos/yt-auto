"""De houtsnede: welke prent wanneer, hoe hij binnenkomt, en de tekst in de marge.

Het tekenen zelf gebeurt in woodcut/ (Node en Chrome). Hier wordt vooral het
plan getest dat Python daarvoor schrijft; de laatste test draait de echte
renderer op een filmpje van twee seconden, als Node en Chrome er zijn.
"""

import json
import os
import shutil
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from ytauto import pipeline
from ytauto.config import load_config
from ytauto.script_builder import Scene
from ytauto.video import woodcut
from ytauto.video.assemble import Timeline

MIDDEN = lambda pad: (0.5, 0.45)          # noqa: E731  geen beelden openen in het plan


def _film(beelden, holds=None, hoofdstukken=None, titel=None):
    """Een tijdlijn met per scene een beeld; `hoofdstukken`: {scene: titel}."""
    holds = holds or [6.0] * len(beelden)
    hoofdstukken = hoofdstukken or {}
    scenes, beats = [], []
    for i, beeld in enumerate(beelden):
        visual = {"kind": "story", "image": beeld}
        if titel is not None and i == titel:
            visual["title"] = {"text": "Marya Morevna"}
        tekst = f"Dit is zin nummer {i + 1}, en daarna komt er nog een."
        scene = Scene(id=f"{i:03d}-tell", narration=tekst, visual=visual)
        scene.duration = holds[i] - 1.0
        scene.words = [(w, k * 0.3, k * 0.3 + 0.25) for k, w in enumerate(tekst.split())]
        scenes.append(scene)
        beats.append(SimpleNamespace(chapter=hoofdstukken.get(i)))
    starts, loopt = [], 0.0
    for hold in holds:
        starts.append(loopt)
        loopt += hold
    return (Timeline(scenes=scenes, starts=starts, holds=list(holds), total=loopt),
            SimpleNamespace(beats=beats, shorts=False, title="Titel", variant="houtsnede"))


@pytest.fixture
def cfg():
    return woodcut.woodcut_config(load_config())


# ---------------------------------------------------------------------------
#  De prenten
# ---------------------------------------------------------------------------


def test_elk_beeld_wordt_een_prent_en_het_eerste_wordt_helemaal_uitgesneden(cfg):
    tl, bp = _film(["a.png", "a.png", "b.png", "c.png"])
    platen = woodcut.plan_plates(cfg, bp, tl, focus=MIDDEN)
    assert [p.image for p in platen] == ["a.png", "b.png", "c.png"]
    assert [p.enter for p in platen] == ["first", "cut", "cut"]
    assert platen[0].r0 == 0 and platen[0].r1 == pytest.approx(woodcut.WOODCUT["first_reveal"])
    # Bij een harde snede staat het lichtste deel er al in.
    assert platen[1].r0 < 0 < platen[1].r1


def test_de_prenten_sluiten_aan_en_lopen_door_tot_het_geluid_ophoudt(cfg):
    tl, bp = _film(["a.png", "b.png", "b.png", "c.png"], holds=[5.0, 7.0, 4.0, 6.0])
    platen = woodcut.plan_plates(cfg, bp, tl, focus=MIDDEN)
    assert platen[0].t0 == 0
    for voor, na in zip(platen, platen[1:]):
        assert voor.t1 == pytest.approx(na.t0)
    # Het geluid is een seconde langer dan de tijdlijn (build_audio_track).
    assert platen[-1].t1 == pytest.approx(tl.total + 1.0)


def test_een_nieuw_hoofdstuk_trekt_het_vel_af_en_de_prent_ligt_er_al(cfg):
    tl, bp = _film(["a.png", "b.png", "c.png"], hoofdstukken={0: "Een", 2: "Twee"})
    platen = woodcut.plan_plates(cfg, bp, tl, focus=MIDDEN)
    assert [p.enter for p in platen] == ["first", "cut", "peel"]
    assert platen[2].r1 < 0                       # al helemaal gesneden onder het vel


def test_elk_hoofdstuk_opent_met_een_beweging_naar_achteren(cfg):
    tl, bp = _film(["a.png", "b.png", "c.png", "d.png"], hoofdstukken={0: "Een", 2: "Twee"})
    platen = woodcut.plan_plates(cfg, bp, tl, focus=MIDDEN)
    assert platen[0].cam == "pull" and platen[2].cam == "pull"
    assert platen[1].cam != "pull" and platen[3].cam != "pull"


def test_nooit_twee_keer_dezelfde_camerabeweging_achter_elkaar(cfg):
    beelden = [f"{i}.png" for i in range(40)]
    tl, bp = _film(beelden)
    for seed in range(6):
        platen = woodcut.plan_plates(cfg, bp, tl, seed=seed, focus=MIDDEN)
        for voor, na in zip(platen, platen[1:]):
            assert voor.cam != na.cam


def test_geen_prent_staat_stil_alleen_de_titelpagina(cfg):
    tl, bp = _film([f"{i}.png" for i in range(12)], titel=1)
    platen = woodcut.plan_plates(cfg, bp, tl, seed=3, focus=MIDDEN)
    assert all(p.cam != "locked" for p in platen if p.title is None)
    assert "drift" in woodcut.CAMERA_ROUND and "locked" not in woodcut.CAMERA_ROUND
    assert [p.cam for p in platen if p.title is not None] == ["locked"]


def test_een_lang_beeld_krijgt_onderweg_een_ander_kader_van_dezelfde_prent(cfg):
    tl, bp = _film(["a.png", "b.png", "b.png", "b.png", "b.png", "c.png"],
                   holds=[6.0, 9.0, 9.0, 9.0, 9.0, 6.0])
    platen = woodcut.plan_plates(cfg, bp, tl, focus=MIDDEN)
    van_b = [p for p in platen if p.image == "b.png"]
    assert len(van_b) >= 3                       # 36 s op één beeld, hooguit 16 s per kader
    assert all(p.t1 - p.t0 <= 16.0 + 1e-6 for p in van_b)
    assert [p.enter for p in van_b[1:]] == ["same"] * (len(van_b) - 1)
    # Zelfde prent: zelfde sneden en zelfde afdruk, niet opnieuw snijden.
    assert len({(p.seed, p.ink) for p in van_b}) == 1
    assert all(p.r1 < 0 for p in van_b[1:])
    # Het nieuwe kader begint waar een zin begint.
    assert {p.t0 for p in van_b[1:]} <= set(tl.starts)


def test_één_hele_lange_zin_wordt_midden_in_de_zin_opgedeeld(cfg):
    tl, bp = _film(["a.png", "b.png"], holds=[6.0, 40.0])
    platen = woodcut.plan_plates(cfg, bp, tl, focus=MIDDEN)
    van_b = [p for p in platen if p.image == "b.png"]
    assert len(van_b) == 3
    assert all(p.t1 - p.t0 <= 16.0 for p in van_b)


def test_een_korte_prent_is_op_tijd_uitgesneden(cfg):
    tl, bp = _film(["a.png", "b.png", "c.png"], holds=[6.0, 2.5, 6.0])
    platen = woodcut.plan_plates(cfg, bp, tl, focus=MIDDEN)
    kort = platen[1]
    assert kort.r1 <= (kort.t1 - kort.t0) * 0.45 + 1e-6


def test_zonder_hoofdstukken_als_de_zinnen_niet_bij_de_scenes_passen(cfg):
    tl, bp = _film(["a.png", "b.png"], hoofdstukken={1: "Twee"})
    bp.beats = bp.beats[:1]
    assert woodcut.chapter_starts(bp, tl) == {}


# ---------------------------------------------------------------------------
#  De tekst in de marge
# ---------------------------------------------------------------------------


def test_hoofdstuktitels_krijgen_een_romeins_nummer(cfg):
    tl, bp = _film(["a.png", "b.png", "c.png"], hoofdstukken={0: "The Man in Chains", 2: "The Falcon"})
    titels, _ = woodcut.plan_texts(cfg, bp, tl)
    assert [t.text for t in titels] == ["I · The Man in Chains", "II · The Falcon"]
    assert titels[1].t0 == pytest.approx(tl.starts[2])


def test_zonder_titelpagina_gaat_de_naam_voor_een_hoofdstuktitel_in_de_rand(cfg):
    cfg.raw["woodcut"] = {"title_page": False}
    tl, bp = _film(["a.png", "b.png", "c.png"], hoofdstukken={0: "Een", 1: "Twee"}, titel=1)
    titels, onder = woodcut.plan_texts(cfg, bp, tl)
    assert [t.text for t in titels] == ["I · Een", "Marya Morevna"]
    # De titelzin zelf staat niet ook nog als ondertitel in beeld.
    assert not [o for o in onder if tl.starts[1] <= o.t0 < tl.starts[2]]
    assert not [p for p in woodcut.plan_plates(cfg, bp, tl, focus=MIDDEN) if p.title]


def test_de_naam_van_het_verhaal_krijgt_een_eigen_bladzijde(cfg):
    tl, bp = _film(["a.png", "a.png", "b.png"], holds=[6.0, 9.0, 6.0], titel=1)
    tl.scenes[1].visual["subtitle"] = {"text": "A folk tale  from Russia"}
    platen = woodcut.plan_plates(cfg, bp, tl, focus=MIDDEN)
    assert [(p.image, p.enter) for p in platen] == [
        ("a.png", "first"), ("", "peel"), ("a.png", "peel"), ("b.png", "cut")]
    pagina = platen[1]
    assert pagina.title == {"text": "Marya Morevna", "sub": "A folk tale from Russia"}
    assert pagina.t0 == pytest.approx(tl.starts[1])
    assert pagina.t1 == pytest.approx(tl.starts[1] + woodcut.WOODCUT["title_page_seconds"])
    # Daarna slaat de bladzijde om naar hetzelfde beeld, tot het volgende komt.
    assert platen[2].t0 == pytest.approx(pagina.t1) and platen[2].t1 == pytest.approx(tl.starts[2])
    for voor, na in zip(platen, platen[1:]):
        assert voor.t1 == pytest.approx(na.t0)
    # In de rand staat dan geen naam en geen ondertitel van de titelzin.
    titels, onder = woodcut.plan_texts(cfg, bp, tl)
    assert not [t for t in titels if t.text == "Marya Morevna"]
    assert not [o for o in onder if tl.starts[1] <= o.t0 < tl.starts[2]]


def test_een_hoofdstuk_op_de_titelpagina_krijgt_zijn_titel_erna(cfg):
    tl, bp = _film(["a.png", "b.png", "c.png"], hoofdstukken={0: "Een", 1: "Twee"}, titel=1)
    platen = woodcut.plan_plates(cfg, bp, tl, focus=MIDDEN)
    pagina = next(p for p in platen if p.title)
    titels, _ = woodcut.plan_texts(cfg, bp, tl)
    assert [t.text for t in titels] == ["I · Een", "II · Twee"]
    assert titels[1].t0 == pytest.approx(pagina.t1)


def test_blijft_er_na_de_titelpagina_weinig_over_dan_blijft_hij_staan(cfg):
    """Anders slaat de bladzijde maar half om voordat het volgende beeld er al is."""
    tl, bp = _film(["a.png", "b.png"], holds=[6.0, 6.0], titel=0)
    platen = woodcut.plan_plates(cfg, bp, tl, focus=MIDDEN)
    assert [(p.image, p.enter) for p in platen] == [("", "first"), ("b.png", "peel")]
    assert platen[0].t1 == pytest.approx(tl.starts[1])


def test_een_korte_titelzin_krijgt_toch_tijd_om_om_te_slaan(cfg):
    tl, bp = _film(["a.png", "b.png", "c.png"], holds=[6.0, 1.5, 9.0], titel=1)
    platen = woodcut.plan_plates(cfg, bp, tl, focus=MIDDEN)
    pagina = next(p for p in platen if p.title)
    assert pagina.t1 - pagina.t0 >= woodcut.SHORTEST_AFTER_PEEL - 1e-6
    assert all(p.t1 - p.t0 >= woodcut.SHORTEST_AFTER_PEEL - 1e-6
               for p in platen if p.enter == "peel")


def test_ondertitels_lopen_met_de_zin_mee_en_passen_op_één_regel(cfg):
    tl, bp = _film(["a.png", "b.png"])
    _, onder = woodcut.plan_texts(cfg, bp, tl)
    assert onder
    assert all(len(o.text) <= woodcut.WOODCUT["caption_chars"] for o in onder)
    assert onder[0].t0 == pytest.approx(cfg.video.get("lead_in", 0.35))
    for voor, na in zip(onder, onder[1:]):
        assert voor.t1 <= na.t0 + 1e-6


def test_zonder_ondertitels_als_dat_uit_staat(cfg):
    cfg.raw["woodcut"] = {"captions": False}
    tl, bp = _film(["a.png", "b.png"])
    _, onder = woodcut.plan_texts(cfg, bp, tl)
    assert onder == []


# ---------------------------------------------------------------------------
#  Wat de pagina leest
# ---------------------------------------------------------------------------


def _beeld(pad: Path, rechts_druk: bool = False) -> str:
    data = np.full((180, 320, 3), 120, dtype=np.uint8)
    if rechts_druk:
        rng = np.random.default_rng(3)
        data[40:140, 220:300] = rng.integers(0, 255, (100, 80, 3), dtype=np.uint8)
    Image.fromarray(data).save(pad)
    return str(pad)


def test_het_manifest_heeft_alles_wat_de_pagina_leest(cfg, tmp_path):
    a, b = _beeld(tmp_path / "a.png"), _beeld(tmp_path / "b.png", rechts_druk=True)
    tl, bp = _film([a, b, b], hoofdstukken={0: "Een"})
    werk = tmp_path / "houtsnede"
    manifest = woodcut.write_film(cfg, bp, tl, werk, seed=42)
    opgeslagen = json.loads((werk / "manifest.json").read_text(encoding="utf-8"))
    assert opgeslagen == manifest
    assert manifest["fps"] == 24 and manifest["total"] == pytest.approx(tl.total + 1.0)
    for plaat in manifest["plates"]:
        assert (werk / plaat["img"]).exists()
        assert set(plaat) >= {"img", "t0", "t1", "enter", "cam", "r0", "r1", "mode", "focus", "seed", "ink"}
    # Elk beeld één keer gekopieerd, ook als het in twee prenten zit.
    assert len(list((werk / "plates").iterdir())) == 2
    assert manifest["titles"][0]["text"] == "I · Een"


def test_een_ontbrekend_beeld_houdt_de_houtsnede_tegen(cfg, tmp_path):
    tl, bp = _film([str(tmp_path / "weg.png")])
    with pytest.raises(FileNotFoundError):
        woodcut.write_film(cfg, bp, tl, tmp_path / "houtsnede")


def test_de_camera_gaat_naar_waar_het_meeste_te_zien_is(tmp_path):
    vlak = woodcut.focus_point(_beeld(tmp_path / "vlak.png"))
    assert vlak == (0.5, 0.45)
    fx, fy = woodcut.focus_point(_beeld(tmp_path / "druk.png", rechts_druk=True))
    assert fx > 0.6
    assert 0.25 <= fy <= 0.7


# ---------------------------------------------------------------------------
#  Instellingen en keuze
# ---------------------------------------------------------------------------


def test_de_houtsnede_krijgt_een_eigen_beeldstijl_en_24_beeldjes():
    gewoon = load_config()
    hout = woodcut.woodcut_config(gewoon)
    assert hout.video["style"] == "woodcut" and hout.fps == 24
    assert "charcoal" in hout.raw["illustrations"]["style"]
    # Het origineel blijft zoals het was.
    assert gewoon.raw["illustrations"]["style"] != hout.raw["illustrations"]["style"]


def test_de_stijl_is_met_de_hand_te_kiezen_en_anders_volgt_hij_channel_yaml(monkeypatch):
    cfg = load_config()
    cfg.raw["video"].pop("style", None)
    monkeypatch.delenv("YTAUTO_STIJL", raising=False)
    assert pipeline.long_style(cfg) == ""
    monkeypatch.setenv("YTAUTO_STIJL", "houtsnede")
    assert pipeline.long_style(cfg) == "houtsnede"
    cfg.raw["video"]["style"] = "woodcut"
    monkeypatch.setenv("YTAUTO_STIJL", "standaard")
    assert pipeline.long_style(cfg) == "houtsnede"
    monkeypatch.setenv("YTAUTO_STIJL", "gewoon")
    assert pipeline.long_style(cfg) == ""


def test_één_plek_kiest_de_stijl_van_een_lange_video(monkeypatch):
    cfg = load_config()
    cfg.raw["video"]["style"] = "woodcut"
    bp = SimpleNamespace(variant="", shorts=False)
    # Met de hand 'gewoon': geschilderd, ook al zegt channel.yaml woodcut.
    monkeypatch.setenv("YTAUTO_STIJL", "gewoon")
    gekozen, nieuw = pipeline.long_config(cfg, bp)
    assert gekozen.video["style"] == "painted" and bp.variant == "" and not nieuw
    assert cfg.video["style"] == "woodcut"            # het origineel blijft zoals het was
    # Standaard volgt channel.yaml, en dan wordt de blueprint een houtsnede.
    monkeypatch.setenv("YTAUTO_STIJL", "standaard")
    gekozen, nieuw = pipeline.long_config(cfg, bp)
    assert gekozen.video["style"] == "woodcut" and bp.variant == "houtsnede" and nieuw
    # Een herkansing van een houtsnede blijft een houtsnede.
    cfg.raw["video"]["style"] = "painted"
    monkeypatch.delenv("YTAUTO_STIJL", raising=False)
    gekozen, nieuw = pipeline.long_config(cfg, bp)
    assert gekozen.video["style"] == "woodcut" and not nieuw


def _montage_zonder_werk(tmp_path, monkeypatch, houtsnede):
    """assemble zonder beelden, geluid of controle; houtsnede: wat build_woodcut_video doet."""
    from ytauto.render import animate
    from ytauto.video import assemble as montage
    from ytauto.video import motion
    from ytauto import safety

    tl, bp = _film(["a.png"])
    bp.scenes = []
    monkeypatch.setattr(montage, "prepare_assets", lambda *a, **k: tl)
    monkeypatch.setattr(montage, "save_timeline", lambda *a, **k: None)
    monkeypatch.setattr(montage, "build_audio_track", lambda *a, **k: tmp_path / "mix.wav")
    monkeypatch.setattr(safety, "check_frames", lambda *a, **k: SimpleNamespace(ok=True))
    monkeypatch.setattr(animate, "attach_opening_clip", lambda *a, **k: None)
    gemaakt = []
    monkeypatch.setattr(woodcut, "build_woodcut_video", houtsnede)
    monkeypatch.setattr(motion, "build_motion_video",
                        lambda *a, **k: gemaakt.append("motion") or tmp_path / "video.mp4")
    return montage, bp, gemaakt


def test_mislukt_de_houtsnede_dan_wordt_het_de_gewone_video(tmp_path, monkeypatch):
    """Liever een gewone video op tijd dan geen; en dan telt hij ook als gewone."""
    def stuk(*a, **k):
        raise RuntimeError("geen chrome")

    montage, bp, gemaakt = _montage_zonder_werk(tmp_path, monkeypatch, stuk)
    cfg = woodcut.woodcut_config(load_config())
    video, _ = montage.assemble(cfg, bp, tmp_path, seed=1)
    assert gemaakt == ["motion"] and video == tmp_path / "video.mp4"
    assert bp.variant == ""


def test_alleen_een_houtsnede_blueprint_wordt_een_houtsnede(tmp_path, monkeypatch):
    """Zegt de config woodcut maar is de blueprint gewoon, dan de gewone video."""
    def niet(*a, **k):
        raise AssertionError("geen houtsnede verwacht")

    montage, bp, gemaakt = _montage_zonder_werk(tmp_path, monkeypatch, niet)
    bp.variant = ""
    montage.assemble(woodcut.woodcut_config(load_config()), bp, tmp_path, seed=1)
    assert gemaakt == ["motion"]


# ---------------------------------------------------------------------------
#  De waakhond om de renderer (met een klein Python-proces als renderer)
# ---------------------------------------------------------------------------


def _bewaakt(tmp_path, code, **kwargs):
    """Draai `code` als renderer; geeft (uitkomst of fout, gelezen regels, seconden)."""
    gelezen = []
    instellingen = dict(max_seconds=60.0, quiet_seconds=60.0, tick=0.05, grace=2.0) | kwargs
    begin = time.monotonic()
    try:
        uitkomst = woodcut.run_watched([sys.executable, "-c", code], cwd=tmp_path,
                                       env=dict(os.environ), on_line=gelezen.append,
                                       **instellingen)
    except RuntimeError as fout:
        uitkomst = fout
    return uitkomst, gelezen, time.monotonic() - begin


def test_de_renderer_geeft_zijn_regels_en_zijn_exitcode_door(tmp_path):
    uitkomst, gelezen, _ = _bewaakt(tmp_path, "print('een'); print(); print('twee'); raise SystemExit(3)")
    assert uitkomst == (3, ["een", "twee"])
    assert gelezen == ["een", "twee"]


def test_een_renderer_die_niets_meer_meldt_wordt_gestopt(tmp_path):
    uitkomst, gelezen, duur = _bewaakt(
        tmp_path, "import time; print('begonnen', flush=True); time.sleep(30)", quiet_seconds=0.5)
    assert isinstance(uitkomst, RuntimeError) and "liep vast" in str(uitkomst)
    assert gelezen == ["begonnen"]
    assert duur < 10


def test_een_renderer_die_te_lang_doorgaat_wordt_gestopt_ook_als_hij_blijft_melden(tmp_path):
    uitkomst, gelezen, duur = _bewaakt(
        tmp_path, "import time\nwhile True:\n    print('bezig', flush=True); time.sleep(0.05)",
        max_seconds=0.6)
    assert isinstance(uitkomst, RuntimeError) and "duurde langer" in str(uitkomst)
    assert len(gelezen) > 3
    assert duur < 10


def test_een_renderer_die_niet_wil_stoppen_gaat_met_zijn_kinderen_hard_weg(tmp_path):
    # Negeert SIGTERM en heeft een kind dat de uitvoer openhoudt (zoals ffmpeg):
    # zonder de hele groep te stoppen zou dit 30 s duren.
    code = ("import signal, subprocess, sys, time\n"
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
            "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
            "print('begonnen', flush=True)\n"
            "time.sleep(30)\n")
    uitkomst, _, duur = _bewaakt(tmp_path, code, quiet_seconds=0.3, grace=0.3)
    assert isinstance(uitkomst, RuntimeError)
    assert duur < 10


def test_de_houtsnede_mag_nooit_de_tijd_van_de_gewone_video_opeten():
    # Lukt de houtsnede niet, dan volgt nog de gewone video (~25 min) en de rest
    # (~15 min); dat moet binnen de tijd van de job passen.
    s = woodcut.settings(woodcut.woodcut_config(load_config()))
    werkstroom = (Path(__file__).resolve().parent.parent / ".github" / "workflows" / "publish.yml").read_text()
    job = werkstroom.split("\n  produce:\n", 1)[1]
    minuten = int(job.split("timeout-minutes:", 1)[1].split()[0])
    assert s["timeout_minutes"] + 25 + 15 <= minuten
    assert s["stall_minutes"] < s["timeout_minutes"]


# ---------------------------------------------------------------------------
#  De echte renderer, als Node en Chrome er zijn
# ---------------------------------------------------------------------------


def _chrome_of_niets():
    if woodcut.available():
        return None
    chrome = woodcut.find_chrome()
    if chrome:
        return chrome
    for pad in Path("/opt/pw-browsers").glob("chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell"):
        return str(pad)
    return None


@pytest.mark.skipif(_chrome_of_niets() is None, reason="Node, woodcut/node_modules of Chrome ontbreekt")
def test_de_renderer_maakt_er_een_echte_video_van(cfg, tmp_path, monkeypatch):
    from ytauto.audio.music import SAMPLE_RATE, write_wav
    from ytauto.video.assemble import probe_duration

    monkeypatch.setenv("WOODCUT_CHROME", _chrome_of_niets())
    a, b = _beeld(tmp_path / "a.png"), _beeld(tmp_path / "b.png", rechts_druk=True)
    tl, bp = _film([a, b], holds=[1.0, 1.0], hoofdstukken={0: "Een", 1: "Twee"})
    geluid = tmp_path / "mix.wav"
    write_wav(geluid, np.zeros(int((tl.total + 1.0) * SAMPLE_RATE), dtype=np.float32))
    cfg.raw["woodcut"] = {"workers": 2}
    video = woodcut.build_woodcut_video(cfg, bp, tl, geluid, tmp_path / "video.mp4", tmp_path, seed=5)
    assert video.exists()
    assert probe_duration(video) == pytest.approx(tl.total + 1.0, abs=0.15)
    # De werkmap is opgeruimd, op het manifest na (handig om na te kijken).
    assert (tmp_path / "houtsnede" / "manifest.json").exists()
    assert not (tmp_path / "houtsnede" / "plates").exists()
    shutil.rmtree(tmp_path / "houtsnede", ignore_errors=True)


# ---------------------------------------------------------------------------
#  De staande houtsnede (Short)
# ---------------------------------------------------------------------------


def _staand():
    return pipeline.shorts_config(load_config())


def test_een_staande_houtsnede_houdt_zijn_maat_en_betaalt_geen_bewegend_beeld():
    staand = _staand()
    hout = woodcut.woodcut_short_config(staand)
    assert (hout.video["width"], hout.video["height"]) == (1080, 1920)
    assert hout.video["style"] == "woodcut" and hout.video["woodcut_short"]
    assert not hout.video["opening_clip"] and not hout.video["all_clips"]
    eigen = woodcut.settings(hout)
    assert eigen["caption_chars"] == 18 and eigen["title_page"] is False
    assert eigen["max_plate_seconds"] < woodcut.WOODCUT["max_plate_seconds"]
    # make_video past shorts_config nog een keer toe: dat verandert niets.
    nog_eens = pipeline.shorts_config(hout)
    assert not nog_eens.video["opening_clip"] and nog_eens.video["woodcut_short"]
    # De gewone Short-config blijft zoals hij was.
    assert "woodcut_short" not in staand.video


def test_een_staande_houtsnede_trekt_geen_vel_af_maar_snijdt(tmp_path):
    hout = woodcut.woodcut_short_config(_staand())
    a, b = _beeld(tmp_path / "a.png"), _beeld(tmp_path / "b.png")
    tl, bp = _film([a, b, a], hoofdstukken={0: "Een", 2: "Twee"})
    bp.shorts = True
    platen = woodcut.plan_plates(hout, bp, tl, focus=MIDDEN)
    assert [p.enter for p in platen] == ["first", "cut", "cut"]
    manifest = woodcut.write_film(hout, bp, tl, tmp_path / "houtsnede", seed=1)
    assert manifest["size"] == [1080, 1920]


def test_het_manifest_van_een_lange_video_is_liggend(cfg, tmp_path):
    tl, bp = _film([_beeld(tmp_path / "a.png")])
    manifest = woodcut.write_film(cfg, bp, tl, tmp_path / "houtsnede", seed=1)
    assert manifest["size"] == [1920, 1080]


def test_de_stijl_van_een_short_is_met_de_hand_te_kiezen(monkeypatch):
    staand = _staand()
    monkeypatch.delenv("YTAUTO_STIJL", raising=False)
    assert pipeline.short_look(staand) == (staand, "")
    monkeypatch.setenv("YTAUTO_STIJL", "standaard")
    assert pipeline.short_look(staand)[1] == ""
    monkeypatch.setenv("YTAUTO_STIJL", "houtsnede")
    hout, naam = pipeline.short_look(staand)
    assert naam and hout.video["woodcut_short"]
    monkeypatch.setenv("YTAUTO_STIJL", "grote-woorden")
    groot, naam = pipeline.short_look(staand)
    assert naam and groot.video["caption_words"] == 2
    assert groot.video["caption_size"] > staand.video.get("caption_size", 0.074)
    nog_eens = pipeline.shorts_config(groot)
    for sleutel in ("caption_chars", "caption_words", "caption_size", "caption_y"):
        assert nog_eens.video[sleutel] == groot.video[sleutel], sleutel


def test_een_short_wordt_alleen_een_houtsnede_als_hij_zo_gekozen_is(tmp_path, monkeypatch):
    gevraagd = []
    montage, bp, gemaakt = _montage_zonder_werk(
        tmp_path, monkeypatch, lambda *a, **k: gevraagd.append(1) or tmp_path / "hout.mp4")
    bp.shorts, bp.variant = True, ""
    # channel.yaml zegt woodcut, maar een gewone Short blijft geschilderd.
    gewoon = _staand()
    gewoon.raw["video"]["style"] = "woodcut"
    montage.assemble(gewoon, bp, tmp_path, seed=1)
    assert gemaakt == ["motion"] and not gevraagd
    video, _ = montage.assemble(woodcut.woodcut_short_config(_staand()), bp, tmp_path, seed=1)
    assert gevraagd == [1] and video == tmp_path / "hout.mp4"


def test_bij_een_korte_pauze_blijft_de_ondertitel_staan(cfg):
    tl, bp = _film(["a.png", "b.png"])
    # Een adempauze van 0,3 s midden in de eerste zin.
    tl.scenes[0].words = [(w, k * 0.3 + (0.3 if k >= 5 else 0), k * 0.3 + 0.25 + (0.3 if k >= 5 else 0))
                          for k, w in enumerate(tl.scenes[0].narration.split())]
    _, onder = woodcut.plan_texts(cfg, bp, tl)
    for voor, na in zip(onder, onder[1:]):
        gat = na.t0 - voor.t1
        assert gat == pytest.approx(0) or gat >= woodcut.GAP_HOLD


# ---------------------------------------------------------------------------
#  Het kaartje van de quiz
# ---------------------------------------------------------------------------


def _quiz(tmp_path, onthulling="It's B. Spiced toast floated in the wine."):
    zinnen = ["Why is raising a glass called a toast?", "A. A sailors' word.",
              "B. Bread in the wine.", "C. The clink of glasses.", "Lock it in.",
              onthulling, "And the woman you drank to was the toast."]
    beeld = _beeld(tmp_path / "a.png")
    tl, bp = _film([beeld] * len(zinnen))
    for scene, zin in zip(tl.scenes, zinnen):
        scene.narration = zin
        scene.words = [(w, k * 0.3, k * 0.3 + 0.25) for k, w in enumerate(zin.split())]
    bp.shorts = True
    return tl, bp


def test_een_quiz_krijgt_een_kaartje_met_de_drie_antwoorden(tmp_path):
    hout = woodcut.woodcut_short_config(_staand())
    tl, bp = _quiz(tmp_path)
    bord = woodcut.quiz_board(hout, tl)
    assert [r["letter"] for r in bord["lines"]] == ["A", "B", "C"]
    assert bord["lines"][1]["text"] == "Bread in the wine."
    # Elk antwoord verschijnt als het klinkt, en het kaartje blijft tot na de onthulling.
    assert [r["t0"] for r in bord["lines"]] == sorted(r["t0"] for r in bord["lines"])
    assert bord["answer"] == "B" and tl.starts[5] < bord["reveal"] < bord["t1"]
    assert bord["t1"] == pytest.approx(tl.starts[5] + tl.holds[5])
    # De antwoorden staan op het kaartje, dus niet nog eens als ondertitel.
    _, onder = woodcut.plan_texts(hout, bp, tl)
    assert not any("sailors" in o.text or "clink" in o.text for o in onder)
    assert any("Lock it in" in o.text for o in onder)
    manifest = woodcut.write_film(hout, bp, tl, tmp_path / "houtsnede", seed=1)
    assert manifest["boards"][0]["answer"] == "B" and "scenes" not in manifest["boards"][0]


def test_zonder_onthulling_blijft_het_kaartje_dicht(tmp_path):
    hout = woodcut.woodcut_short_config(_staand())
    tl, _ = _quiz(tmp_path, onthulling="Spiced toast floated in the wine.")
    bord = woodcut.quiz_board(hout, tl)
    assert bord["reveal"] is None and bord["answer"] is None
    assert bord["t1"] == pytest.approx(tl.starts[4] + tl.holds[4])


def test_een_gewone_short_krijgt_geen_kaartje(cfg, tmp_path):
    tl, bp = _film([_beeld(tmp_path / "a.png")] * 3)
    assert woodcut.quiz_board(cfg, tl) is None
    assert woodcut.write_film(cfg, bp, tl, tmp_path / "houtsnede", seed=1)["boards"] == []


def test_het_eerste_beeldje_van_een_short_is_niet_zwart(tmp_path):
    hout = woodcut.woodcut_short_config(_staand())
    tl, bp = _film([_beeld(tmp_path / "a.png")] * 2)
    eerste = woodcut.plan_plates(hout, bp, tl, focus=MIDDEN)[0]
    assert eerste.enter == "first" and eerste.r0 < 0 < eerste.r1


def test_een_short_kan_een_ander_beeldthema_krijgen(monkeypatch):
    staand = _staand()
    for thema in pipeline.THEMAS:
        monkeypatch.setenv("YTAUTO_STIJL", thema)
        anders, naam = pipeline.short_look(staand)
        assert naam and anders.raw["illustrations"]["style"] == pipeline.THEMAS[thema][1]
        assert anders.video["caption_words"] == 2
        assert anders.raw["illustrations"]["model"] == staand.raw["illustrations"]["model"]
    assert staand.raw["illustrations"]["style"] not in [s for _, s in pipeline.THEMAS.values()]
